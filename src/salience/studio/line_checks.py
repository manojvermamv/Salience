"""Whether a line says what its claims say, and nothing of what may only be said in a claim's own words."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path

from salience.studio.bench import Held, SaysNo, Step
from salience.studio.own_words import LONGEST_LINE, BriefClaim, month_left_out, own_words, speaks_of
from salience.studio.production import ChangeRecord, ConfirmWords, Production, SetLine, says_other_words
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


async def line_fault(
    step: Step, video: Production, line: ScriptLine, claims: Sequence[BriefClaim], folder: Path
) -> str | None:
    """What is wrong with one line, as a sentence, or None. `claims` are all of the brief, and `line.claims` counts them
    from 1."""
    if not all(1 <= number <= len(claims) for number in line.claims):
        return "It rests on a claim that is not in the brief."
    mine = [claims[number - 1] for number in line.claims]
    own = own_words_needed(line.text, mine, claims, video.intent.language)
    if own:
        return f"It is about something that is not settled, which may only be said in these words: {_quoted(own)}"
    fault = code_fault(video, line, mine)
    if fault is not None or line.text in [own_words(claim, video.intent.language) for claim in mine]:
        return fault
    more = await added(step, video, line.text, mine, folder)
    return None if more is None else shortened(f"It says more than its claims do: {more}.", 300)


def own_words_needed(
    text: str, mine: Sequence[BriefClaim], claims: Sequence[BriefClaim], language: str
) -> tuple[str, ...]:
    """The only words in which this may be said. Empty when the text is them, or says nothing that is held back.

    A line cannot get round this by naming another claim, or none.
    """
    if len(mine) == 1 and text == own_words(mine[0], language):
        return ()
    held = [claim for claim in mine if claim.holds_back]
    held = held or [claim for claim in claims if claim.holds_back and speaks_of(text, claim)]
    return tuple(own_words(claim, language) for claim in held)


def code_fault(video: Production, line: ScriptLine, mine: Sequence[ScriptClaim]) -> str | None:
    """What can be found without a model: a number or a name that no claim has, or a source that is not named."""
    month = month_left_out(line.text, mine)
    if month:
        return f"It does not say that this is from {month}."
    # A month that has to be said is nothing that the line made up.
    months = " ".join(claim.said_when for claim in mine if isinstance(claim, BriefClaim))
    # Everything else about this script is right, so whatever is found is about the line.
    alone = ScriptGiven(
        topic=shortened(f"{months} {video.topic}", 600),
        objective="",
        audience="",
        actions=("Anything",),
        claims=tuple(mine) or (ScriptClaim(claim_id="none", text="Nothing"),),
        seconds=600,
    )
    script = ScriptAnswer(
        headline="",
        lines=(ScriptLine(text=line.text, claims=tuple(range(1, len(mine) + 1)), shot=1),),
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
    given = SameMeaningGiven(line=text, claims=facts[:MOST_CLAIMS])
    try:
        answer = await ask_writer(step, video, "same_meaning", given, SameMeaningAnswer, folder)
    except SaysNo:
        return "it could not be compared with them"
    return None if answer.adds_nothing else answer.added or "something that they do not say"


def _facts(claim: ScriptClaim) -> tuple[str, ...]:
    """A claim with who says it before it, so that the name in a line does not count as something it added. A claim is
    never cut to make room for that: its end can say when it does not hold."""
    when = f"In {claim.said_when}, " if isinstance(claim, BriefClaim) and claim.said_when else ""
    if not claim.said_by and not when:
        return (claim.text,)
    who = f"{claim.said_by} says" if claim.said_by else "it was said"
    whole = f"{when}{who}: {claim.text}"
    return (whole,) if len(whole) <= LONGEST_LINE else (claim.text, f"{when}{who} this.")


# --- The lines of a video


async def check_lines(step: Step, video: Production, claims: Sequence[BriefClaim]) -> None:
    """Hold the video when a line rests on a claim that does not stand, when a person's words say too much, or when a
    chosen take says other words than its line."""
    changes = await step.store.changes(video.production_id)
    numbers = {claim.claim_id: number for number, claim in enumerate(claims, 1)}
    persons, confirmed = persons_lines(changes), confirmed_words(changes)
    takes = {take.take_id: take for take in await step.takes()}
    async with step.scratch() as folder:
        for number, line in enumerate(video.lines, 1):
            if not set(line.claim_ids) <= numbers.keys():
                raise Held(f"Line {number} rests on a claim that is not one of the brief's checked claims.")
            chosen = takes.get(line.chosen or "")
            if chosen is not None and says_other_words(line, chosen):
                raise Held(
                    f"The take that was chosen for line {number} says other words than the line does now. "
                    "Choose another take, or change the line."
                )
            script_line = ScriptLine(text=line.text, claims=tuple(numbers[one] for one in line.claim_ids), shot=1)
            mine = [claims[one - 1] for one in script_line.claims]
            own = own_words_needed(line.text, mine, claims, video.intent.language)
            if line.line_id not in persons:
                if own:
                    raise Held(f"What line {number} tells is not settled any more, so plan the video again.")
                continue
            await step.pulse.doing(f"Checking the changed line {number}.")
            if own and (line.line_id, line.text) not in confirmed:
                raise Held(
                    f"Line {number} is about something that is not settled, which can only be said in these words: "
                    f"{_quoted(own)} Take them, or confirm that you answer for your own."
                )
            # Whoever answers for their own words still cannot bring in a number or a name, or leave out the source.
            fault = code_fault(video, script_line, mine) if own else await line_fault(
                step, video, script_line, claims, folder
            )
            if fault is not None:
                raise Held(f"Line {number} cannot be said as it was changed. {fault}")


def _quoted(texts: Iterable[str]) -> str:
    return " ".join(f"“{text}”" for text in texts)


def persons_lines(changes: Iterable[ChangeRecord]) -> frozenset[str]:
    """The lines whose words, or what they rest on, a person set."""
    return frozenset(
        record.change.line_id
        for record in changes
        if isinstance(record.change, SetLine)
        and (record.change.text is not None or record.change.claim_ids is not None)
    )


def confirmed_words(changes: Iterable[ChangeRecord]) -> frozenset[tuple[str, str]]:
    """The lines with the words that a person answers for."""
    return frozenset(
        (record.change.line_id, record.change.text) for record in changes if isinstance(record.change, ConfirmWords)
    )
