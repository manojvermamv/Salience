"""Proving one stretch of a clip: that it shows what is wanted, moves, is filmed, and has nothing in it that it must
not have. The same for a whole shot and for each of its pieces."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from salience.studio.bench import Step
from salience.studio.contracts import Check
from salience.studio.edit.editlist import Frame, frame_for
from salience.studio.edit.measure import stretch, track
from salience.studio.edit.shots import as_shown, kept_share, sized
from salience.studio.eyes import (
    MOVES,
    Looks,
    Proof,
    Seen,
    filmed_check,
    harm_check,
    overlay_check,
    prove,
)
from salience.studio.production import HARM_IN_DOUBT, Framing, Production
from salience.studio.takes import Verdict

AS_CROPPED = "as it is cropped for this video"
_FPS = 30
_WHOLE_WIDE = 640
_WIDEST = 720  # of what the eye is shown, which it makes smaller itself
SHOWN_WHOLE = "It is shown whole, over a dark copy of itself."
_NEARLY_ALL = 0.98  # of the picture; what lies beyond that is no loss
_MUCH_IS_LOST = 0.85  # when a video keeps less of it than this

Focus = tuple[float, float]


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
    news: str | None = None  # what is spoken of over the shot, when the film's title says that it is of that
    is_cleared: bool = False  # whether this stretch was proved free of harm before
    title: str = ""  # of the film, as its source calls it
    kept: tuple[float, float] = (1.0, 1.0)  # how much of its picture the video keeps, across and down

    @property
    def is_cropped(self) -> bool:
        return min(self.kept) < _NEARLY_ALL

    @property
    def may_be_whole(self) -> bool:
        """Whether its picture can be shown whole. One that nearly fits would have narrow bars, which look like a
        mistake."""
        return min(self.kept) < _MUCH_IS_LOST

    @property
    def may_be_doubtful(self) -> bool:
        """Whether a doubt about harm does not rule a stretch out: a person answers it, or an earlier proof did."""
        return self.step.a_person_decides or self.is_cleared

    def is_met_by(self, seen: Seen) -> bool:
        """Whether one picture shows what is wanted, and nothing that it must not. Doubt about harm is asked apart."""
        is_ruled_out = seen.overlay == "seen" or (self.must_be_filmed and seen.made == "drawn")
        return seen.shows_it and not seen.is_harmful and not is_ruled_out


async def prove_stretch(
    wish: Wish, start: float, length: float, *, measured: Sequence[Check] = (), seen: Mapping[float, Seen] | None = None
) -> Verdict:
    """Cut the stretch out and show it to the eye. `measured` are the checks that it has passed already, and `seen` what
    is known of its whole pictures, by their moment.

    Where the video keeps only a part of the picture, the stretch is proved as it will be cropped, around what stands
    out in it. Where the crop loses what is wanted, it is proved as a whole, to be shown so. What was seen in any picture
    of it counts, however it is shown. The verdict has the focus and the framing that were judged, for the edit to use.
    It has no `seconds` when something else than what it shows rules the stretch out.
    """
    looked = list((seen or {}).values())

    def judged(proof: Proof, focus: Focus | None, framing: Framing) -> Verdict:
        return _judged(wish, start, length, measured, looked, proof, focus, framing)

    if (against := _against(wish, looked)) is not None:
        return verdict_of((*measured, against))
    if wish.is_cropped:
        focus = _place_to_look(wish, looked)
        part = await _cut_out(wish, start, length, focus)
        proof = await _prove(wish, part, 0, length, clip=part, all_must_show=wish.made_by is None)
        looked += proof.seen
        found = judged(proof, focus, "fill")
        loses_it = any(one.is_wrong for one in proof.seen) and found.seconds is not None
        if not loses_it or not wish.may_be_whole:
            return found
    clip = await _cut_out(wish, start, length)
    known = {moment: one for moment, one in (seen or {}).items() if one.judged}
    proof = await _prove(wish, wish.path, start, length, clip=clip, known=known, asked_before=tuple(seen or ()))
    looked += proof.seen
    return judged(proof, _middle_of(proof.seen), "whole" if wish.is_cropped else "fill")


def _against(wish: Wish, looked: Sequence[Seen]) -> Check | None:
    """What one picture alone says against a stretch: harm, or a doubt that nobody answers for, somebody else's
    lettering, or a drawing."""
    if any(one.is_harmful or (one.is_doubtful and not wish.may_be_doubtful) for one in looked):
        return harm_check(looked)
    if any(one.overlay == "seen" for one in looked):
        return overlay_check(Proof((), None, "seen"))
    if wish.must_be_filmed and any(one.shows_it and one.made == "drawn" for one in looked):
        return filmed_check(Proof(tuple(looked), None))
    return None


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
        may_be_doubtful=wish.may_be_doubtful,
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
    if wish.is_cleared and harm.says == HARM_IN_DOUBT:
        says = "No harm was seen in it, and an earlier proof of these very seconds cleared every picture."
        harm = harm.model_copy(update={"status": "pass", "says": says})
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


def _place_to_look(wish: Wish, whole: Sequence[Seen]) -> Focus:
    """Around what to crop: what stands out in the whole pictures, or else their middle."""
    x, y = _middle_of(whole)
    axis = 0 if wish.kept[0] <= wish.kept[1] else 1
    half = wish.kept[axis] / 2
    place = round(min(max(half, (x, y)[axis]), 1 - half), 4)
    return (place, 0.5) if axis == 0 else (0.5, place)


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
