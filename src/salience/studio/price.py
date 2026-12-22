"""The plan a person says yes to: the words, the shots, which tool makes what, and what one take of everything costs."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from salience.studio.bench import CAN, Held, Step, nobody_can
from salience.studio.contracts import Ability, Order
from salience.studio.jobs import part_name
from salience.studio.orders import items_of_others, music_order, rules_of, shot_order, voice_order, voices_of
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
from salience.studio.router import Choice, _dollars
from salience.studio.script import check_lines, persons_lines, save, search_words, shorter
from salience.studio.shoot import NEW_WORDS, seconds_of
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
    left = await step.store.left_micros(video.production_id)
    if plan["price_micros"] > left:
        raise Held(
            f"One take of everything would cost up to {_dollars(plan['price_micros'])}, "
            f"but only {_dollars(left)} may be spent on this video."
        )
    return plan | {"limit_micros": left}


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
            raise Held(f"A video cannot be finished here, since no tool can {CAN[ability]}. {' '.join(reasons)}".strip())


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
        video = await save(step, video.model_copy(update={"lines": lines}))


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


async def _planned(step: Step, video: Production, folder: Path) -> dict[str, Any]:
    takes = await step.takes()
    laid = laid_out(video, takes)
    seconds = seconds_of(laid)
    shots = []
    for number, shot in enumerate(video.shots, 1):
        await step.pulse.doing(f"Planning shot {number} of {len(video.shots)}.")
        take = current_take(video, shot_part(shot.shot_id), takes)
        if take is not None:
            shots.append((shot, _kept(take.tool_name)))
            continue
        shot, choice = await _choose_for_shot(step, video, shot, seconds[shot.shot_id], folder)
        shots.append((shot, _priced(choice)))
    found = tuple(shot for shot, _ in shots)
    if found != video.shots:
        # Other search words, found before anyone was asked, belong to the plan.
        video = await save(step, video.model_copy(update={"shots": found}))
    speech = []
    for number, line in enumerate(video.lines, 1):
        await step.pulse.doing(f"Planning line {number} of {len(video.lines)}.")
        take = current_take(video, line_part(line.line_id), takes)
        if take is not None:
            speech.append(_kept(take.tool_name))
            continue
        ((tool_id, voice),) = voices_of(video, line.speaker).items()
        choice = await _choose(step, video, voice_order(video, line, voice), folder, only=tool_id)
        if choice.tool is None:
            raise nobody_can("voice", choice.passed_over)
        speech.append(_priced(choice))
    music = await _planned_music(step, video, folder)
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
            | made
            for line, made in zip(video.lines, speech, strict=True)
        ],
        "shots": [
            {"shot_id": shot.shot_id, "wanted": shot.wanted, "seconds": round(seconds[shot.shot_id], 2)} | made
            for shot, made in shots
        ],
        "music": music,
        "price_micros": sum(one["price_micros"] for one in (*speech, *(made for _, made in shots), music or _kept(""))),
    }


async def _choose(
    step: Step, video: Production, order: Order, folder: Path, *, only: str | None = None
) -> Choice:
    """The tool for an order, whatever is left: the plan as a whole is held against that."""
    rules = rules_of(video.settings)
    return await step.choose(order, rules, folder, left_micros=rules.item_limit_micros, only=only)


async def _choose_for_shot(
    step: Step, video: Production, shot: Shot, seconds: float, folder: Path
) -> tuple[Shot, Choice]:
    """A tool for a shot, with other search words when nothing is found with the first ones."""
    others = items_of_others(video, shot_part(shot.shot_id), await step.takes())
    tried = set(shot.search)
    asked = shot
    for _ in range(NEW_WORDS + 1):
        order = await shot_order(step, video, asked, seconds, refused=others)
        choice = await _choose(step, video, order, folder)
        if choice.tool is not None:
            return asked, choice
        words = await search_words(step, video, shot.wanted, sorted(tried), folder)
        if not words:
            break
        tried |= set(words)
        asked = shot.model_copy(update={"search": words})
    why = nobody_can("shot", choice.passed_over)
    raise type(why)(f"{part_name(video, shot_part(shot.shot_id))} cannot be made. {why}")


async def _planned_music(step: Step, video: Production, folder: Path) -> dict[str, Any] | None:
    if video.music is None:
        return None
    await step.pulse.doing("Planning the music.")
    take = current_take(video, MUSIC, await step.takes())
    if take is not None:
        return _kept(take.tool_name)
    choice = await _choose(step, video, music_order(video), folder)
    if choice.tool is None:
        return {"tool": None, "price_micros": 0, "differs": ["No music was found, so the video will have none."]}
    return _priced(choice)


def _priced(choice: Choice) -> dict[str, Any]:
    assert choice.tool is not None and choice.plan is not None
    option = choice.plan.options[0]
    return {"tool": choice.tool.card.name, "price_micros": option.price_micros or 0, "differs": list(option.differs)}


def _kept(tool_name: str) -> dict[str, Any]:
    """A part that has its take already costs nothing more."""
    return {"tool": tool_name, "price_micros": 0, "differs": []}
