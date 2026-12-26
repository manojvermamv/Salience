"""The lines of a video: which may still be said as they are, and what each has to say of its source and month."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, NamedTuple

from salience.intelligence.claims import WhyNot, why_not_said
from salience.studio.bench import Held, Step
from salience.studio.claims import as_told
from salience.studio.jobs import part_name
from salience.studio.objections import (
    AS_IT_IS,
    UNCHECKED,
    Fault,
    all_faults,
    beside_fault,
    is_covered,
    is_own_words,
    more_than_claims,
    notes_on,
    objects_to,
    of_line,
    own_words_needed,
)
from salience.studio.own_words import (
    LONGEST_LINE,
    BriefClaim,
    fronted,
    is_told_as_disputed,
    month_left_out,
    own_words,
    source_left_out,
    told_together,
    without_front,
)
from salience.studio.production import (
    ChangeRecord,
    ConfirmWords,
    Line,
    Production,
    SetLine,
    line_part,
    post_id,
    posts_of,
    says_other_words,
)

_NOBODY_KNOWN: Mapping[str, str] = MappingProxyType({})



def _change(video: Production) -> str:
    again = "is made again" if video.text is None else "is checked again"
    return f"Otherwise change the line with “content base video change”, and the {video.called} {again}."


# --- The lines of a video


async def check_lines(step: Step, video: Production, claims: Sequence[BriefClaim]) -> None:
    """Hold the video when a line rests on a claim that does not stand, when a person's words say what no claim does
    and nobody answers for them, or when a chosen take says other words than its line. A story tells no facts."""
    if video.is_story:
        return
    changes = await step.store.changes(video.production_id)
    persons, confirmed = persons_lines(changes), confirmed_words(changes)
    stored = await step.bench.claims.under(video)
    # What is only disputed or not checked is gone from the brief, and a person can still answer for words about it.
    left = [
        as_told(claim_id, claim, video.intent.language)
        for claim_id, claim in stored.items()
        if claim_id not in {one.claim_id for one in claims} and claim["verification_status"] != "rejected"
    ]
    doubted = {
        one.number: one.says
        for one in doubts(video, changes, stored, a_person_decides=step.a_person_decides)
        if one.why != "missing"
    }
    known = [*claims, *left]
    before, language = claims_before(video, {claim.claim_id: claim for claim in known}), video.intent.language
    takes = {take.take_id: take for take in await step.takes()}
    told: list[str] = []  # everything, so that a person hears of it once
    async with step.scratch() as folder:
        for number, line in enumerate(video.lines, 1):
            chosen = takes.get(line.chosen or "")
            if chosen is not None and says_other_words(line, chosen):
                told.append(
                    f"The take that was chosen for line {number} says other words than the line does now. "
                    "Choose another take, or change the line."
                )
            after = before[line.line_id]
            if number in doubted:
                told.append(doubted[number])
                continue
            if line.line_id in persons:
                if says := await _against_a_persons(step, video, number, known, after, confirmed, folder):
                    told.append(says)
                continue
            mine = of_line(line, known)
            if len(mine) < len(line.claim_ids):
                told.append(_missing(number))
                continue
            if own_words_needed(line.text, mine, claims, language, after):
                told.append(f"What line {number} tells is not settled any more, so plan the {video.called} again.")
            elif _leaves_out(line.text, mine, language, after) or beside_fault(
                line.text, mine, claims, language, after
            ):
                told.append(f"What line {number} tells cannot be said like that any more, so plan the {video.called} again.")
    if video.text is not None:
        told += _told_by_half(video, claims)
    if told:
        raise Held(" ".join(told))


def can_stand(video: Production, post: Sequence[Line], claims: Sequence[BriefClaim]) -> bool:
    """Whether a post that was just written passes what `check_lines` asks of it, so that nobody is told of a text that its
    own writer got wrong. `claims` are all of the brief, also those that the writer was not given."""
    language = video.intent.language
    alone = video.model_copy(update={"lines": tuple(line.model_copy(update={"shot_id": post_id(1)}) for line in post)})
    return not _told_by_half(alone, claims) and not any(
        own_words_needed(line.text, mine, claims, language)
        or _leaves_out(line.text, mine, language, ())
        or beside_fault(line.text, mine, claims, language, ())
        for line in post
        for mine in [of_line(line, claims)]
    )


def _told_by_half(video: Production, claims: Sequence[BriefClaim]) -> list[str]:
    """The posts that tell something without what is said against it, or that alone. Each can be read without the others."""
    texts, found = {claim.claim_id: claim.text for claim in claims}, []
    for number, post in enumerate(posts_of(video), 1):
        ids = {claim_id for line in post for claim_id in line.claim_ids}
        for group in told_together(claims):
            left = [f"“{texts[one]}”" for one in group if one not in ids]
            if left and len(left) < len(group):
                here = " ".join(f"“{texts[one]}”" for one in group if one in ids)
                found.append(
                    f"Post {number} tells {here} without what belongs to it: {' '.join(left)} Change its lines so that it "
                    "tells both or neither."
                )
    return found


def _missing(number: int) -> str:
    return f"Line {number} rests on a claim that is not one of the brief's checked claims."


class Doubt(NamedTuple):
    """A line that may not be said any more, because of what became of a claim that it rests on."""

    number: int
    why: WhyNot | Literal["missing"]
    claim: str  # its text
    says: str  # what is wrong, and what a person can do about it


def doubts(
    video: Production,
    changes: Iterable[ChangeRecord],
    stored: Mapping[str, Mapping[str, Any]],
    *,
    a_person_decides: bool,
    who: Mapping[str, str] = _NOBODY_KNOWN,
) -> tuple[Doubt, ...]:
    """The lines of a video that may not be said any more, as the claims are that they rest on now.

    Asked before the lines are spoken, when the finished video is checked, and before each post. `who` says who turned a
    claim down. A person can answer for words about a claim that is disputed or not checked, when they were told so, and
    never for one that a person turned down.
    """
    language, confirmed = video.intent.language, confirmed_words(changes)
    known = {claim_id: as_told(claim_id, claim, language) for claim_id, claim in stored.items()}
    before, found = claims_before(video, known), list[Doubt]()
    for number, line in enumerate(video.lines, 1):
        is_told = is_told_as_disputed(line.text, language)
        whys = {
            claim_id: why_not_said(
                stored[claim_id]["verification_status"], stored[claim_id].get("provenance"), told_as_disputed=is_told
            )
            for claim_id in line.claim_ids
            if claim_id in stored
        }
        down = next((claim_id for claim_id, why in whys.items() if why == "turned_down"), None)
        if down is not None:
            claim = known[down].text
            says = f"Line {number} says “{claim.rstrip('.')}”. {who.get(down, 'A person')} turned this down, and that is final. {_change(video).replace('Otherwise change', 'Change')}"
            found.append(Doubt(number, "turned_down", claim, says))
            continue
        if len(whys) < len(line.claim_ids):
            found.append(Doubt(number, "missing", "", _missing(number)))
            continue
        doubtful = {claim_id: why for claim_id, why in whys.items() if why is not None}
        if not doubtful:
            continue
        claims = tuple(known.values())
        faults = all_faults(video, line, claims, before[line.line_id])
        if "unchecked" in doubtful.values():
            faults = [Fault(UNCHECKED, UNCHECKED), *faults]
        shown = confirmed.get((line.line_id, line.text))
        if shown is not None and a_person_decides and is_covered(line, claims, faults, shown):
            continue
        first, why = next(iter(doubtful.items()))
        says = objects_to(number, [fault.says for fault in faults], line, claims, a_person_decides, AS_IT_IS)
        found.append(Doubt(number, why, known[first].text, f"{says} {_change(video)}"))
    return tuple(found)


async def _against_a_persons(
    step: Step,
    video: Production,
    number: int,
    claims: Sequence[BriefClaim],
    after: Sequence[BriefClaim],
    confirmed: Mapping[tuple[str, str], str],
    folder: Path,
) -> str | None:
    """All that is wrong with a person's words, unless they answer for them knowing it."""
    line = video.lines[number - 1]
    await step.pulse.doing(f"Checking the changed line {number}.")
    shown = confirmed.get((line.line_id, line.text))
    faults = all_faults(video, line, claims, after)
    if shown is not None and step.a_person_decides and is_covered(line, claims, faults, shown):
        return None
    more = await more_than_claims(step, video, line, claims, after, folder)
    says = [*(fault.says for fault in faults), *([more] if more else [])]
    return objects_to(number, says, line, claims, step.a_person_decides) if says else None


def answered_for(
    video: Production, claims: Sequence[BriefClaim], changes: Iterable[ChangeRecord]
) -> dict[str, tuple[str, ...]]:
    """For each line that is said because a person answers for it, sentences that tell so, with all that is said
    against it: what code finds now, and what the writer found when they were asked."""
    confirmed = confirmed_words(changes)
    before, told = claims_before(video, {claim.claim_id: claim for claim in claims}), {}
    for number, line in enumerate(video.lines, 1):
        shown = confirmed.get((line.line_id, line.text))
        if shown is not None:
            told[line.line_id] = notes_on(number, line, all_faults(video, line, claims, before[line.line_id]), shown)
    return told


# --- What the lines before have said


def claims_before(video: Production, claims: Mapping[str, BriefClaim]) -> dict[str, tuple[BriefClaim, ...]]:
    """For each line the claims of the one that is spoken right before it. One that leaves out its source or its month,
    as a person's may, has said neither to the next one."""
    if video.text is not None:
        return {line.line_id: () for line in video.lines}  # each post can be shared alone, so each says all of it
    before: dict[str, tuple[BriefClaim, ...]] = {}
    said: tuple[BriefClaim, ...] = ()
    for line in _as_spoken(video):
        before[line.line_id] = said
        said = _said_by(line, claims, said, video.intent.language)
    return before


def _as_spoken(video: Production) -> list[Line]:
    """Lines are spoken shot by shot. Those of a text are read in their order."""
    if video.text is not None:
        return list(video.lines)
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
        after = _said_by(line, claims, after, language) if video.text is None else ()
    return tuple(now[line.line_id] for line in video.lines)


def _with_names_to_say(text: str, mine: Sequence[BriefClaim]) -> str:
    """The text with each source's name that can be said, where it stands by its address. A name that holds the address,
    as "the website example.com" does, is left as it is where it stands already."""
    for claim in mine:
        if claim.said_at and claim.said_at not in claim.text:
            parts = text.split(claim.said_by) if claim.said_at in claim.said_by else [text]
            text = claim.said_by.join(part.replace(claim.said_at, claim.said_by) for part in parts)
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


def persons_lines(changes: Iterable[ChangeRecord]) -> frozenset[str]:
    """The lines whose words, or what they rest on, a person set or answers for."""
    return frozenset(
        record.change.line_id
        for record in changes
        if isinstance(record.change, ConfirmWords)
        or isinstance(record.change, SetLine)
        and (record.change.text is not None or record.change.claim_ids is not None)
    )


def confirmed_words(changes: Iterable[ChangeRecord]) -> dict[tuple[str, str], str]:
    """The lines with the words that a person answers for, and what they had been told against them."""
    return {
        (one.change.line_id, one.change.text): one.change.objection
        for one in changes
        if isinstance(one.change, ConfirmWords)
    }
