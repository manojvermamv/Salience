"""Judging one clip: which stretch of it shows what is wanted, and whether that stretch can be used."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace
from pathlib import Path

from salience.studio.bench import Step
from salience.studio.contracts import Check, Job
from salience.studio.edit.ffmpeg import FileRefused
from salience.studio.edit.measure import check_clip, cuts, facts, pictures, stretch, track
from salience.studio.eyes import (
    MOVES,
    Proof,
    Seen,
    filmed_check,
    harm_check,
    look_at,
    other_than_asked,
    overlay_check,
    prove,
)
from salience.studio.jobs import part_name
from salience.studio.orders import SPARE_SECONDS
from salience.studio.production import Production, Take, current_take, recipe, shot_part
from salience.studio.takes import Verdict

ELSEWHERE = "Another shot of this video already shows this footage."
_MOMENTS = 8  # pictures that a clip is searched with
# Kept beyond what the shot needs, so that a small change of the timeline does not ask for another take.
_KEPT_SECONDS = 0.5
_STRETCHES = 3  # of one film that are tried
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
    order, must_move = take.order, video.intent.requires_subject_motion or not video.intent.allow_still_fallback
    assert order.ability == "shot"
    must_be_filmed = not video.intent.allow_still_fallback or not is_made_by_a_tool(step, take)
    needed, wanted = order.seconds - SPARE_SECONDS, order.wanted
    scenes = _scenes(await cuts(step.media, path), (await facts(step.media, path)).seconds, needed)
    if not scenes:
        return _bad("long_enough", f"It has no scene that lasts the {needed:.1f} seconds that are needed.")
    start, end = scenes[0]
    search: _Search | None = None
    if sum(b - a for a, b in scenes) > needed + 2 * _KEPT_SECONDS:
        search = _Search(step, video, path, scenes, needed, wanted, folder, must_be_filmed)
    checks: Sequence[Check] = ()
    before: dict[float, Seen] = {}
    length = 0.0
    for left in reversed(range(_STRETCHES)):
        if search is not None:
            found = await search.best()
            searched = tuple(search.seen.values())
            if any(one.is_harmful for one in searched):
                return _verdict([harm_check(searched)])
            if found is None and not checks:
                return _verdict([harm_check(searched) if search.is_only_doubtful else _shows_it_nowhere(searched)])
            if found is None:
                return _verdict(checks)
            start, end = found
        length = min(end - start, needed + _KEPT_SECONDS)
        measured = await check_clip(step.media, path, start_seconds=start, seconds=length, needs_motion=must_move)
        before = search.inside(start, length) if search is not None else {}
        seen_wrong = _wrong_with(before.values(), must_be_filmed, may_be_doubtful=step.a_person_decides)
        checks = (*measured, *seen_wrong)
        if all(check.status == "pass" for check in checks):
            break
        if search is None or not left:
            return _verdict(checks)
        # A film is minutes long. To look further in it costs far less than to fetch another one.
        search.leave_out(start, length)
    part = await _cut_out(step, path, start, length, folder)
    proof = await prove(
        step,
        video,
        path,
        start,
        length,
        wanted,
        folder,
        clip=part,
        must_move=must_move,
        must_be_filmed=must_be_filmed,
        may_be_doubtful=step.a_person_decides,
        known={moment: one for moment, one in before.items() if one.judged},
    )
    harm, lettering, motion = harm_check((*before.values(), *proof.seen)), overlay_check(proof), _moves(proof)
    filmed = (filmed_check(proof, take.tool_name if is_made_by_a_tool(step, take) else None),) if must_be_filmed else ()
    for ruled_out in (harm, lettering, *filmed):
        if ruled_out.status == "fail":
            return _verdict((*checks, ruled_out))
    if harm.status != "pass" and not step.a_person_decides:
        return _verdict((*checks, harm))  # it was not looked at any further
    # What is not asked of this clip is told as it is, and does not decide.
    needed_too = (motion,) if must_move else ()
    only_told = (*(() if must_move else (motion,)), lettering, *filmed)
    result = _verdict((*checks, _shows(proof), *needed_too, harm), told=only_told)
    good = [seen.focus for seen in proof.seen if seen.shows_it] or [(0.5, 0.5)]
    focus = (sum(x for x, _ in good) / len(good), sum(y for _, y in good) / len(good))
    return replace(result, seconds=length, start_seconds=start, focus=focus)


def _wrong_with(seen: Iterable[Seen], must_be_filmed: bool, *, may_be_doubtful: bool) -> list[Check]:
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


def is_made_by_a_tool(step: Step, take: Take) -> bool:
    """Whether nobody ever filmed it. When its tool is gone, what has no source was made."""
    origins = {tool.card.tool_id: tool.card.origin for tool in step.bench.toolbox.with_ability("shot")}
    return origins[take.tool_id] != "recorded" if take.tool_id in origins else take.source is None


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


class _Search:
    """Looks for the stretch of a clip that shows what is wanted, one picture at a time and from the middle outwards."""

    def __init__(
        self,
        step: Step,
        video: Production,
        path: Path,
        scenes: Sequence[tuple[float, float]],
        needed: float,
        wanted: str,
        folder: Path,
        must_be_filmed: bool,
    ) -> None:
        self._must_be_filmed = must_be_filmed
        self._step, self._video, self._path, self._folder = step, video, path, folder
        self._scenes, self._needed, self._wanted = scenes, needed, wanted
        self._moments = _spread(scenes, _MOMENTS)
        self._may_be_doubtful = False
        self._left_out: set[int] = set()
        self.seen: dict[int, Seen] = {}

    async def best(self) -> tuple[float, float] | None:
        """Where the stretch starts, and where its scene ends. None when no picture that was judged shows it, or shows
        it without somebody else's lettering and, where that is asked for, as real footage."""
        found = await self._best()
        if found is None and self.is_only_doubtful and self._step.a_person_decides:
            self._may_be_doubtful = True
            found = await self._best()
        return found

    @property
    def is_only_doubtful(self) -> bool:
        """Whether a picture would do but for harm that could not be ruled out."""
        return any(one.is_doubtful and self._would_do(one) for one in self.seen.values())

    def leave_out(self, start: float, length: float) -> None:
        """Do not offer a stretch from there again."""
        self._left_out |= {at for at, moment in enumerate(self._moments) if start <= moment <= start + length}

    def inside(self, start: float, length: float) -> dict[float, Seen]:
        """What was seen in a stretch, by its moment."""
        moments = {self._moments[at]: one for at, one in sorted(self.seen.items())}
        return {moment: one for moment, one in moments.items() if start <= moment <= start + length}

    async def _best(self) -> tuple[float, float] | None:
        middle = (_MOMENTS - 1) / 2
        for at in sorted(set(range(_MOMENTS)) - self._left_out, key=lambda one: abs(one - middle)):
            shows = await self._shows(at)
            if any(one.is_harmful for one in self.seen.values()):
                return None
            if shows:
                return await self._around(at)
        # An eye that would judge none of them has not said no.
        return None if self._left_out or any(one.judged for one in self.seen.values()) else self._scenes[0]

    async def _around(self, at: int) -> tuple[float, float]:
        """The stretch in the middle of the pictures around this one that show it too."""
        start, end = next(scene for scene in self._scenes if scene[0] <= self._moments[at] <= scene[1])
        first = last = at
        for way in (1, -1):
            nearest = at + way
            while (
                0 <= nearest < _MOMENTS
                and nearest not in self._left_out
                and start <= self._moments[nearest] <= end
                # A stretch that is shorter than the way to the next picture holds only this one.
                and abs(self._moments[nearest] - self._moments[at]) <= self._needed
                and self._moments[last] - self._moments[first] < self._needed
                and await self._shows(nearest)
            ):
                first, last = min(first, nearest), max(last, nearest)
                nearest += way
        centre = (self._moments[first] + self._moments[last]) / 2
        return min(max(start, centre - self._needed / 2), end - self._needed), end

    async def _shows(self, at: int) -> bool:
        if at not in self.seen:
            (picture,) = await pictures(self._step.media, self._path, [self._moments[at]], self._folder / "search")
            self.seen[at] = (await look_at(self._step, self._video, picture, self._wanted, self._folder)).seen
        return self.is_right(self.seen[at])

    def _would_do(self, seen: Seen) -> bool:
        is_ruled_out = seen.overlay == "seen" or (self._must_be_filmed and seen.made == "drawn")
        return seen.shows_it and not seen.is_harmful and not is_ruled_out

    def is_right(self, seen: Seen) -> bool:
        return self._would_do(seen) and (self._may_be_doubtful or not seen.is_doubtful)


# --- What was found


def _shows(proof: Proof) -> Check:
    status = {True: "pass", False: "fail", None: "not_checked"}[proof.shows]
    return Check.model_validate({"name": "shows_what_was_asked", "status": status, "says": proof.says, "by": "eye"})


def _shows_it_nowhere(seen: Sequence[Seen]) -> Check:
    """A clear no needs every picture. One that was not judged could be the one that shows it."""
    judged = [one for one in seen if one.judged]
    if any(one.matches for one in judged):
        status = "fail"
        says = (
            "What was asked for is only seen in it drawn or animated, or with a logo or lettering of somebody else."
            if any(one.matches and one.made == "drawn" for one in judged)
            else "What was asked for is only seen in it with a logo or lettering of somebody else."
        )
    elif len(judged) < len(seen):
        status = "not_checked"
        says = (
            f"Only {len(judged)} of {len(seen)} pictures from it could be judged. None of those shows what was asked "
            "for, so it is not known whether it is there."
        )
    else:
        status = "fail"
        says = f"None of {len(seen)} pictures from it shows what was asked for. {other_than_asked(judged)}".strip()
    name = "shows_what_was_asked"
    return Check.model_validate({"name": name, "status": status, "says": says, "by": "eye"})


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


def _verdict(checks: Sequence[Check], told: Sequence[Check] = ()) -> Verdict:
    """`told` are findings that decide nothing."""
    # What failed says more than what could not be checked because of it.
    wrong = sorted((check for check in checks if check.status != "pass"), key=lambda check: check.status != "fail")
    return Verdict(not wrong, wrong[0].says if wrong else "", checks=(*checks, *told))


def _bad(name: str, says: str) -> Verdict:
    return Verdict(False, says, checks=(Check(name=name, status="fail", says=says, by="ffmpeg"),))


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
