"""Proving one stretch of a clip: that it shows what is wanted, moves, is filmed, and has nothing in it that it must
not have. The same for a whole shot and for each of its pieces."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from salience.studio.bench import Step
from salience.studio.contracts import Check
from salience.studio.edit.editlist import Frame, frame_for
from salience.studio.edit.measure import pictures, stretch, track
from salience.studio.edit.shots import as_shown, kept_share, sized
from salience.studio.eyes import (
    MOVES,
    Looks,
    Proof,
    Seen,
    filmed_check,
    harm_check,
    look_at,
    overlay_check,
    prove,
)
from salience.studio.production import Framing, Production
from salience.studio.takes import Verdict

AS_CROPPED = "as it is cropped for this video"
_FPS = 30
_WHOLE_WIDE = 640
_WIDEST = 720  # of what the eye is shown, which it makes smaller itself
SHOWN_WHOLE = "It is shown whole, over a dark copy of itself."
_NEARLY_ALL = 0.98  # of the picture; what lies beyond that is no loss
_MUCH_IS_LOST = 0.85  # when a video keeps less of it than this
_OTHER_PLACE = 1 / 3  # of the part that is kept; so far apart, two of them show something else


Focus = tuple[float, float]
# What was seen in the part of the picture that is kept around a focus, by that and its moment.
Crops = dict[tuple[Focus, float], Seen]


@dataclass(frozen=True)
class Wish:
    """What is asked of a clip."""

    step: Step
    video: Production
    path: Path
    wanted: str
    folder: Path
    must_move: bool
    must_be_filmed: bool
    made_by: str | None  # the tool that made it; None for recorded footage
    looks: Looks
    is_named: bool = False  # whether the title of the film names what is wanted
    kept: tuple[float, float] = (1.0, 1.0)  # how much of its picture the video keeps, across and down

    @property
    def is_cropped(self) -> bool:
        return min(self.kept) < _NEARLY_ALL

    @property
    def may_be_whole(self) -> bool:
        """Whether its picture can be shown whole. One that nearly fits would have narrow bars, which look like a
        mistake."""
        return min(self.kept) < _MUCH_IS_LOST

    async def look(self, moment: float, focus: Focus | None = None) -> Seen:
        """What one picture of the clip shows. With a `focus`, what the part shows that the video keeps around it."""
        self.looks.one_more()
        path, at = (self.path, moment) if focus is None else (await _cut_out(self, moment, 0.2, focus), 0.0)
        folder = self.folder / ("search" if focus is None else "cropped")
        (picture,) = await pictures(self.step.media, path, [at], folder)
        seen = (await look_at(self.step, self.video, picture, self.wanted, self.folder)).seen
        self.looks.seen.append(seen)
        return seen

    def is_met_by(self, seen: Seen) -> bool:
        """Whether one picture shows what is wanted, and nothing that it must not. Doubt about harm is asked apart."""
        is_ruled_out = seen.overlay == "seen" or (self.must_be_filmed and seen.made == "drawn")
        return seen.shows_it and not seen.is_harmful and not is_ruled_out


async def prove_stretch(
    wish: Wish,
    start: float,
    length: float,
    *,
    measured: Sequence[Check] = (),
    seen: Mapping[float, Seen] | None = None,
    asked: dict[float, Seen] | None = None,
    begin: float | None = None,
    crops: Crops | None = None,
    focus: Focus | None = None,
    framing: Framing | None = None,
    is_again: bool = False,
) -> Verdict:
    """Cut the stretch out and show it to the eye. `measured` are the checks that it has passed already, and `seen`
    what was seen in it before, by its moment. What is asked anew goes into `asked`, beginning with the one at `begin`.

    Where the video keeps only a part of the picture, the stretch is proved as it will be cropped: around the place that
    the eye names for the whole picture, or around `focus` when that is given. Where the crop loses what the whole
    picture shows, it is proved as a whole, to be shown so. `framing` leaves no choice. `crops` keeps what was seen of
    the parts. With `is_again` the stretch is a part of one whose whole picture was looked at.

    The verdict has the focus and the framing that were judged, for the edit to use. It has no `seconds` when something
    else than what it shows rules the stretch out.
    """
    whole, crops = dict(seen or {}), crops if crops is not None else {}
    new: dict[float, Seen] = {}

    def ruled_out() -> Verdict | None:
        """What was seen in any picture of it counts, however it is shown: all of a crop is in the whole picture too,
        where a small mark is easier to miss."""
        if not wish.is_cropped:
            return None
        against = _against(wish, [*whole.values(), *new.values(), *_inside(crops, start, length)])
        return verdict_of((*measured, against)) if against is not None else None

    try:
        if (no := ruled_out()) is not None:
            return no
        if wish.is_cropped and framing != "whole":
            if not is_again:
                first = await _whole_picture(wish, start, length, measured, whole, new, begin)
                if isinstance(first, Verdict):
                    return first
                whole |= new
            part = await _best_part(wish, start, length, whole, new, begin, crops, focus, framing == "fill")
            if (no := ruled_out()) is not None:
                return no
            if part is not None:
                at, proof = part
                if not is_again and any(one.overlay == "unclear" for one in new.values()) and proof.overlay == "none":
                    proof = replace(proof, overlay="unclear")
                looked = [*whole.values(), *_inside(crops, start, length)]
                return _judged(wish, start, length, measured, looked, proof, at, "fill")
            harm = harm_check([*whole.values(), *_inside(crops, start, length)])
            if harm.status == "not_checked" and not wish.step.a_person_decides:
                return verdict_of((*measured, harm))  # more pictures would not rule it out
        clip = await _cut_out(wish, start, length)
        known = {moment: one for moment, one in whole.items() if one.judged}
        proof = await _prove(
            wish,
            wish.path,
            start,
            length,
            clip=clip,
            known=known,
            asked=new,
            begin=begin if begin not in whole else None,
            asked_before=tuple(whole),
        )
        if (no := ruled_out()) is not None:
            return no
        # Harm and doubt in any picture count, whichever way it is shown. A crop that the eye would not judge is not in
        # the proof when the stretch is a part of a longer one, but it is a doubt all the same.
        looked = [*whole.values(), *proof.seen, *_inside(crops, start, length)]
        return _judged(
            wish, start, length, measured, looked, proof, _middle_of(proof.seen), "whole" if wish.is_cropped else "fill"
        )
    finally:
        if asked is not None:
            asked |= new


def _inside(crops: Crops, start: float, length: float) -> list[Seen]:
    return [one for (_, when), one in crops.items() if start <= when <= start + length]


def _against(wish: Wish, looked: Sequence[Seen]) -> Check | None:
    """What one picture alone says against a stretch: harm, somebody else's lettering, or a drawing."""
    if any(one.is_harmful for one in looked):
        return harm_check(looked)
    if any(one.overlay == "seen" for one in looked):
        return overlay_check(Proof((), None, "seen"))
    if wish.must_be_filmed and any(one.shows_it and one.made == "drawn" for one in looked):
        return filmed_check(Proof(tuple(looked), None))
    return None


async def _whole_picture(
    wish: Wish,
    start: float,
    length: float,
    measured: Sequence[Check],
    seen: Mapping[float, Seen],
    asked: dict[float, Seen] | None,
    begin: float | None,
) -> Verdict | None:
    """One look at the whole picture, with the whole clip, unless one is known. It tells whether the stretch is worth
    more, and where to look. A verdict when it is not."""
    if any(one.shows_it for one in seen.values()):
        return None
    part, first = await _cut_out(wish, start, length), start + length / 2 if begin is None else begin
    proof = await _prove(
        wish,
        wish.path,
        start,
        length,
        clip=part,
        asked=asked,
        begin=first if first not in seen else None,
        only_begin=True,
        asked_before=tuple(seen),
    )
    found = _judged(wish, start, length, measured, (*seen.values(), *proof.seen), proof, None, "fill")
    # Of a clip that a tool made the parts decide: one picture is no reason to have it made again.
    is_useless = begin is not None and not any(one.shows_it for one in proof.seen)
    is_still = wish.must_move and proof.motion is not None and proof.motion.by_itself < MOVES
    return replace(found, seconds=None) if found.seconds is None or is_useless or is_still else None


async def _best_part(
    wish: Wish,
    start: float,
    length: float,
    whole: dict[float, Seen],
    new: dict[float, Seen],
    begin: float | None,
    crops: Crops,
    focus: Focus | None,
    must_be_cropped: bool,
) -> tuple[Focus, Proof] | None:
    """The focus around which to crop, with what was seen around it. None when the whole picture shows the wish where
    the crop does not. `whole` are the whole pictures that are known, and one that is asked here goes into `new` too."""
    first = (start + length / 2 if begin is None else begin) - start
    found: tuple[Focus, Proof] | None = None
    for at in [focus] if focus is not None else _places_to_look(wish, whole.values()):
        there = {when - start: one for (place, when), one in crops.items() if place == at}
        there = {when: one for when, one in there.items() if 0 <= when <= length}
        known = {when: one for when, one in there.items() if one.judged}
        part = await _cut_out(wish, start, length, at)
        asked: dict[float, Seen] = {}
        proof = await _prove(
            wish,
            part,
            0,
            length,
            clip=part,
            known=known,
            asked=asked,
            begin=None if known or first in there else first,
            all_must_show=wish.made_by is None,
            asked_before=tuple(there),
        )
        crops |= {(at, start + when): one for when, one in asked.items()}
        wrong = [when for when, one in sorted((known | asked).items()) if one.is_wrong]
        if not wrong or any(one.is_harmful for one in proof.seen) or (wish.made_by is not None and proof.shows):
            return at, proof
        if found is None or (proof.seen[0].shows_it and not found[1].seen[0].shows_it):
            found = at, proof
        if not proof.seen[0].shows_it:
            continue
        # Something else that fades in is wrong in the whole picture too. Then it is cut off, and the crop is right.
        moment = start + wrong[0]
        if moment not in whole:
            whole[moment] = new[moment] = await wish.look(moment)
        if whole[moment].is_wrong or whole[moment].is_harmful:
            return at, proof
    return None if wish.may_be_whole and not must_be_cropped else found


async def _prove(wish: Wish, path: Path, start: float, length: float, **asking: Any) -> Proof:
    """`start` counts in the file at `path`."""
    folder = wish.folder if path == wish.path else wish.folder / "cropped"
    return await prove(
        wish.step,
        wish.video,
        path,
        start,
        length,
        wish.wanted,
        folder,
        must_move=wish.must_move,
        must_be_filmed=wish.must_be_filmed,
        may_be_doubtful=wish.step.a_person_decides,
        looks=wish.looks,
        **asking,
    )


def _judged(
    wish: Wish,
    start: float,
    length: float,
    measured: Sequence[Check],
    looked: Sequence[Seen],
    proof: Proof,
    focus: Focus | None,
    framing: Framing,
) -> Verdict:
    """`looked` is all that was seen of the stretch, whole or in part. Without a `focus` the proof is of the whole
    picture, though the video keeps a part."""
    decides = wish.step.a_person_decides
    harm, lettering, motion = harm_check(looked), overlay_check(proof), _moves(proof)
    filmed = (filmed_check(proof, wish.made_by),) if wish.must_be_filmed else ()
    for ruled_out in (harm, lettering, *filmed):
        if ruled_out.status == "fail":
            return verdict_of((*measured, ruled_out))
    if harm.status != "pass" and not decides:
        return verdict_of((*measured, harm))  # it was not looked at any further
    # What is not asked of this clip is told as it is, and does not decide.
    needed_too = (motion,) if wish.must_move else ()
    only_told = (*(() if wish.must_move else (motion,)), lettering, *filmed)
    shows = _shows(proof)
    if framing == "whole":
        shows = shows.model_copy(update={"says": f"{shows.says} {SHOWN_WHOLE}"})
    elif wish.is_cropped and focus is not None:
        shows = _shows_as_cropped(proof, wish)
    result = verdict_of((*measured, shows, *needed_too, harm), told=only_told)
    return replace(result, seconds=length, start_seconds=start, focus=focus, framing=framing)


def _middle_of(seen: Sequence[Seen]) -> Focus:
    """The middle of where the eye saw what matters."""
    good = [one.focus for one in seen if one.shows_it] or [one.focus for one in seen] or [(0.5, 0.5)]
    return sum(x for x, _ in good) / len(good), sum(y for _, y in good) / len(good)


def _places_to_look(wish: Wish, whole: Iterable[Seen]) -> list[Focus]:
    """Where to crop: around what the eye named in the whole pictures, and around a second place when it named one that
    is clearly another."""
    named = [one.focus for one in whole if one.shows_it] or [(0.5, 0.5)]
    axis = 0 if wish.kept[0] <= wish.kept[1] else 1
    half = wish.kept[axis] / 2
    places = [round(min(max(half, focus[axis]), 1 - half), 4) for focus in named]
    first = round(sum(places) / len(places), 4)
    second = max(places, key=lambda place: abs(place - first))
    found = [first, second] if abs(second - first) >= _OTHER_PLACE * 2 * half else [first]
    return [(place, 0.5) if axis == 0 else (0.5, place) for place in found]


async def _cut_out(wish: Wish, start: float, seconds: float, focus: Focus | None = None) -> Path:
    """The stretch as a small file of its own, since an eye measures motion through a whole file. With a `focus` only
    the part of the picture that the video keeps around it, cut as the edit cuts it."""
    media = wish.step.media
    clip = await track(media, wish.path)
    inputs, look = stretch(clip, wish.path, start, round(seconds * _FPS), _FPS)
    height = 2 * max(1, round(_WHOLE_WIDE * clip.facts.height / clip.facts.width / 2))
    made, out = sized(clip, _WHOLE_WIDE, height), wish.folder / "stretch.mp4"
    if focus is not None:
        whole = frame_for(wish.video.settings.aspect)
        width = 2 * max(1, round(min(_WIDEST, clip.facts.width * kept_share(clip.facts, whole)[0]) / 2))
        frame = Frame(width, 2 * max(1, round(width * whole.height / whole.width / 2)), _FPS)
        made, out = as_shown(clip, frame, focus), wish.folder / "cropped.mp4"
    save = ["-map", "0:V:0", "-vf", f"{look},{made}", "-c:v", "libx264", "-preset", "veryfast"]
    await media.run([*inputs, *save, "-crf", "18", out], hard_seconds=120 + 20 * seconds)
    return out


def wrong_with(seen: Iterable[Seen], must_be_filmed: bool, *, may_be_doubtful: bool) -> list[Check]:
    """What the pictures that the search saw in a stretch already say against it. Those that the proof asks about lie
    between them, and can look right all the same."""
    seen = tuple(seen)
    lettered = Proof((), None, "seen" if any(one.overlay == "seen" for one in seen) else "none")
    proof = Proof(tuple(one for one in seen if one.judged), None)
    found = [overlay_check(lettered)]
    if must_be_filmed and proof.made == "drawn":
        found.append(filmed_check(proof))
    if proof.shows is False:
        found.append(_shows(proof))
    if any(one.is_doubtful for one in seen) and not may_be_doubtful:
        found.append(harm_check(seen))
    return [check for check in found if check.status != "pass"]


def _shows(proof: Proof) -> Check:
    status = {True: "pass", False: "fail", None: "not_checked"}[proof.shows]
    return Check.model_validate({"name": "shows_what_was_asked", "status": status, "says": proof.says, "by": "eye"})


def _shows_as_cropped(proof: Proof, wish: Wish) -> Check:
    check, wrong = _shows(proof), sum(one.is_wrong for one in proof.seen)
    if wrong and (wish.made_by is None or not proof.shows):
        # Recorded footage has other pieces, so in this one the wanted thing must stay in from end to end.
        says = f"{wrong} of {len(proof.seen)} pictures from it do not show what was asked for."
        check = check.model_copy(update={"status": "fail", "says": says})
    says = check.says.replace("pictures from it", f"pictures from it, {AS_CROPPED},", 1)
    return check.model_copy(update={"says": says})


def _moves(proof: Proof) -> Check:
    """The number that was measured. It is a first line and no proof, so the finding does not claim more."""
    if proof.motion is None:
        status, says = "not_checked", "It could not be measured whether something in it moves by itself."
    else:
        share = proof.motion.by_itself
        status = "pass" if share >= MOVES else "fail"
        says = f"The part of its picture that moves by itself was measured as {share:.1%}."
        if status == "fail":
            says = f"{says[:-1]}, and at least {MOVES:.1%} is needed."
    return Check.model_validate({"name": "moves_by_itself", "status": status, "says": says, "by": "eye"})


def verdict_of(checks: Sequence[Check], told: Sequence[Check] = ()) -> Verdict:
    """`told` are findings that decide nothing."""
    # What failed says more than what could not be checked because of it.
    wrong = sorted((check for check in checks if check.status != "pass"), key=lambda check: check.status != "fail")
    return Verdict(not wrong, wrong[0].says if wrong else "", checks=(*checks, *told))
