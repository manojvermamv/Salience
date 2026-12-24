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
from salience.studio.production import Production
from salience.studio.takes import Verdict

AS_CROPPED = "as it is cropped for this video"
_FPS = 30
_WHOLE_WIDE = 640
_WIDEST = 720  # of what the eye is shown, which it makes smaller itself
_NEARLY_ALL = 0.98  # of the picture; what lies beyond that is no loss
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
    kept: tuple[float, float] = (1.0, 1.0)  # how much of its picture the video keeps, across and down

    @property
    def is_cropped(self) -> bool:
        return min(self.kept) < _NEARLY_ALL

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
    is_again: bool = False,
) -> Verdict:
    """Cut the stretch out and show it to the eye, as the video will show it. `measured` are the checks that it has
    passed already, and `seen` what was seen in it before, by its moment. What is asked anew goes into `asked`,
    beginning with the one at `begin`.

    Where the video keeps only a part of the picture, that part decides. It is looked at around the place that the eye
    names for the whole picture, and else around others, or only around `focus` when that is given. `crops` keeps what
    was seen of the parts. The verdict has the focus that was judged, for the edit to use. With `is_again` the stretch
    is a part of one whose whole picture was looked at.

    The verdict has no `seconds` when something else than what it shows rules the stretch out.
    """
    seen = seen or {}
    if wish.is_cropped:
        crops = crops if crops is not None else {}
        whole = None if is_again else await _whole_picture(wish, start, length, measured, seen, asked, begin)
        if isinstance(whole, Verdict):
            return whole
        looked = [*seen.values(), *(whole.seen if whole is not None else ())]
        at, proof = await _best_part(wish, start, length, looked, begin, crops, focus)
        if whole is not None and whole.overlay == "unclear" and proof.overlay == "none":
            proof = replace(proof, overlay="unclear")
        # Harm and doubt in any picture count, whichever part of it the video keeps. A crop that the eye would not judge
        # is not in the proof when the stretch is a part of a longer one, but it is a doubt all the same.
        in_crops = [one for (_, when), one in crops.items() if start <= when <= start + length]
        return _judged(wish, start, length, measured, (*looked, *in_crops), proof, at)
    part = await _cut_out(wish, start, length)
    known = {moment: one for moment, one in seen.items() if one.judged}
    proof = await _prove(wish, wish.path, start, length, clip=part, known=known, asked=asked, begin=begin)
    return _judged(wish, start, length, measured, (*seen.values(), *proof.seen), proof, _middle_of(proof.seen))


async def _whole_picture(
    wish: Wish,
    start: float,
    length: float,
    measured: Sequence[Check],
    seen: Mapping[float, Seen],
    asked: dict[float, Seen] | None,
    begin: float | None,
) -> Proof | Verdict | None:
    """One look at the whole picture, with the whole clip. It tells whether the stretch is worth more, and where to
    look. A verdict when it is not, and None when that is known already."""
    if any(one.shows_it for one in seen.values()):
        return None
    part, first = await _cut_out(wish, start, length), start + length / 2 if begin is None else begin
    proof = await _prove(wish, wish.path, start, length, clip=part, asked=asked, begin=first, only_begin=True)
    found = _judged(wish, start, length, measured, (*seen.values(), *proof.seen), proof, None)
    # Of a clip that a tool made the parts decide: one picture is no reason to have it made again.
    is_useless = begin is not None and not any(one.shows_it for one in proof.seen)
    is_still = wish.must_move and proof.motion is not None and proof.motion.by_itself < MOVES
    return replace(found, seconds=None) if found.seconds is None or is_useless or is_still else proof


async def _best_part(
    wish: Wish,
    start: float,
    length: float,
    whole: Sequence[Seen],
    begin: float | None,
    crops: Crops,
    focus: Focus | None,
) -> tuple[Focus, Proof]:
    """The focus that keeps the wanted thing in from end to end, or else the first that does so in the picture asked
    first. With what was seen around it."""
    first = (start + length / 2 if begin is None else begin) - start
    second_best: tuple[Focus, Proof] | None = None
    for at in [focus] if focus is not None else _places_to_look(wish, _middle_of(whole)):
        known = {when - start: one for (place, when), one in crops.items() if place == at and one.judged}
        known = {when: one for when, one in known.items() if 0 <= when <= length}
        part = await _cut_out(wish, start, length, at)
        new: dict[float, Seen] = {}
        proof = await _prove(
            wish, part, 0, length, clip=part, known=known, asked=new, begin=None if known else first
        )
        crops |= {(at, start + when): one for when, one in new.items()}
        wrong = [when for when, one in sorted((known | new).items()) if one.is_wrong]
        if not wrong or any(one.is_harmful for one in proof.seen) or (wish.made_by is not None and proof.shows):
            return at, proof
        if proof.seen[0].shows_it:
            second_best = second_best or (at, proof)
            first = wrong[0]  # where another place has to be better
    return second_best or (at, proof)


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
    shows = _shows_as_cropped(proof, wish) if wish.is_cropped and focus is not None else _shows(proof)
    result = verdict_of((*measured, shows, *needed_too, harm), told=only_told)
    return replace(result, seconds=length, start_seconds=start, focus=focus)


def _middle_of(seen: Sequence[Seen]) -> Focus:
    """The middle of where the eye saw what matters."""
    good = [one.focus for one in seen if one.shows_it] or [one.focus for one in seen] or [(0.5, 0.5)]
    return sum(x for x, _ in good) / len(good), sum(y for _, y in good) / len(good)


def _places_to_look(wish: Wish, hint: Focus) -> list[Focus]:
    """Where to crop, the likeliest place first: around what the eye named, and then around the two nearest of the
    middle and both ends that show something else. What is named is what catches the eye, and need not be what was
    asked for."""
    axis = 0 if wish.kept[0] <= wish.kept[1] else 1
    half = wish.kept[axis] / 2
    first = round(min(max(half, hint[axis]), 1 - half), 4)
    others = [round(place, 4) for place in (half, 0.5, 1 - half) if abs(place - first) >= _OTHER_PLACE * 2 * half]
    places = [first, *sorted(others, key=lambda place: abs(place - first))[:2]]
    return [(place, 0.5) if axis == 0 else (0.5, place) for place in places]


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
