"""What a person reads of what research came to: why it gave no claims, which were left out, and those to be checked."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from salience.base.claim_sentences import (
    LEFT_OUT_AS_BLAMING,
    LEFT_OUT_AS_PARTLY_COMPARED,
    LEFT_OUT_AS_UNDATED,
    blaming_left_out_sentence,
    is_undated,
    no_claims_sentence,
    partly_compared_left_out_sentence,
    reading_lines,
    sources_say,
    undated_left_out_sentence,
)
from salience.base.payloads import ClaimRecord, ClaimView, DisputedClaim
from salience.base.store import NewEvent
from salience.intelligence.claims import checked_by_person, is_disputed
from salience.intelligence.run_output import (
    ResearchReading,
    ResearchRelevance,
    research_plan_status,
    research_reading,
    research_relevance,
)
from salience.shared.types import Detail
from salience.shared.wording import listed

EVERY_RESEARCH_CLAIM_TURNED_DOWN = "Every claim the research found was turned down."
EVERY_RESEARCH_CLAIM_CONTRADICTED = "Every claim the research found was contradicted by its sources."
EVERY_RESEARCH_CLAIM_TURNED_DOWN_OR_CONTRADICTED = (
    "Every claim the research found was turned down or contradicted by its sources."
)
NO_NEW_CLAIMS_SENTENCE = "Research produced no new claims to check."
RESEARCH_SOURCE_CANNOT_SEARCH_TOPIC = (
    "The research source cannot search for a video's topic, so there was no text to draft claims from."
)
RESEARCH_FOUND_NOTHING = "Research found nothing for this topic, so there were no claims to check."
RESEARCH_FOUND_NO_EXCERPT = (
    "Research found sources, but the one chosen for the video had no short excerpt to draft claims from."
)
# How the workflow refuses video research that found no source.
NO_FINDINGS_REASON = "video_research_no_findings"
# Why research proposed no claims, by the research plan status a video run records. Other runs, which record
# none (None), get NO_NEW_CLAIMS_SENTENCE.
_NO_CLAIMS_SENTENCES: dict[str | None, str] = {
    "topic_only": RESEARCH_SOURCE_CANNOT_SEARCH_TOPIC,
    "no_findings": RESEARCH_FOUND_NOTHING,
    "findings_unreviewed": RESEARCH_FOUND_NO_EXCERPT,
}
# How the workflow refuses research that could use none of its sources, and what to say when the run's record of
# why is missing or cannot be read.
_NO_SOURCE_USED_REASONS = frozenset({"research_none_about_topic", "research_relevance_not_checked"})
NO_SOURCE_USED_UNEXPLAINED = "Research could not use any of its sources, and the record of why could not be read."


@dataclass(frozen=True)
class NoClaims:
    """This cycle's research proposed no claims; `sentence` says why, as far as its run recorded, and `code` as `holds`
    knows it."""

    sentence: str
    code: str | None


def short(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def claim_is_disputed(claim: ClaimRecord) -> bool:
    """Whether a source contradicts the claim. Such a claim is never put to anybody, and never used."""
    return is_disputed(claim["verification_status"], claim.get("label"))


def disputed_view(claim: ClaimRecord) -> DisputedClaim:
    """What a person can read of a claim that sources disagree about."""
    return DisputedClaim(
        text=claim["text"],
        said_by=claim.get("said_by", ""),
        published=claim.get("published"),
        address=claim.get("address", ""),
        contradicted_by=claim.get("contradicted_by", []),
    )


def only_for_a_person(claims: list[ClaimRecord]) -> list[tuple[list[ClaimRecord], str, str]]:
    """The claims that no automated reviewer may keep, by reason: which, the timeline's line, and why for each."""
    blaming = [c for c in claims if c.get("blames")]
    partly = [c for c in claims if c.get("partly_compared") and not c.get("blames")]
    undated = [c for c in claims if is_undated(c) and not c.get("blames") and not c.get("partly_compared")]
    reasons = [
        (blaming, blaming_left_out_sentence(len(blaming)), LEFT_OUT_AS_BLAMING),
        (partly, partly_compared_left_out_sentence(len(partly)), LEFT_OUT_AS_PARTLY_COMPARED),
        (undated, undated_left_out_sentence(len(undated)), LEFT_OUT_AS_UNDATED),
    ]
    return [reason for reason in reasons if reason[0]]


def left_out_detail(claims: list[ClaimRecord], why: str) -> Detail:
    """Which claims were left out and why, each with the articles it was not compared with, if that is known."""
    left_out: list[Detail] = [{"text": short(claim["text"]), "why": why} for claim in claims]
    for one, claim in zip(left_out, claims, strict=True):
        if claim.get("not_compared_with"):
            one["not_compared_with"] = claim["not_compared_with"]
    return {"left_out": left_out}


def claim_view(claim: ClaimRecord, now: datetime) -> ClaimView:
    """A claim as an evidence request lists it, with its real counts, and its proof when it has one."""
    view = ClaimView(
        claim_id=claim["claim_id"],
        text=claim["text"],
        supporting=claim["supporting"],
        contradicting=claim["contradicting"],
    )
    if "label" in claim:
        view.update({
            "label": claim["label"],
            "quote": claim["quote"],
            "said_by": claim["said_by"],
            "published": claim["published"],
            "address": claim["address"],
            "sources_say": sources_say(claim, now),
        })
    if claim.get("not_compared_with"):
        view["not_compared_with"] = claim["not_compared_with"]
    return view


def automated_views(verified: list[ClaimRecord], now: datetime) -> list[ClaimView]:
    """Verified claims that no person checked, shaped as evidence-request claims with real counts."""
    return [
        {**claim_view(c, now), "previously_reviewed_by": c["reviewed_by"]}
        for c in verified
        if not checked_by_person(c["reviewed_by"])
    ]


def reading_events(reading: ResearchReading | None) -> list[NewEvent]:
    """The timeline's lines about what research read and found. The whole record goes in the first one's detail."""
    if reading is None:
        return []
    read, *found = reading_lines(reading)
    detail = {"stage": "research", **reading.model_dump(mode="json")}
    return [NewEvent("articles_read", read, detail), *(NewEvent("claims_found", line) for line in found)]


def research_finished_sentence(relevance: ResearchRelevance | None) -> str:
    """That research finished, with how many of the sources it found it used and why not the others."""
    if relevance is None or relevance.outcome != "kept":
        return "Research finished."
    if relevance.found == 1:
        return "Research finished. The one source it found was about the topic."
    if relevance.about == relevance.found:
        return f"Research finished. All {relevance.found} sources it found were about the topic."
    return (
        f"Research finished. It used {relevance.about} of the {relevance.found} sources it found: "
        f"{_why_not_used(relevance)}."
    )


def _no_source_used_sentence(relevance: ResearchRelevance | None) -> str | None:
    """Why research used none of the sources it found; None when it used one, or has no record of them."""
    if relevance is None or relevance.outcome == "kept":
        return None
    found, one = relevance.found, relevance.found == 1
    if relevance.outcome == "none_about_topic":
        if one:
            return "Research found one source but could not use it: it was about something else."
        return f"Research found {found} sources but could use none of them: {_why_not_used(relevance)}."
    if relevance.outcome == "undecided":
        if one:
            return "Research found one source but could not tell whether it was about the topic, so it was not used."
        unread = f" {_were(relevance.not_considered)} not looked at." if relevance.not_considered else ""
        return (
            f"Research found {found} sources but could not tell whether any was about the topic, "
            f"so it used none of them.{unread}"
        )
    if relevance.outcome == "no_judge":
        if one:
            return (
                "Research found one source, but no program is set to check that it is about the topic, "
                "so it was not used."
            )
        return (
            f"Research found {found} sources, but no program is set to check that they are about the topic, "
            "so it used none of them."
        )
    if relevance.outcome == "check_unavailable":
        if one:
            return "Research found one source, but the check that it is about the topic failed, so it was not used."
        return (
            f"Research found {found} sources, but the check that they are about the topic failed, "
            "so it used none of them."
        )
    if one:
        return "Research found one source, but it had no text to check, so it was not used."
    return f"Research found {found} sources, but none had text to check, so it used none of them."


def _why_not_used(relevance: ResearchRelevance) -> str:
    """The reasons sources were not used, with how many each: "13 were about something else and 2 could not ..."."""
    reasons = []
    if relevance.not_about:
        reasons.append(f"{_were(relevance.not_about)} about something else")
    if relevance.unchecked:
        reasons.append(f"{relevance.unchecked} could not be checked")
    if relevance.not_considered:
        reasons.append(f"{_were(relevance.not_considered)} not looked at")
    return listed(reasons)


def _were(count: int) -> str:
    return f"{count} was" if count == 1 else f"{count} were"


def no_source_refusal_sentence(output: Mapping[str, object], relevance: ResearchRelevance | None) -> str | None:
    """What a refused research run's lack of a source means; None when it was refused for another reason."""
    reason = output.get("denial_reason")
    unused = _no_source_used_sentence(relevance)
    if unused is not None:
        return unused
    if reason in _NO_SOURCE_USED_REASONS:
        return NO_SOURCE_USED_UNEXPLAINED
    if reason == NO_FINDINGS_REASON and research_plan_status(output) == "no_findings":
        return RESEARCH_FOUND_NOTHING
    return None


def no_claims(output: Mapping[str, object]) -> NoClaims:
    """Why the research run proposed no claims: it used no source it found, what it read gave none, or what its
    research plan status says."""
    relevance, reading = research_relevance(output), research_reading(output)
    unused = _no_source_used_sentence(relevance)
    if unused is not None and relevance is not None:
        return NoClaims(unused, relevance.outcome)
    unread = no_claims_sentence(reading) if reading is not None else None
    if unread is not None and reading is not None:
        # Where the judge failed, nobody knows whether there was something.
        return NoClaims(unread, "claims_not_searched" if reading.not_judged else "no_claims")
    status = research_plan_status(output)
    return NoClaims(
        _NO_CLAIMS_SENTENCES.get(status, NO_NEW_CLAIMS_SENTENCE), status if status in _NO_CLAIMS_SENTENCES else "no_claims"
    )


def none_usable(found: list[ClaimRecord]) -> tuple[str, str]:
    """Why none of the research run's claims (none unchecked or verified) can be checked or used: a code of `holds`, and
    a sentence."""
    statuses = {"contradicted" if claim_is_disputed(c) else c["verification_status"] for c in found}
    if "contradicted" not in statuses:
        return "claims_turned_down", EVERY_RESEARCH_CLAIM_TURNED_DOWN
    if "rejected" not in statuses:
        return "claims_contradicted", EVERY_RESEARCH_CLAIM_CONTRADICTED
    return "claims_turned_down_or_contradicted", EVERY_RESEARCH_CLAIM_TURNED_DOWN_OR_CONTRADICTED


def person_evidence_summary(pending: int, automated: int) -> str:
    if not automated:
        return f"Check the {pending} claims research found before a brief is written."
    if not pending:
        return f"Check the {automated} claims an automated reviewer approved earlier."
    return (
        f"Check the {pending + automated} claims research found, including {automated} "
        "an automated reviewer approved earlier."
    )
