"""Asking the eye what pictures show.

A model on the machine itself takes seconds for each question, and answers many at once almost as fast as one. So all
the pictures of a stretch are shown together, and every answer is kept by the picture's hash and the question, so that
nothing is asked twice.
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
_LOOK_SECONDS = 60.0  # four pictures were seen to take up to 35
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

    def more(self, wished: int = 1) -> int:
        """How many of so many more may be looked at. Raises NoMoreLooks when none may."""
        if not self.is_film:
            return wished
        looked = self.step.looked.get(self.part, 0)
        if looked >= MOST_FOR_A_SHOT:
            raise NoMoreLooks
        count = min(wished, MOST_FOR_A_SHOT - looked)
        self.step.looked[self.part] = looked + count
        return count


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
    (look,) = await look_at_all(step, video, [picture], wanted, folder, clip=clip, same_as=same_as)
    return look


async def look_at_all(
    step: Step,
    video: Production,
    shown: Sequence[Path],
    wanted: str,
    folder: Path,
    *,
    clip: Path | None = None,
    same_as: Sequence[Path] = (),
    ends_at_doubt: bool = False,
) -> list[Look]:
    """What each picture shows, asked together. Without `wanted` they are only described. Raises Trouble when it cannot
    be told, and NoMoreLooks when no more may be asked about."""
    files = [await _file(one) for one in shown]
    order = EyeOrder(
        pictures=tuple(files),
        wanted=wanted[:400],
        clip=clip,
        same_as=tuple([await _file(one) for one in same_as]),
        ends_at_doubt=ends_at_doubt,
    )
    clip_sha256 = await asyncio.to_thread(file_sha256, clip) if clip else None
    places = [_kept_at(step, video, order, one.sha256, clip_sha256) for one in files]
    known: dict[Path, _Answer] = {}
    for place in places:
        with suppress(OSError, ValidationError):
            known[place] = _Answer.model_validate_json(place.read_bytes())
    if not ends_at_doubt:
        # What it said when it was to end at a doubt is all of it where it had none.
        shorter = order.model_copy(update={"ends_at_doubt": True})
        for file, place in zip(files, places, strict=True):
            with suppress(OSError, ValidationError):
                kept = _kept_at(step, video, shorter, file.sha256, clip_sha256).read_bytes()
                whole = _Answer.model_validate_json(kept)
                if place not in known and all(seen.judged and seen.harm == "none" for seen in whole.pictures):
                    known[place] = whole
    new = [(one, place) for one, place in zip(files, places, strict=True) if place not in known]
    new = [pair for at, pair in enumerate(new) if pair[1] not in {place for _, place in new[:at]}]
    if new:
        if not step.has_time_for(_LOOK_SECONDS):
            raise Trouble(
                "The time of this step is nearly over, too little to look at another picture. What was seen is kept, so "
                "another try goes on from there."
            )
        if step.may_ask_anew is not None:
            if step.may_ask_anew < len(new):
                raise NoMoreLooks
            step.may_ask_anew -= len(new)
        asked = order.model_copy(update={"pictures": tuple(one for one, _ in new)})
        job = await step.ask(asked, video.settings, folder)
        try:
            answer = _Answer.model_validate(job.answer)
        except ValidationError:
            answer = _Answer(pictures=())
        if len(answer.pictures) != len(new):
            raise Trouble("The tool that looks at pictures gave an answer that could not be understood.")
        for (_, place), one in zip(new, answer.pictures, strict=True):
            known[place] = answer.model_copy(update={"pictures": (one,)})
            # An eye that would not judge it may do so another time, and one that another picture's doubt cut off is asked
            # then. The doubt itself stays one.
            if one.judged or (one.shows and (not wanted or (ends_at_doubt and one.harm != "none"))):
                _keep(place, known[place])
        step.pulse.moved()
    return [_look(known[place]) for place in places]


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
    told = seen.model_dump(exclude={"made"})
    return Look(Seen(**told, overlay=answer.overlay, made=seen.made or answer.made), answer.motion)


async def _file(path: Path) -> PictureFile:
    return PictureFile(sha256=await asyncio.to_thread(file_sha256, path), path=path)


# --- Answers that are kept


def eyes_of(step: Step, video: Production) -> list[list[str]]:
    """The eyes that a video is shown to, with their versions."""
    listed = video.settings.tools.get("eye")
    cards = [tool.card for tool in step.bench.toolbox.with_ability("eye")]
    return [[card.tool_id, card.version] for card in cards if listed is None or card.tool_id in listed]


def _kept_at(step: Step, video: Production, order: EyeOrder, picture_sha256: str, clip_sha256: str | None) -> Path:
    """Where the answer to a question is kept. Another eye, or another version of it, is asked anew."""
    question = [
        eyes_of(step, video),
        order.wanted,
        picture_sha256,
        clip_sha256,
        [one.sha256 for one in order.same_as],
        *(["ends at doubt"] if order.ends_at_doubt else []),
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
    named = {tool.card.tool_id: tool.card.name for tool in step.bench.toolbox.with_ability("eye")}
    used = [f"{named[tool_id]}, version {version}" for tool_id, version in eyes_of(step, video)]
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
    looks: Looks | None = None,
    all_must_show: bool = False,
    asked_before: Collection[float] = (),
    part: tuple[int, int, int, int] | None = None,
) -> Proof:
    """Look at four pictures from a stretch together, and then at others in the place of those that the eye would not
    judge, unless something in the first ones rules the stretch out.

    That is two that do not show what is wanted, or one where `all_must_show`; one with harm in it or, unless it
    `may_be_doubtful`, one that may have; somebody else's lettering, unless it `may_be_lettered`; a drawn one where it
    `must_be_filmed`; and a clip in which nothing moves that has to. `known` are pictures from it by their moment that
    were judged before: all of them count, and they take the place of the nearest ones. One is always asked anew, with
    the clip. What is asked anew goes into `asked`. `looks` counts them, and may allow no more. None of `known`, or of
    the moments that were `asked_before` in vain, is asked about again. With `part` only that part of each picture is
    shown to the eye.
    """
    first = [start + length * (at + 0.5) / _PICTURES for at in range(_PICTURES)]
    seen: list[Seen] = []
    for moment, one in (known or {}).items():
        if len(first) > 1:
            first.remove(min(first, key=lambda other: abs(other - moment)))
        seen.append(one)
    others = [start + length * (at + 1) / (_PICTURES + 1) for at in range(_PICTURES)]
    # Between all of these, in case that most of them were asked about before.
    others += [start + length * (at + 0.5) / (4 * _PICTURES) for at in range(4 * _PICTURES)]
    done = {*(known or {}), *asked_before}
    first = [moment for moment in first if _is_new(moment, done)]
    others = [moment for moment in others if _is_new(moment, {*done, *first})]
    motion: SeenMotion | None = None
    overlay: Literal["none", "seen", "unclear"] = "none"
    for is_first, moments in ((True, first or others[:1]), (False, others)):
        judged = sum(one.judged for one in seen)
        if not is_first:
            moments = [] if judged >= _MUST_SHOW else moments[: _PICTURES - judged]
        if looks is not None and moments:
            moments = moments[: looks.more(len(moments))]
        if not moments:
            break
        shown = await pictures(step.media, path, moments, folder / "proof", part=part)
        found = await look_at_all(
            step, video, shown, wanted, folder, clip=clip if is_first else None, ends_at_doubt=not may_be_doubtful
        )
        seen += [one.seen for one in found]
        if asked is not None:
            asked |= {moment: one.seen for moment, one in zip(moments, found, strict=True)}
        if looks is not None:
            looks.seen.extend(one.seen for one in found)
        motion = motion or next((one.motion for one in found if one.motion is not None), None)
        if is_first or clip is None:
            overlay = max(overlay, *(one.seen.overlay for one in found), key=_BY_WEIGHT.index)
        so_far = Proof(tuple(seen), motion, overlay)
        is_harmful = any(one.is_harmful or (one.is_doubtful and not may_be_doubtful) for one in seen)
        is_out = (overlay == "seen" and not may_be_lettered) or (must_be_filmed and so_far.made == "drawn")
        stands_still = must_move and motion is not None and motion.by_itself < MOVES
        is_lost = so_far.shows is False or (all_must_show and any(one.is_wrong for one in seen))
        if is_harmful or is_out or stands_still or is_lost:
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
