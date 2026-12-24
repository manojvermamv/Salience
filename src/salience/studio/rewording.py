"""A line that the voice says and the ear does not hear rightly, said in other words before anybody is asked."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from pathlib import Path

from salience.studio.bench import Step
from salience.studio.figures import dates, in_the_other_form
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.line_checks import claims_before, line_fault
from salience.studio.own_words import LONGEST_LINE, BriefClaim, fronted, own_words, without_front
from salience.studio.production import Line, Production, line_part, says_other_words
from salience.studio.script import shorter
from salience.studio.voices import NotHeard, said_otherwise, speak_line
from salience.studio.writing import ScriptLine

_A_FIFTH_LESS = 0.8
# With one of these a date can belong to a part of the sentence only, and must stay with it.
_HAS_PARTS = re.compile(
    r"[,;:]|\b(?:that|which|who|whom|whose|where|when|while|after|before|because|since|until|and|or|but|if|as|than"
    r"|not|never|no|by|from|to be)\b",
    re.IGNORECASE,
)


async def spoken_somehow(
    step: Step, video: Production, number: int, claims: Mapping[str, BriefClaim], fixed: Collection[str]
) -> Production:
    """Speak a line, in other words where the first ones are not heard rightly. The video comes back with the words
    that were. Those in `fixed` are a person's, and stay as they are."""
    line = video.lines[number - 1]
    try:
        await speak_line(step, video, number)
        return video
    except NotHeard as error:
        if line.line_id in fixed:
            raise
        first = error
    misheard = [
        take for take in await step.takes() if take.part == line_part(line.line_id) and said_otherwise(take)
    ]
    count, now = 1, video
    async with step.scratch() as folder:
        async for text in _wordings(step, video, line, claims, folder):
            new = line.model_copy(update={"text": text})
            count += 1
            # Asked before and not heard then either, by a step that was held.
            if sum(not says_other_words(new, take) for take in misheard) >= 2:
                continue
            lines = tuple(new if one.line_id == line.line_id else one for one in video.lines)
            now = await step.save(now.model_copy(update={"lines": lines}))
            try:
                await speak_line(step, now, number)
                return now
            except NotHeard:
                continue
    if now.lines != video.lines:
        await step.save(now.model_copy(update={"lines": video.lines}))
    if count == 1:
        raise first
    says = f"Line {number} was not heard as it is written, in {count} wordings. {first.reason}"
    raise NotHeard(cut_to_a_sentence(says), first.reason)


async def _wordings(
    step: Step, video: Production, line: Line, claims: Mapping[str, BriefClaim], folder: Path
) -> AsyncIterator[str]:
    """Other words for the same, each checked as any line is: the date in its other form, then in front, then the
    claim's own words, and last fewer words."""
    mine = [claims[one] for one in line.claim_ids]
    after, language = claims_before(video, claims)[line.line_id], video.intent.language
    numbers = {claim_id: number for number, claim_id in enumerate(claims, 1)}
    holds_back = any(claim.holds_back for claim in mine)
    texts = [] if holds_back else _with_the_date_elsewhere(line.text, mine, language, after)
    if len(mine) == 1:
        texts.append(own_words(mine[0], language, after))
    tried = {line.text}
    for text in texts:
        if text in tried or len(text) > LONGEST_LINE:
            continue
        tried.add(text)
        checked = ScriptLine(text=text, claims=tuple(numbers[one] for one in line.claim_ids), shot=1)
        if await line_fault(step, video, checked, tuple(claims.values()), folder, after) is None:
            yield text
    fewer = await shorter(step, video, line, claims, int(len(line.text) * _A_FIFTH_LESS), folder)
    if fewer is not None and fewer not in tried:
        yield fewer


def _with_the_date_elsewhere(
    text: str, mine: Sequence[BriefClaim], language: str, after: Sequence[BriefClaim]
) -> list[str]:
    """The line with its date in the other form, and with it at the beginning. Only English has two forms here."""
    if re.split(r"[-_]", language)[0].casefold() != "en":
        return []
    rest = without_front(text, mine, language) if mine else text
    front = text.removesuffix(rest) if rest is not None else ""
    rest = text if rest is None else rest
    if not text.endswith(rest):  # the front made its first letter small
        rest = rest[:1].lower() + rest[1:]
        front = text.removesuffix(rest)
    whole = [date for date in dates(rest) if date.is_whole]
    if not whole:
        return []
    found = [front + in_the_other_form(rest)]
    date = whole[0]
    before, behind = rest[: date.start], rest[date.end :]
    if len(whole) == 1 and before.endswith(" on ") and before.strip() and not _HAS_PARTS.search(before + behind):
        written = in_the_other_form(rest[date.start : date.end], always="December 3")
        told = f"{before.removesuffix(' on ')}{behind}"
        if re.match(r"(?:The|An?|It|Its|This|These|They|Their)\b", told):
            told = told[0].lower() + told[1:]
        moved = f"On {written}, {told}"
        found.append(fronted(moved, mine[0], language, after) if front and mine else moved)
    return found
