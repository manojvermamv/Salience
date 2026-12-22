"""What is said and what is seen, written from the brief's checked claims.

Every line rests on claims or states no fact. Code looks for numbers and names that a line did not get from its claims,
and the writer is asked apart whether the line says more than they do. A line that fails twice says its claim's own
words. Words that a person changed are checked in the same way but never replaced: then the video is held.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from salience.base.store import Conflict
from salience.studio.bench import Held, SaysNo, Step, Trouble
from salience.studio.contracts import WriterOrder
from salience.studio.production import (
    SHORTEST_SHOT_SECONDS,
    ChangeRecord,
    Line,
    MusicPart,
    Production,
    SetLine,
    Shot,
    VideoSettings,
)
from salience.studio.takes import CHANGED
from salience.studio.writing import (
    SameMeaningAnswer,
    SameMeaningGiven,
    ScriptAnswer,
    ScriptClaim,
    ScriptGiven,
    ScriptLine,
    ScriptShot,
    SearchWordsAnswer,
    SearchWordsGiven,
    ShortenAnswer,
    ShortenGiven,
    WORDS_A_SECOND,
    check_script,
)

_MOST = 12  # actions and claims that a writer takes at once
_LONGEST_LINE = 600
_LONGEST_SHOT_SECONDS = 10.0  # footage without a cut is rarely longer
_PHRASES, _PHRASE_WORDS = 3, 3
# How an English sentence can begin with a word that is no name, so that it loses its capital after "According to".
_PLAIN_OPENING = re.compile(r"(?:The|A|An|It|Its|This|These|Those|That|In|On|At|By|For|From|More|Most|Many|Some)\b")
_SMALL_WORDS = frozenset(
    "a an and are as at be being by for from her his in into is it its of on or over some that the their them they "
    "this to under up while who with".split()
)

Task = Literal["script", "same_meaning", "search_words", "shorten"]


async def write(step: Step) -> Production:
    """The video with its lines and shots. When it has them already, only what a person changed is checked."""
    video = await step.video()
    claims = await step.bench.claims.of(video)
    if video.shots:
        await check_lines(step, video, claims)
        return video
    given = _given(video, claims)
    async with step.scratch() as folder:
        script = await _script(step, video, given, folder)
        script = _split_long_shots(script, video.intent.duration_seconds)
        shots = []
        for number, shot in enumerate(script.shots, 1):
            await step.pulse.doing(f"Looking for words to search with for shot {number} of {len(script.shots)}.")
            search = tidy(shot.search) or await search_words(step, video, shot.wanted, (), folder)
            shots.append(_shot(video, number, shot, search, len(script.shots)))
    lines = tuple(
        Line(
            line_id=f"line-{number}",
            shot_id=shots[line.shot - 1].shot_id,
            text=line.text,
            claim_ids=tuple(given.claims[claim - 1].claim_id for claim in line.claims),
        )
        for number, line in enumerate(script.lines, 1)
    )
    music = MusicPart() if video.settings.music != "none" else None
    new = {"headline": script.headline, "shots": tuple(shots), "lines": lines, "music": music}
    return await save(step, video.model_copy(update=new))


async def save(step: Step, video: Production) -> Production:
    # Copies are not validated, so what goes into the store is.
    try:
        return await step.store.save(Production.model_validate(video.model_dump()))
    except Conflict:
        raise Held(CHANGED) from None


def _given(video: Production, claims: Sequence[ScriptClaim]) -> ScriptGiven:
    intent, settings = video.intent, video.settings
    if not claims:
        raise Held("The brief has no checked claims, so there is nothing that this video may say.")
    actions = intent.required_actions or (video.topic,)
    if len(actions) > _MOST:
        raise Held(f"The goal asks for {len(actions)} actions, and one video can show at most {_MOST}.")
    return ScriptGiven(
        topic=video.topic,
        objective=shortened(intent.objective, 600),
        audience=intent.audience,
        actions=actions,
        claims=tuple(claims[:_MOST]),
        seconds=intent.duration_seconds if intent.duration_seconds <= 600 else 600,
        style=shortened(style_of(settings, intent.visual_style), 400),
        pace=settings.pace,
    )


def style_of(settings: VideoSettings, visual_style: str) -> str:
    return ", ".join(filter(None, [visual_style.replace("_", " "), settings.look]))


# --- Asking the writer


async def _ask[Answer: BaseModel](
    step: Step, video: Production, task: Task, given: BaseModel, shape: type[Answer], folder: Path
) -> Answer:
    order = WriterOrder(task=task, given=given.model_dump(mode="json"), language=video.intent.language)
    job = await step.ask(order, video.settings, folder)
    try:
        return shape.model_validate(job.answer)
    except ValidationError:
        raise SaysNo("The writer gave an answer that could not be understood.") from None


async def _script(step: Step, video: Production, given: ScriptGiven, folder: Path) -> ScriptAnswer:
    """The writer's script when all of it is right, and after a second try the script with its faults mended."""
    answer: ScriptAnswer | None = None
    bad: list[bool] = []
    for again in ("", " again"):
        await step.pulse.doing(f"Writing the script{again}.")
        try:
            answer = await _ask(step, video, "script", given, ScriptAnswer, folder)
        except SaysNo:
            continue
        await step.pulse.doing("Checking every line against its claims.")
        bad = [await line_fault(step, video, line, given.claims, folder) is not None for line in answer.lines]
        if not any(bad) and not _shape_faults(given, answer) and _headline_is_right(given, answer.headline):
            return answer
    return _in_the_claims_words(given) if answer is None else _mended(given, answer, bad)


# --- Checking


async def line_fault(
    step: Step, video: Production, line: ScriptLine, claims: Sequence[ScriptClaim], folder: Path
) -> str | None:
    """What is wrong with one line, as a sentence, or None. `line.claims` counts `claims` from 1."""
    if not all(1 <= number <= len(claims) for number in line.claims):
        return "It rests on a claim that is not in the brief."
    mine = [claims[number - 1] for number in line.claims]
    # Everything else about this script is right, so whatever is found is about the line.
    alone = ScriptGiven(
        topic=video.topic,
        objective="",
        audience="",
        actions=("Anything",),
        claims=tuple(mine) or (ScriptClaim(claim_id="none", text="Nothing"),),
        seconds=600,
    )
    numbers = tuple(range(1, len(mine) + 1))
    script = ScriptAnswer(
        headline="",
        lines=(ScriptLine(text=line.text, claims=numbers, shot=1),),
        shots=(ScriptShot(action=1, wanted="Anything", search=()),),
    )
    found = check_script(alone, script)
    if found:
        return found[0].replace("Line 1 ", "It ", 1)
    if any(line.text in (own_words(claim), claim.text) for claim in mine):
        return None
    if any(step.bench.drops_reserve(claim.text, line.text) for claim in mine):
        # A small model takes an accusation or a plan for the deed itself, so its own yes is not enough.
        return "It gives as a fact what its claim only accuses, expects, plans, denies or makes depend on something."
    given = SameMeaningGiven(line=line.text, claims=tuple(_as_said(claim) for claim in mine))
    try:
        answer = await _ask(step, video, "same_meaning", given, SameMeaningAnswer, folder)
    except SaysNo:
        return "It could not be checked against its claims."
    if answer.adds_nothing:
        return None
    return shortened(f"It says more than its claims do: {answer.added or 'something that they do not say'}.", 300)


def _shape_faults(given: ScriptGiven, answer: ScriptAnswer) -> bool:
    over = [line.shot for line in answer.lines]
    shots_only = answer.model_copy(update={"headline": "", "lines": (ScriptLine(text=given.topic, claims=(), shot=1),)})
    return (
        bool(check_script(given.model_copy(update={"seconds": 600}), shots_only))
        or over != sorted(over)
        or not all(1 <= shot <= len(answer.shots) for shot in over)
    )


def _headline_is_right(given: ScriptGiven, headline: str) -> bool:
    script = ScriptAnswer(
        headline=headline,
        lines=(ScriptLine(text=given.topic, claims=(), shot=1),),
        shots=tuple(ScriptShot(action=n, wanted=a, search=()) for n, a in enumerate(given.actions, 1)),
    )
    return not check_script(given.model_copy(update={"seconds": 600}), script)


async def check_lines(step: Step, video: Production, claims: Sequence[ScriptClaim]) -> None:
    """Hold the video when a line rests on a claim that does not stand, or when a person's words say too much."""
    numbers = {claim.claim_id: number for number, claim in enumerate(claims, 1)}
    persons = persons_lines(await step.store.changes(video.production_id))
    async with step.scratch() as folder:
        for number, line in enumerate(video.lines, 1):
            if not set(line.claim_ids) <= numbers.keys():
                raise Held(f"Line {number} rests on a claim that is not one of the brief's checked claims.")
            if line.line_id not in persons:
                continue
            await step.pulse.doing(f"Checking the changed line {number}.")
            script_line = ScriptLine(text=line.text, claims=tuple(numbers[one] for one in line.claim_ids), shot=1)
            fault = await line_fault(step, video, script_line, claims, folder)
            if fault is not None:
                raise Held(f"Line {number} cannot be said as it was changed. {fault}")


def persons_lines(changes: Iterable[ChangeRecord]) -> frozenset[str]:
    """The lines whose words, or what they rest on, a person set."""
    return frozenset(
        record.change.line_id
        for record in changes
        if isinstance(record.change, SetLine)
        and (record.change.text is not None or record.change.claim_ids is not None)
    )


# --- When the writer fails


def own_words(claim: ScriptClaim) -> str:
    """A claim as a line: its own words, with who says it when that has to be said."""
    if not claim.said_by or claim.said_by.casefold() in claim.text.casefold():
        return claim.text
    text = claim.text
    if _PLAIN_OPENING.match(text):
        text = text[0].lower() + text[1:]
    return f"According to {claim.said_by}, {text}"


def _as_said(claim: ScriptClaim) -> str:
    """A claim with who says it before it, so that the name in a line does not count as something it added."""
    if not claim.said_by or claim.said_by.casefold() in claim.text.casefold():
        return claim.text
    return f"{claim.said_by} says: {claim.text}"[:_LONGEST_LINE]


def _in_the_claims_words(given: ScriptGiven) -> ScriptAnswer:
    """A script without a writer: the actions as they were asked for, and as many claims as there is time to say."""
    room = given.seconds * WORDS_A_SECOND
    told: list[tuple[str, int]] = []
    for number, claim in enumerate(given.claims, 1):
        text = own_words(claim)
        needs = len(text.split())
        if len(text) <= _LONGEST_LINE and (needs <= room or not told):
            told.append((text, number))
            room -= needs
    shots = _one_for_each_action(given, ())
    return ScriptAnswer(
        headline=shortened(given.topic, 200),
        lines=tuple(
            ScriptLine(text=text, claims=(number,), shot=at * len(shots) // len(told) + 1)
            for at, (text, number) in enumerate(told)
        ),
        shots=shots,
    )


def _one_for_each_action(given: ScriptGiven, written: Sequence[ScriptShot]) -> tuple[ScriptShot, ...]:
    by_action = {shot.action: shot for shot in reversed(written)}
    return tuple(
        by_action.get(number, ScriptShot(action=number, wanted=action, search=()))
        for number, action in enumerate(given.actions, 1)
    )


def _mended(given: ScriptGiven, answer: ScriptAnswer, bad: Sequence[bool]) -> ScriptAnswer:
    """The script with the claims' own words for every bad line, and with one shot for each action when the shots do
    not show the actions in order."""
    shots, over = answer.shots, [line.shot for line in answer.lines]
    if _shape_faults(given, answer) or len(shots) * SHORTEST_SHOT_SECONDS > given.seconds:
        shots = _one_for_each_action(given, answer.shots)
        shown = {number: shot.action for number, shot in enumerate(answer.shots, 1)}
        over = [min(max(1, shown.get(shot, 1)), len(shots)) for shot in over]
    told = {claim for line, is_bad in zip(answer.lines, bad, strict=True) if not is_bad for claim in line.claims}
    lines: list[ScriptLine] = []
    reached = 1
    for line, is_bad, shot in zip(answer.lines, bad, over, strict=True):
        reached = max(reached, shot)
        if not is_bad:
            lines.append(line.model_copy(update={"shot": reached}))
            continue
        for number in line.claims:
            if 1 <= number <= len(given.claims) and number not in told:
                text = own_words(given.claims[number - 1])
                if len(text) <= _LONGEST_LINE:
                    told.add(number)
                    lines.append(ScriptLine(text=text, claims=(number,), shot=reached))
                    break
    if not any(line.claims for line in lines):
        lines = list(_in_the_claims_words(given.model_copy(update={"actions": _wanted(shots)})).lines)
    headline = answer.headline if _headline_is_right(given, answer.headline) else shortened(given.topic, 200)
    return ScriptAnswer(headline=headline, lines=tuple(lines), shots=shots)


def _wanted(shots: Sequence[ScriptShot]) -> tuple[str, ...]:
    return tuple(shot.wanted for shot in shots)


async def shorter(
    step: Step, video: Production, line: Line, claims: Mapping[str, ScriptClaim], characters: int, folder: Path
) -> str | None:
    """The line in at most so many characters and with nothing added, or None when the writer cannot do that."""
    mine = [claims[claim_id] for claim_id in line.claim_ids]
    for _ in range(2):
        try:
            given = ShortenGiven(line=line.text, max_characters=characters)
            text = (await _ask(step, video, "shorten", given, ShortenAnswer, folder)).line.strip()
        except SaysNo:
            return None
        if not text or len(text) >= len(line.text):
            continue
        checked = ScriptLine(text=text, claims=tuple(range(1, len(mine) + 1)), shot=1)
        if await line_fault(step, video, checked, mine, folder) is None:
            return text
    return None


# --- Shots


def _split_long_shots(script: ScriptAnswer, seconds: float) -> ScriptAnswer:
    """Several shots of one action where a single one would last longer than footage mostly does."""
    times = math.ceil(seconds / len(script.shots) / _LONGEST_SHOT_SECONDS)
    if times < 2:
        return script
    lines = []
    for number in range(1, len(script.shots) + 1):
        over = [line for line in script.lines if line.shot == number]
        lines += [
            line.model_copy(update={"shot": (number - 1) * times + at * times // len(over) + 1})
            for at, line in enumerate(over)
        ]
    shots = tuple(shot for shot in script.shots for _ in range(times))
    return script.model_copy(update={"shots": shots, "lines": tuple(lines)})


def _shot(video: Production, number: int, shot: ScriptShot, search: tuple[str, ...], shots: int) -> Shot:
    named = tuple(
        character.character_id
        for character in video.settings.cast
        if re.search(rf"\b{re.escape(character.name)}\b", shot.wanted, re.IGNORECASE)
    )
    return Shot(
        shot_id=f"shot-{number}",
        wanted=shot.wanted,
        search=search,
        characters=named[:9],
        seconds=max(SHORTEST_SHOT_SECONDS, video.intent.duration_seconds / shots),
        action=shot.action - 1 if video.intent.required_actions else None,
    )


async def search_words(
    step: Step, video: Production, wanted: str, tried: Collection[str], folder: Path
) -> tuple[str, ...]:
    """New words to search footage with. Empty when there are none that were not tried."""
    given = SearchWordsGiven(wanted=wanted, tried=tuple(tried)[:40])
    phrases: tuple[str, ...] = ()
    try:
        phrases = tidy((await _ask(step, video, "search_words", given, SearchWordsAnswer, folder)).phrases, tried)
    except Trouble:
        pass  # the wish's own words will do
    return phrases or tidy(_pairs(wanted), tried)


def tidy(phrases: Iterable[str], tried: Collection[str] = ()) -> tuple[str, ...]:
    """At most three phrases of at most three words. A source wants all words to match, so a long one finds nothing."""
    known = {phrase.casefold() for phrase in tried}
    kept: dict[str, str] = {}
    for phrase in phrases:
        short = " ".join(phrase.split()[:_PHRASE_WORDS])[:80].strip()
        if short and short.casefold() not in known:
            kept.setdefault(short.casefold(), short)
    return tuple(kept.values())[:_PHRASES]


def without_last_words(phrases: Iterable[str], tried: Collection[str] = ()) -> tuple[str, ...]:
    """The same phrases, each with its last word left out. Phrases of one word cannot be made any wider."""
    return tidy([phrase.rsplit(" ", 1)[0] for phrase in phrases if " " in phrase], tried)


def _pairs(wanted: str) -> list[str]:
    words = [word for word in re.findall(r"[^\W\d_]+", wanted) if word.casefold() not in _SMALL_WORDS]
    return [" ".join(words[at : at + 2]) for at in range(0, len(words), 2)]


def shortened(text: str, most: int) -> str:
    """At most so many characters, ending with a whole word."""
    text = " ".join(text.split())
    return text if len(text) <= most else text[: most + 1].rsplit(" ", 1)[0][:most]
