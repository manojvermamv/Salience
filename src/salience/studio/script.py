"""What is said and what is seen, written from the brief's checked claims.

Every line rests on claims or states no fact. Code puts who says it, and from when it is, in front of what the writer
wrote. A claim that holds something back is told in its own words, and no other line may speak of it. For the rest,
code looks for numbers and names that a line did not get from its claims, and the writer is asked apart whether the
line says more than they do. A line that fails twice says its claims' own words.

Words that a person wrote are checked in the same way and never replaced: then the video is held.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from salience.research.blame import names_a_wrong
from salience.studio.bench import Held, SaysNo, Step
from salience.studio.fronts import each_in_its_own, with_fronts, without_months_said_twice
from salience.studio.objections import MOST_CLAIMS, added, capitals_are_names, line_fault
from salience.studio.line_checks import (
    check_lines,
    claims_before,
    persons_lines,
    told_rightly,
)
from salience.studio.own_words import (
    LONGEST_LINE,
    BriefClaim,
    can_be_told_in,
    fronted,
    names_the_source,
    own_words,
    speaks_of,
    unfair_alone,
    without_front,
)
from salience.studio.production import (
    SHORTEST_SHOT_SECONDS,
    Line,
    MusicPart,
    Production,
    Shot,
    VideoSettings,
)
from salience.studio.search import ask_writer, search_words, shortened, tidy
from salience.studio.timeless import is_timeless
from salience.studio.writing import (
    WORDS_A_SECOND,
    ScriptAnswer,
    ScriptClaim,
    ScriptGiven,
    ScriptLine,
    ScriptShot,
    ShortenAnswer,
    ShortenGiven,
    check_script,
    opening_wrong,
)

_MOST_ACTIONS = 12  # that a writer takes at once
_LONGEST_HEADLINE = 200
_LONGEST_SHOT_SECONDS = 10.0  # footage without a cut is rarely longer


async def write(step: Step) -> Production:
    """The video with its lines and shots. When it has them already, only what a person changed is checked."""
    video = await step.video()
    if not can_be_told_in(video.intent.language):
        raise Held(
            "Videos can be made in English, German, French, Spanish, Italian and Portuguese so far. "
            "In any other language it could not be said rightly whose word something is."
        )
    claims = await step.bench.claims.of(video)
    if video.shots:
        video = await _with_claims_as_told_now(step, video, claims)
        await check_lines(step, video, claims)
        return video
    given = _given(video, claims)
    async with step.scratch() as folder:
        script = await _script(step, video, given, claims, folder)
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
            claim_ids=tuple(claims[claim - 1].claim_id for claim in line.claims),
        )
        for number, line in enumerate(script.lines, 1)
    )
    music = MusicPart() if video.settings.music != "none" else None
    new = {"headline": script.headline, "shots": tuple(shots), "lines": lines, "music": music}
    return await step.save(video.model_copy(update=new))


def _given(video: Production, claims: Sequence[BriefClaim]) -> ScriptGiven:
    intent, settings = video.intent, video.settings
    if not claims:
        raise Held("The brief has no checked claims, so there is nothing that this video may say.")
    actions = intent.required_actions or (video.topic,)
    if len(actions) > _MOST_ACTIONS:
        raise Held(f"The goal asks for {len(actions)} actions, and one video can show at most {_MOST_ACTIONS}.")
    return ScriptGiven(
        topic=video.topic,
        objective=shortened(intent.objective, 600),
        audience=intent.audience,
        actions=actions,
        claims=tuple(ScriptClaim(claim_id=one.claim_id, text=one.text) for one in claims[:MOST_CLAIMS]),
        seconds=intent.duration_seconds if intent.duration_seconds <= 600 else 600,
        style=shortened(style_of(settings, intent.visual_style), 400),
        pace=settings.pace,
        opening=settings.opening,
    )


def _seconds_to_write_for(given: ScriptGiven, claims: Sequence[BriefClaim], language: str) -> float:
    """The time that is left beside the words in front, if the claims are told in turn."""
    claims = claims[: len(given.claims)]
    alone = sum(len(claim.text.split()) for claim in claims)
    turns = zip(claims, [(), *([one] for one in claims)], strict=False)
    whole = sum(len(own_words(claim, language, after).split()) for claim, after in turns)
    return given.seconds * alone / max(whole, 1)


def style_of(settings: VideoSettings, visual_style: str) -> str:
    return ", ".join(filter(None, [visual_style.replace("_", " "), settings.look]))


async def _script(
    step: Step, video: Production, given: ScriptGiven, claims: Sequence[BriefClaim], folder: Path
) -> ScriptAnswer:
    """The writer's script when all of it is right, and after a second try the script with its faults mended."""
    answer: ScriptAnswer | None = None
    opens_otherwise: ScriptAnswer | None = None  # a right script, except that it does not begin as was wished
    bad: list[bool] = []
    language = video.intent.language
    asked = given.model_copy(update={"seconds": _seconds_to_write_for(given, claims, language)})
    for again in ("", " again"):
        await step.pulse.doing(f"Writing the script{again}.")
        try:
            answer = await ask_writer(step, video, "script", asked, ScriptAnswer, folder)
        except SaysNo:
            continue
        answer = answer.model_copy(update={"lines": with_fronts(answer.lines, claims, language)})
        await step.pulse.doing("Checking every line against its claims.")
        bad = [await line_fault(step, video, line, claims, folder) is not None for line in answer.lines]
        if not any(bad) and not _shape_faults(given, answer):
            if not opening_wrong(given, answer):
                break
            opens_otherwise = answer
    else:
        if opens_otherwise is not None:
            answer, bad = opens_otherwise, [False] * len(opens_otherwise.lines)
    if answer is None:
        answer = _in_the_claims_words(given, claims, language)
    elif any(bad) or _shape_faults(given, answer):
        answer = _mended(given, answer, bad, claims, language)
    lines = _fair(answer.lines, claims)
    if not any(line.claims for line in lines):
        whole = given.model_copy(update={"actions": tuple(shot.wanted for shot in answer.shots)})
        lines = _fair(_in_the_claims_words(whole, claims, language).lines, claims)
    if not lines:
        raise Held("None of the brief's claims can be told here: each is too long, or only fair beside one that is.")
    lines = without_months_said_twice(lines, claims, language)
    headline = await _headline(step, video, answer.headline, claims, folder)
    return answer.model_copy(update={"lines": lines, "headline": headline})


def _shape_faults(given: ScriptGiven, answer: ScriptAnswer) -> bool:
    over = [line.shot for line in answer.lines]
    shots_only = answer.model_copy(update={"headline": "", "lines": (ScriptLine(text=given.topic, claims=(), shot=1),)})
    return (
        bool(check_script(given.model_copy(update={"seconds": 600, "opening": None}), shots_only))
        or over != sorted(over)
        or not all(1 <= shot <= len(answer.shots) for shot in over)
    )


async def _headline(
    step: Step, video: Production, headline: str, claims: Sequence[BriefClaim], folder: Path
) -> str:
    """The writer's headline when it says no more than the claims that may be told freely, or else the topic. It is
    the largest lettering, and has no room for who says so or when. So it may not speak of what is held back, and only
    one that could be from any month may rest on a claim with a month. The topic is the owner's own wording and no
    claim, so it is always right, unless it says that somebody did wrong: then there is no headline."""
    topic = shortened(video.topic, _LONGEST_HEADLINE)
    text = headline.strip()
    if text and text != topic and not any(speaks_of(text, claim) for claim in claims if claim.holds_back):
        fits_any_month = is_timeless(text, video.intent.language)
        free = [claim for claim in claims if not claim.holds_back and (fits_any_month or not claim.said_when)]
        free = free[:MOST_CLAIMS]
        if free and _has_nothing_new(video, text, free) and await added(step, video, text, free, folder) is None:
            return text
    return "" if names_a_wrong(topic, video.intent.language) else topic


def _has_nothing_new(video: Production, headline: str, claims: Sequence[BriefClaim]) -> bool:
    """Whether every number and name of a headline is in the claims. Everything else about this script is right."""
    given = ScriptGiven(
        topic=video.topic, objective="", audience="", actions=("Anything",), claims=tuple(claims), seconds=600
    )
    lines = (ScriptLine(text=video.topic, claims=(), shot=1),)
    script = ScriptAnswer(headline=headline, lines=lines, shots=(ScriptShot(action=1, wanted="Anything", search=()),))
    return not check_script(given, script, finds_names=capitals_are_names(video))


# --- The claims' own words


def _in_the_claims_words(given: ScriptGiven, claims: Sequence[BriefClaim], language: str) -> ScriptAnswer:
    """A script without a writer: the actions as they were asked for, and as many claims as there is time to say."""
    room = given.seconds * WORDS_A_SECOND
    told: list[ScriptLine] = []
    everything = ScriptLine(text="", claims=tuple(range(1, len(given.claims) + 1)), shot=1)
    for line in each_in_its_own(everything, claims, language):
        needs = len(line.text.split())
        if needs <= room or not told:
            told.append(line)
            room -= needs
    if not told:
        raise Held("None of the brief's claims is short enough to be said in one line.")
    shots = _one_for_each_action(given, ())
    lines = tuple(
        line.model_copy(update={"shot": at * len(shots) // len(told) + 1}) for at, line in enumerate(told)
    )
    return ScriptAnswer(headline="", lines=lines, shots=shots)


def _one_for_each_action(given: ScriptGiven, written: Sequence[ScriptShot]) -> tuple[ScriptShot, ...]:
    by_action = {shot.action: shot for shot in reversed(written)}
    return tuple(
        by_action.get(number, ScriptShot(action=number, wanted=action, search=()))
        for number, action in enumerate(given.actions, 1)
    )


def _mended(
    given: ScriptGiven, answer: ScriptAnswer, bad: Sequence[bool], claims: Sequence[BriefClaim], language: str
) -> ScriptAnswer:
    """The script with the claims' own words for every bad line, and with one shot for each action when the shots do
    not show the actions in order. It can come back without any line that tells a claim."""
    shots, over = answer.shots, [line.shot for line in answer.lines]
    if _shape_faults(given, answer) or len(shots) * SHORTEST_SHOT_SECONDS > given.seconds:
        shots = _one_for_each_action(given, answer.shots)
        shown = {number: shot.action for number, shot in enumerate(answer.shots, 1)}
        over = [min(max(1, shown.get(shot, 1)), len(shots)) for shot in over]
    good = [line for line, is_bad in zip(answer.lines, bad, strict=True) if not is_bad]
    lines: list[ScriptLine] = []
    reached = 1
    for line, is_bad, shot in zip(answer.lines, bad, over, strict=True):
        reached = max(reached, shot)
        line = line.model_copy(update={"shot": reached})
        lines += each_in_its_own(line, claims, language, (*good, *lines)) if is_bad else [line]
    return answer.model_copy(update={"lines": tuple(lines), "shots": shots})


def _fair(lines: Sequence[ScriptLine], claims: Sequence[BriefClaim]) -> tuple[ScriptLine, ...]:
    """The lines without a claim whose answer is missing, such as what a firm denies without its denial."""
    ids = {number: claim.claim_id for number, claim in enumerate(claims, 1)}
    alone = unfair_alone((ids[number] for line in lines for number in line.claims), claims)
    return tuple(line for line in lines if not any(ids[number] in alone for number in line.claims))


async def _with_claims_as_told_now(step: Step, video: Production, claims: Sequence[BriefClaim]) -> Production:
    """The maker's own lines brought up to date, as when sources came to disagree about a claim since they were
    written, or a person took away the line that said the month."""
    persons = persons_lines(await step.store.changes(video.production_id))
    lines = told_rightly(video, {claim.claim_id: claim for claim in claims}, persons)
    return video if lines == video.lines else await step.save(video.model_copy(update={"lines": lines}))


def not_told(video: Production, claims: Sequence[BriefClaim]) -> list[dict[str, str]]:
    """The claims of the brief that no line tells, each with a sentence that says why, for whoever reads the plan."""
    told = {claim_id for line in video.lines for claim_id in line.claim_ids}
    left = []
    for number, claim in enumerate(claims, 1):
        if claim.claim_id in told:
            continue
        if len(own_words(claim, video.intent.language)) > LONGEST_LINE:
            why = "It is too long for one line, and is not cut."
        elif number > MOST_CLAIMS:
            why = f"A script is written from the first {MOST_CLAIMS} claims."
        else:
            why = "There was no time for it, or it is not needed here."
        left.append({"claim_id": claim.claim_id, "text": claim.text, "why": why})
    return left


async def shorter(
    step: Step, video: Production, line: Line, claims: Mapping[str, BriefClaim], characters: int, folder: Path
) -> str | None:
    """The line in at most so many characters and with nothing added, or None when the writer cannot do that. The front
    stays, and counts. What is held back is never put in fewer words."""
    mine = [claims[claim_id] for claim_id in line.claim_ids]
    if any(claim.holds_back for claim in mine):
        return None
    after = claims_before(video, claims)[line.line_id]
    numbers = {claim_id: number for number, claim_id in enumerate(claims, 1)}
    language = video.intent.language
    rest = without_front(line.text, mine, language)
    before = mine[:1] if rest is not None and fronted(rest, mine[0], language) != line.text else ()
    whole = line.text if rest is None else rest
    most = characters - (len(line.text) - len(whole))
    if most < 1:
        return None
    for _ in range(2):
        try:
            given = ShortenGiven(line=whole, max_characters=most)
            text = (await ask_writer(step, video, "shorten", given, ShortenAnswer, folder)).line.strip()
        except (SaysNo, Held):
            return None  # not every writer can shorten, and then a line stays whole or is left out
        if not text or len(text) >= len(whole):
            continue
        if rest is not None:
            if any(names_the_source(text, claim) for claim in mine):
                continue
            text = fronted(text, mine[0], language, before)
        checked = ScriptLine(text=text, claims=tuple(numbers[claim_id] for claim_id in line.claim_ids), shot=1)
        if await line_fault(step, video, checked, tuple(claims.values()), folder, after) is None:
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
