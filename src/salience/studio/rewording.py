"""A line that the voice says and the ear does not hear rightly, said in other words before anybody is asked."""

from __future__ import annotations

from collections.abc import AsyncIterator, Collection, Mapping
from pathlib import Path

from salience.studio.bench import Step
from salience.studio.figures import in_the_other_form
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.line_checks import claims_before
from salience.studio.objections import line_fault
from salience.studio.own_words import LONGEST_LINE, BriefClaim, in_english, with_its_source_first, without_front
from salience.studio.production import Line, Production, line_part, says_other_words
from salience.studio.voices import NotHeard, said_otherwise, speak_line
from salience.studio.writing import ScriptLine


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
    """The same in another form, each checked as any line is: its dates the other way round, then its source in a
    sentence of its own. No part of what a claim says is ever moved or left out, since that can make it say something
    else, and nobody may be there to notice."""
    mine = [claims[one] for one in line.claim_ids]
    after, language = claims_before(video, claims)[line.line_id], video.intent.language
    if any(claim.holds_back for claim in mine) or not in_english(language):
        return
    rest = without_front(line.text, mine, language) if mine else None
    whole = line.text if rest is None else rest
    # A front can have made the first letter small.
    said = whole if line.text.endswith(whole) else whole[:1].lower() + whole[1:]
    front = line.text.removesuffix(said) if line.text.endswith(said) else ""
    texts = [front + in_the_other_form(line.text.removeprefix(front))]
    if rest is not None and front:
        texts.append(with_its_source_first(rest, mine[0], language, after) or line.text)
    numbers = {claim_id: number for number, claim_id in enumerate(claims, 1)}
    for text in texts:
        if text == line.text or len(text) > LONGEST_LINE:
            continue
        checked = ScriptLine(text=text, claims=tuple(numbers[one] for one in line.claim_ids), shot=1)
        if await line_fault(step, video, checked, tuple(claims.values()), folder, after) is None:
            yield text
