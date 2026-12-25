"""A script's lines with who says it, and from when it is, in front of the writer's words."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from salience.studio.own_words import (
    LONGEST_LINE,
    BriefClaim,
    fronted,
    have_one_front,
    names_the_source,
    own_words,
    told_beside,
    told_together,
    without_front,
)
from salience.studio.writing import ScriptLine


def with_fronts(
    lines: Sequence[ScriptLine], claims: Sequence[BriefClaim], language: str
) -> tuple[ScriptLine, ...]:
    """The lines, each with who says it and from when it is in front. In the place of one that cannot be told like that
    there is one for each of its claims, in the claim's own words."""
    lines = _on_what_they_say(lines, claims)
    texts = [_text_with_front(line, claims, language) for line in lines]
    free = [line for line, text in zip(lines, texts, strict=True) if text is not None]
    told: list[ScriptLine] = []
    for line, text in zip(lines, texts, strict=True):
        if text is None:
            told += each_in_its_own(line, claims, language, (*free, *told))
        else:
            told.append(line.model_copy(update={"text": text}))
    return tuple(told)


def _on_what_they_say(lines: Sequence[ScriptLine], claims: Sequence[BriefClaim]) -> list[ScriptLine]:
    """The lines, where one that names no claim and says one rests on that. It is left out when another line tells that
    claim already."""
    numbers = {claim.claim_id: number for number, claim in enumerate(claims, 1)}
    known = {number for line in lines for number in line.claims}
    found = []
    for line in lines:
        said = told_beside(line.text, (), claims) if not line.claims else None
        # What is held back may only be said in its own words, and a line about it is refused as a whole.
        if said is not None and not said.holds_back:
            number = numbers[said.claim_id]
            if number in known:
                continue
            known.add(number)
            line = line.model_copy(update={"claims": (number,)})
        found.append(line)
    return found


def _text_with_front(line: ScriptLine, claims: Sequence[BriefClaim], language: str) -> str | None:
    """None when a claim holds something back, when the claims need different fronts or one is said against another, when the writer
    named the source itself after all, when it says what another claim says too, or when there is no room for the front."""
    if not line.claims or not all(1 <= number <= len(claims) for number in line.claims):
        return line.text  # the check of the line says what is wrong with it
    mine = [claims[number - 1] for number in line.claims]
    if any(claim.holds_back or names_the_source(line.text, claim) for claim in mine) or not have_one_front(mine):
        return None
    if any(len(set(line.claims) & group) > 1 for group in _together(claims)):
        return None  # what is said and what is said against it: nothing else would show that one of them was left out
    if told_beside(line.text, mine, claims) is not None:
        return None
    text = fronted(line.text, mine[0], language) if line.text.strip() else line.text
    return text if len(text) <= LONGEST_LINE else None


def _together(claims: Sequence[BriefClaim]) -> list[set[int]]:
    """The numbers of the claims that are only fair together."""
    numbers = {claim.claim_id: number for number, claim in enumerate(claims, 1)}
    return [{numbers[one] for one in group} for group in told_together(claims)]


def each_in_its_own(
    line: ScriptLine, claims: Sequence[BriefClaim], language: str, others: Iterable[ScriptLine] = ()
) -> list[ScriptLine]:
    """In the place of a line, one for each of its claims that no other line tells. One that is too long for a line is
    not told."""
    known = {number for other in others for number in other.claims}
    left = [one for one in dict.fromkeys(line.claims) if one not in known and 1 <= one <= len(claims)]
    texts = {number: own_words(claims[number - 1], language) for number in left}
    return [
        ScriptLine(text=text, claims=(number,), shot=line.shot)
        for number, text in texts.items()
        if len(text) <= LONGEST_LINE
    ]


def without_months_said_twice(
    lines: Sequence[ScriptLine], claims: Sequence[BriefClaim], language: str
) -> tuple[ScriptLine, ...]:
    """The lines, where one leaves the month out when the line before has just said it."""
    told: list[ScriptLine] = []
    after: list[BriefClaim] = []
    for line in lines:
        mine = [claims[number - 1] for number in line.claims]
        rest = without_front(line.text, mine, language)
        if rest is not None:
            line = line.model_copy(update={"text": fronted(rest, mine[0], language, after)})
        told.append(line)
        after = mine
    return tuple(told)
