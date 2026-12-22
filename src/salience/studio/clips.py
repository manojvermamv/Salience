"""Judging one clip: which stretch of it shows what is wanted, and whether that stretch can be used."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from salience.studio.bench import Step
from salience.studio.contracts import Check, Job
from salience.studio.edit.ffmpeg import FileRefused
from salience.studio.edit.measure import check_clip, cuts, facts, pictures, stretch, track
from salience.studio.eyes import HARM, EyeAnswer, Seen, look_at
from salience.studio.jobs import part_name
from salience.studio.orders import SPARE_SECONDS
from salience.studio.production import Production, Take, current_take, recipe, shot_part
from salience.studio.takes import Verdict

ELSEWHERE = "Another shot of this video already shows this footage."
_MOMENTS = 8  # pictures that a clip is searched with
_PROOF = 4  # pictures that a stretch is judged by, and how many of them must show what is wanted
_ENOUGH_PROOF = 3
_MOVES = 0.005  # the share of the picture that must move by itself; stills were measured at up to 0.0021
# Kept beyond what the shot needs, so that a small change of the timeline does not ask for another take.
_KEPT_SECONDS = 0.5
_EDGE_SECONDS = 0.1  # kept away from a cut, whose moment is only known to the picture
_FPS = 30


async def judge_clip(step: Step, video: Production, take: Take, path: Path, job: Job) -> Verdict:
    """Find the best stretch for the shot and check it. Raises Trouble only for what is not the clip's fault."""
    if await _is_elsewhere(step, video, take):
        return Verdict(False, ELSEWHERE)
    name = part_name(video, take.part)
    await step.pulse.doing(f"Making {name[0].lower()}{name[1:]}: looking at take {take.try_number}.")
    try:
        async with step.scratch() as folder:
            found = await _judged(step, video, take, path, folder)
    except FileRefused as refused:
        return _bad("plays", str(refused))
    if found.good and await _is_elsewhere(step, video, take):
        return replace(found, good=False, reason=ELSEWHERE)
    return found


async def _judged(step: Step, video: Production, take: Take, path: Path, folder: Path) -> Verdict:
    # A photograph that the camera moves over passes every other check, so where stills are not allowed this one counts.
    order, needs_motion = take.order, video.intent.requires_subject_motion or not video.intent.allow_still_fallback
    assert order.ability == "shot"
    needed, wanted = order.seconds - SPARE_SECONDS, order.wanted
    scenes = _scenes(await cuts(step.media, path), (await facts(step.media, path)).seconds, needed)
    if not scenes:
        return _bad("long_enough", f"It has no scene that lasts the {needed:.1f} seconds that are needed.")
    start, end = scenes[0]
    if sum(b - a for a, b in scenes) > needed + 2 * _KEPT_SECONDS:
        moments = _spread(scenes, _MOMENTS)
        shown = await look_at(step, video, await pictures(step.media, path, moments, folder), wanted, folder)
        matches = [seen.matches for seen in shown.pictures]
        if not any(matches):
            return _bad("shows_what_was_asked", _does_not_show(shown.pictures))
        start, end = _best(scenes, moments, matches, needed)
    length = min(end - start, needed + _KEPT_SECONDS)
    checks = await check_clip(step.media, path, start_seconds=start, seconds=length, needs_motion=needs_motion)
    if any(check.status != "pass" for check in checks):
        return _verdict(checks)
    moments = [start + length * (at + 0.5) / _PROOF for at in range(_PROOF)]
    proof = await pictures(step.media, path, moments, folder / "proof")
    part = await _cut_out(step, path, start, length, folder)
    shown = await look_at(step, video, proof, wanted, folder, clip=part)
    harm = await look_at(step, video, proof, HARM, folder)
    found = _verdict((*checks, _shows(shown.pictures), _moves(shown, needs_motion), _harmless(harm)))
    good = [seen.focus for seen in shown.pictures if seen.matches] or [(0.5, 0.5)]
    focus = (sum(x for x, _ in good) / len(good), sum(y for _, y in good) / len(good))
    return replace(found, seconds=length, start_seconds=start, focus=focus)


async def _cut_out(step: Step, path: Path, start: float, seconds: float, folder: Path) -> Path:
    """The stretch as a small file of its own, since an eye measures motion through a whole file."""
    inputs, look = stretch(await track(step.media, path), path, start, round(seconds * _FPS), _FPS)
    out = folder / "stretch.mp4"
    save = ["-map", "0:V:0", "-vf", f"{look},scale=640:-2,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast"]
    await step.media.run([*inputs, *save, "-crf", "18", out], hard_seconds=120 + 20 * seconds)
    return out


# --- Which stretch


def _scenes(changes: Sequence[float], length: float, needed: float) -> list[tuple[float, float]]:
    """The parts of a clip without a cut that are long enough, as start and end."""
    edges = [0.0, *changes, length]
    scenes = [
        (start + (_EDGE_SECONDS if start else 0), end - (_EDGE_SECONDS if end < length else 0))
        for start, end in zip(edges, edges[1:], strict=False)
    ]
    return [(start, end) for start, end in scenes if end - start >= needed]


def _spread(scenes: Sequence[tuple[float, float]], count: int) -> list[float]:
    """Moments at equal distances over all scenes together."""
    whole = sum(end - start for start, end in scenes)
    moments = []
    for at in range(count):
        rest = whole * (at + 0.5) / count
        for start, end in scenes:
            if rest <= end - start:
                moments.append(start + rest)
                break
            rest -= end - start
    return moments


def _best(
    scenes: Sequence[tuple[float, float]], moments: Sequence[float], matches: Sequence[bool], needed: float
) -> tuple[float, float]:
    """Where the best stretch starts, and where its scene ends: the one with the most matches and the fewest misses."""

    def worth(start: float) -> tuple[int, float]:
        inside = [(at, match) for at, match in zip(moments, matches, strict=True) if start <= at <= start + needed]
        good = [at for at, match in inside if match]
        # Among equals, the one whose middle is nearest to what was seen.
        off = abs(start + needed / 2 - sum(good) / len(good)) if good else needed
        return sum(1 if match else -1 for _, match in inside), -off

    starts = [
        (min(max(start, at - share * needed), end - needed), end)
        for start, end in scenes
        for at, match in zip(moments, matches, strict=True)
        if match and start <= at <= end
        for share in (0.5, 0.1, 0.9)
    ]
    return max(starts, key=lambda one: worth(one[0]))


# --- What was found


def _shows(seen: Sequence[Seen]) -> Check:
    right = sum(one.matches for one in seen)
    says = f"{right} of {len(seen)} pictures from it show what was asked for."
    if right < _ENOUGH_PROOF:
        says = f"Only {says} {_other(seen)}" if right else _does_not_show(seen)
    return _by_eye("shows_what_was_asked", right >= _ENOUGH_PROOF, says)


def _does_not_show(seen: Sequence[Seen]) -> str:
    return f"None of {len(seen)} pictures from it shows what was asked for. {_other(seen)}".strip()


def _other(seen: Sequence[Seen]) -> str:
    shows = " ".join(next((one.shows for one in seen if not one.matches and one.shows.strip()), "").split())
    return f"One shows: {shows[:160].rstrip('.')}." if shows else ""


def _moves(shown: EyeAnswer, needed: bool) -> Check:
    if shown.motion is None:
        if not needed:
            return _by_eye("moves_by_itself", True, "Nothing has to move by itself in this video.")
        says = "It could not be measured whether something in it moves by itself."
        return Check(name="moves_by_itself", status="not_checked", says=says, by="eye")
    share = shown.motion.by_itself
    says = f"{share:.1%} of the picture moves by itself, apart from the camera."
    return _by_eye("moves_by_itself", share >= _MOVES or not needed, says)


def _harmless(seen: EyeAnswer) -> Check:
    bad = any(one.matches for one in seen.pictures)
    says = "It may show someone being hurt, blood, a weapon being fired, or nudity."
    return _by_eye("nobody_is_harmed", not bad, says if bad else "Nobody is hurt in it, and nothing else is shocking.")


def _by_eye(name: str, good: bool, says: str) -> Check:
    return Check(name=name, status="pass" if good else "fail", says=says, by="eye")


def _verdict(checks: Sequence[Check]) -> Verdict:
    # What failed says more than what could not be checked because of it.
    wrong = sorted((check for check in checks if check.status != "pass"), key=lambda check: check.status != "fail")
    return Verdict(not wrong, wrong[0].says if wrong else "", checks=tuple(checks))


def _bad(name: str, says: str) -> Verdict:
    check = Check(name=name, status="fail", says=says, by="eye" if name == "shows_what_was_asked" else "ffmpeg")
    return Verdict(False, says, checks=(check,))


async def _is_elsewhere(step: Step, video: Production, take: Take) -> bool:
    """Whether another shot has the same footage. Of two that were picked at the same moment, the later one yields."""
    if take.source is None:
        return False
    takes = await step.takes()
    for shot in video.shots:
        part = shot_part(shot.shot_id)
        if part == take.part:
            continue
        there = current_take(video, part, takes)
        for other in takes:
            is_live = other.unfinished and other.recipe == recipe(video, part)
            if (
                other.part == part
                and (other == there or is_live)
                and other.source is not None
                and other.source.item == take.source.item
                and (other.made_at, other.take_id) < (take.made_at, take.take_id)
            ):
                return True
    return False
