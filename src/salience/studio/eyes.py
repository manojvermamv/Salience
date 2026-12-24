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
from collections.abc import Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import ValidationError

from salience.studio.bench import Step, Trouble
from salience.studio.contracts import Check, EyeAnswer, EyeOrder, PictureFile, SeenMotion, SeenPicture
from salience.studio.edit.ffmpeg import EditFailed
from salience.studio.edit.measure import pictures
from salience.studio.edit.shots import file_sha256
from salience.studio.lettering import grey, opened
from salience.studio.production import HARM_IN_DOUBT, NOBODY_IS_HARMED, Production

_BY_WEIGHT = ("none", "unclear", "seen")
LOOKED_AT_BY = "looked_at_by"  # the name of the finding that tells which eye it was
MOVES = 0.005  # the share of the picture that must move by itself; stills were measured at up to 0.0021
_PLAIN = 12  # of 256 greys between the dark and the bright parts of a picture; what shows something had 83 and more
_PICTURES = 4  # that a stretch is judged by
_MUST_SHOW = 3  # of them
MOST_FOR_A_SHOT = 60  # pictures of all films together that are looked at for one shot in one step
_SAME_MOMENT = 0.02  # seconds; two pictures that are nearer to each other are the same one
_LOOK_SECONDS = 60.0  # one picture was seen to take up to 35
_KEPT_SECONDS = 30 * 86_400


Made = Literal["filmed", "drawn", "unclear"]
_MADE_BY_WEIGHT = ("filmed", "unclear", "drawn")


class _Answer(EyeAnswer):
    """An eye's answer, also from one that says whether it looks at real footage or at something drawn."""

    made: Made = "unclear"


class Seen(SeenPicture):
    """What an eye says of one picture, and of lettering and the kind of picture in all that it was shown with it."""

    overlay: Literal["none", "seen", "unclear"] = "unclear"
    made: Made = "unclear"

    @property
    def is_harmful(self) -> bool:
        return self.harm == "seen"

    @property
    def is_doubtful(self) -> bool:
        """Whether harm can neither be seen nor ruled out."""
        return self.harm == "unclear"

    @property
    def shows_it(self) -> bool:
        return self.judged and self.matches

    @property
    def is_wrong(self) -> bool:
        return self.judged and not self.matches


class NoMoreLooks(Exception):
    """As many pictures were looked at for this shot as may be."""


@dataclass(frozen=True)
class Looks:
    """The pictures of one clip that are looked at for one shot. Those of films are counted over all films. A clip that
    a tool made is looked at in any case, since it may have cost money."""

    step: Step
    part: str
    is_film: bool
    seen: list[Seen] = field(default_factory=list)  # in the order in which they were asked about

    def one_more(self) -> None:
        """Raises NoMoreLooks when there may be none."""
        if self.is_film:
            if are_used_up(self.step, self.part):
                raise NoMoreLooks
            self.step.looked[self.part] = self.step.looked.get(self.part, 0) + 1


def are_used_up(step: Step, part: str) -> bool:
    return step.looked.get(part, 0) >= MOST_FOR_A_SHOT


@dataclass(frozen=True)
class Look:
    seen: Seen
    motion: SeenMotion | None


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
        return _look(_Answer.model_validate_json(kept.read_bytes()))
    if not step.has_time_for(_LOOK_SECONDS):
        raise Trouble(
            "The time of this step is nearly over, too little to look at another picture. What was seen is kept, so "
            "another try goes on from there."
        )
    if step.may_ask_anew is not None:
        if step.may_ask_anew < 1:
            raise NoMoreLooks
        step.may_ask_anew -= 1
    job = await step.ask(order, video.settings, folder)
    try:
        answer = _Answer.model_validate(job.answer)
    except ValidationError:
        answer = _Answer(pictures=())
    if len(answer.pictures) != 1:
        raise Trouble("The tool that looks at pictures gave an answer that could not be understood.")
    if answer.pictures[0].judged:
        _keep(kept, answer)  # an eye that would not judge it may do so another time
    step.pulse.moved()
    return _look(answer)


async def is_plain(step: Step, picture: Path, folder: Path) -> bool:
    """Whether a picture is black or all of one colour, as the first one of many films is. An eye that is asked about
    it makes something up. One that cannot be opened is left to the eye."""
    try:
        points = sorted(await grey(step.media, opened(picture), "[0:V:0]scale=32:32:flags=area,format=gray", folder))
    except (EditFailed, OSError):
        return False
    edge = len(points) // 50  # a speck does not count
    return bool(points) and points[-1 - edge] - points[edge] < _PLAIN


def _look(answer: _Answer) -> Look:
    (seen,) = answer.pictures
    return Look(Seen(**seen.model_dump(), overlay=answer.overlay, made=answer.made), answer.motion)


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


def _keep(path: Path, answer: _Answer) -> None:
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


def looked_at_by(step: Step, video: Production) -> Check:
    """Which eye looks at pictures for a video now, to be kept with what it said."""
    listed = video.settings.tools.get("eye")
    eyes = [tool.card for tool in step.bench.toolbox.with_ability("eye")]
    used = [f"{card.name}, version {card.version}" for card in eyes if listed is None or card.tool_id in listed]
    says = f"Its pictures were shown to {' or '.join(used)}."
    return Check(name=LOOKED_AT_BY, status="pass", says=says[:400], by="studio")


# --- Judging a stretch


@dataclass(frozen=True)
class Proof:
    """What a few pictures from one stretch of a clip show."""

    seen: tuple[Seen, ...]
    motion: SeenMotion | None
    # Lettering laid over the clip. An eye that was given all of it tells that better than from any one picture.
    overlay: Literal["none", "seen", "unclear"] = "unclear"

    @property
    def made(self) -> Made:
        """The worst that was said of a picture that shows what is wanted. The eye is not asked it of the others."""
        kinds = [one.made for one in self.seen if one.shows_it]
        return max(kinds, key=_MADE_BY_WEIGHT.index, default="unclear")

    @property
    def shows(self) -> bool | None:
        """None when too few of the pictures could be judged."""
        if sum(one.is_wrong for one in self.seen) > _PICTURES - _MUST_SHOW:
            return False
        return True if sum(one.shows_it for one in self.seen) >= _MUST_SHOW else None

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
    must_be_filmed: bool = False,
    may_be_doubtful: bool = False,
    known: Mapping[float, Seen] | None = None,
    asked: dict[float, Seen] | None = None,
    begin: float | None = None,
    only_begin: bool = False,
    looks: Looks | None = None,
    all_must_show: bool = False,
    asked_before: Collection[float] = (),
    part: tuple[int, int, int, int] | None = None,
) -> Proof:
    """Look at four pictures from a stretch, and at others in the place of those that the eye would not judge.

    It stops at two that do not show what is wanted, at one with harm in it or, unless it `may_be_doubtful`, one that
    may have, or, unless it `may_be_lettered`, with somebody else's lettering, at a drawn one where it
    `must_be_filmed`, and where nothing moves that has to. `known` are pictures from it by their moment that
    were judged before: all of them count, and they take the place of the nearest ones. One is always asked anew, with
    the clip. What is asked anew goes into `asked`. The first is the one at `begin`,
    when that is given, and nothing more is asked when it does not show what is wanted, or
    with `only_begin`. `looks` counts them, and may allow no more. With
    `all_must_show` it stops at the first that does not show what is wanted. None of `known`, or of the moments that
    were `asked_before` in vain, is asked about again. With `part` only that part of each picture is shown to the eye.
    """
    first = [start + length * (at + 0.5) / _PICTURES for at in range(_PICTURES)]
    seen: list[Seen] = []
    for moment, one in (known or {}).items():
        if len(first) > 1:
            first.remove(min(first, key=lambda other: abs(other - moment)))
        seen.append(one)
    if begin is not None:
        first.remove(min(first, key=lambda other: abs(other - begin)))
        first.insert(0, begin)
    others = [start + length * (at + 1) / (_PICTURES + 1) for at in range(_PICTURES)]
    # Between all of these, in case that most of them were asked about before.
    others += [start + length * (at + 0.5) / (4 * _PICTURES) for at in range(4 * _PICTURES)]
    done = {*(known or {}), *asked_before}
    first = [moment for moment in first if _is_new(moment, done)]
    others = [moment for moment in others if _is_new(moment, {*done, *first})][: _PICTURES + (not first)]
    motion: SeenMotion | None = None
    overlay: Literal["none", "seen", "unclear"] = "none"
    for at, moment in enumerate((*first, *others)):
        judged = sum(one.judged for one in seen)
        if at and (judged >= _PICTURES or (at == len(first) and judged >= _MUST_SHOW)):
            break
        if looks is not None:
            looks.one_more()
        (picture,) = await pictures(step.media, path, [moment], folder / "proof", part=part)
        look = await look_at(step, video, picture, wanted, folder, clip=None if at else clip)
        seen.append(look.seen)
        if asked is not None:
            asked[moment] = look.seen
        if looks is not None:
            looks.seen.append(look.seen)
        motion = motion or look.motion
        stands_still = must_move and motion is not None and motion.by_itself < MOVES
        if at == 0 or (clip is None and _BY_WEIGHT.index(look.seen.overlay) > _BY_WEIGHT.index(overlay)):
            overlay = look.seen.overlay
        so_far = Proof(tuple(seen), motion, overlay)
        is_drawn = must_be_filmed and so_far.made == "drawn"
        is_harmful = look.seen.is_harmful or (look.seen.is_doubtful and not may_be_doubtful)
        is_lettered = overlay == "seen" and not may_be_lettered
        is_useless = begin is not None and at == 0 and not look.seen.shows_it
        is_ruled_out = is_harmful or is_lettered or is_drawn or stands_still or is_useless
        is_lost = so_far.shows is False or (all_must_show and look.seen.is_wrong)
        if is_ruled_out or is_lost or only_begin:
            break
    return Proof(tuple(seen), motion, overlay)


def _is_new(moment: float, done: Collection[float]) -> bool:
    return all(abs(moment - other) >= _SAME_MOMENT for other in done)


def other_than_asked(wrong: Sequence[Seen]) -> str:
    """What is there instead, in the eye's own words."""
    shows = " ".join(next((one.shows for one in wrong if one.shows.strip()), "").split())
    return f"One shows: {shows[:160].rstrip('.')}." if shows else ""


def overlay_check(proof: Proof) -> Check:
    """Whether somebody's logo, watermark or lettering is in the clip. What is only unclear is told and refuses
    nothing: signs and screens in a scene look much the same."""
    status, says = {
        "none": ("pass", "No logo, watermark or lettering was seen in it."),
        "seen": ("fail", "It has a logo, a watermark or lettering of somebody else in it."),
        "unclear": (
            "not_checked",
            "It could not be told whether a logo, a watermark or lettering of somebody else is in it.",
        ),
    }[proof.overlay]
    return Check.model_validate({"name": "no_foreign_lettering", "status": status, "says": says, "by": "eye"})


def filmed_check(proof: Proof, made_by: str | None = None) -> Check:
    """Whether a clip that has to look like real footage does. A drawing that only may be one refuses nothing.

    `made_by` names the tool that made it. However real that looks, it is no footage of anything."""
    status, says = {
        "filmed": (
            "pass",
            "It is real footage, and not drawn or animated."
            if made_by is None
            else f"It looks filmed, and not drawn or animated. {made_by} made it, so it is no real footage.",
        ),
        "drawn": ("fail", "It is drawn or animated, and real footage was asked for."),
        "unclear": ("not_checked", "It could not be told whether it was filmed or drawn."),
    }[proof.made]
    return Check.model_validate({"name": "is_filmed", "status": status, "says": says, "by": "eye"})


def harm_check(seen: Sequence[Seen]) -> Check:
    """Whether anything in the pictures must not be shown. Only a clear no from the eye for each of them is a pass.
    What is only not ruled out is for a person to look at."""
    status, says = "pass", "Nobody is hurt in it, and nothing else in it is shocking."
    if any(one.harm == "seen" for one in seen):
        status, says = "fail", "It may show someone being hurt, blood, a weapon being fired, or nudity."
    elif any(one.is_doubtful for one in seen):
        status = "not_checked"
        says = HARM_IN_DOUBT
    elif not seen:
        status, says = "not_checked", "No picture of it was looked at for harm."
    return Check.model_validate({"name": NOBODY_IS_HARMED, "status": status, "says": says, "by": "eye"})
