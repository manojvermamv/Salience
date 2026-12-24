"""Whether a line says what its claims say, and nothing of what may only be said in a claim's own words."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path

from salience.studio.bench import Held, SaysNo, Step
from salience.studio.figures import dates_as_in
from salience.studio.jobs import part_name
from salience.studio.own_words import (
    LONGEST_LINE,
    BriefClaim,
    bare,
    fronted,
    month_left_out,
    own_words,
    source_left_out,
    speaks_of,
    told_beside,
    without_front,
    without_months,
)
from salience.studio.production import (
    ChangeRecord,
    ConfirmWords,
    Line,
    Production,
    SetLine,
    line_part,
    says_other_words,
)
from salience.studio.search import ask_writer, shortened
from salience.studio.writing import (
    SameMeaningAnswer,
    SameMeaningGiven,
    ScriptAnswer,
    ScriptClaim,
    ScriptGiven,
    ScriptLine,
    ScriptShot,
    check_script,
)

MOST_CLAIMS = 12  # that a writer takes at once
_NOT_IN_THE_BRIEF = "It rests on a claim that is not one of the brief's checked claims."


async def line_fault(
    step: Step,
    video: Production,
    line: ScriptLine,
    claims: Sequence[BriefClaim],
    folder: Path,
    after: Sequence[BriefClaim] = (),
) -> str | None:
    """What is wrong with one line, as a sentence, or None. `claims` are all of the brief, and `line.claims` counts them
    from 1. `after` are those of the line that is spoken right before."""
    if not all(1 <= number <= len(claims) for number in line.claims):
        return _NOT_IN_THE_BRIEF
    mine = [claims[number - 1] for number in line.claims]
    own = own_words_needed(line.text, mine, claims, video.intent.language, after)
    if own:
        return _not_settled(own)
    fault = _beside_fault(line.text, mine, claims, video.intent.language, after)
    fault = fault or code_fault(video, line, mine, after)
    if fault is not None or any(is_own_words(line.text, claim, video.intent.language, after) for claim in mine):
        return fault
    more = await added(step, video, *_behind_the_front(line.text, mine, video.intent.language), folder)
    return None if more is None else shortened(f"It says more than its claims do: {more}.", 300)


def _not_settled(own: Iterable[str]) -> str:
    return f"It is about something that is not settled, which may only be said in these words: {_quoted(own)}"


def _beside_fault(
    text: str,
    mine: Sequence[BriefClaim],
    claims: Sequence[BriefClaim],
    language: str,
    after: Sequence[BriefClaim],
) -> str | None:
    """Whether a line says a claim that it does not rest on, and so without its source or its month."""
    if len(mine) == 1 and is_own_words(text, mine[0], language, after):
        return None
    other = told_beside(text, mine, claims)
    if other is None:
        return None
    whose = f"comes from {other.said_by}" if other.said_by else f"is from {other.said_when}"
    return f"It says what {whose}, so it has to rest on that claim: {_quoted([other.text])}"


def _behind_the_front(
    text: str, mine: Sequence[BriefClaim], language: str
) -> tuple[str, Sequence[BriefClaim]]:
    """What is left to compare, and with what. Code put the front there from the claims, so it is right by itself, and
    a name or month in it must not excuse the same one in the rest."""
    rest = without_front(text, mine, language)
    return (without_months(text, mine, language), mine) if rest is None else (rest, bare(mine))


def is_own_words(text: str, claim: BriefClaim, language: str, after: Sequence[BriefClaim] = ()) -> bool:
    """Whether a text is the claim's own words, with its month or, after such a line, without it."""
    return text in (own_words(claim, language), own_words(claim, language, after))


def own_words_needed(
    text: str,
    mine: Sequence[BriefClaim],
    claims: Sequence[BriefClaim],
    language: str,
    after: Sequence[BriefClaim] = (),
) -> tuple[str, ...]:
    """The only words in which this may be said. Empty when the text is them, or says nothing that is held back.

    A line cannot get round this by naming another claim, or none.
    """
    if len(mine) == 1 and is_own_words(text, mine[0], language, after):
        return ()
    held = [claim for claim in mine if claim.holds_back]
    held = held or [claim for claim in claims if claim.holds_back and speaks_of(text, claim)]
    return tuple(own_words(claim, language, after) for claim in held)


def code_fault(
    video: Production, line: ScriptLine, mine: Sequence[BriefClaim], after: Sequence[BriefClaim] = ()
) -> str | None:
    """What can be found without a model: a number or a name that no claim has, or a source or month that is not said.
    When both are missing, the source comes first."""
    language = video.intent.language
    for claim in mine:
        source, month = source_left_out(line.text, [claim]), month_left_out(line.text, [claim], language, after)
        if source or month:
            what = f"comes from {source}" if source else f"is from {month}"
            front = fronted("…", claim, language)
            return f"It does not say that this {what}. Begin it like this: “{front}”"
    text, mine = _behind_the_front(line.text, mine, language)
    # Everything else about this script is right, so whatever is found is about the line.
    alone = ScriptGiven(
        topic=video.topic,
        objective="",
        audience="",
        actions=("Anything",),
        claims=tuple(mine) or (ScriptClaim(claim_id="none", text="Nothing"),),
        seconds=600,
    )
    script = ScriptAnswer(
        headline="",
        lines=(ScriptLine(text=text, claims=tuple(range(1, len(mine) + 1)), shot=1),),
        shots=(ScriptShot(action=1, wanted="Anything", search=()),),
    )
    found = check_script(alone, script, finds_names=capitals_are_names(video))
    return found[0].replace("Line 1 ", "It ", 1) if found else None


def capitals_are_names(video: Production) -> bool:
    return not video.intent.language.casefold().startswith("de")


async def added(
    step: Step, video: Production, text: str, claims: Sequence[ScriptClaim], folder: Path
) -> str | None:
    """What a text says beyond these claims, as the writer sees it, or None when it is nothing."""
    facts = tuple(fact for claim in claims for fact in _facts(claim))
    # Some writers compare word by word, and a date in another form is no other date.
    given = SameMeaningGiven(line=dates_as_in(text, facts), claims=facts[:MOST_CLAIMS])
    try:
        answer = await ask_writer(step, video, "same_meaning", given, SameMeaningAnswer, folder)
    except SaysNo:
        return "it could not be compared with them"
    return None if answer.adds_nothing else answer.added or "something that they do not say"


def _facts(claim: ScriptClaim) -> tuple[str, ...]:
    """A claim with who says it before it, so that the name in a line does not count as something it added. A claim is
    never cut to make room for that: its end can say when it does not hold."""
    if not claim.said_by:
        return (claim.text,)
    whole = f"{claim.said_by} says: {claim.text}"
    return (whole,) if len(whole) <= LONGEST_LINE else (claim.text, f"{claim.said_by} says this.")


# --- The lines of a video


async def check_lines(step: Step, video: Production, claims: Sequence[BriefClaim]) -> None:
    """Hold the video when a line rests on a claim that does not stand, when a person's words say what no claim does
    and nobody answers for them, or when a chosen take says other words than its line."""
    changes = await step.store.changes(video.production_id)
    persons, confirmed = persons_lines(changes), confirmed_words(changes)
    before, language = claims_before(video, {claim.claim_id: claim for claim in claims}), video.intent.language
    takes = {take.take_id: take for take in await step.takes()}
    async with step.scratch() as folder:
        for number, line in enumerate(video.lines, 1):
            chosen = takes.get(line.chosen or "")
            if chosen is not None and says_other_words(line, chosen):
                raise Held(
                    f"The take that was chosen for line {number} says other words than the line does now. "
                    "Choose another take, or change the line."
                )
            if (line.line_id, line.text) in confirmed and step.a_person_decides:
                continue
            after = before[line.line_id]
            if line.line_id in persons:
                await step.pulse.doing(f"Checking the changed line {number}.")
                fault = _checked_by_code(video, line, claims, after)
                if fault is None:
                    fault = await line_fault(step, video, _as_written(line, claims), claims, folder, after)
                if fault is not None:
                    raise Held(objects_to(number, fault, step.a_person_decides))
                continue
            if not {*line.claim_ids} <= {claim.claim_id for claim in claims}:
                raise Held(f"Line {number} rests on a claim that is not one of the brief's checked claims.")
            mine = _of_line(line, claims)
            if own_words_needed(line.text, mine, claims, language, after):
                raise Held(f"What line {number} tells is not settled any more, so plan the video again.")
            if _beside_fault(line.text, mine, claims, language, after) or _leaves_out(line.text, mine, language, after):
                raise Held(f"What line {number} tells cannot be said like that any more, so plan the video again.")


def _of_line(line: Line, claims: Sequence[BriefClaim]) -> list[BriefClaim]:
    known = {claim.claim_id: claim for claim in claims}
    return [known[one] for one in line.claim_ids if one in known]


def _as_written(line: Line, claims: Sequence[BriefClaim]) -> ScriptLine:
    numbers = {claim.claim_id: number for number, claim in enumerate(claims, 1)}
    return ScriptLine(text=line.text, claims=tuple(numbers.get(one, 0) for one in line.claim_ids), shot=1)


def _checked_by_code(
    video: Production, line: Line, claims: Sequence[BriefClaim], after: Sequence[BriefClaim]
) -> str | None:
    """Everything that is wrong with a line as far as it can be told without a model, since a person is told once."""
    if len(mine := _of_line(line, claims)) < len(line.claim_ids):
        return _NOT_IN_THE_BRIEF
    language = video.intent.language
    own = own_words_needed(line.text, mine, claims, language, after)
    found = (
        _not_settled(own) if own else None,
        _beside_fault(line.text, mine, claims, language, after),
        code_fault(video, _as_written(line, claims), mine, after),
    )
    return " ".join(filter(None, found)) or None


# --- Words that a person answers for

_CANNOT_BE_SAID = "Line {} cannot be said as it was changed. "
_CONFIRM = " If you answer for these very words, confirm them: “content base video confirm-words VIDEO {}”."
_NOBODY_THERE = " That somebody answers for these words counts only where a person decides, and here nobody does."


def objects_to(number: int, fault: str, a_person_decides: bool) -> str:
    """What is said against a person's line, and what they can do about it."""
    how = _CONFIRM.format(number) if a_person_decides else _NOBODY_THERE
    return f"{_CANNOT_BE_SAID.format(number)}{fault}{how}"


def answered_for(
    video: Production, claims: Sequence[BriefClaim], changes: Iterable[ChangeRecord]
) -> dict[str, str]:
    """For each line that is said because a person answers for it, a sentence that tells so, with what is said against
    it. What code finds comes before what the confirmation itself says was found."""
    confirmed = {
        (one.change.line_id, one.change.text): one.change.objection
        for one in changes
        if isinstance(one.change, ConfirmWords)
    }
    before, told = claims_before(video, {claim.claim_id: claim for claim in claims}), {}
    for number, line in enumerate(video.lines, 1):
        shown = confirmed.get((line.line_id, line.text))
        if shown is None:
            continue
        shown = shown.removeprefix(_CANNOT_BE_SAID.format(number)).partition(_CONFIRM.partition("{")[0])[0]
        fault = _checked_by_code(video, line, claims, before[line.line_id]) or shown
        fault = re.sub(r" Begin it like this: “[^”]*”", "", fault)  # nobody will any more
        against = f" This is said against it: {shortened(fault, 400)}" if fault else ""
        told[line.line_id] = (
            f"Line {number} is said in the words of a person who answers for them: “{line.text}”{against}"
        )
    return told


# --- What the lines before have said


def claims_before(video: Production, claims: Mapping[str, BriefClaim]) -> dict[str, tuple[BriefClaim, ...]]:
    """For each line the claims of the one that is spoken right before it. One that leaves out its source or its month,
    as a person's may, has said neither to the next one."""
    before: dict[str, tuple[BriefClaim, ...]] = {}
    said: tuple[BriefClaim, ...] = ()
    for line in _as_spoken(video):
        before[line.line_id] = said
        said = _said_by(line, claims, said, video.intent.language)
    return before


def _as_spoken(video: Production) -> list[Line]:
    """Lines are spoken shot by shot."""
    return [line for shot in video.shots for line in video.lines if line.shot_id == shot.shot_id]


def _said_by(
    line: Line, claims: Mapping[str, BriefClaim], after: Sequence[BriefClaim], language: str
) -> tuple[BriefClaim, ...]:
    mine = tuple(claims[one] for one in line.claim_ids if one in claims)
    return () if _leaves_out(line.text, mine, language, after) else mine


def told_rightly(
    video: Production, claims: Mapping[str, BriefClaim], fixed: Collection[str]
) -> tuple[Line, ...]:
    """The lines, brought up to date where one cannot be said any more as it is. One whose claim holds something back by
    now, or that leaves out its source, gets the claim's own words. One that leaves out a month that the line before
    does not say any more gets it back in its front, and one that names its source by its address gets the name that can
    be said. Those in `fixed` stay as they are."""
    language, now = video.intent.language, {line.line_id: line for line in video.lines}
    after: tuple[BriefClaim, ...] = ()
    for line in _as_spoken(video):
        mine = [claims[one] for one in line.claim_ids if one in claims]
        if line.line_id not in fixed:
            text = line.text if line.chosen else _with_names_to_say(line.text, mine)
            text = _told_now(text, mine, language, after)
            if text != line.text:
                if len(text) > LONGEST_LINE:
                    raise Held(
                        f"{part_name(video, line_part(line.line_id))} is too long to be told as it has to be now."
                    )
                line = line.model_copy(update={"text": text, "chosen": None})
        now[line.line_id] = line
        after = _said_by(line, claims, after, language)
    return tuple(now[line.line_id] for line in video.lines)


def _with_names_to_say(text: str, mine: Sequence[BriefClaim]) -> str:
    for claim in mine:
        if claim.said_at and claim.said_at not in claim.text:
            text = text.replace(claim.said_at, claim.said_by)
    return text


def _told_now(text: str, mine: Sequence[BriefClaim], language: str, after: Sequence[BriefClaim]) -> str:
    holds_back = any(claim.holds_back for claim in mine)
    if not holds_back and not _leaves_out(text, mine, language, after):
        return text
    if len(mine) == 1 and is_own_words(text, mine[0], language, after):
        return text
    rest = None if holds_back else without_front(text, mine, language)
    told = fronted(rest, mine[0], language, after) if rest is not None else ""
    if told and len(told) <= LONGEST_LINE:
        return told
    return own_words(mine[0], language, after) if len(mine) == 1 else text  # `check_lines` tells of the others


def without_who_or_when(video: Production, claims: Mapping[str, BriefClaim]) -> frozenset[str]:
    """The lines that do not name their sources, or their months where those have to be said."""
    before = claims_before(video, claims)
    return frozenset(
        line.line_id
        for line in video.lines
        if _leaves_out(
            line.text,
            [claims[one] for one in line.claim_ids if one in claims],
            video.intent.language,
            before[line.line_id],
        )
    )


def _leaves_out(text: str, mine: Sequence[BriefClaim], language: str, after: Sequence[BriefClaim]) -> bool:
    return bool(source_left_out(text, mine) or month_left_out(text, mine, language, after))


def _quoted(texts: Iterable[str]) -> str:
    return " ".join(f"“{text}”" for text in texts)


def persons_lines(changes: Iterable[ChangeRecord]) -> frozenset[str]:
    """The lines whose words, or what they rest on, a person set or answers for."""
    return frozenset(
        record.change.line_id
        for record in changes
        if isinstance(record.change, ConfirmWords)
        or isinstance(record.change, SetLine)
        and (record.change.text is not None or record.change.claim_ids is not None)
    )


def confirmed_words(changes: Iterable[ChangeRecord]) -> frozenset[tuple[str, str]]:
    """The lines with the words that a person answers for."""
    return frozenset(
        (record.change.line_id, record.change.text) for record in changes if isinstance(record.change, ConfirmWords)
    )
