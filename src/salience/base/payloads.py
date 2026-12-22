"""Shared payload types for the base contract.

These describe JSON the base stores (a cycle's `data`, an approval's subject), so the keys one module
writes and another reads are checked statically. They change no stored shape.
"""

from typing import Any, Literal, NotRequired, TypedDict, final

JobKey = Literal["research_job_id", "creative_job_id", "publication_job_id"]
HaltableStage = Literal["creative", "publication"]


class ClaimView(TypedDict):
    """A claim awaiting review, with its evidence counts."""

    claim_id: str
    text: str
    supporting: int
    contradicting: int
    previously_reviewed_by: NotRequired[str | None]


class VerifiedClaim(TypedDict):
    """A verified claim and who reviewed it, if known."""

    claim_id: str
    text: str
    reviewed_by: str | None


class ClaimRecord(TypedDict):
    """A claim as stored now: its status ("unverified", "verified", "rejected" or "contradicted"), who verified
    it when it is verified (None otherwise, and when the research step verified it), and its real evidence
    counts."""

    claim_id: str
    text: str
    verification_status: str
    reviewed_by: str | None
    supporting: int
    contradicting: int


class CycleData(TypedDict, total=False):
    """What a cycle remembers between steps: the cycle's stored `data`. Every key may be missing.

    Cycles saved before the brief was written from the checked claims may also hold `brief_job_id`; nothing reads it.
    """

    attempts: dict[str, int]  # resumes used, per stage
    research_job_id: str
    creative_job_id: str
    publication_job_id: str
    stage_started_at: str  # ISO time the current stage's run started
    held_reason: str  # the sentence the cycle was held with
    halt_requested_at: str  # ISO time a creative or publishing run was asked to stop
    halted_stage: HaltableStage  # whose run that was
    halt_failed: bool  # asking it to stop failed, so it may still be running
    opportunity_id: str
    first_brief_id: str | None
    brief_id: str
    ready_package_id: str | None  # None when the creative step produced no package
    publish_approval_id: str
    used_approval_ids: list[str]  # approvals whose decision was already applied
    cycle_budget_id: str  # the cycle's own budget, when it may spend


@final
class EvidenceSubject(TypedDict):
    """What is checked at the evidence gate."""

    claims: list[ClaimView]


@final
class CreateSubject(TypedDict):
    """What is allowed at the create gate. A spending cycle names its own budget and that budget's limit."""

    brief_id: str
    dry_run: bool
    max_cycle_spend_micros: int
    cycle_budget_id: NotRequired[str]
    cycle_limit_micros: NotRequired[int]


@final
class PublishSubject(TypedDict):
    """What is allowed at the publish gate."""

    ready_package_id: str
    publisher_account_id: str
    platform: str
    destination: str
    locale: str
    territory: str
    visibility: str
    capability_profile_version: int


Subject = EvidenceSubject | CreateSubject | PublishSubject
Detail = dict[str, Any]


def subject_claims(subject: Subject) -> list[ClaimView]:
    """The claims an evidence request lists; a request at another gate lists none."""
    return subject["claims"] if "claims" in subject else []
