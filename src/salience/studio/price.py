"""The plan a person says yes to: the words, the shots, which tool makes what and which may step in, what one take of
everything costs, and the most that all of it can cost.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from salience.shared.wording import dollars
from salience.studio.bench import CAN, Held, Step, nobody_can
from salience.studio.contracts import Ability, Order, Tool
from salience.studio.ears import nobody_listens
from salience.studio.for_the_ear import findings
from salience.studio.jobs import cut_to_a_sentence, part_name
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
    Take,
    current_take,
    line_part,
    notes_on_harm,
    says_shorter,
    scene_of,
    shot_part,
    timeline,
)
from salience.studio.router import Choice, ToolRules
from salience.studio.line_checks import answered_for, check_lines, persons_lines, told_rightly, without_who_or_when
from salience.studio.rewording import spoken_somehow
from salience.studio.script import not_told, shorter
from salience.studio.shoot import Words, seconds_of
from salience.studio.slideshow import Seen, slideshow_note
from salience.studio.takes import TRIES
from salience.studio.voices import NotHeard, choose_voices, does_not_fit, laid_out
from salience.studio.objections import of_line
from salience.studio.own_words import BriefClaim, unfair_alone, without_front

# Without these a video can be made, but not finished and checked, so it is not begun.
_NEEDED: tuple[Ability, ...] = ("writer", "titles", "eye", "ear")
OWN_STORY = "This is a story of your own. Nothing that is said in it was checked, and its people are made by an AI."
_LAID_OVER = "{} cannot let people speak, so what they say is laid over the picture. Choose another model for that."
_SHORTENED = 2  # how often the writer is asked to make the words fit
_A_LITTLE_LESS = 0.95
_FOUND_IN_A_NOTE = 2  # of what makes the words hard to listen to; the rest is seen when these are put right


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
            f"One take of everything would cost up to {dollars(plan['price_micros'])}, "
            f"but only {dollars(left)} may be spent on this video."
        )
    now = await step.video()  # a plan for what somebody has changed meanwhile is none
    return plan | {
        "notes": [*plan["notes"], *await notes_on_lines(step, now, claims), *await _still_hard_to_hear(step, now, claims)],
        "limit_micros": left,
        "most_micros": min(plan["most_micros"], left),
        "not_told": not_told(now, claims),
    }


async def notes_on_lines(step: Step, video: Production, claims: Sequence[BriefClaim]) -> list[str]:
    """What whoever says yes has to know of the lines: whose word a person answers for, and what nobody compared."""
    if video.is_story:
        cards = {tool.card.tool_id: tool.card for tool in step.bench.toolbox.with_ability("shot")}
        films = [cards[one] for one in allowed_tools(step, video, "shot") if one in cards]
        mute = [card.name for card in films if card.limits.speech is None] if any(line.in_picture for line in video.lines) else []
        listen = nobody_listens(step, video)
        return [*(_LAID_OVER.format(name) for name in mute), *([listen] if listen else []), OWN_STORY]
    told = video.claim_ids
    alone = [one.text for one in claims if one.claim_id in told and not one.is_compared]
    lone = [f"Nobody compared this with other sources: “{text}”" for text in alone]
    answered = answered_for(video, claims, await step.store.changes(video.production_id))
    return [*(note for notes in answered.values() for note in notes), *lone]


async def _still_hard_to_hear(step: Step, video: Production, claims: Sequence[BriefClaim]) -> list[str]:
    """One note on what the writer left hard to listen to, though it was asked again. A person knows how their own words
    sound, and what is held back can be told in no other words. Whether all of it fits into the time is told apart."""
    if video.is_story:
        return []
    persons = persons_lines(await step.store.changes(video.production_id))
    lines, passed_over = list[str](), set[int]()
    for number, line in enumerate(video.lines, 1):
        mine = of_line(line, claims)
        behind = without_front(line.text, mine, video.intent.language) if mine else None
        lines.append(line.text if behind is None else behind)
        if line.line_id in persons or any(claim.holds_back for claim in mine):
            passed_over.add(number)
    found = findings(lines, video.intent.language, passed_over=passed_over)
    return [" ".join(["The words could be easier to listen to.", *found[:_FOUND_IN_A_NOTE]])] if found else []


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


async def _fit(step: Step, video: Production, claims: Mapping[str, BriefClaim]) -> Production:
    """Make the words fit into the video before anyone says yes to them. A person's words, and a line whose take they
    chose, stay as they are.

    New words are shortened by the writer first. Then speech may be a little faster. Then whole lines are left out,
    those that state no fact first and then the last ones. Where lines were spoken before, speech is made faster first,
    and then one line after the other is shortened, so that as few as can be are spoken, and paid for, again. A line is
    never cut in the middle.
    """
    before = await step.takes()
    fixed = persons_lines(await step.store.changes(video.production_id)) | {
        line.line_id for line in video.lines if line.chosen is not None or video.is_story
    }
    spoken = {line.line_id for line in video.lines if current_take(video, line_part(line.line_id), before) is not None}
    rounds, tried = 0, set[str]()
    while True:
        video = await _speak_what_is_free(step, video, claims, fixed)
        takes = await step.takes()
        places = timeline(video, takes)
        if places.why_not is None:
            return video
        silent = timeline(video.model_copy(update={"lines": ()}), takes)
        if silent.why_not is not None:
            raise Held(silent.why_not)  # no other words would help
        if spoken and laid_out(video, takes).places.why_not is None:
            return video
        if video.is_story:
            if laid_out(video, takes).places.why_not is None:
                return video
            raise Held(does_not_fit(places))  # nobody else shortens the owner's words
        share = _A_LITTLE_LESS / (places.speed_to_fit or 2)
        lines: tuple[Line, ...] | None = None
        if spoken or rounds < _SHORTENED:
            rounds += 1
            await step.pulse.doing("Shortening what is said, so that it fits into the video.")
            if spoken:
                lines = await _one_shortened(step, video, claims, fixed, spoken, tried, share)
            else:
                lines = await _all_shortened(step, video, claims, fixed, share)
        if lines is None:
            if laid_out(video, takes).places.why_not is None:
                return video
            lines = _without_one(video, fixed, claims)
        if lines is None:
            raise Held(does_not_fit(places))
        video = await step.save(video.model_copy(update={"lines": lines}))


async def _speak_what_is_free(
    step: Step, video: Production, claims: Mapping[str, BriefClaim], fixed: Collection[str]
) -> Production:
    """Measure the lines whose voice costs nothing. The length of the others is estimated. One that is not heard rightly
    gets other words here, before anyone says yes to them, and is left out when none are heard rightly, such as where the
    source misspelt a word. The plan says what is not told. The only line, or one of a person, holds the video."""
    free = {tool.card.tool_id for tool in step.bench.toolbox.with_ability("voice") if tool.card.free}
    for line in video.lines:
        number = next((at for at, one in enumerate(video.lines, 1) if one.line_id == line.line_id), None)
        if number is None or not voices_of(video, line.speaker).keys() <= free:
            continue  # it went with another one
        try:
            video = await spoken_somehow(step, video, number, claims, fixed)
        except NotHeard:
            lines = None if line.line_id in fixed else _without_one(video, fixed, claims, video.lines[number - 1])
            if lines is None:
                raise
            video = await step.save((await step.video()).model_copy(update={"lines": lines}))
    return video


async def _all_shortened(
    step: Step, video: Production, claims: Mapping[str, BriefClaim], fixed: Collection[str], share: float
) -> tuple[Line, ...] | None:
    """Every line cut by the same share, or None when the writer can shorten none."""
    lines = list(video.lines)
    async with step.scratch() as folder:
        for at, line in enumerate(lines):
            if line.line_id not in fixed:
                text = await shorter(step, video, line, claims, max(1, int(len(line.text) * share)), folder)
                if text is not None:
                    lines[at] = line.model_copy(update={"text": text})
    return tuple(lines) if tuple(lines) != video.lines else None


async def _one_shortened(
    step: Step,
    video: Production,
    claims: Mapping[str, BriefClaim],
    fixed: Collection[str],
    spoken: Collection[str],
    tried: set[str],
    share: float,
) -> tuple[Line, ...] | None:
    """One line cut by all that is too much, or by half: first of those that have to be spoken anyway, and the longest
    first. None when every line had its turn, which `tried` keeps."""
    too_much = round((1 - share) * sum(len(line.text) for line in video.lines))
    left = [line for line in video.lines if line.line_id not in fixed and line.line_id not in tried]
    async with step.scratch() as folder:
        for line in sorted(left, key=lambda line: (line.line_id in spoken, -len(line.text))):
            tried.add(line.line_id)
            most = max(len(line.text) // 2, len(line.text) - too_much, 1)
            text = await shorter(step, video, line, claims, most, folder)
            if text is not None:
                new = line.model_copy(update={"text": text})
                return tuple(new if one == line else one for one in video.lines)
    return None


def _without_one(
    video: Production, fixed: Collection[str], claims: Mapping[str, BriefClaim], this: Line | None = None
) -> tuple[Line, ...] | None:
    """The lines without `this` or the one that is missed least, and without what is only fair beside it. The next line
    gets the month that the lost one said. None when all of them have to stay."""
    lines = video.lines
    ours = [this] if this is not None else [line for line in reversed(lines) if line.line_id not in fixed]
    for less in sorted(ours, key=lambda line: bool(line.claim_ids)):
        rest = [line for line in lines if line != less]
        alone = unfair_alone((claim_id for line in rest for claim_id in line.claim_ids), tuple(claims.values()))
        gone = [line for line in rest if alone.intersection(line.claim_ids)]
        rest = [line for line in rest if line not in gone]
        says_a_fact = any(line.claim_ids for line in rest) or not any(line.claim_ids for line in lines)
        if rest and says_a_fact and not any(line.line_id in fixed for line in gone):
            left = video.model_copy(update={"lines": tuple(rest)})
            left = left.model_copy(update={"lines": told_rightly(left, claims, fixed)})
            if without_who_or_when(left, claims) <= without_who_or_when(video, claims):
                return left.lines
    return None


# --- Tools and prices


@dataclass(frozen=True)
class _Part:
    """How one part of the video would be made."""

    tool: str | None  # by its name
    price_micros: int = 0  # of one take with it
    differs: tuple[str, ...] = ()
    may_step_in: tuple[tuple[str, int], ...] = ()  # the other tools that the goal allows, with their prices
    most_micros: int = 0  # that all takes of it can cost, whichever of these tools makes them
    kept_take_id: str | None = None  # the take that it has already

    def as_json(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "price_micros": self.price_micros,
            "differs": list(self.differs),
            "kept_take_id": self.kept_take_id,
            "may_step_in": [{"tool": tool, "price_micros": micros} for tool, micros in self.may_step_in],
        }


async def _planned(step: Step, video: Production, folder: Path) -> dict[str, Any]:
    takes = await step.takes()
    laid = laid_out(video, takes)
    seconds = seconds_of(laid)
    shots: list[tuple[Shot, _Part]] = []
    used: dict[str, Take] = {}
    for number, shot in enumerate(video.shots, 1):
        await step.pulse.doing(f"Planning shot {number} of {len(video.shots)}.")
        take = made_already(video, shot_part(shot.shot_id), takes, seconds)
        if take is not None:
            used[take.part] = take
            shots.append((shot, _Part(take.tool_name, kept_take_id=take.take_id)))  # it costs nothing more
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
        if take is not None:
            speech.append(_Part(take.tool_name, kept_take_id=take.take_id))
        else:
            speech.append(await _plan_a_line(step, video, line, folder))
    music = await _plan_the_music(step, video, folder)
    parts = (*speech, *(made for _, made in shots), *([music] if music else []))
    places = {place.line_id: place for place in laid.places.lines}
    return {
        "contract_version": "VideoPlan@v1",
        "production_id": video.production_id,
        "revision": video.revision,
        "headline": video.headline,
        "seconds": video.intent.duration_seconds,
        "lasts": round(laid.places.seconds),
        "speech_speed": laid.speed,
        "notes": [*_notes(video, laid.speed, laid.places.seconds), *_like_slides(step, video, shots), *notes_on_harm(video, used, takes)],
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


def _notes(video: Production, speed: float, seconds: float) -> list[str]:
    """What a reader of the plan would not see otherwise."""
    faster = f"Speech will be {round((speed - 1) * 100)}% faster than normal, so that all of it fits."
    short = says_shorter(video.intent.duration_seconds, seconds) if not video.is_story else None
    return [*([faster] if speed != 1 else []), *([short] if short is not None else [])]


def _like_slides(step: Step, video: Production, shots: Sequence[tuple[Shot, _Part]]) -> list[str]:
    """A note when the plan would look like a slideshow. Only while no shot is made: after that anybody can look at them,
    and a note that is new would have a person asked again who has said yes already."""
    if any(part.kept_take_id is not None for _, part in shots):
        return []
    origins = {tool.card.name: tool.card.origin for tool in step.bench.toolbox.with_ability("shot")}
    seen = []
    for shot, part in shots:
        scene = scene_of(video, shot)
        seen.append(Seen(origins.get(part.tool or ""), shot.camera, scene.scene if scene is not None else None))
    note = slideshow_note(seen)
    return [note] if note is not None else []


async def _plan_a_shot(
    step: Step, video: Production, shot: Shot, seconds: float, folder: Path
) -> tuple[Shot, _Part]:
    """A tool for a shot, with other search words when nothing is found with the first ones. Where all of them are free
    there is nothing to ask before the go-ahead: the search is done once, when the shot is made."""
    cards = {tool.card.tool_id: tool.card for tool in step.bench.toolbox.with_ability("shot")}
    allowed = [cards[one] for one in allowed_tools(step, video, "shot", scene_of(video, shot)) if one in cards]
    if allowed and all(card.free for card in allowed):
        first, *rest = sorted(allowed, key=lambda card: shot.is_graphic and card.origin != "graphic")
        is_alone = shot.is_graphic and not first.limits.scenes
        return shot, _Part(first.name, may_step_in=() if is_alone else tuple((one.name, 0) for one in rest))
    takes = await step.takes()
    others = items_of_others(video, shot_part(shot.shot_id), takes)
    words, rules = Words(step, video, shot), rules_for_shots(step, video, takes, scene=scene_of(video, shot))
    await words.begin(folder)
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
        return _Part(take.tool_name, kept_take_id=take.take_id)
    order = music_order(video)
    choice = await _choose(step, order, rules_of(video.settings), folder)
    if choice.tool is None:
        why = " ".join(f"{one.name}: {one.why}" for one in choice.passed_over[:3])
        return _Part(None, differs=(cut_to_a_sentence(f"The video will have no music. {why}"),))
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
    scene = order.scene if order.ability == "shot" else None
    for tool_id in allowed_tools(step, video, order.ability, scene):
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
