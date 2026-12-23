"""The plan a person says yes to: the words, the shots, which tool makes what and which may step in, what one take of
everything costs, and the most that all of it can cost.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from salience.studio.bench import CAN, Held, Step, nobody_can
from salience.studio.contracts import Ability, Order, Tool
from salience.studio.jobs import part_name
from salience.studio.money import spent_micros
from salience.studio.orders import (
    allowed_tools,
    items_of_others,
    made_already,
    music_order,
    rules_for_shots,
    rules_of,
    shot_order,
    voice_order,
    voices_of,
)
from salience.studio.production import (
    MUSIC,
    Line,
    Production,
    Shot,
    current_take,
    line_part,
    shot_part,
    timeline,
)
from salience.studio.router import Choice, ToolRules, _dollars
from salience.studio.script import check_lines, persons_lines, shorter
from salience.studio.shoot import Words, seconds_of
from salience.studio.takes import TRIES
from salience.studio.voices import choose_voices, does_not_fit, laid_out, speak_line
from salience.studio.writing import ScriptClaim

# Without these a video can be made, but not finished and checked, so it is not begun.
_NEEDED: tuple[Ability, ...] = ("writer", "titles", "eye", "ear")
_SHORTENED = 2  # how often the writer is asked to make the words fit
_A_LITTLE_LESS = 0.95


async def price(step: Step) -> dict[str, Any]:
    """The plan, after the words were made to fit. Raises Held when it cannot be made or costs more than is left."""
    video = await step.video()
    claims = await step.bench.claims.of(video)
    await check_lines(step, video, claims)
    await _need_tools(step, video)
    video = await choose_voices(step, video)
    video = await _fit(step, video, {claim.claim_id: claim for claim in claims})
    async with step.scratch() as folder:
        plan = await _planned(step, video, folder)
    left = await step.budget_micros()
    if plan["price_micros"] > left:
        raise Held(
            f"One take of everything would cost up to {_dollars(plan['price_micros'])}, "
            f"but only {_dollars(left)} may be spent on this video."
        )
    await step.video()  # a plan for what somebody has changed meanwhile is none
    return plan | {"limit_micros": left, "most_micros": min(plan["most_micros"], left)}


async def _need_tools(step: Step, video: Production) -> None:
    for ability in _NEEDED:
        listed = video.settings.tools.get(ability)
        tools = [tool for tool in step.bench.toolbox.with_ability(ability) if tool.card.free]
        tools = [tool for tool in tools if listed is None or tool.card.tool_id in listed]
        reasons = []
        for tool in tools:
            with step.pulse.patience(300):
                why = await tool.check()
            if why is None:
                break
            reasons.append(f"{tool.card.name}: {why}")
        else:
            says = f"A video cannot be finished here, since no tool can {CAN[ability]}."
            raise Held(" ".join([says, *reasons]))


# --- Words that fit


async def _fit(step: Step, video: Production, claims: Mapping[str, ScriptClaim]) -> Production:
    """Make the words fit into the video before anyone says yes to them. What a person wrote stays as it is.

    The writer shortens lines first. Then speech may be a little faster. Then whole lines are left out, those that
    state no fact first and then the last ones. A line is never cut in the middle.
    """
    persons = persons_lines(await step.store.changes(video.production_id))
    asked = 0
    while True:
        await _speak_what_is_free(step, video)
        takes = await step.takes()
        places = timeline(video, takes)
        if places.why_not is None:
            return video
        lines: tuple[Line, ...] | None = None
        if asked < _SHORTENED:
            asked += 1
            await step.pulse.doing("Shortening what is said, so that it fits into the video.")
            share = _A_LITTLE_LESS / (places.speed_to_fit or 2)
            lines = await _shortened(step, video, claims, persons, share)
        if lines is None:
            laid = laid_out(video, takes)
            if laid.places.why_not is None:
                return video
            lines = _without_one(video.lines, persons)
        if lines is None:
            raise Held(does_not_fit(places))
        video = await step.save(video.model_copy(update={"lines": lines}))


async def _speak_what_is_free(step: Step, video: Production) -> None:
    """Measure the lines whose voice costs nothing. The length of the others is estimated."""
    free = {tool.card.tool_id for tool in step.bench.toolbox.with_ability("voice") if tool.card.free}
    for number, line in enumerate(video.lines, 1):
        if voices_of(video, line.speaker).keys() <= free:
            await speak_line(step, video, number)


async def _shortened(
    step: Step, video: Production, claims: Mapping[str, ScriptClaim], persons: Collection[str], share: float
) -> tuple[Line, ...] | None:
    lines = list(video.lines)
    async with step.scratch() as folder:
        for at, line in enumerate(lines):
            if line.line_id not in persons:
                text = await shorter(step, video, line, claims, max(1, int(len(line.text) * share)), folder)
                if text is not None:
                    lines[at] = line.model_copy(update={"text": text, "chosen": None})
    return tuple(lines) if tuple(lines) != video.lines else None


def _without_one(lines: Sequence[Line], persons: Collection[str]) -> tuple[Line, ...] | None:
    """The lines without the one that is missed least, or None when all of them have to stay."""
    ours = [line for line in lines if line.line_id not in persons]
    factless = [line for line in ours if not line.claim_ids]
    facts = [line for line in lines if line.claim_ids]
    last = next((line for line in reversed(ours) if line.claim_ids), None)
    less = factless[-1] if factless else last if len(facts) > 1 else None
    return None if less is None or len(lines) == 1 else tuple(line for line in lines if line != less)


# --- Tools and prices


@dataclass(frozen=True)
class _Part:
    """How one part of the video would be made."""

    tool: str | None  # by its name
    price_micros: int = 0  # of one take with it
    differs: tuple[str, ...] = ()
    may_step_in: tuple[tuple[str, int], ...] = ()  # the other tools that the goal allows, with their prices
    most_micros: int = 0  # that all takes of it can cost, whichever of these tools makes them

    def as_json(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "price_micros": self.price_micros,
            "differs": list(self.differs),
            "may_step_in": [{"tool": tool, "price_micros": micros} for tool, micros in self.may_step_in],
        }


async def _planned(step: Step, video: Production, folder: Path) -> dict[str, Any]:
    takes = await step.takes()
    laid = laid_out(video, takes)
    seconds = seconds_of(laid)
    shots: list[tuple[Shot, _Part]] = []
    for number, shot in enumerate(video.shots, 1):
        await step.pulse.doing(f"Planning shot {number} of {len(video.shots)}.")
        take = made_already(video, shot_part(shot.shot_id), takes, seconds)
        if take is not None:
            shots.append((shot, _Part(take.tool_name)))  # it costs nothing more
        else:
            shots.append(await _plan_a_shot(step, video, shot, seconds[shot.shot_id], folder))
    found = tuple(shot for shot, _ in shots)
    if found != video.shots:
        # Other search words, found before anyone was asked, belong to the plan.
        video = await step.save(video.model_copy(update={"shots": found}))
    speech = []
    for number, line in enumerate(video.lines, 1):
        await step.pulse.doing(f"Planning line {number} of {len(video.lines)}.")
        take = current_take(video, line_part(line.line_id), takes)
        speech.append(_Part(take.tool_name) if take is not None else await _plan_a_line(step, video, line, folder))
    music = await _plan_the_music(step, video, folder)
    parts = (*speech, *(made for _, made in shots), *([music] if music else []))
    places = {place.line_id: place for place in laid.places.lines}
    return {
        "contract_version": "VideoPlan@v1",
        "production_id": video.production_id,
        "revision": video.revision,
        "headline": video.headline,
        "seconds": video.intent.duration_seconds,
        "lines": [
            {
                "line_id": line.line_id,
                "shot_id": line.shot_id,
                "speaker": line.speaker,
                "text": line.text,
                "claim_ids": list(line.claim_ids),
                "start_ms": places[line.line_id].start_ms,
                "end_ms": places[line.line_id].end_ms,
            }
            | made.as_json()
            for line, made in zip(video.lines, speech, strict=True)
        ],
        "shots": [
            {"shot_id": shot.shot_id, "wanted": shot.wanted, "seconds": round(seconds[shot.shot_id], 2)}
            | made.as_json()
            for shot, made in shots
        ],
        "music": music.as_json() if music else None,
        "spent_micros": spent_micros(takes),
        "price_micros": sum(part.price_micros for part in parts),
        "most_micros": sum(part.most_micros for part in parts),
    }


async def _plan_a_shot(
    step: Step, video: Production, shot: Shot, seconds: float, folder: Path
) -> tuple[Shot, _Part]:
    """A tool for a shot, with other search words when nothing is found with the first ones."""
    takes = await step.takes()
    others = items_of_others(video, shot_part(shot.shot_id), takes)
    words, rules = Words(step, video, shot), rules_for_shots(step, video, takes)
    while True:
        order = await shot_order(step, video, shot, seconds, search=words.now, refused=others)
        choice = await _choose(step, order, rules, folder)
        if choice.tool is not None:
            part = await _priced(step, video, order, choice, folder, tries=TRIES)
            return shot.model_copy(update={"search": words.now}), part
        if not await words.turn(folder, found=False):
            why = nobody_can("shot", choice.passed_over)
            raise type(why)(f"{part_name(video, shot_part(shot.shot_id))} cannot be made. {why}")


async def _plan_a_line(step: Step, video: Production, line: Line, folder: Path) -> _Part:
    """No other tool may step in here, since a voice cannot be swapped for another one."""
    ((tool_id, voice),) = voices_of(video, line.speaker).items()
    choice = await _choose(step, voice_order(video, line, voice), rules_of(video.settings), folder, only=tool_id)
    if choice.tool is None or choice.plan is None:
        raise nobody_can("voice", choice.passed_over)
    option = choice.plan.options[0]
    return _Part(choice.tool.card.name, option.price_micros or 0, option.differs, (), _dearest(choice))


async def _plan_the_music(step: Step, video: Production, folder: Path) -> _Part | None:
    if video.music is None:
        return None
    await step.pulse.doing("Planning the music.")
    take = current_take(video, MUSIC, await step.takes())
    if take is not None:
        return _Part(take.tool_name)
    order = music_order(video)
    choice = await _choose(step, order, rules_of(video.settings), folder)
    if choice.tool is None:
        return _Part(None, differs=("No music was found, so the video will have none.",))
    return await _priced(step, video, order, choice, folder, tries=1)


async def _choose(step: Step, order: Order, rules: ToolRules, folder: Path, *, only: str | None = None) -> Choice:
    """The tool for an order, whatever is left: the plan as a whole is held against that."""
    left = 0 if step.is_dry else rules.item_limit_micros
    return await step.choose(order, rules, folder, left_micros=left, only=only)


async def _priced(
    step: Step, video: Production, order: Order, choice: Choice, folder: Path, *, tries: int
) -> _Part:
    assert choice.tool is not None and choice.plan is not None
    first, others = choice.plan.options[0], await _others(step, video, order, choice.tool, folder)
    dearest = max(_dearest(choice), *(micros for _, micros in others), 0)
    return _Part(choice.tool.card.name, first.price_micros or 0, first.differs, others, tries * dearest)


async def _others(
    step: Step, video: Production, order: Order, chosen: Tool, folder: Path
) -> tuple[tuple[str, int], ...]:
    """The other tools that may come to make this part, and what each would take."""
    rules, limit = rules_of(video.settings), video.settings.item_limit_micros
    cards = {tool.card.tool_id: tool.card for tool in step.bench.toolbox.with_ability(order.ability)}
    others = []
    for tool_id in allowed_tools(step, video, order.ability):
        card = cards.get(tool_id)
        if card is None or tool_id == chosen.card.tool_id:
            continue
        if card.free:
            others.append((card.name, 0))
        elif not step.is_dry:
            choice = await step.choose(order, rules, folder, left_micros=limit, only=tool_id, waits=False)
            if choice.tool is not None:
                others.append((card.name, _dearest(choice)))
            elif any(one.ask_again for one in choice.passed_over):
                # Nobody knows its price now, and later it may be used all the same.
                others.append((card.name, limit))
    return tuple(others)


def _dearest(choice: Choice) -> int:
    return max((option.price_micros or 0 for option in choice.plan.options), default=0) if choice.plan else 0
