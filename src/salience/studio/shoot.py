"""Getting one shot right: the footage or the clip that shows what is wanted, within three takes."""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

from salience.studio.bench import Held, SaysNo, Step, nobody_can
from salience.studio.clips import judge_clip
from salience.studio.contracts import Option, ShotOrder, Tool
from salience.studio.eyes import look_at
from salience.studio.jobs import part_name
from salience.studio.orders import rules_of, shot_order, still_to_pay
from salience.studio.production import Production, Shot, Take, current_take, shot_part
from salience.studio.router import ToolRules
from salience.studio.script import search_words
from salience.studio.takes import make_take, part_made
from salience.studio.voices import Laid, laid_out

_PREVIEWED = 6  # finds whose small pictures are looked at
_NEW_WORDS = 2  # further sets of search words for one take
# A take may be so much shorter than its place, which is less than the last picture is held for.
_TOLERANCE_SECONDS = 0.1
_PERSONS_RIGHTS = re.compile(r"\b(?:people|persons?|personality|likeness|privacy)\b", re.IGNORECASE)
# What to keep out of the next clip, by the check that the last one failed.
_AVOID = {
    "not_frozen": "a still picture",
    "moves_by_itself": "a still scene in which only the camera moves",
    "not_black": "black pictures",
    "no_cut_inside": "a change of scene",
    "nobody_is_harmed": "injury, blood, weapons and nudity",
}


async def shots_to_make(step: Step) -> tuple[str, ...]:
    """The shots that have no take that counts and is long enough for its place, in their order."""
    video, takes = await step.video(), await step.takes()
    laid = _laid(video, takes)
    return tuple(
        place.shot_id
        for place in laid.places.shots
        if current_take(video, shot_part(place.shot_id), takes, at_least=_least(laid, place.shot_id)) is None
    )


async def shoot(step: Step, shot_id: str) -> Take:
    video = await step.video()
    laid = _laid(video, await step.takes())
    shot = next(one for one in video.shots if one.shot_id == shot_id)
    crew = _Crew(step, video, shot, seconds_of(laid))
    return await part_made(
        step, video, shot_part(shot_id), judge_clip, crew.attempt, at_least=_least(laid, shot_id)
    )


def _laid(video: Production, takes: Sequence[Take]) -> Laid:
    laid = laid_out(video, takes)
    if laid.places.why_not is not None:
        raise Held(laid.places.why_not)
    return laid


def seconds_of(laid: Laid) -> dict[str, float]:
    return {place.shot_id: place.frames / laid.places.fps for place in laid.places.shots}


def _least(laid: Laid, shot_id: str) -> float:
    return seconds_of(laid)[shot_id] - _TOLERANCE_SECONDS


@dataclass(frozen=True)
class _Pick:
    tool: Tool
    option: Option
    order: ShotOrder
    shows_it: bool  # whether the eye saw it in a small picture, or there was none to look at


class _Crew:
    """Makes the takes of one shot."""

    def __init__(self, step: Step, video: Production, shot: Shot, seconds: dict[str, float]) -> None:
        self._step, self._video, self._shot, self._seconds = step, video, shot, seconds
        self._part = shot_part(shot.shot_id)
        self._number = video.shots.index(shot) + 1

    async def attempt(self, takes: Sequence[Take], failed: Sequence[Take]) -> None:
        step, video = self._step, self._video
        reserved = step.bench.picked.setdefault(video.production_id, {})
        async with step.scratch() as folder:
            pick = await self._pick(takes, failed, folder, reserved)
            item = pick.option.source.item if pick.option.source else None
            if item is not None:
                # No other shot of this process can pick it between here and the claim.
                reserved[item] = self._part
            try:
                await self._doing("making it" if pick.option.source is None else "fetching a clip")
                await make_take(step, video, self._part, pick.tool, pick.order, pick.option, judge_clip)
            finally:
                if item is not None:
                    reserved.pop(item, None)

    async def _doing(self, what: str) -> None:
        await self._step.pulse.doing(f"Making shot {self._number} of {len(self._video.shots)}: {what}.")

    # --- Choosing

    async def _pick(
        self, takes: Sequence[Take], failed: Sequence[Take], folder: Path, reserved: dict[str, str]
    ) -> _Pick:
        """The best way to make the next take: what shows it, then other search words, then the next tool."""
        step, video, shot = self._step, self._video, self._shot
        left = await step.store.left_micros(video.production_id)
        if failed:
            self._hold_unless_it_can_get_better(failed[-1])
            left -= await still_to_pay(step, video, self._part, self._seconds, folder)
        searches = [take.order.search for take in failed if take.order.ability == "shot"]
        search = searches[-1] if searches else shot.search
        tried = {*shot.search, *(phrase for words in searches for phrase in words)}
        second_best: _Pick | None = None
        without: set[str] = set()
        new_words = 0
        while True:
            await self._doing("looking for footage" if not without else "asking the next tool")
            order = await shot_order(
                step,
                video,
                shot,
                self._seconds[shot.shot_id],
                search=search,
                refused=self._not_again(takes, reserved),
                avoid=_avoid(failed),
            )
            rules = self._rules_without(without)
            choice = await step.choose(order, rules, folder, left_micros=left)
            if choice.tool is not None and choice.plan is not None:
                pick = await self._best_of(choice.tool, choice.plan.options, order, folder)
                if pick is not None and pick.shows_it:
                    return pick
                second_best = second_best or pick
            elif any(one.ask_again for one in choice.passed_over) and second_best is None:
                raise nobody_can("shot", choice.passed_over)
            if new_words < _NEW_WORDS and (words := await self._new_words(tried, folder)):
                new_words += 1
                search, tried = words, tried | set(words)
                continue
            if choice.tool is not None and len(self._allowed()) > len(without) + 1:
                without.add(choice.tool.card.tool_id)
                continue
            if second_best is not None:
                return second_best
            why = " ".join(f"{one.name}: {one.why}" for one in choice.passed_over[:3])
            raise Held(f"{part_name(video, self._part)} could not be made. {why}".strip())

    def _hold_unless_it_can_get_better(self, last: Take) -> None:
        """A paid clip that could not be checked says nothing against the maker, so no other one is bought for it."""
        failing = [check for check in last.checks if check.status == "fail"]
        unchecked = [check for check in last.checks if check.status == "not_checked"]
        if last.paid and last.state == "refused" and unchecked and not failing:
            raise Held(f"{part_name(self._video, self._part)} was made but could not be checked. {unchecked[0].says}")

    def _not_again(self, takes: Sequence[Take], reserved: dict[str, str]) -> tuple[str, ...]:
        """Footage that this shot had already, and footage of the other shots."""
        mine = [take for take in takes if take.part == self._part and take.state != "cancelled"]
        others = []
        for shot in self._video.shots:
            part = shot_part(shot.shot_id)
            if part != self._part:
                there = current_take(self._video, part, takes)
                others += [take for take in takes if take.part == part and (take == there or take.unfinished)]
        # One that only lost to another shot is no worse than before, but that shot has it now.
        items = [take.source.item for take in (*mine, *others) if take.source is not None]
        items += [item for item, part in reserved.items() if part != self._part]
        return tuple(dict.fromkeys(items))

    def _allowed(self) -> tuple[str, ...]:
        listed = self._video.settings.tools.get("shot")
        if listed is not None:
            return listed
        return tuple(tool.card.tool_id for tool in self._step.bench.toolbox.with_ability("shot") if tool.card.free)

    def _rules_without(self, tools: Collection[str]) -> ToolRules:
        rules = rules_of(self._video.settings)
        if not tools:
            return rules
        rest = tuple(tool_id for tool_id in self._allowed() if tool_id not in tools)
        return ToolRules({**rules.allowed, "shot": rest}, rules.item_limit_micros)

    async def _new_words(self, tried: Collection[str], folder: Path) -> tuple[str, ...]:
        """Other words to search with, or none when nothing that is allowed searches."""
        tools = {tool.card.tool_id: tool.card for tool in self._step.bench.toolbox.with_ability("shot")}
        if not any(tools[name].origin == "recorded" for name in self._allowed() if name in tools):
            return ()
        await self._doing("looking for other words to search with")
        return await search_words(self._step, self._video, self._shot.wanted, sorted(tried), folder)

    async def _best_of(
        self, tool: Tool, options: Sequence[Option], order: ShotOrder, folder: Path
    ) -> _Pick | None:
        """The first option that shows what is wanted in its small picture, or else the first that may be used."""
        allowed = [option for option in options if not _is_about_a_person(option)]
        if not allowed:
            return None
        if tool.card.origin != "recorded":
            return _Pick(tool, allowed[0], order, True)
        looked_at = [option for option in allowed if option.previews][:_PREVIEWED]
        if looked_at:
            await self._doing(f"looking at {len(looked_at)} finds")
        shown: list[bool] = []
        try:
            # The middle picture says most about a clip.
            middles = [option.previews[len(option.previews) // 2] for option in looked_at]
            answer = await look_at(self._step, self._video, middles, order.wanted, folder)
            shown = [seen.matches for seen in answer.pictures]
        except SaysNo:
            pass  # the small pictures cannot be judged, so the clips have to be
        for option, shows_it in zip(looked_at, shown, strict=False):
            if shows_it:
                return _Pick(tool, option, order, True)
        unseen = next((option for option in allowed if not option.previews), None)
        if unseen is not None or not shown:
            return _Pick(tool, unseen or allowed[0], order, True)
        return _Pick(tool, allowed[0], order, False)


def _avoid(failed: Sequence[Take]) -> str:
    names = [check.name for take in failed for check in take.checks if check.status == "fail"]
    return ", ".join(dict.fromkeys(_AVOID[name] for name in names if name in _AVOID))


def _is_about_a_person(option: Option) -> bool:
    """Whether its source warns that someone in it may have rights of their own."""
    return option.source is not None and any(_PERSONS_RIGHTS.search(one) for one in option.source.warnings)

