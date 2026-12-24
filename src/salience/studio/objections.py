"""What is wrong with a line: whether it says what its claims say, and nothing of what may only be said in a claim's own
words. And what a person is told of it before they answer for their words, and everybody else after that."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import NamedTuple

from salience.studio.bench import SaysNo, Step
from salience.studio.figures import dates_as_in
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
from salience.studio.production import Line, Production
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
    is_said_by,
    without_source_at_end,
)

MOST_CLAIMS = 12  # that a writer takes at once
NOT_IN_THE_BRIEF = "It rests on a claim that is not one of the brief's checked claims."
_UNSETTLED = "It is about something that is not settled"
UNCHECKED = "It rests on a claim that is not checked by now as it has to be."
_MORE = "It says more than its claims do: "


class Fault(NamedTuple):
    """One thing that is wrong with a line."""

    says: str
    key: str  # what a person was told when they were told this; empty when they need not be asked for it again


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
        return NOT_IN_THE_BRIEF
    mine = [claims[number - 1] for number in line.claims]
    own = own_words_needed(line.text, mine, claims, video.intent.language, after)
    if own:
        return _not_settled(own)
    fault = beside_fault(line.text, mine, claims, video.intent.language, after)
    if fault is None:
        fault = next((one.says for one in _code_faults(video, line.text, mine, after)), None)
    if fault is not None or any(is_own_words(line.text, claim, video.intent.language, after) for claim in mine):
        return fault
    return await _more(step, video, line.text, mine, folder)


async def _more(
    step: Step, video: Production, text: str, mine: Sequence[BriefClaim], folder: Path
) -> str | None:
    more = await added(step, video, *_behind_the_front(text, mine, video.intent.language), folder)
    return None if more is None else shortened(f"{_MORE}{more}.", 300)


def _not_settled(own: Iterable[str]) -> str:
    return f"{_UNSETTLED}, which may only be said in these words: {_quoted(own)}"


def beside_fault(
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
    if rest is None and len({claim.said_by for claim in mine}) == 1:
        rest = without_source_at_end(mine[0].said_by, text)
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


def _code_faults(
    video: Production, text: str, mine: Sequence[BriefClaim], after: Sequence[BriefClaim] = ()
) -> list[Fault]:
    """All that can be found without a model: numbers, dates and names that no claim has, and sources and months that
    are not said."""
    language = video.intent.language
    found = []
    for claim in mine:
        source, month = source_left_out(text, [claim]), month_left_out(text, [claim], language, after)
        if source or month:
            says = f"It does not say that this {f'comes from {source}' if source else f'is from {month}'}."
            # Whether a month has to be said depends on the line before, so nobody is asked again for that.
            found.append(Fault(f"{says} Begin it like this: “{fronted('…', claim, language)}”", says if source else ""))
    text, mine = _behind_the_front(text, mine, language)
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
    for wrong in check_script(alone, script, finds_names=capitals_are_names(video)):
        says = wrong.replace("Line 1 ", "It ", 1)
        if not any(says.rstrip(".") in one.says for one in found):  # the source was looked for already
            found.append(Fault(says, says))
    return found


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


def _quoted(texts: Iterable[str]) -> str:
    return " ".join(f"“{text}”" for text in texts)


# --- All that is wrong with a person's words


def of_line(line: Line, claims: Sequence[BriefClaim]) -> list[BriefClaim]:
    known = {claim.claim_id: claim for claim in claims}
    return [known[one] for one in line.claim_ids if one in known]


def all_faults(
    video: Production, line: Line, claims: Sequence[BriefClaim], after: Sequence[BriefClaim]
) -> list[Fault]:
    """Everything that is wrong with a line as far as it can be told without a model."""
    mine, language = of_line(line, claims), video.intent.language
    found = [Fault(NOT_IN_THE_BRIEF, NOT_IN_THE_BRIEF)] if len(mine) < len(line.claim_ids) else []
    if own := own_words_needed(line.text, mine, claims, language, after):
        found.append(Fault(_not_settled(own), _UNSETTLED))
    if beside := beside_fault(line.text, mine, claims, language, after):
        found.append(Fault(beside, beside))
    return [*found, *_code_faults(video, line.text, mine, after)]


async def more_than_claims(
    step: Step,
    video: Production,
    line: Line,
    claims: Sequence[BriefClaim],
    after: Sequence[BriefClaim],
    folder: Path,
) -> str | None:
    """What the writer finds in a line beyond its claims, as a sentence."""
    # A source that the line leaves out is told of already, and the writer would only find its name missing.
    mine = [one if is_said_by(one.said_by, line.text) else bare([one])[0] for one in of_line(line, claims)]
    if any(is_own_words(line.text, claim, video.intent.language, after) for claim in mine):
        return None
    return await _more(step, video, line.text, mine, folder)


def _rests_on(line: Line, claims: Sequence[BriefClaim]) -> list[str]:
    """What a line rests on and what is known of that, a sentence for each claim."""
    if not line.claim_ids:
        return ["It rests on no claim."]
    told = []
    for claim in of_line(line, claims):
        known = [", ".join(filter(None, (claim.said_by, claim.said_when)))]
        known += ["sources disagree about it"] if claim.is_disputed else []
        known += [] if claim.is_compared else ["nobody compared it with other sources"]
        aside = "; ".join(filter(None, known))
        told.append(f"It rests on “{claim.text}”{f' ({aside})' if aside else ''}.")
    return told


CHANGED = "Line {} cannot be said as it was changed."
AS_IT_IS = "Line {} cannot be said any more as it is."
_CONFIRM = " If you answer for these very words, confirm them: “content base video confirm-words VIDEO {}”."
_NOBODY_THERE = " That somebody answers for these words counts only where a person decides, and here nobody does."


def objects_to(
    number: int,
    faults: Iterable[str],
    line: Line,
    claims: Sequence[BriefClaim],
    a_person_decides: bool,
    begin: str = CHANGED,
) -> str:
    """All that is said against a person's line, what it rests on, and what they can do about it."""
    how = _CONFIRM.format(number) if a_person_decides else _NOBODY_THERE
    return f"{begin.format(number)} {' '.join([*faults, *_rests_on(line, claims)])}{how}"


def is_covered(line: Line, claims: Sequence[BriefClaim], faults: Iterable[Fault], shown: str) -> bool:
    """Whether a person who answers for these words was told all that is wrong with them now, and what is known now of
    the claims they rest on. What they were told is in the confirmation."""
    return all(one in shown for one in (*(fault.key for fault in faults), *_rests_on(line, claims)))


_LONGEST_NOTE = 400  # letters, as a check says
_SHORTEST_QUOTE = 40


def notes_on(number: int, line: Line, faults: Iterable[Fault], shown: str) -> tuple[str, ...]:
    """That a person answers for a line, for whoever says yes to the video. What is said against it comes first, and is
    all there, in more than one note where it has to be."""
    against = [_in_short(fault.says) for fault in faults]
    from_the_writer = re.compile(rf"{re.escape(_MORE)}.*?\.?(?= It rests on )")
    against += [_in_short(one) for one in from_the_writer.findall(shown)]
    notes = [f"Line {number} is said because a person answers for it."]
    if against:
        notes[0] += " This is said against it:"
    for one in against:
        if len(notes[-1]) + 1 + len(one) > _LONGEST_NOTE:
            notes.append(f"Also said against line {number}:")
        notes[-1] += f" {one}"
    room = _LONGEST_NOTE - len(notes[0]) - len(" The line: “…”")
    if room >= min(_SHORTEST_QUOTE, len(line.text)):
        text = line.text if len(line.text) <= room else f"{shortened(line.text, room)}…"
        notes[0] += f" The line: “{text}”"
    return tuple(notes)


def _in_short(says: str) -> str:
    """Without the words that would have been right, which nobody needs any more."""
    if says.startswith(_UNSETTLED):
        return f"{_UNSETTLED}."
    return _ended(shortened(says.partition(" Begin it like this: ")[0], 300))


def _ended(text: str) -> str:
    return text if text.endswith((".", "”")) else f"{text}…"
