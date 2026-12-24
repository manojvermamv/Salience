"""Re-issue a research run's brief with its claims as they stand after the evidence gate.

A research run persists the opportunity, the selected package, the strategy version and a
first brief written while its claims were still unchecked. Since then only the claims' statuses
have changed, so the checked brief is the same assembly with each claim's current status:
verified claims become required; rejected, contradicted or unchecked claims become prohibited. So does one that no
person kept and that a later cycle could not fully compare (`why_not_said`).
Nothing is fetched again.

Inputs are taken so the checked brief's content matches the first brief's except for the
claim-derived fields (`required_claims`, `supported_claims`, `prohibited_claims`, `claim_review_queue`):

- topic, `source_references` (the signal ids) and the strategic package content come from the
  first brief's content, which holds exactly what the research run used;
- the package's diversity fingerprint comes from the package row (it is the row's unique key, so
  it equals what the research run used);
- the opportunity fingerprint is derived the way the research run's brief step derives it;
- explanation and risks are the research run's brief step's constants;
- `video_intent` and `research_plan` come from the first brief's content.

A run on judged sources from before briefs were about the goal's own topic has a source's headline as its topic. In the
checked brief the researched topic, or else the program's niche, stands in its place, also in the package.

The assembler keys a brief by its verified claim ids and the insert is idempotent, so a re-run
returns the same brief, and an unchanged verified set returns the research run's own brief.

A person may turn a claim down between the status read and the insert. So once the brief is
recorded, the statuses of the claims it requires are read again; if one is no longer verified,
the brief is assembled and recorded once more with the statuses as they are then, and that
brief is the one returned.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from salience.intelligence.briefs import ContentBriefAssembler
from salience.intelligence.claims import why_not_said
from salience.intelligence.contracts import ClaimInput, ContentBriefInput, OpportunityInput, PackageInput
from salience.intelligence.packages import about_the_goal
from salience.intelligence.repository import IntelligenceRepository
from salience.intelligence.video_intent import VideoIntent
from salience.told import ForAPerson

# What the research run's brief step states for the opportunity it selected.
OPPORTUNITY_EXPLANATION = "Selected from the deterministic source-grounded opportunity ranking."
OPPORTUNITY_RISKS = ("untrusted_external_support",)

# Plain lower-case reasons: the base shows them after "The brief step could not start:".
BRIEF_NOT_FOUND = "the research run's brief was not found"
BRIEF_INCOMPLETE = "the research run's brief is incomplete"
VIDEO_INTENT_UNREADABLE = "the research run's video intent could not be read"
NO_PROGRAM = "the research run has no program"
OPPORTUNITY_NOT_FOUND = "the research run's opportunity was not found in its program"
PACKAGE_NOT_FOUND = "the research run's package was not found in its program"
CLAIM_NOT_FOUND = "a claim of the research run was not found in its program"


class CheckedBriefUnavailable(ForAPerson, ValueError):
    """The research run's records cannot give a checked brief."""


async def issue_checked_brief(
    repository: IntelligenceRepository,
    *,
    research_brief_id: str,
    claim_ids: Sequence[str],
    sources_were_judged: bool = False,
) -> str:
    """Record the research run's brief again with its claims' current statuses; return its id.

    A brief already recorded with the same verified claims is returned as it is, not rewritten: creative work
    may already have used it, so a recorded brief never changes and only its required claims are kept current.
    """
    research = await _research_brief(repository, research_brief_id, sources_were_judged)
    brief_id, required = await _record(repository, research, claim_ids)
    if await _still_verified(repository, research, required):
        return brief_id
    # A required claim lost its verified status (a person turned it down) after the statuses were read, so the
    # brief just recorded may require it. That brief is never returned: one with the statuses read now is.
    brief_id, _ = await _record(repository, research, claim_ids)
    return brief_id


@dataclass(frozen=True)
class _ResearchBrief:
    """What the research run's first brief was assembled from, except its claims."""

    workspace_id: str
    program_id: str
    opportunity_id: str
    package_id: str
    strategy_version_id: str | None
    trace_id: str
    opportunity: OpportunityInput
    package: PackageInput
    video_intent: VideoIntent | None
    research_plan: dict[str, object] | None
    # The topic that took the place of a headline; empty when the first brief had none.
    own_topic: str

    def assemble(self, claims: list[tuple[str, ClaimInput]]) -> ContentBriefInput:
        # The package fields the assembler reads were checked when the first brief was read, so an error here is
        # a code or claim-data problem and is raised as it is.
        brief = ContentBriefAssembler().create(
            program_id=self.program_id,
            opportunity_id=self.opportunity_id,
            opportunity=self.opportunity,
            package_id=self.package_id,
            package=self.package,
            strategy_version_id=self.strategy_version_id,
            claims=claims,
            video_intent=self.video_intent,
            research_plan=self.research_plan,
        )
        if not self.own_topic:
            return brief
        # Under a key of its own, or the recorded brief that has the headline would come back.
        key = hashlib.sha256(json.dumps([brief.brief_key, self.own_topic]).encode()).hexdigest()[:32]
        return replace(brief, brief_key=key)


async def _research_brief(
    repository: IntelligenceRepository, research_brief_id: str, sources_were_judged: bool
) -> _ResearchBrief:
    brief_id = _uuid(research_brief_id, BRIEF_NOT_FOUND)
    first = await repository.content_brief_record(brief_id)
    if first is None:
        raise CheckedBriefUnavailable(BRIEF_NOT_FOUND)
    program_id: str = first["content_program_id"]
    opportunity_id: str = first["opportunity_id"]
    topic, signal_ids, strategic_package = _first_brief_content(first["content"])
    content: dict[str, Any] = first["content"]
    video_intent = _video_intent(content)
    try:
        opportunity = await repository.opportunity_details(
            opportunity_id=opportunity_id, program_id=program_id
        )
    except KeyError:
        raise CheckedBriefUnavailable(OPPORTUNITY_NOT_FOUND) from None
    # The package row is read only for its diversity fingerprint and to check it is this program's; its content
    # is the first brief's `strategic_package`.
    package = await repository.package_details(package_id=first["package_id"], program_id=program_id)
    if package is None:
        raise CheckedBriefUnavailable(PACKAGE_NOT_FOUND)
    own_topic = ""
    if sources_were_judged and topic == opportunity["topic"]:
        plan = content.get("research_plan")
        researched = plan.get("topic") if isinstance(plan, dict) else None
        own_topic = researched if isinstance(researched, str) and researched else opportunity["niche"]
        strategic_package = about_the_goal(strategic_package, headline=topic, topic=own_topic)
        topic = own_topic
    return _ResearchBrief(
        workspace_id=first["workspace_id"],
        program_id=program_id,
        opportunity_id=opportunity_id,
        package_id=first["package_id"],
        strategy_version_id=first["strategy_version_id"],
        # The checked brief stays on the research run's trace.
        trace_id=first["trace_id"],
        opportunity=OpportunityInput(
            fingerprint=_opportunity_fingerprint(opportunity_id),
            topic=topic,
            score=opportunity["score"],
            signal_ids=signal_ids,
            explanation=OPPORTUNITY_EXPLANATION,
            risks=list(OPPORTUNITY_RISKS),
        ),
        package=PackageInput(
            diversity_fingerprint=package["diversity_fingerprint"],
            content=strategic_package,
            status="selected",
        ),
        video_intent=video_intent,
        research_plan=content.get("research_plan"),
        own_topic=own_topic,
    )


async def _record(
    repository: IntelligenceRepository, research: _ResearchBrief, claim_ids: Sequence[str]
) -> tuple[str, list[str]]:
    """Assemble the brief with the claims' statuses read now and record it; its id and its required claim ids."""
    claims = await _current_claims(repository, research.workspace_id, research.program_id, claim_ids)
    brief = research.assemble(claims)
    brief_id = await repository.record_content_brief(
        workspace_id=research.workspace_id,
        program_id=research.program_id,
        brief=brief,
        trace_id=research.trace_id,
    )
    return brief_id, brief.claim_ids


async def _still_verified(repository: IntelligenceRepository, research: _ResearchBrief, required: list[str]) -> bool:
    """Whether every claim the recorded brief requires is still verified."""
    if not required:
        return True
    rows = await repository.claims_by_ids(
        workspace_id=research.workspace_id, program_id=research.program_id, claim_ids=required
    )
    stand = {row["id"] for row in rows if why_not_said(row["verification_status"], row["provenance"]) is None}
    return stand.issuperset(required)


def _status_now(row: Mapping[str, Any]) -> str:
    """A brief is made from the verified claims, so one that may not be said any more is not called so."""
    status: str = row["verification_status"]
    may_be_said = why_not_said(status, row["provenance"]) is None
    return status if may_be_said or status != "verified" else "unverified"


async def _current_claims(
    repository: IntelligenceRepository, workspace_id: str, program_id: str, claim_ids: Sequence[str]
) -> list[tuple[str, ClaimInput]]:
    """The listed claims, in the research run's proposal order, with their current status."""
    ids = [_uuid(claim_id, CLAIM_NOT_FOUND) for claim_id in claim_ids]
    rows = {
        row["id"]: row
        for row in await repository.claims_by_ids(
            workspace_id=workspace_id, program_id=program_id, claim_ids=ids
        )
    }
    if any(claim_id not in rows for claim_id in ids):
        # A claim id from another program (or none at all) is never pulled into this brief.
        raise CheckedBriefUnavailable(CLAIM_NOT_FOUND)
    return [
        (
            claim_id,
            ClaimInput(
                fingerprint=rows[claim_id]["fingerprint"],
                text=rows[claim_id]["text"],
                verification_status=_status_now(rows[claim_id]),
                confidence=rows[claim_id]["confidence"],
                provenance=rows[claim_id]["provenance"],
            ),
        )
        for claim_id in ids
    ]


# The strategic-package fields the brief assembler reads: text fields it copies, and the package's risk notes.
PACKAGE_TEXT_FIELDS = ("target_audience", "audience_problem_or_desire", "promise", "format", "opening_visual_concept")


def _first_brief_content(content: object) -> tuple[str, list[str], dict[str, Any]]:
    """The first brief's topic, signal ids and strategic package; refused plainly when one is missing or a
    package field the brief is assembled from is missing or of the wrong kind."""
    if not isinstance(content, dict):
        raise CheckedBriefUnavailable(BRIEF_INCOMPLETE)
    topic = content.get("topic")
    signal_ids = content.get("source_references")
    strategic_package = content.get("strategic_package")
    if not isinstance(topic, str) or not isinstance(signal_ids, list) or not isinstance(strategic_package, dict):
        raise CheckedBriefUnavailable(BRIEF_INCOMPLETE)
    if not _complete_package(strategic_package):
        raise CheckedBriefUnavailable(BRIEF_INCOMPLETE)
    return topic, list(signal_ids), strategic_package


def _complete_package(package: dict[str, Any]) -> bool:
    """Whether the package has every field the brief assembler reads, each of the kind it reads."""
    risk_notes = package.get("risk_notes")
    return (
        all(isinstance(package.get(field), str) for field in PACKAGE_TEXT_FIELDS)
        and isinstance(risk_notes, list)
        and all(isinstance(note, str) for note in risk_notes)
    )


def _video_intent(content: dict[str, Any]) -> VideoIntent | None:
    """The first brief's video intent, if it has one; refused plainly when it no longer validates."""
    intent = content.get("video_intent")
    if intent is None:
        return None
    try:
        return VideoIntent.model_validate(intent)
    except ValidationError:
        raise CheckedBriefUnavailable(VIDEO_INTENT_UNREADABLE) from None


def _opportunity_fingerprint(opportunity_id: str) -> str:
    """As the research run's brief step derives it: its ranked opportunity carries only an id.

    The assembler does not read this fingerprint; it is kept equal for a faithful reproduction.
    """
    return hashlib.sha256(
        json.dumps({"opportunity_id": opportunity_id}, sort_keys=True).encode()
    ).hexdigest()


def _uuid(value: str, reason: str) -> str:
    try:
        return str(UUID(value))
    except (TypeError, ValueError):
        raise CheckedBriefUnavailable(reason) from None
