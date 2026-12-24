"""Judging one clip: which stretch of it shows what is wanted, and whether that stretch can be used."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from salience.studio.bench import Step
from salience.studio.contracts import Check, Job
from salience.studio.edit.editlist import frame_for
from salience.studio.edit.ffmpeg import FileRefused
from salience.studio.edit.measure import check_clip, cuts, dissolves, facts
from salience.studio.edit.shots import kept_share
from salience.studio.eyes import (
    MOST_FOR_A_SHOT,
    Looks,
    NoMoreLooks,
    Seen,
    harm_check,
    looked_at_by,
    other_than_asked,
)
from salience.studio.film import (
    IN_VAIN_WHEN_NAMED,
    KEPT_SECONDS,
    LONGEST_PIECE,
    MOST_IN_VAIN,
    MOST_PIECES,
    SHORTEST_PIECE,
    Film,
    scenes_of,
)
from salience.studio.jobs import part_name
from salience.studio.orders import SPARE_SECONDS
from salience.studio.production import (
    NOBODY_IS_HARMED,
    SCENES_IN_DOUBT,
    Piece,
    Production,
    Take,
    current_take,
    has_harm,
    recipe,
    shot_part,
    waiting_for_a_word,
)
from salience.studio.proving import AS_CROPPED, SHOWN_WHOLE, Crops, Wish, prove_stretch, verdict_of, wrong_with
from salience.studio.search import names_the_wish
from salience.studio.takes import Verdict

ELSEWHERE = "Another shot of this video already shows this footage."
_HARMFUL = "Something that must not be shown was seen in this film when it was looked at before."
_STRETCHES = 3  # of one film that are tried


async def judge_clip(step: Step, video: Production, take: Take, path: Path, job: Job) -> Verdict:
    """Find the best stretch for the shot and check it. Raises Trouble only for what is not the clip's fault."""
    taken = await shown_elsewhere(step, video, take)
    if taken is None:
        return Verdict(False, ELSEWHERE)
    if await _has_known_harm(step, take):
        return Verdict(False, _HARMFUL)
    name = part_name(video, take.part)
    await step.pulse.doing(f"Making {name[0].lower()}{name[1:]}: looking at take {take.try_number}.")
    try:
        async with step.scratch() as folder:
            found = await _judged(step, video, take, path, folder, taken=taken)
    except FileRefused as refused:
        return _bad("plays", str(refused))
    if found.good and overlaps(found, await shown_elsewhere(step, video, take)):
        return replace(found, good=False, reason=ELSEWHERE)
    # Another shot may have looked at the same film meanwhile.
    return replace(found, good=False, reason=_HARMFUL) if found.good and await _has_known_harm(step, take) else found


async def judge_film(
    step: Step, video: Production, take: Take, path: Path, *, kept: Sequence[Verdict] = ()
) -> Verdict:
    """Look through a film that is here already for the shot of this take, in what no other shot shows of it. `kept` are
    the pieces of it that the shot shows already."""
    taken = await shown_elsewhere(step, video, take)
    if taken is None:
        return Verdict(False, ELSEWHERE)
    try:
        async with step.scratch() as folder:
            return await _judged(step, video, take, path, folder, taken=taken, kept=kept)
    except FileRefused as refused:
        return _bad("plays", str(refused))


async def _judged(
    step: Step,
    video: Production,
    take: Take,
    path: Path,
    folder: Path,
    *,
    taken: Sequence[tuple[float, float]] = (),
    kept: Sequence[Verdict] = (),
) -> Verdict:
    """`taken` are the parts of the film that other shots show, and `kept` the pieces that this one shows already."""
    # A photograph that the camera moves over passes every other check, so where stills are not allowed this one counts.
    order, must_move = take.order, video.intent.requires_subject_motion or not video.intent.allow_still_fallback
    assert order.ability == "shot"
    is_made = is_made_by_a_tool(step, take)
    clip = await facts(step.media, path)
    wish = Wish(
        step,
        video,
        path,
        order.wanted,
        folder,
        must_move,
        must_be_filmed=not video.intent.allow_still_fallback or not is_made,
        made_by=take.tool_name if is_made else None,
        is_named=take.source is not None and names_the_wish(take.source.title, order.wanted),
        looks=Looks(step, take.part, is_film=not is_made),
        kept=kept_share(clip, frame_for(video.settings.aspect)),
    )
    if wish.is_cropped:
        # What was proved before the crop was looked at may not have the wanted thing in it.
        known = (AS_CROPPED, SHOWN_WHOLE)
        kept = [one for one in kept if any(text in check.says for check in one.checks for text in known)]
    found = await _found(wish, order.seconds - SPARE_SECONDS, taken, kept)
    if found.framing == "whole" and not found.pieces and found.seconds:
        # How it is shown is told of each piece, so also of the only one.
        only = Piece(
            start_seconds=found.start_seconds,
            seconds=found.seconds,
            focus=found.focus or (0.5, 0.5),
            framing="whole",
        )
        found = replace(found, pieces=(only,))
    # An eye that is changed later may say otherwise.
    was_looked_at = bool(wish.looks.seen) or any(check.by == "eye" for check in found.checks)
    return replace(found, checks=(*found.checks, looked_at_by(step, video))) if was_looked_at else found


async def _found(
    wish: Wish, needed: float, taken: Sequence[tuple[float, float]], kept: Sequence[Verdict]
) -> Verdict:
    step, path, is_made = wish.step, wish.path, wish.made_by is not None
    changes, lasts = await cuts(step.media, path), (await facts(step.media, path)).seconds
    slow = () if is_made else await dissolves(step.media, path)
    # Pieces cannot fill a very long shot, but one unbroken scene can.
    missing = needed - sum(one.seconds or 0 for one in kept)
    is_too_long = missing > (MOST_PIECES - len(kept)) * LONGEST_PIECE
    in_pieces = not is_made and LONGEST_PIECE < needed and not is_too_long
    least = SHORTEST_PIECE if in_pieces else needed
    if in_pieces:
        taken = [*taken, *((one.start_seconds, one.start_seconds + (one.seconds or 0)) for one in kept)]
    scenes = scenes_of(changes, lasts, least, [*taken, *slow])
    if not scenes and taken and not kept and scenes_of(changes, lasts, least, slow):
        return Verdict(False, ELSEWHERE)
    if not scenes and not is_made and is_too_long:
        says = (
            f"It has no unbroken scene of the {needed:.1f} seconds that are needed, and at most {MOST_PIECES} pieces "
            f"of at most {LONGEST_PIECE:.0f} seconds are put together."
        )
        return _bad("long_enough", says)
    if in_pieces:
        return await Film(wish, needed, scenes, kept).pieces()
    try:
        return await _one_stretch(wish, needed, scenes)
    except NoMoreLooks:
        if any(one.is_harmful for one in wish.looks.seen):
            return verdict_of([harm_check(wish.looks.seen)])
        says = f"No more than {MOST_FOR_A_SHOT} pictures are looked at for one shot, so it is not known what it shows."
        found = verdict_of([Check(name="shows_what_was_asked", status="not_checked", says=says, by="eye")])
        is_in_doubt = any(one.is_doubtful and wish.is_met_by(one) for one in wish.looks.seen)
        return replace(found, checks=(*found.checks, SCENES_IN_DOUBT)) if is_in_doubt else found


async def _one_stretch(wish: Wish, needed: float, scenes: Sequence[tuple[float, float]]) -> Verdict:
    if not scenes:
        return _bad("long_enough", f"It has no scene that lasts the {needed:.1f} seconds that are needed.")
    step, start, end = wish.step, *scenes[0]
    search = _Search(wish, scenes, needed) if sum(b - a for a, b in scenes) > needed + 2 * KEPT_SECONDS else None
    checks: Sequence[Check] = ()
    before: dict[float, Seen] = {}
    failed: Verdict | None = None
    crops: Crops = {}
    asked: dict[float, Seen] = {}  # whole pictures beside those of the search
    for left in reversed(range(_STRETCHES)):
        if search is not None:
            found = await search.best()
            searched = tuple(search.seen.values())
            if any(one.is_harmful for one in searched):
                return verdict_of([harm_check(searched)])
            if found is None and not checks:
                return verdict_of([harm_check(searched) if search.is_only_doubtful else _shows_it_nowhere(searched)])
            if found is None:
                return failed or verdict_of(checks)
            start, end = found
        length = min(end - start, needed + KEPT_SECONDS)
        measured = await check_clip(
            step.media, wish.path, start_seconds=start, seconds=length, needs_motion=wish.must_move
        )
        before = search.inside(start, length) if search is not None else {}
        before |= {moment: one for moment, one in asked.items() if start <= moment <= start + length}
        seen_wrong = wrong_with(before.values(), wish.must_be_filmed, may_be_doubtful=step.a_person_decides)
        checks = (*measured, *seen_wrong)
        if all(check.status == "pass" for check in checks):
            failed = await prove_stretch(wish, start, length, measured=checks, seen=before, asked=asked, crops=crops)
            is_harmless = all(check.status == "pass" for check in failed.checks if check.name == NOBODY_IS_HARMED)
            # In another stretch the wanted thing may stay in when it is cropped.
            if failed.good or not wish.is_cropped or not is_harmless:
                return failed
        else:
            failed = verdict_of(checks)
        if search is None or not left:
            return failed
        # A film is minutes long. To look further in it costs far less than to fetch another one.
        search.leave_out(start, length)
    raise AssertionError("the last round always answers")


def is_made_by_a_tool(step: Step, take: Take) -> bool:
    """Whether nobody ever filmed it. When its tool is gone, what has no source was made."""
    origins = {tool.card.tool_id: tool.card.origin for tool in step.bench.toolbox.with_ability("shot")}
    return origins[take.tool_id] != "recorded" if take.tool_id in origins else take.source is None


# --- Which stretch


def _spread(scenes: Sequence[tuple[float, float]], count: int) -> list[float]:
    """One moment for each scene, of which the longest come first, and what is left at equal distances in the longest.
    At equal distances over the whole film the short scenes would be missed."""
    chosen = sorted(sorted(scenes, key=lambda scene: scene[0] - scene[1])[:count])
    many = [1] * len(chosen)
    for _ in range(count - len(chosen)):
        many[max(range(len(chosen)), key=lambda at: (chosen[at][1] - chosen[at][0]) / many[at])] += 1
    return [
        start + (end - start) * (at + 0.5) / number
        for (start, end), number in zip(chosen, many, strict=True)
        for at in range(number)
    ]


class _Search:
    """Looks for the stretch of a clip that shows what is wanted, one picture at a time and from the middle outwards."""

    def __init__(self, wish: Wish, scenes: Sequence[tuple[float, float]], needed: float) -> None:
        self._wish, self._scenes, self._needed = wish, scenes, needed
        # More only for scenes that would not be looked at otherwise.
        most = max(MOST_IN_VAIN, min(len(scenes), IN_VAIN_WHEN_NAMED)) if wish.is_named else MOST_IN_VAIN
        self._moments = _spread(scenes, most)
        self._may_be_doubtful = False
        self._left_out: set[int] = set()
        self.seen: dict[int, Seen] = {}

    async def best(self) -> tuple[float, float] | None:
        """Where the stretch starts, and where its scene ends. None when no picture that was judged shows it, or shows
        it without somebody else's lettering and, where that is asked for, as real footage."""
        found = await self._best()
        if found is None and self.is_only_doubtful and self._wish.step.a_person_decides:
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
        middle = (len(self._moments) - 1) / 2
        for at in sorted(set(range(len(self._moments))) - self._left_out, key=lambda one: abs(one - middle)):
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
                0 <= nearest < len(self._moments)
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
            self.seen[at] = await self._wish.look(self._moments[at])
        return self.is_right(self.seen[at])

    def _would_do(self, seen: Seen) -> bool:
        return self._wish.is_met_by(seen)

    def is_right(self, seen: Seen) -> bool:
        return self._would_do(seen) and (self._may_be_doubtful or not seen.is_doubtful)


# --- What was found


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


def _bad(name: str, says: str) -> Verdict:
    return Verdict(False, says, checks=(Check(name=name, status="fail", says=says, by="ffmpeg"),))


async def _has_known_harm(step: Step, take: Take) -> bool:
    """Whether harm was seen in the film of a take, for whichever shot and at whatever time."""
    if take.source is None:
        return False
    others = [other for other in await step.takes() if other.take_id != take.take_id and other.source is not None]
    return any(other.source.item == take.source.item and has_harm(other) for other in others if other.source)


async def shown_elsewhere(step: Step, video: Production, take: Take) -> list[tuple[float, float]] | None:
    """The parts of a take's film that other shots show, as start and end. None when it may be all of it: another shot
    picked the same film at the same moment and is not done with it. Of those two the later one yields."""
    if take.source is None:
        return []
    takes, taken = await step.takes(), []
    for shot in video.shots:
        part = shot_part(shot.shot_id)
        if part == take.part:
            continue
        there = current_take(video, part, takes)
        if there is None and step.a_person_decides:
            # A person may take each of these, so no two shots offer them the same.
            for other in waiting_for_a_word(video, part, takes):
                if other.source is not None and other.source.item == take.source.item:
                    taken += [(piece.start_seconds, piece.start_seconds + piece.seconds) for piece in other.stretches]
        for other in takes:
            is_earlier = (other.made_at, other.take_id) < (take.made_at, take.take_id)
            is_same = other.source is not None and other.source.item == take.source.item
            if other.part != part or not is_earlier or not is_same:
                continue
            if other == there:
                taken += [(piece.start_seconds, piece.start_seconds + piece.seconds) for piece in other.stretches]
            elif other.unfinished and other.recipe == recipe(video, part):
                return None
    return taken


def overlaps(found: Verdict, taken: Sequence[tuple[float, float]] | None) -> bool:
    """Whether something of what was found is shown by another shot."""
    if taken is None:
        return True
    start = found.start_seconds
    mine = [(one.start_seconds, one.start_seconds + one.seconds) for one in found.pieces]
    mine = mine or [(start, start + (found.seconds or 0))]
    return any(begins < to and from_ < ends for begins, ends in mine for from_, to in taken)
