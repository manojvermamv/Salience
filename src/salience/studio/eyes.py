"""Asking the eye what pictures show.

A model on the machine itself takes seconds for each picture. So it is shown one at a time, looking stops as soon as
the answer is clear, and every answer is kept by the picture's hash and the question, so that nothing is asked twice.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from salience.studio.bench import Step, Trouble
from salience.studio.contracts import Check, EyeOrder, PictureFile
from salience.studio.edit.measure import pictures
from salience.studio.edit.shots import file_sha256
from salience.studio.production import Production

MOVES = 0.005  # the share of the picture that must move by itself; stills were measured at up to 0.0021
_PICTURES = 4  # that a stretch is judged by
_MUST_SHOW = 3  # of them
_KEPT_SECONDS = 30 * 86_400

_Share = Annotated[float, Field(ge=0, le=1)]


class _Model(BaseModel):
    # An eye may say more than is asked of it.
    model_config = ConfigDict(frozen=True, extra="ignore")


class Seen(_Model):
    shows: str
    matches: bool
    focus: tuple[_Share, _Share]  # what matters in the picture, across and down
    same: bool | None = None  # whether it is the same someone; None when the eye cannot tell
    judged: bool = True  # False when the eye would not or could not say, which is neither a yes nor a no
    harm: Literal["none", "seen", "unclear"] | None = None  # None from an eye that does not look for it
    # Lettering, a logo or a watermark that belongs to the clip. None from an eye that does not look for it.
    overlay: Literal["none", "seen", "unclear"] | None = None

    @property
    def is_harmful(self) -> bool:
        return self.harm in ("seen", "unclear")

    @property
    def is_wrong(self) -> bool:
        return self.judged and not self.matches


class Motion(_Model):
    by_itself: float = Field(ge=0)  # the share of the picture that moves apart from the camera
    camera: float


class EyeAnswer(_Model):
    pictures: tuple[Seen, ...]
    motion: Motion | None = None
    overlay: Literal["none", "seen", "unclear"] | None = None  # told once, for what is asked one picture at a time


@dataclass(frozen=True)
class Look:
    seen: Seen
    motion: Motion | None


async def look_at(
    step: Step,
    video: Production,
    picture: Path,
    wanted: str,
    folder: Path,
    *,
    clip: Path | None = None,
    same_as: Sequence[Path] = (),
) -> Look:
    """What one picture shows, and with `clip` how much moves in that. Raises Trouble when it cannot be told."""
    order = EyeOrder(
        pictures=(await _file(picture),),
        wanted=wanted[:400],
        clip=clip,
        same_as=tuple([await _file(one) for one in same_as]),
    )
    kept = _kept_at(step, video, order, await asyncio.to_thread(file_sha256, clip) if clip else None)
    with suppress(OSError, ValidationError):
        return _look(EyeAnswer.model_validate_json(kept.read_bytes()))
    job = await step.ask(order, video.settings, folder)
    try:
        answer = EyeAnswer.model_validate(job.answer)
    except ValidationError:
        answer = EyeAnswer(pictures=())
    if len(answer.pictures) != 1:
        raise Trouble("The tool that looks at pictures gave an answer that could not be understood.")
    if answer.pictures[0].judged:
        _keep(kept, answer)  # an eye that would not judge it may do so another time
    step.pulse.moved()
    return _look(answer)


def _look(answer: EyeAnswer) -> Look:
    (seen,) = answer.pictures
    return Look(seen.model_copy(update={"overlay": seen.overlay or answer.overlay}), answer.motion)


async def _file(path: Path) -> PictureFile:
    return PictureFile(sha256=await asyncio.to_thread(file_sha256, path), path=path)


# --- Answers that are kept


def _kept_at(step: Step, video: Production, order: EyeOrder, clip_sha256: str | None) -> Path:
    """Where the answer to a question is kept. Another eye, or another version of it, is asked anew."""
    listed = video.settings.tools.get("eye")
    eyes = [tool.card for tool in step.bench.toolbox.with_ability("eye")]
    question = [
        [[card.tool_id, card.version] for card in eyes if listed is None or card.tool_id in listed],
        order.wanted,
        order.pictures[0].sha256,
        clip_sha256,
        [one.sha256 for one in order.same_as],
    ]
    name = hashlib.sha256(json.dumps(question).encode()).hexdigest()
    return step.bench.folder / "seen" / f"{name}.json"


def _keep(path: Path, answer: EyeAnswer) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    half = path.with_name(f".{uuid4().hex}")
    try:
        half.write_text(answer.model_dump_json(), encoding="utf-8")
        os.replace(half, path)
    except OSError:
        half.unlink(missing_ok=True)  # then it is asked again another time


def forget_old_answers(folder: Path) -> None:
    """Remove the answers that are a month old."""
    for path in (folder / "seen").glob("*.json"):
        with suppress(OSError):
            if time.time() - path.stat().st_mtime > _KEPT_SECONDS:
                path.unlink()


# --- Judging a stretch


@dataclass(frozen=True)
class Proof:
    """What a few pictures from one stretch of a clip show."""

    seen: tuple[Seen, ...]
    motion: Motion | None

    @property
    def shows(self) -> bool | None:
        """None when too few of the pictures could be judged."""
        if sum(one.is_wrong for one in self.seen) > _PICTURES - _MUST_SHOW:
            return False
        return True if sum(one.judged and one.matches for one in self.seen) >= _MUST_SHOW else None

    @property
    def says(self) -> str:
        count, wrong = len(self.seen), [one for one in self.seen if one.is_wrong]
        if self.shows is None:
            judged = sum(one.judged for one in self.seen)
            return (
                f"Only {judged} of {count} pictures from it could be judged, "
                "so it is not known whether it shows what was asked."
            )
        if self.shows:
            return f"{count - len(wrong)} of {count} pictures from it show what was asked for."
        says = f"{len(wrong)} of {count} pictures from it do not show what was asked for."
        return f"{says} {other_than_asked(wrong)}".strip()


async def prove(
    step: Step,
    video: Production,
    path: Path,
    start: float,
    length: float,
    wanted: str,
    folder: Path,
    *,
    clip: Path | None = None,
    must_move: bool = False,
    may_be_lettered: bool = False,
) -> Proof:
    """Look at four pictures from a stretch, and at others in the place of those that the eye would not judge.

    It stops at two that do not show what is wanted, at one with harm in it or, unless it `may_be_lettered`, with
    somebody else's lettering, and where nothing moves that has to.
    """
    first = [start + length * (at + 0.5) / _PICTURES for at in range(_PICTURES)]
    others = [start + length * (at + 1) / (_PICTURES + 1) for at in range(_PICTURES)]
    seen: list[Seen] = []
    motion = None
    for at, moment in enumerate((*first, *others)):
        judged = sum(one.judged for one in seen)
        if judged == _PICTURES or (at == _PICTURES and judged >= _MUST_SHOW):
            break
        (picture,) = await pictures(step.media, path, [moment], folder / "proof")
        look = await look_at(step, video, picture, wanted, folder, clip=None if at else clip)
        seen.append(look.seen)
        motion = motion or look.motion
        stands_still = must_move and motion is not None and motion.by_itself < MOVES
        is_lettered = look.seen.overlay == "seen" and not may_be_lettered
        if look.seen.is_harmful or is_lettered or stands_still or Proof(tuple(seen), motion).shows is False:
            break
    return Proof(tuple(seen), motion)


def other_than_asked(wrong: Sequence[Seen]) -> str:
    """What is there instead, in the eye's own words."""
    shows = " ".join(next((one.shows for one in wrong if one.shows.strip()), "").split())
    return f"One shows: {shows[:160].rstrip('.')}." if shows else ""


def overlay_check(seen: Sequence[Seen]) -> Check:
    """Whether somebody's logo, watermark or lettering is in the clip. What is only unclear is told and refuses
    nothing: signs and screens in a scene look much the same."""
    status, says = "pass", "No logo, watermark or lettering was seen in it."
    if any(one.overlay == "seen" for one in seen):
        status, says = "fail", "It has a logo, a watermark or lettering of somebody else in it."
    elif any(one.overlay == "unclear" for one in seen):
        status, says = "not_checked", "It may have a logo, a watermark or lettering of somebody else in it."
    elif not seen or any(one.overlay is None for one in seen):
        status = "not_checked"
        says = "The tool that looks at pictures does not say whether a logo or lettering of somebody else is in them."
    return Check.model_validate({"name": "no_foreign_lettering", "status": status, "says": says, "by": "eye"})


def harm_check(seen: Sequence[Seen]) -> Check:
    """Whether anything in the pictures must not be shown. Only a clear no from the eye for each of them is a pass."""
    status, says = "pass", "Nobody is hurt in it, and nothing else in it is shocking."
    if any(one.harm == "seen" for one in seen):
        status, says = "fail", "It may show someone being hurt, blood, a weapon being fired, or nudity."
    elif any(one.harm == "unclear" for one in seen):
        status, says = "fail", "It cannot be ruled out that someone is hurt in it, or that it shows something shocking."
    elif not seen or any(one.harm is None for one in seen):
        status, says = "not_checked", "The tool that looks at pictures does not say whether anyone is harmed in them."
    return Check.model_validate({"name": "nobody_is_harmed", "status": status, "says": says, "by": "eye"})
