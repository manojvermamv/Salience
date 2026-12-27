"""What is said and what is seen, written from the brief's checked claims.

Every line rests on claims or states no fact. Code puts who says it, and from when it is, in front of what the writer
wrote. A claim that holds something back is told in its own words, and no other line may speak of it. For the rest,
code looks for numbers and names that a line did not get from its claims, and the writer is asked apart whether the
line says more than they do. A line that fails twice says its claims' own words.

Words that a person wrote are checked in the same way and never replaced: then the video is held.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from salience.research.blame import names_a_wrong
from salience.studio.bench import Held, SaysNo, Step, Trouble
from salience.studio.for_the_ear import findings
from salience.studio.fronts import each_in_its_own, with_fronts, without_months_said_twice
from salience.studio.orders import allowed_tools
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
    told_together,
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
    words_of,
)
from salience.studio.search import much_the_same, ask_writer, search_words, shortened, tidy
from salience.studio.slides import is_short
from salience.studio.timeless import is_timeless
from salience.studio.writing import (
    WORDS_A_SECOND,
    PictureOfAnswer,
    PictureOfGiven,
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
_SHOT_SECONDS = {"calm": 6.0, "steady": 5.0, "brisk": 4.0}  # about how long each picture stays


async def write(step: Step) -> Production:
    """The video with its lines and shots. When it has them already, only what a person changed is checked."""
    video = await step.video()
    if video.is_story:
        return video  # its words are the owner's own, letter for letter
    if not can_be_told_in(video.intent.language):
        raise Held(
            "Videos can be made in English, German, French, Spanish, Italian and Portuguese so far. "
            "In any other language it could not be said rightly whose word something is."
        )
    claims = await step.bench.claims.of(video)
    if video.shots:
        video = await with_claims_as_told_now(step, video, claims)
        await check_lines(step, video, claims)
        return video
    actions, seconds = len(video.intent.required_actions), video.intent.duration_seconds
    if actions * SHORTEST_SHOT_SECONDS > seconds:
        raise Held(
            f"{actions} shots of at least {SHORTEST_SHOT_SECONDS} seconds each do not fit into {seconds} seconds. "
            "Ask for fewer actions, or for a longer video."
        )
    claims = new_ones(video, claims)
    given = _given(video, claims)
    async with step.scratch() as folder:
        script = await script_of(step, video, given, claims, folder)
        shots, begins = await _storyboard(step, video, [line.text for line in script.lines], folder)
    lines = tuple(
        Line(
            line_id=f"line-{number}",
            shot_id=shots[begins[number - 1]].shot_id,
            text=line.text,
            claim_ids=tuple(claims[claim - 1].claim_id for claim in line.claims),
        )
        for number, line in enumerate(script.lines, 1)
    )
    music = MusicPart() if video.settings.music != "none" else None
    new = {"headline": script.headline, "shots": tuple(shots), "lines": lines, "music": music}
    return await step.save(video.model_copy(update=new))


def new_ones(video: Production, claims: Sequence[BriefClaim]) -> tuple[BriefClaim, ...]:
    """The claims that the goal has not told before, and with a new one what it is only fair beside."""
    kept = {claim.claim_id for claim in claims} - set(video.leave_out)
    kept |= {one for group in told_together(claims) if kept & set(group) for one in group}
    if claims and not kept:
        raise Held(
            f"The brief has no checked claim that was not told before, so there is nothing that this {video.called} may say."
        )
    return tuple(claim for claim in claims if claim.claim_id in kept)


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


async def script_of(
    step: Step, video: Production, given: ScriptGiven, claims: Sequence[BriefClaim], folder: Path
) -> ScriptAnswer:
    """The writer's script when all of it is right, and after a second try the script with its faults mended.

    A first answer that is hard to listen to is written once more with what was found. Its facts are looked at only when
    that brings nothing right, so it costs one question more. What is still hard to listen to then is taken as it is.
    """
    language = video.intent.language
    asked = given.model_copy(update={"seconds": _seconds_to_write_for(given, claims, language)})
    judged: list[_Judged] = []
    put_off: ScriptAnswer | None = None  # the first answer, while it is written again for the ear
    broke: Trouble | Held | None = None
    for again in ("", " again"):
        await step.pulse.doing(f"Writing the script{again}.")
        try:
            answer = await ask_writer(step, video, "script", asked, ScriptAnswer, folder)
        except SaysNo:
            continue
        except (Trouble, Held) as why:
            if put_off is None:
                raise
            broke = why
            break
        found = _hard_to_hear(asked, answer, claims, language) if not again and video.text is None else ()
        if found:
            put_off = answer
            before = tuple(line.text for line in answer.lines)
            asked = asked.model_copy(update={"before": before, "findings": (*found, *opening_wrong(given, answer))})
            continue
        judged.append(await _judge(step, video, given, answer, claims, folder))
        if judged[-1].is_as_wished:
            break
    if put_off is not None and not any(one.is_as_wished for one in judged):
        judged.insert(0, await _judge(step, video, given, put_off, claims, folder))
        if broke is not None and not judged[0].is_right:
            raise broke
    # The last of the best: as was wished, or right but for how it begins, or with faults that code has to mend.
    best = max(reversed(judged), key=lambda one: (one.is_as_wished, one.is_right), default=None)
    if best is None:
        answer = _in_the_claims_words(given, claims, language)
    elif best.is_right:
        answer = best.answer
    else:
        answer = _mended(given, best.answer, best.bad, claims, language)
    lines = fair(answer.lines, claims)
    if not any(line.claims for line in lines):
        whole = given.model_copy(update={"actions": tuple(shot.wanted for shot in answer.shots)})
        lines = fair(_in_the_claims_words(whole, claims, language).lines, claims)
    lines = _filled(given, _each_once(lines), claims, language)
    if not lines:
        raise Held("None of the brief's claims can be told here: each is too long, or only fair beside one that is.")
    if video.text is None:  # each post of a text can be shared alone, so each says its month
        lines = without_months_said_twice(lines, claims, language)
    headline = await _headline(step, video, answer.headline, claims, folder)
    return answer.model_copy(update={"lines": lines, "headline": headline})


class _Judged(NamedTuple):
    """A script with who says it in front of its lines, and what is wrong with it."""

    answer: ScriptAnswer
    bad: list[bool]  # for each line, whether it says something else than its claims
    is_right: bool
    is_as_wished: bool  # and begins as was wished


async def _judge(
    step: Step, video: Production, given: ScriptGiven, answer: ScriptAnswer, claims: Sequence[BriefClaim], folder: Path
) -> _Judged:
    answer = answer.model_copy(update={"lines": with_fronts(answer.lines, claims, video.intent.language)})
    await step.pulse.doing("Checking every line against its claims.")
    bad = [await line_fault(step, video, line, claims, folder) is not None for line in answer.lines]
    is_right = not any(bad) and not _shape_faults(given, answer)
    return _Judged(answer, bad, is_right, is_right and not opening_wrong(given, answer))


def _hard_to_hear(
    asked: ScriptGiven, answer: ScriptAnswer, claims: Sequence[BriefClaim], language: str
) -> tuple[str, ...]:
    """What the writer can make easier to listen to in its own words. What is held back is told in the claim's words."""
    held = {number for number, claim in enumerate(claims, 1) if claim.holds_back}
    words = sum(len(line.text.split()) for line in answer.lines)
    told = {number for line in answer.lines for number in line.claims}
    left = [claim.text for number, claim in enumerate(claims[: len(asked.claims)], 1) if number not in told | held]
    room = asked.seconds * WORDS_A_SECOND - words
    return findings(
        [line.text for line in answer.lines],
        language,
        asked.seconds,
        has_more=any(len(text.split()) <= room for text in left),
        passed_over={number for number, line in enumerate(answer.lines, 1) if held & set(line.claims)},
    )


def _each_once(lines: Sequence[ScriptLine]) -> tuple[ScriptLine, ...]:
    """The lines without one that tells what an earlier one does in other words, as two papers write of one event."""
    kept: list[ScriptLine] = []
    for line in lines:
        said = words_of(line.text).text
        if not line.claims or not any(much_the_same(said, words_of(one.text).text) for one in kept if one.claims):
            kept.append(line)
    return tuple(kept)


def _filled(
    given: ScriptGiven, lines: Sequence[ScriptLine], claims: Sequence[BriefClaim], language: str
) -> tuple[ScriptLine, ...]:
    """The lines, and while there is room more of the checked claims in their own words. Nobody watches a video that has
    nothing to say for a third of its time."""
    room = given.seconds * WORDS_A_SECOND - sum(len(line.text.split()) for line in lines)
    last = max((line.shot for line in lines), default=1)
    left = ScriptLine(text="", claims=tuple(range(1, len(given.claims) + 1)), shot=last)
    told = list(lines)
    for line in each_in_its_own(left, claims, language, lines):
        needs = len(line.text.split())
        if any(much_the_same(words_of(line.text).text, words_of(one.text).text) for one in told):
            continue
        if needs <= room and fair([*told, line], claims) == (*told, line):
            told.append(line)
            room -= needs
    return tuple(told)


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


def fair(lines: Sequence[ScriptLine], claims: Sequence[BriefClaim]) -> tuple[ScriptLine, ...]:
    """The lines without a claim whose answer is missing, such as what a firm denies without its denial."""
    ids = {number: claim.claim_id for number, claim in enumerate(claims, 1)}
    alone = unfair_alone((ids[number] for line in lines for number in line.claims), claims)
    return tuple(line for line in lines if not any(ids[number] in alone for number in line.claims))


async def with_claims_as_told_now(step: Step, video: Production, claims: Sequence[BriefClaim]) -> Production:
    """The maker's own lines brought up to date, as when sources came to disagree about a claim since they were
    written, or a person took away the line that said the month."""
    persons = persons_lines(await step.store.changes(video.production_id))
    lines = told_rightly(video, {claim.claim_id: claim for claim in claims}, persons)
    return video if lines == video.lines else await step.save(video.model_copy(update={"lines": lines}))


def not_told(video: Production, claims: Sequence[BriefClaim]) -> list[dict[str, str]]:
    """The claims of the brief that no line tells, each with a sentence that says why, for whoever reads the plan."""
    told = video.claim_ids
    where, room, most = ("line", "time", LONGEST_LINE)
    if video.text is not None:
        where, room, most = "post", "room", min(LONGEST_LINE, video.text.characters)
    if video.text is not None and video.text.slides:
        where, most = "slide", LONGEST_LINE
    left = []
    for number, claim in enumerate(claims, 1):
        if claim.claim_id in told:
            continue
        words = own_words(claim, video.intent.language)
        if len(words) > most or (where == "slide" and not is_short(words)):
            why = f"It is too long for one {where}, and is not cut."
        elif claim.claim_id in video.leave_out:
            why = "This goal has told it before."
        elif number > MOST_CLAIMS:
            why = f"A script is written from the first {MOST_CLAIMS} claims."
        else:
            why = f"There was no {room} for it, or it is not needed here."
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
        if text == whole.strip():
            return None  # the writer says that nothing can go without loss, and would say so again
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


async def _storyboard(
    step: Step, video: Production, said: Sequence[str], folder: Path
) -> tuple[tuple[Shot, ...], list[int]]:
    """The shots, a new one every few seconds, and with which of them each line begins.

    The goal's actions are shown in their order, spread over the video. The other shots show what their line is about,
    and a line with room for it also has its words as a graphic. Where only footage is allowed, all show the actions.
    """
    each = _SHOT_SECONDS[video.settings.pace]
    many = [max(1, round(len(text.split()) / WORDS_A_SECOND / each)) for text in said]
    actions = video.intent.required_actions
    opens = 1 if video.settings.opening == "scene" else 0
    most = max(1, int(video.intent.duration_seconds / SHORTEST_SHOT_SECONDS))
    while opens + sum(many) > most and max(many) > 1:
        many[many.index(max(many))] -= 1
    while opens + sum(many) < min(len(actions), most):
        many[min(range(len(many)), key=lambda at: many[at])] += 1
    over = [0] * opens + [at for at, count in enumerate(many) for _ in range(count)]  # which line is heard over each
    begins = [opens + sum(many[:at]) for at in range(len(many))]
    cards = {tool.card.tool_id: tool.card for tool in step.bench.toolbox.with_ability("shot")}
    origins = {cards[one].origin for one in allowed_tools(step, video, "shot") if one in cards}
    shows: dict[int, int] = {at * len(over) // len(actions): at for at in range(len(actions))} if actions else {}
    if "picture" not in origins and actions:
        shows = {at: at * len(actions) // len(over) for at in range(len(over))}
    graphics = set[int]()
    if "graphic" in origins:
        for line in range(len(said)):
            free = [at for at, one in enumerate(over) if one == line and at not in shows]
            if free and over.count(line) > 1:
                graphics.add(free[-1])
    shots: list[Shot] = []
    heard: dict[int, int] = {}  # how many pictures a line has already
    for at, line in enumerate(over):
        await step.pulse.doing(f"Choosing what to show in shot {at + 1} of {len(over)}.")
        action, search = shows.get(at), tuple[str, ...]()
        if action is not None:
            wanted = actions[action]
        elif at in graphics:
            wanted = shortened(said[line], 380)
        else:
            heard[line] = nth = heard.get(line, 0) + 1
            wanted, search = await _picture_of(step, video, said[line], nth, folder)
        if at not in graphics and not search:
            same = next((shot.search for shot in shots if shot.wanted == wanted), ())
            search = same or await search_words(step, video, wanted, (), folder)
        shots.append(_shot(video, at + 1, wanted, search, action, len(over), is_graphic=at in graphics))
    return tuple(shots), begins


async def _picture_of(
    step: Step, video: Production, line: str, nth: int, folder: Path
) -> tuple[str, tuple[str, ...]]:
    """What a camera can show while a line is heard, and the words to look for it. Who says it is not for the eye."""
    said = words_of(line).text
    given = PictureOfGiven(line=said, topic=shortened(video.topic, 600), nth=min(nth, 4))
    try:
        answer = await ask_writer(step, video, "picture_of", given, PictureOfAnswer, folder)
    except (Trouble, Held):
        return shortened(video.topic, 400), ()  # not every writer can tell
    return answer.wanted, tidy(answer.search)


def _shot(
    video: Production, number: int, wanted: str, search: tuple[str, ...], action: int | None, shots: int, *, is_graphic: bool
) -> Shot:
    named = tuple(
        character.character_id
        for character in video.settings.cast
        if re.search(rf"\b{re.escape(character.name)}\b", wanted, re.IGNORECASE)
    )
    return Shot(
        shot_id=f"shot-{number}",
        wanted=wanted,
        search=search,
        characters=() if is_graphic else named[:9],
        seconds=max(SHORTEST_SHOT_SECONDS, video.intent.duration_seconds / shots),
        action=action,
        is_graphic=is_graphic,
    )
