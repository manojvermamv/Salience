"""How the base orders runs and asks about them. Who runs them is not its business."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from salience.intelligence.checked_brief import CheckedBriefUnavailable
from salience.intelligence.run_output import PRE_UPDATE_RESEARCH, research_claim_ids
from salience.told import Refused

# The states a research or creative run ends in; there is nothing left to stop.
FINISHED = frozenset({"succeeded", "denied", "failed", "cancelled"})


@dataclass(frozen=True)
class ControlJob:
    job_id: str
    state: str
    dry_run: bool
    trace_id: str
    audit_events: list[dict[str, object]]
    provenance_records: list[dict[str, object]]
    cost_entries: list[dict[str, object]]
    output: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class ControlWorkspace:
    workspace_id: str
    slug: str
    display_name: str


@dataclass(frozen=True)
class ControlContentProgram:
    content_program_id: str
    workspace_id: str
    slug: str
    name: str
    niche: str


@dataclass(frozen=True)
class ControlIntelligenceRun:
    job_id: str
    state: str
    dry_run: bool
    trace_id: str
    output: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class ControlCreativeRun:
    job_id: str
    state: str
    dry_run: bool
    trace_id: str
    output: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class VideoOrder:
    """One run of a video that is already in the studio's store."""

    workspace_id: str
    content_program_id: str
    production_id: str
    revision: int  # the only one that the run works on
    idempotency_key: str
    dry_run: bool  # nothing is paid for
    # For "make": the run whose plan somebody said yes to. Without it only free tools are used.
    plan_job_id: str | None = None
    # Whether somebody is there to look at a clip that no tool can judge.
    a_person_decides: bool = False


@dataclass(frozen=True)
class ControlPublicationRun:
    job_id: str
    state: str
    dry_run: bool
    trace_id: str
    output: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class ControlSchedule:
    schedule_id: str
    workspace_id: str
    content_program_id: str
    name: str
    job_type: str
    schedule_expression: str


@dataclass(frozen=True)
class ControlContentBrief:
    brief_id: str
    content_program_id: str
    opportunity_id: str
    package_id: str
    content: dict[str, object]
    claim_ids: list[str]


class ControlPlane(Protocol):
    async def start_dummy(self, *, dry_run: bool, idempotency_key: str) -> ControlJob: ...

    async def get_job(self, job_id: str) -> ControlJob | None: ...

    async def create_workspace(self, *, slug: str, display_name: str) -> ControlWorkspace: ...

    async def create_content_program(
        self, *, workspace_id: str, slug: str, name: str, niche: str
    ) -> ControlContentProgram: ...

    async def start_intelligence(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        niche: str,
        dry_run: bool,
        idempotency_key: str,
        video_intent: dict[str, object] | None = None,
    ) -> ControlIntelligenceRun: ...

    async def get_intelligence(self, job_id: str) -> ControlIntelligenceRun | None: ...

    async def cancel_intelligence(self, job_id: str) -> ControlIntelligenceRun | None:
        """Ask the research run to stop. None when nothing was sent (no such run, or nothing to signal)."""
        ...

    async def start_content_brief(
        self,
        *,
        opportunity_id: str,
        content_program_id: str,
        idempotency_key: str,
        dry_run: bool,
        video_intent: dict[str, object] | None = None,
    ) -> ControlIntelligenceRun: ...

    async def issue_checked_brief(self, *, research_job_id: str) -> ControlContentBrief:
        """The research run's brief again, with its claims as checked now; no research is repeated.

        Raises KeyError for an unknown research run; ValueError with PRE_UPDATE_RESEARCH for a run recorded
        before runs listed their claim ids; CheckedBriefUnavailable (a ValueError) when the run's records cannot
        give a checked brief (no brief, a job without a program, a missing, incomplete or unreadable record, or a
        record of another program). The base's brief step holds the cycle on each of these.
        """
        ...

    async def get_content_brief(self, brief_id: str) -> ControlContentBrief | None: ...

    async def get_content_brief_lineage(self, brief_id: str) -> dict[str, object] | None: ...

    async def start_creative(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        brief_id: str,
        idempotency_key: str,
        target_profile_key: str,
        target_profile_version: int,
        dry_run: bool,
        budget_id: str | None,
        max_variants: int = 1,
    ) -> ControlCreativeRun: ...

    async def start_video(self, order: VideoOrder, phase: Literal["plan", "make"]) -> ControlCreativeRun:
        """Plan or make a video. The same key gives the same run again, and starts one that was never begun.

        It is read and stopped with `get_creative` and `cancel_creative`. While it is being stopped its state is
        "stopping". Raises KeyError for a video that is not in that program.
        """
        ...

    async def find_video(self, idempotency_key: str) -> ControlCreativeRun | None:
        """The run of a video that was ordered with this key, or None when none was."""
        ...

    async def get_creative(self, job_id: str) -> ControlCreativeRun | None: ...

    async def cancel_creative(self, job_id: str) -> ControlCreativeRun | None:
        """Ask the creative run to stop. None when nothing was sent (no such run, or nothing to signal)."""
        ...

    async def start_publication(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        ready_package_id: str,
        publisher_account_id: str,
        publication_approval_request_id: str,
        budget_id: str,
        idempotency_key: str,
        platform: str = "fixture",
        destination: str = "fixture://account",
        locale: str = "en",
        territory: str = "global",
        visibility: str = "private",
        capability_profile_version: int = 1,
    ) -> ControlPublicationRun: ...

    async def get_publication(self, job_id: str) -> ControlPublicationRun | None: ...

    async def cancel_publication(self, job_id: str) -> ControlPublicationRun | None: ...

    async def get_ready_package_lineage(
        self, ready_package_id: str
    ) -> dict[str, object] | None: ...


def research_brief_and_claims(
    run: ControlIntelligenceRun | None, research_job_id: str
) -> tuple[str, list[str]]:
    """What a checked brief is made from: the research run's first brief and its claim ids."""
    if run is None:
        raise KeyError(research_job_id)
    claim_ids = research_claim_ids(run.output)
    if claim_ids is None:
        raise Refused(PRE_UPDATE_RESEARCH)
    brief_id = run.output.get("content_brief_id")
    if not brief_id:
        raise CheckedBriefUnavailable("The research run wrote no brief.")
    return str(brief_id), claim_ids
