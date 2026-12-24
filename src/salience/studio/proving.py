"""Proving one stretch of a clip: that it shows what is wanted, moves, is filmed, and has nothing in it that it must
not have. The same for a whole shot and for each of its pieces."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from salience.studio.bench import Step
from salience.studio.contracts import Check
from salience.studio.edit.measure import pictures, stretch, track
from salience.studio.eyes import MOVES, Proof, Seen, filmed_check, harm_check, look_at, overlay_check, prove
from salience.studio.production import Production
from salience.studio.takes import Verdict

_FPS = 30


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

    async def look(self, moment: float) -> Seen:
        """What one picture of the clip shows."""
        (picture,) = await pictures(self.step.media, self.path, [moment], self.folder / "search")
        return (await look_at(self.step, self.video, picture, self.wanted, self.folder)).seen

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
    most: int | None = None,
    begin: float | None = None,
) -> Verdict:
    """Cut the stretch out and show it to the eye. `measured` are the checks that it has passed already, and `seen` what
    was seen in it before, by its moment. What is asked anew goes into `asked`, which are at most `most` pictures, beginning
    with the one at `begin`."""
    seen = seen or {}
    step, must_move, must_be_filmed = wish.step, wish.must_move, wish.must_be_filmed
    part = await _cut_out(step, wish.path, start, length, wish.folder)
    proof = await prove(
        step,
        wish.video,
        wish.path,
        start,
        length,
        wish.wanted,
        wish.folder,
        clip=part,
        must_move=must_move,
        must_be_filmed=must_be_filmed,
        may_be_doubtful=step.a_person_decides,
        known={moment: one for moment, one in seen.items() if one.judged},
        asked=asked,
        most=most,
        begin=begin,
    )
    harm, lettering, motion = harm_check((*seen.values(), *proof.seen)), overlay_check(proof), _moves(proof)
    filmed = (filmed_check(proof, wish.made_by),) if must_be_filmed else ()
    for ruled_out in (harm, lettering, *filmed):
        if ruled_out.status == "fail":
            return verdict_of((*measured, ruled_out))
    if harm.status != "pass" and not step.a_person_decides:
        return verdict_of((*measured, harm))  # it was not looked at any further
    # What is not asked of this clip is told as it is, and does not decide.
    needed_too = (motion,) if must_move else ()
    only_told = (*(() if must_move else (motion,)), lettering, *filmed)
    result = verdict_of((*measured, _shows(proof), *needed_too, harm), told=only_told)
    good = [one.focus for one in proof.seen if one.shows_it] or [(0.5, 0.5)]
    focus = (sum(x for x, _ in good) / len(good), sum(y for _, y in good) / len(good))
    return replace(result, seconds=length, start_seconds=start, focus=focus)


async def _cut_out(step: Step, path: Path, start: float, seconds: float, folder: Path) -> Path:
    """The stretch as a small file of its own, since an eye measures motion through a whole file."""
    inputs, look = stretch(await track(step.media, path), path, start, round(seconds * _FPS), _FPS)
    out = folder / "stretch.mp4"
    save = ["-map", "0:V:0", "-vf", f"{look},scale=640:-2,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast"]
    await step.media.run([*inputs, *save, "-crf", "18", out], hard_seconds=120 + 20 * seconds)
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
