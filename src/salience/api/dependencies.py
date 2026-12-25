import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import timedelta
from secrets import token_hex
from typing import Annotated, Literal, Protocol, Self
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, ValidationError, model_validator
from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.errordetails.v1 import NotFoundFailure
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from salience.workflows.jobs import DummyWorkflowRequest, DurableDummyWorkflow
from salience.workflows.intelligence import (
    INTELLIGENCE_WORKFLOW_TYPE,
    IntelligenceLoopRequest,
    IntelligenceLoopWorkflow,
)
from salience.workflows.creative import (
    CREATIVE_WORKFLOW_TYPE,
    CreativeProductionRequest,
    CreativeProductionWorkflow,
)
from salience.workflows.publication import (
    PUBLICATION_WORKFLOW_TYPE,
    GovernedPublicationWorkflow,
    PublicationScheduleRequest as DurablePublicationScheduleRequest,
    PublicationScheduleService,
    PublicationWorkflowRequest,
)
from salience.workflows.video import VIDEO_WORKFLOW_TYPE, VideoRequest, VideoWorkflow
from salience.workflows.persistence import CanonicalJobStore
from salience.workflows.schedules import ScheduleRequest, TemporalScheduleService
from salience.creative.repository import CreativeRepository
from salience.intelligence.checked_brief import (
    BRIEF_NOT_FOUND,
    NO_PROGRAM,
    CheckedBriefUnavailable,
    issue_checked_brief as reissue_research_brief,
)
from salience.intelligence.repository import IntelligenceRepository
from salience.publication.repository import PublicationRepository
from salience.told import NotAllowed, Refused


@dataclass(frozen=True)
class RequestContext:
    scopes: frozenset[str]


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


# A research run recorded before runs listed their claim ids cannot give a checked brief.
PRE_UPDATE_RESEARCH = "This cycle's research ran before an update; end the cycle and start a new one."


def research_claim_ids(output: Mapping[str, object]) -> list[str] | None:
    """The claim ids a research run's output lists; None when it lists none (a run recorded before the update).

    An empty list is a run that proposed no claims. Anything other than a list of strings counts as unlisted, so
    the evidence gate and the brief step, which both read the list here, never disagree about a run.
    """
    listed = output.get("claim_ids")
    if not isinstance(listed, list) or not all(isinstance(claim_id, str) for claim_id in listed):
        return None
    return list(listed)


# The research plan statuses a video research run records (set by salience.agents.intelligence).
_RESEARCH_PLAN_STATUSES = frozenset({"topic_only", "no_findings", "findings_unreviewed"})


def research_plan_status(output: Mapping[str, object]) -> str | None:
    """The research plan status a video research run's output records; None when it records none.

    A standard run and a run recorded before runs carried the status have none. Anything other than a known
    status counts as none, so the base falls back to its plain sentence instead of guessing.
    """
    status = output.get("research_plan_status")
    return status if isinstance(status, str) and status in _RESEARCH_PLAN_STATUSES else None


class LeftOutSource(BaseModel):
    """A source research did not use. Its title and subject are outside text, never put in a summary."""

    model_config = ConfigDict(frozen=True, strict=True)

    title: str
    source_uri: str
    verdict: Literal["not_about", "unchecked"]
    subject: str


class ResearchRelevance(BaseModel):
    """Which of a research run's sources were about its topic (`research_relevance` in the run's output)."""

    model_config = ConfigDict(frozen=True, strict=True)

    outcome: Literal["kept", "none_about_topic", "undecided", "no_judge", "check_unavailable", "no_text"]
    judge_id: str
    topic_meaning: str
    # Every source that needed checking: the sum of the four counts below.
    found: NonNegativeInt
    about: NonNegativeInt
    not_about: NonNegativeInt
    unchecked: NonNegativeInt
    # Beyond the most that are judged in one run, so never looked at.
    not_considered: NonNegativeInt
    # A JSON list, so not strictly a tuple; its entries are still read strictly.
    left_out: Annotated[tuple[LeftOutSource, ...], Field(strict=False)]

    @model_validator(mode="after")
    def _counts_agree(self) -> Self:
        """The base says these counts to a person, so they must agree with one another and the outcome."""
        if self.about:
            fits = self.outcome == "kept"
        elif self.not_about:
            fits = self.outcome == "none_about_topic"
        else:
            fits = self.outcome in ("undecided", "no_judge", "check_unavailable", "no_text") and self.unchecked > 0
        if not fits or self.found != self.about + self.not_about + self.unchecked + self.not_considered:
            raise ValueError("the counts do not agree")
        return self


def research_relevance(output: Mapping[str, object]) -> ResearchRelevance | None:
    """Which sources a research run's output says were about its topic; None when it does not say.

    A run on the offline source, whose findings have no text, and one recorded before sources were checked have
    none. A malformed record counts as none too, so the base never says something it cannot read.
    """
    try:
        return ResearchRelevance.model_validate(output.get("research_relevance"))
    except ValidationError:
        return None


class ArticleRead(BaseModel):
    """An article about the topic, and why it was not read when it was not. Its title and publisher are outside text."""

    model_config = ConfigDict(frozen=True, strict=True)

    title: str
    publisher: str
    address: str
    state: Literal["read", "headline_only", "not_read"]
    reason: str


class ResearchReading(BaseModel):
    """What a research run read of the articles about its topic, and what came of it (`research_reading` in the run's
    output)."""

    model_config = ConfigDict(frozen=True, strict=True)

    # Without a claim judge nothing is read, and claims are the feed's own excerpts.
    has_judge: bool
    # False when reading articles is turned off, so only the feeds' own texts counted.
    from_pages: bool
    read: NonNegativeInt
    headline_only: NonNegativeInt
    not_read: NonNegativeInt
    # How many articles were not read for each reason.
    reasons: dict[str, NonNegativeInt]
    articles: Annotated[tuple[ArticleRead, ...], Field(strict=False)]
    # Of those read, how many only repeat another or go back to the same origin.
    copies: NonNegativeInt
    # Beyond the most that are read in one run.
    not_considered: NonNegativeInt
    # Read, but not searched for claims: the judge could not, or there was no time.
    not_judged: NonNegativeInt
    # Claims beyond the most that are compared in one run, so left out.
    not_compared: NonNegativeInt = 0
    # Claims to which another article says something close that got no verdict.
    partly_compared: NonNegativeInt = 0
    already_turned_down: NonNegativeInt
    # The run's claims by how well other sources bear them out.
    confirmed: NonNegativeInt
    one_source: NonNegativeInt
    disputed: NonNegativeInt
    not_checked: NonNegativeInt

    @model_validator(mode="after")
    def _counts_agree(self) -> Self:
        """The base says these counts to a person, so they must agree with one another."""
        states = [article.state for article in self.articles]
        listed = (states.count("read"), states.count("headline_only"), states.count("not_read"))
        if (
            listed != (self.read, self.headline_only, self.not_read)
            or sum(self.reasons.values()) != self.headline_only + self.not_read
            or (self.copies and self.copies >= self.read)
            or self.not_judged > self.read
        ):
            raise ValueError("the counts do not agree")
        return self


def research_reading(output: Mapping[str, object]) -> ResearchReading | None:
    """What a research run's output says it read of the articles about its topic; None when it does not say, or when
    that cannot be read."""
    try:
        return ResearchReading.model_validate(output.get("research_reading"))
    except ValidationError:
        return None


def _research_brief_and_claims(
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


# The states a research or creative run ends in; there is nothing left to stop.
_FINISHED = frozenset({"succeeded", "denied", "failed", "cancelled"})
# How the workflow of a video's run is called, which tells it from the other creative runs.
_VIDEO_RUN = "control-video-"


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


@dataclass
class InMemoryControlPlane:
    """Deterministic API harness; production implementations own persistence."""

    _jobs: dict[str, ControlJob] = field(default_factory=dict)
    _workspaces: dict[str, ControlWorkspace] = field(default_factory=dict)
    _content_programs: dict[tuple[str, str], ControlContentProgram] = field(
        default_factory=dict
    )
    _intelligence_runs: dict[str, ControlIntelligenceRun] = field(default_factory=dict)
    _creative_runs: dict[str, ControlCreativeRun] = field(default_factory=dict)
    _publication_runs: dict[str, ControlPublicationRun] = field(default_factory=dict)
    _ready_package_lineages: dict[str, dict[str, object]] = field(default_factory=dict)
    _briefs: dict[str, ControlContentBrief] = field(default_factory=dict)

    async def start_dummy(self, *, dry_run: bool, idempotency_key: str) -> ControlJob:
        job_id = str(uuid4())
        trace_id = token_hex(16)
        job = ControlJob(
            job_id=job_id,
            state="succeeded" if dry_run else "queued",
            dry_run=dry_run,
            trace_id=trace_id,
            audit_events=[
                {
                    "action": "job.started",
                    "outcome": "allowed",
                    "idempotency_key": idempotency_key,
                }
            ],
            provenance_records=[
                {"origin_type": "control_plane", "trace_id": trace_id}
            ],
            cost_entries=[
                {"kind": "estimated", "micros": 0},
                {"kind": "actual", "micros": 0},
            ],
        )
        self._jobs[job_id] = job
        return job

    async def start_intelligence(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        niche: str,
        dry_run: bool,
        idempotency_key: str,
        selected_opportunity_id: str | None = None,
        video_intent: dict[str, object] | None = None,
    ) -> ControlIntelligenceRun:
        if not any(
            program.content_program_id == content_program_id and program.workspace_id == workspace_id
            for program in self._content_programs.values()
        ):
            raise KeyError(content_program_id)
        existing = next(
            (
                run
                for run in self._intelligence_runs.values()
                if run.output.get("idempotency_key") == idempotency_key
            ),
            None,
        )
        if existing is not None:
            return existing
        run = ControlIntelligenceRun(
            job_id=str(uuid4()),
            # A video run lists no claims here, as a run whose research found no source does; like the workflow,
            # such a run is refused.
            state="denied" if video_intent is not None else "succeeded",
            dry_run=dry_run,
            trace_id=token_hex(16),
            output={
                "contract_version": "IntelligenceRunResult@v1",
                "niche": niche,
                "idempotency_key": idempotency_key,
                "selected_opportunity_id": selected_opportunity_id,
                "claim_ids": [],
                **(
                    {
                        "video_intent": video_intent,
                        "denial_reason": "video_research_no_findings",
                        "research_plan_status": "no_findings",
                    }
                    if video_intent is not None
                    else {}
                ),
            },
        )
        self._intelligence_runs[run.job_id] = run
        return run

    async def start_content_brief(
        self,
        *,
        opportunity_id: str,
        content_program_id: str,
        idempotency_key: str,
        dry_run: bool,
        video_intent: dict[str, object] | None = None,
    ) -> ControlIntelligenceRun:
        program = next(
            (
                candidate
                for candidate in self._content_programs.values()
                if candidate.content_program_id == content_program_id
            ),
            None,
        )
        if program is None:
            raise KeyError(content_program_id)
        return await self.start_intelligence(
            workspace_id=program.workspace_id,
            content_program_id=content_program_id,
            niche=program.niche,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            selected_opportunity_id=opportunity_id,
            video_intent=video_intent,
        )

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
    ) -> ControlCreativeRun:
        if not dry_run and budget_id is None:
            raise ValueError("non-dry creative runs require a budget identity")
        if not any(
            program.content_program_id == content_program_id and program.workspace_id == workspace_id
            for program in self._content_programs.values()
        ):
            raise KeyError(content_program_id)
        existing = next(
            (
                run
                for run in self._creative_runs.values()
                if run.output.get("idempotency_key") == idempotency_key
            ),
            None,
        )
        if existing is not None:
            return existing
        run = ControlCreativeRun(
            job_id=str(uuid4()),
            state="succeeded",
            dry_run=dry_run,
            trace_id=token_hex(16),
            output={
                "contract_version": "CreativeProductionRequest@v1",
                "brief_id": brief_id,
                "idempotency_key": idempotency_key,
                "target_profile_key": target_profile_key,
                "target_profile_version": target_profile_version,
                "budget_id": budget_id,
                "max_variants": max_variants,
            },
        )
        self._creative_runs[run.job_id] = run
        return run

    async def start_video(self, order: VideoOrder, phase: Literal["plan", "make"]) -> ControlCreativeRun:
        """Nothing here makes videos, so the run only stands in the queue."""
        existing = await self.find_video(order.idempotency_key)
        if existing is not None:
            return existing
        run = ControlCreativeRun(
            job_id=str(uuid4()),
            state="queued",
            dry_run=order.dry_run,
            trace_id=token_hex(16),
            output={"idempotency_key": order.idempotency_key, "phase": phase, "production_id": order.production_id},
        )
        self._creative_runs[run.job_id] = run
        return run

    async def find_video(self, idempotency_key: str) -> ControlCreativeRun | None:
        runs = self._creative_runs.values()
        return next((run for run in runs if run.output.get("idempotency_key") == idempotency_key), None)

    async def issue_checked_brief(self, *, research_job_id: str) -> ControlContentBrief:
        # No claim statuses here, so the research brief's claims are kept and the research brief itself comes back.
        research, _ = self._research_records(research_job_id)
        return self._store_checked_brief(research, research.claim_ids)

    def _research_records(self, research_job_id: str) -> tuple[ControlContentBrief, list[str]]:
        brief_id, claim_ids = _research_brief_and_claims(
            self._intelligence_runs.get(research_job_id), research_job_id
        )
        research = self._briefs.get(brief_id)
        if research is None:
            raise CheckedBriefUnavailable(BRIEF_NOT_FOUND)
        return research, claim_ids

    def _store_checked_brief(
        self, research: ControlContentBrief, claim_ids: list[str]
    ) -> ControlContentBrief:
        """The research brief when its claims are `claim_ids` (the real plane returns the research run's own brief
        when the verified claims are unchanged); otherwise a brief keyed by them, so a re-run gives the same one."""
        if sorted(claim_ids) == sorted(research.claim_ids):
            return research
        brief_id = str(uuid5(NAMESPACE_URL, json.dumps([research.brief_id, sorted(claim_ids)])))
        existing = self._briefs.get(brief_id)
        if existing is not None:
            return existing
        brief = replace(research, brief_id=brief_id, claim_ids=list(claim_ids))
        self._briefs[brief_id] = brief
        return brief

    async def get_content_brief(self, brief_id: str) -> ControlContentBrief | None:
        return self._briefs.get(brief_id)

    async def get_content_brief_lineage(self, brief_id: str) -> dict[str, object] | None:
        brief = await self.get_content_brief(brief_id)
        if brief is None:
            return None
        return {
            "opportunity_id": brief.opportunity_id,
            "package_id": brief.package_id,
            "claim_ids": brief.claim_ids,
            "source_ids": [],
            "fetch_ids": [],
            "signal_ids": [],
        }

    async def get_intelligence(self, job_id: str) -> ControlIntelligenceRun | None:
        return self._intelligence_runs.get(job_id)

    async def get_creative(self, job_id: str) -> ControlCreativeRun | None:
        return self._creative_runs.get(job_id)

    async def cancel_intelligence(self, job_id: str) -> ControlIntelligenceRun | None:
        run = self._intelligence_runs.get(job_id)
        if run is None or run.state in _FINISHED:
            return run
        cancelled = replace(run, state="cancelled")
        self._intelligence_runs[job_id] = cancelled
        return cancelled

    async def cancel_creative(self, job_id: str) -> ControlCreativeRun | None:
        run = self._creative_runs.get(job_id)
        if run is None or run.state in _FINISHED:
            return run
        cancelled = replace(run, state="cancelled")
        self._creative_runs[job_id] = cancelled
        return cancelled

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
    ) -> ControlPublicationRun:
        if not any(
            program.content_program_id == content_program_id and program.workspace_id == workspace_id
            for program in self._content_programs.values()
        ):
            raise KeyError(content_program_id)
        existing = next(
            (
                run
                for run in self._publication_runs.values()
                if run.output.get("idempotency_key") == idempotency_key
            ),
            None,
        )
        if existing is not None:
            return existing
        run = ControlPublicationRun(
            job_id=str(uuid4()),
            state="running",
            dry_run=False,
            trace_id=token_hex(16),
            output={
                "contract_version": "PublicationWorkflowRequest@v1",
                "ready_package_id": ready_package_id,
                "publisher_account_id": publisher_account_id,
                "publication_approval_request_id": publication_approval_request_id,
                "budget_id": budget_id,
                "idempotency_key": idempotency_key,
                "platform": platform,
                "destination": destination,
                "locale": locale,
                "territory": territory,
                "visibility": visibility,
                "capability_profile_version": capability_profile_version,
            },
        )
        self._publication_runs[run.job_id] = run
        return run

    async def get_publication(self, job_id: str) -> ControlPublicationRun | None:
        return self._publication_runs.get(job_id)

    async def cancel_publication(self, job_id: str) -> ControlPublicationRun | None:
        run = await self.get_publication(job_id)
        if run is None:
            return None
        cancelled = replace(run, state="cancelled")
        self._publication_runs[job_id] = cancelled
        return cancelled

    async def get_ready_package_lineage(
        self, ready_package_id: str
    ) -> dict[str, object] | None:
        return self._ready_package_lineages.get(ready_package_id)

    async def get_job(self, job_id: str) -> ControlJob | None:
        return self._jobs.get(job_id)

    async def create_workspace(self, *, slug: str, display_name: str) -> ControlWorkspace:
        existing = next(
            (workspace for workspace in self._workspaces.values() if workspace.slug == slug),
            None,
        )
        workspace = ControlWorkspace(
            workspace_id=existing.workspace_id if existing is not None else str(uuid4()),
            slug=slug,
            display_name=display_name,
        )
        self._workspaces[workspace.workspace_id] = workspace
        return workspace

    async def create_content_program(
        self, *, workspace_id: str, slug: str, name: str, niche: str
    ) -> ControlContentProgram:
        if workspace_id not in self._workspaces:
            raise KeyError(workspace_id)
        existing = self._content_programs.get((workspace_id, slug))
        program = ControlContentProgram(
            content_program_id=existing.content_program_id if existing is not None else str(uuid4()),
            workspace_id=workspace_id,
            slug=slug,
            name=name,
            niche=niche,
        )
        self._content_programs[(workspace_id, slug)] = program
        return program


class TemporalControlPlane:
    """Production control-plane adapter backed by canonical data and Temporal."""

    def __init__(
        self,
        *,
        database_url: str,
        temporal_target: str,
        task_queue: str,
        creative_effects_enabled: bool = False,
    ) -> None:
        self._store = CanonicalJobStore(database_url)
        self._intelligence = IntelligenceRepository(database_url)
        self._creative = CreativeRepository(database_url)
        self._publication = PublicationRepository(database_url)
        self._temporal_target = temporal_target
        self._task_queue = task_queue
        self._creative_effects_enabled = creative_effects_enabled

    async def start_dummy(self, *, dry_run: bool, idempotency_key: str) -> ControlJob:
        if not dry_run:
            raise PermissionError("non-dry-run jobs require an explicit policy adapter")
        existing = await self._store.job_by_idempotency_key(idempotency_key)
        if existing is not None:
            return ControlJob(
                job_id=existing.job_id,
                state=existing.state,
                dry_run=existing.dry_run,
                trace_id=existing.trace_id,
                audit_events=existing.audit_events,
                provenance_records=existing.provenance_records,
                cost_entries=existing.cost_entries,
            )
        workflow_id = f"control-dummy-{uuid4()}"
        run = await self._store.create_run(
            workflow_run_id=workflow_id,
            task_queue=self._task_queue,
            idempotency_key=idempotency_key,
            dry_run=True,
        )
        client = await Client.connect(self._temporal_target)
        await client.start_workflow(
            DurableDummyWorkflow.run,
            DummyWorkflowRequest(idempotency_key=idempotency_key, dry_run=True),
            id=workflow_id,
            task_queue=self._task_queue,
        )
        job = await self.get_job(str(run.job_id))
        if job is None:
            raise RuntimeError("started canonical job is not inspectable")
        return job

    async def start_intelligence(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        niche: str,
        dry_run: bool,
        idempotency_key: str,
        selected_opportunity_id: str | None = None,
        video_intent: dict[str, object] | None = None,
    ) -> ControlIntelligenceRun:
        if not dry_run:
            raise PermissionError("non-dry-run intelligence requires an explicit policy adapter")
        workflow_id = f"control-intelligence-{uuid4()}"
        run = await self._store.create_intelligence_run(
            workflow_run_id=workflow_id,
            task_queue=self._task_queue,
            workspace_id=workspace_id,
            content_program_id=content_program_id,
            niche=niche,
            idempotency_key=idempotency_key,
            dry_run=True,
            video_intent=video_intent,
            selected_opportunity_id=selected_opportunity_id,
        )
        client = await Client.connect(self._temporal_target)
        try:
            await client.start_workflow(
                INTELLIGENCE_WORKFLOW_TYPE,
                IntelligenceLoopRequest(
                    workspace_id=workspace_id,
                    content_program_id=content_program_id,
                    niche=niche,
                    idempotency_key=idempotency_key,
                    dry_run=True,
                    selected_opportunity_id=selected_opportunity_id,
                    video_intent=video_intent,
                ),
                id=run.workflow_run_id,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                task_queue=run.task_queue or self._task_queue,
            )
        except WorkflowAlreadyStartedError:
            existing = await self._store.job_snapshot(str(run.job_id))
            if existing is None:
                raise
            return _intelligence_from_job(existing)
        return ControlIntelligenceRun(
            job_id=str(run.job_id),
            state="running",
            dry_run=True,
            trace_id=run.trace_context.trace_id,
        )

    async def start_content_brief(
        self,
        *,
        opportunity_id: str,
        content_program_id: str,
        idempotency_key: str,
        dry_run: bool,
        video_intent: dict[str, object] | None = None,
    ) -> ControlIntelligenceRun:
        details = await self._intelligence.opportunity_details(
            opportunity_id=opportunity_id, program_id=content_program_id
        )
        return await self.start_intelligence(
            workspace_id=details["workspace_id"],
            content_program_id=content_program_id,
            niche=details["niche"],
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            selected_opportunity_id=opportunity_id,
            video_intent=video_intent,
        )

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
    ) -> ControlCreativeRun:
        if not dry_run and not self._creative_effects_enabled:
            raise NotAllowed("Only dry runs are switched on here, so nothing is made for real.")
        if not dry_run and budget_id is None:
            raise ValueError("non-dry creative runs require a budget identity")
        workflow_id = f"control-creative-{uuid4()}"
        run = await self._store.create_creative_run(
            workflow_run_id=workflow_id,
            task_queue=self._task_queue,
            workspace_id=workspace_id,
            content_program_id=content_program_id,
            brief_id=brief_id,
            idempotency_key=idempotency_key,
            dry_run=dry_run,
        )
        if run.workflow_run_id != workflow_id:
            existing = await self._store.job_snapshot(str(run.job_id))
            if existing is None:
                raise RuntimeError("existing creative job is unavailable")
            return _creative_from_job(existing)
        client = await Client.connect(self._temporal_target)
        await client.start_workflow(
            CREATIVE_WORKFLOW_TYPE,
            CreativeProductionRequest(
                workspace_id=workspace_id,
                content_program_id=content_program_id,
                brief_id=brief_id,
                idempotency_key=idempotency_key,
                dry_run=dry_run,
                budget_id=budget_id,
                target_profile_key=target_profile_key,
                target_profile_version=target_profile_version,
                max_variants=max_variants,
            ),
            id=workflow_id,
            task_queue=self._task_queue,
        )
        return ControlCreativeRun(
            job_id=str(run.job_id),
            state="running",
            dry_run=dry_run,
            trace_id=run.trace_context.trace_id,
            output={
                "contract_version": "CreativeProductionRequest@v1",
                "brief_id": brief_id,
                "target_profile_key": target_profile_key,
                "target_profile_version": target_profile_version,
                "budget_id": budget_id,
                "max_variants": max_variants,
            },
        )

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
    ) -> ControlPublicationRun:
        existing = await self._store.job_by_idempotency_key(idempotency_key)
        if existing is not None:
            return _publication_from_job(existing)
        workflow_request = PublicationWorkflowRequest(
            workspace_id=workspace_id,
            content_program_id=content_program_id,
            ready_package_id=ready_package_id,
            publisher_account_id=publisher_account_id,
            publication_approval_request_id=publication_approval_request_id,
            budget_id=budget_id,
            idempotency_key=idempotency_key,
            platform=platform,
            destination=destination,
            locale=locale,
            territory=territory,
            visibility=visibility,
            capability_profile_version=capability_profile_version,
        )
        await self._publication.create_request(
            ready_package_id=workflow_request.ready_package_id,
            workspace_id=workflow_request.workspace_id,
            content_program_id=workflow_request.content_program_id,
            publisher_account_id=workflow_request.publisher_account_id,
            publication_approval_request_id=workflow_request.publication_approval_request_id,
            idempotency_key=workflow_request.idempotency_key,
            platform=workflow_request.platform,
            destination=workflow_request.destination,
            locale=workflow_request.locale,
            territory=workflow_request.territory,
            visibility=workflow_request.visibility,
            capability_profile_version=workflow_request.capability_profile_version,
        )
        workflow_id = f"control-publication-{uuid4()}"
        run = await self._store.create_publication_run(
            workflow_run_id=workflow_id,
            task_queue=self._task_queue,
            workspace_id=workspace_id,
            content_program_id=content_program_id,
            ready_package_id=ready_package_id,
            publisher_account_id=publisher_account_id,
            idempotency_key=idempotency_key,
        )
        client = await Client.connect(self._temporal_target)
        await client.start_workflow(
            PUBLICATION_WORKFLOW_TYPE,
            workflow_request,
            id=workflow_id,
            task_queue=self._task_queue,
        )
        return ControlPublicationRun(
            job_id=str(run.job_id),
            state="running",
            dry_run=False,
            trace_id=run.trace_context.trace_id,
            output={
                "contract_version": "PublicationWorkflowRequest@v1",
                "ready_package_id": ready_package_id,
                "publisher_account_id": publisher_account_id,
                "publication_approval_request_id": publication_approval_request_id,
                "budget_id": budget_id,
                "idempotency_key": idempotency_key,
            },
        )

    async def issue_checked_brief(self, *, research_job_id: str) -> ControlContentBrief:
        run = await self.get_intelligence(research_job_id)
        brief_id, claim_ids = _research_brief_and_claims(run, research_job_id)
        research_brief = await self.get_content_brief(brief_id)
        if research_brief is None:
            raise CheckedBriefUnavailable(BRIEF_NOT_FOUND)
        # The run's output names the brief; its job row says which program the run was for. An unknown job is a
        # KeyError; a job row that names no program cannot give a checked brief.
        program_id = await self._store.content_program_id_for_job(research_job_id)
        if program_id is None:
            raise CheckedBriefUnavailable(NO_PROGRAM)
        if research_brief.content_program_id != program_id:
            raise CheckedBriefUnavailable("The research run's brief belongs to another program.")
        checked_id = await reissue_research_brief(
            self._intelligence,
            research_brief_id=brief_id,
            claim_ids=claim_ids,
            sources_were_judged=run is not None and run.output.get("research_relevance") is not None,
        )
        checked = await self.get_content_brief(checked_id)
        if checked is None:
            raise RuntimeError("the checked brief is not inspectable")
        return checked

    async def get_content_brief(self, brief_id: str) -> ControlContentBrief | None:
        details = await self._intelligence.brief_details(brief_id)
        return _content_brief_from_details(details) if details is not None else None

    async def get_content_brief_lineage(self, brief_id: str) -> dict[str, object] | None:
        details = await self._intelligence.brief_details(brief_id)
        if details is None:
            return None
        return await self._intelligence.lineage_for_brief(brief_id)

    async def get_intelligence(self, job_id: str) -> ControlIntelligenceRun | None:
        snapshot = await self._store.job_snapshot(job_id)
        return _intelligence_from_job(snapshot) if snapshot is not None else None

    async def get_creative(self, job_id: str) -> ControlCreativeRun | None:
        snapshot = await self._store.job_snapshot(job_id)
        return _creative_from_job(snapshot) if snapshot is not None else None

    async def cancel_intelligence(self, job_id: str) -> ControlIntelligenceRun | None:
        """Ask a running research workflow to stop; None when nothing was sent, as for `cancel_creative`."""
        research = await self.get_intelligence(job_id)
        if research is None or research.state in _FINISHED:
            return research
        if not await self._signal_stop(job_id, IntelligenceLoopWorkflow.request_cancellation):
            is_lost = await self._end_if_lost(job_id)
            ended = await self.get_intelligence(job_id) if is_lost else None
            return replace(ended, output={**ended.output, "lost": True}) if ended is not None else None
        return await self.get_intelligence(job_id) or research

    async def cancel_creative(self, job_id: str) -> ControlCreativeRun | None:
        """Ask a running creative workflow to stop; None when nothing was sent.

        Nothing is sent for an unknown job, a job row with no workflow, or a workflow Temporal does
        not know (it never started). A finished run is returned as it is. Other errors raise.
        """
        creative = await self.get_creative(job_id)
        if creative is None or creative.state in _FINISHED:
            return creative
        workflow_id = await self._store.workflow_run_id_for_job(job_id)
        if workflow_id is not None and workflow_id.startswith(_VIDEO_RUN):
            return await self._cancel_video(job_id, workflow_id)
        if not await self._signal_stop(job_id, CreativeProductionWorkflow.request_cancellation):
            is_lost = await self._end_if_lost(job_id)
            ended = await self.get_creative(job_id) if is_lost else None
            return replace(ended, output={**ended.output, "lost": True}) if ended is not None else None
        return await self.get_creative(job_id) or creative

    async def _signal_stop(self, job_id: str, signal: Callable[..., None]) -> bool:
        """Send a job's workflow its own signal to stop; False when it has no workflow, or Temporal knows none."""
        workflow_run_id = await self._store.workflow_run_id_for_job(job_id)
        if workflow_run_id is None:
            return False
        client = await Client.connect(self._temporal_target)
        try:
            await client.get_workflow_handle(workflow_run_id).signal(signal)
        except RPCError as error:
            if error.status == RPCStatusCode.NOT_FOUND:
                return False
            raise
        return True

    async def _end_if_lost(self, job_id: str) -> bool:
        """End the job of a run whose workflow the service that runs them does not know. One that was only just booked may
        still be on its way there, and stays. Raises when it is not known what became of the run."""
        workflow_id = await self._store.workflow_run_id_for_job(job_id)
        if workflow_id is None:
            return False
        client = await Client.connect(self._temporal_target)
        if await self._what_temporal_says(client, workflow_id) is not None:
            # It goes on after all, or was ended by force, and then the work of its last step may still go on.
            raise RuntimeError(f"what became of workflow {workflow_id} is not known")
        return await self._store.end_lost_run(workflow_id)

    async def _what_temporal_says(self, client: Client, workflow_id: str) -> WorkflowExecutionStatus | None:
        """The state of a workflow, or None when there is no such workflow. Only the service that runs our work can say
        that there is none, so a worker of ours has to be there. Every other answer raises: an unknown namespace, too, is
        told as "not found"."""
        try:
            return (await client.get_workflow_handle(workflow_id).describe()).status
        except RPCError as error:
            is_about_the_workflow = any(one.Is(NotFoundFailure.DESCRIPTOR) for one in error.grpc_status.details)
            if error.status != RPCStatusCode.NOT_FOUND or not is_about_the_workflow:
                raise
        if not await self._has_a_worker(client):
            raise RuntimeError(f"what became of workflow {workflow_id} is not known: no worker is at this Temporal")
        return None

    async def _has_a_worker(self, client: Client) -> bool:
        asked = DescribeTaskQueueRequest(
            namespace=client.namespace,
            task_queue=TaskQueue(name=self._task_queue),
            task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW,
        )
        return bool((await client.workflow_service.describe_task_queue(asked)).pollers)

    async def get_publication(self, job_id: str) -> ControlPublicationRun | None:
        snapshot = await self._store.job_snapshot(job_id)
        return _publication_from_job(snapshot) if snapshot is not None else None

    async def start_video(self, order: VideoOrder, phase: Literal["plan", "make"]) -> ControlCreativeRun:
        """The policy for effects does not come in here: money is only spent by a paid tool that this installation
        lists and the goal names, from the cycle's own budget, and never above what a person said yes to. The base sees
        to that yes before it orders "make" with a plan, and without a plan nothing is paid for."""
        run = await self._store.create_video_run(
            workflow_run_id=f"{_VIDEO_RUN}{uuid4()}",
            task_queue=self._task_queue,
            workspace_id=order.workspace_id,
            content_program_id=order.content_program_id,
            production_id=order.production_id,
            phase=phase,
            revision=order.revision,
            idempotency_key=order.idempotency_key,
            dry_run=order.dry_run,
            plan_job_id=order.plan_job_id,
        )
        booked = await self.get_creative(str(run.job_id))
        if booked is None:
            raise RuntimeError("the job of a video run is unavailable")
        if booked.state != "queued":
            return booked
        # Still queued: it is new, or the program ended between booking and starting it. Temporal knows which.
        client = await Client.connect(self._temporal_target)
        try:
            await client.start_workflow(
                VIDEO_WORKFLOW_TYPE,
                VideoRequest(
                    production_id=order.production_id,
                    phase=phase,
                    revision=order.revision,
                    plan_job_id=order.plan_job_id,
                    a_person_decides=order.a_person_decides,
                ),
                id=run.workflow_run_id,
                task_queue=run.task_queue or self._task_queue,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )
        except WorkflowAlreadyStartedError:
            pass
        return booked

    async def find_video(self, idempotency_key: str) -> ControlCreativeRun | None:
        snapshot = await self._store.job_by_idempotency_key(idempotency_key)
        return _creative_from_job(snapshot) if snapshot is not None else None

    async def _cancel_video(self, job_id: str, workflow_id: str) -> ControlCreativeRun | None:
        """The job is marked first: from then on the run pays for nothing more, however long the signal takes."""
        run = await self._store.run_for_workflow(workflow_id)
        try:
            client = await Client.connect(self._temporal_target)
            handle = client.get_workflow_handle(workflow_id)
            is_there = await self._what_temporal_says(client, workflow_id) == WorkflowExecutionStatus.RUNNING
        except Exception:
            await self._store.mark_video_run_ending(run)
            raise
        if is_there:
            await self._store.mark_video_run_ending(run)
            await handle.signal(VideoWorkflow.request_cancellation)
            return await self.get_creative(job_id)
        # It was never started, or ended without a word, as Temporal says itself. It cannot begin any more.
        is_lost = await self._store.end_lost_video_run(workflow_id)
        ended = await self.get_creative(job_id)
        return replace(ended, output={**ended.output, "lost": True}) if is_lost and ended is not None else ended

    async def cancel_publication(self, job_id: str) -> ControlPublicationRun | None:
        publication = await self.get_publication(job_id)
        if publication is None:
            return None
        workflow_run_id = await self._store.workflow_run_id_for_job(job_id)
        if workflow_run_id is None:
            return None
        client = await Client.connect(self._temporal_target)
        handle = client.get_workflow_handle(workflow_run_id)
        await handle.signal(GovernedPublicationWorkflow.request_cancellation)
        return replace(publication, state="cancelling")

    # Not part of ControlPlane: no fixture route schedules work any more. Kept because the V4 native
    # schedule tests create the schedules they adopt through it.
    async def create_publication_schedule(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        publication_request_id: str,
        publication_plan_id: str,
        schedule_version: int,
        name: str,
        every_seconds: int,
        budget_id: str,
    ) -> ControlSchedule:
        if every_seconds <= 0 or schedule_version <= 0:
            raise ValueError("publication schedule interval and version must be positive")
        fingerprint = hashlib.sha256(
            json.dumps(
                {
                    "publication_request_id": publication_request_id,
                    "publication_plan_id": publication_plan_id,
                    "schedule_version": schedule_version,
                    "name": name,
                    "every_seconds": every_seconds,
                    "budget_id": budget_id,
                },
                default=str,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        schedule_expression = f"every {every_seconds}s"
        schedule_payload = {
            "publication_request_id": publication_request_id,
            "publication_plan_id": publication_plan_id,
            "budget_id": budget_id,
            "schedule_version": schedule_version,
            "contract_version": "PublicationSchedule@v1",
        }
        existing_schedule_matches = await self._store.publication_schedule_matches(
            workspace_id=workspace_id,
            content_program_id=content_program_id,
            name=name,
            schedule_expression=schedule_expression,
            payload=schedule_payload,
        )
        if existing_schedule_matches is False:
            raise ValueError("publication schedule name already identifies a different immutable schedule")
        canonical = await self._store.create_schedule(
            workspace_id=workspace_id,
            content_program_id=content_program_id,
            name=name,
            schedule_expression=schedule_expression,
            job_type="governed_publication",
            payload=schedule_payload,
        )
        publication_schedule = await self._publication.create_schedule(
            publication_request_id=publication_request_id,
            publication_plan_id=publication_plan_id,
            job_schedule_id=canonical.schedule_id,
            budget_id=budget_id,
            version=schedule_version,
            schedule_fingerprint=fingerprint,
        )
        client = await Client.connect(self._temporal_target)
        await PublicationScheduleService(client, task_queue=self._task_queue).create_every(
            DurablePublicationScheduleRequest(
                publication_schedule_id=publication_schedule.id,
                name=name,
                every=timedelta(seconds=every_seconds),
            )
        )
        return ControlSchedule(
            schedule_id=canonical.schedule_id,
            workspace_id=canonical.workspace_id,
            content_program_id=canonical.content_program_id,
            name=canonical.name,
            job_type=canonical.job_type,
            schedule_expression=canonical.schedule_expression,
        )

    async def get_ready_package_lineage(
        self, ready_package_id: str
    ) -> dict[str, object] | None:
        try:
            return await self._creative.lineage_for_ready_package(ready_package_id)
        except KeyError:
            return None

    # Not part of ControlPlane: no fixture route schedules work any more. Kept because the V4 native
    # schedule tests create the schedules they adopt through it.
    async def create_intelligence_schedule(
        self,
        *,
        workspace_id: str,
        content_program_id: str,
        name: str,
        every_seconds: int,
        niche: str,
    ) -> ControlSchedule:
        if every_seconds <= 0:
            raise ValueError("every_seconds must be positive")
        canonical = await self._store.create_schedule(
            workspace_id=workspace_id,
            content_program_id=content_program_id,
            name=name,
            schedule_expression=f"every {every_seconds}s",
            job_type="intelligence_research",
            payload={"niche": niche, "dry_run": True},
        )
        client = await Client.connect(self._temporal_target)
        await TemporalScheduleService(client).create_every(
            ScheduleRequest(
                schedule_id=canonical.schedule_id,
                task_queue=self._task_queue,
                every=timedelta(seconds=every_seconds),
                workflow_type=INTELLIGENCE_WORKFLOW_TYPE,
                payload={
                    "workspace_id": workspace_id,
                    "content_program_id": content_program_id,
                    "niche": niche,
                    "idempotency_key": f"schedule:{canonical.schedule_id}",
                    "dry_run": True,
                    "contract_version": "IntelligenceRunRequest@v1",
                },
            )
        )
        return ControlSchedule(
            schedule_id=canonical.schedule_id,
            workspace_id=canonical.workspace_id,
            content_program_id=canonical.content_program_id,
            name=canonical.name,
            job_type=canonical.job_type,
            schedule_expression=canonical.schedule_expression,
        )

    async def get_job(self, job_id: str) -> ControlJob | None:
        snapshot = await self._store.job_snapshot(job_id)
        if snapshot is None:
            return None
        return ControlJob(
            job_id=snapshot.job_id,
            state=snapshot.state,
            dry_run=snapshot.dry_run,
            trace_id=snapshot.trace_id,
            audit_events=snapshot.audit_events,
            provenance_records=snapshot.provenance_records,
            cost_entries=snapshot.cost_entries,
            output=snapshot.output_payload,
        )

    async def create_workspace(self, *, slug: str, display_name: str) -> ControlWorkspace:
        workspace = await self._store.create_workspace(
            slug=slug, display_name=display_name
        )
        return ControlWorkspace(
            workspace_id=workspace.workspace_id,
            slug=workspace.slug,
            display_name=workspace.display_name,
        )

    async def create_content_program(
        self, *, workspace_id: str, slug: str, name: str, niche: str
    ) -> ControlContentProgram:
        program = await self._store.create_content_program(
            workspace_id=workspace_id, slug=slug, name=name, niche=niche
        )
        return ControlContentProgram(
            content_program_id=program.content_program_id,
            workspace_id=program.workspace_id,
            slug=program.slug,
            name=program.name,
            niche=program.niche,
        )


def _intelligence_from_job(snapshot) -> ControlIntelligenceRun:
    return ControlIntelligenceRun(
        job_id=snapshot.job_id,
        state=snapshot.state,
        dry_run=snapshot.dry_run,
        trace_id=snapshot.trace_id,
        output=snapshot.output_payload,
    )


def _creative_from_job(snapshot) -> ControlCreativeRun:
    return ControlCreativeRun(
        job_id=snapshot.job_id,
        state=snapshot.state,
        dry_run=snapshot.dry_run,
        trace_id=snapshot.trace_id,
        output=snapshot.output_payload,
    )


def _publication_from_job(snapshot) -> ControlPublicationRun:
    return ControlPublicationRun(
        job_id=snapshot.job_id,
        state=snapshot.state,
        dry_run=snapshot.dry_run,
        trace_id=snapshot.trace_id,
        output=snapshot.output_payload,
    )


def _content_brief_from_details(details: dict[str, object]) -> ControlContentBrief:
    return ControlContentBrief(
        brief_id=str(details["brief_id"]),
        content_program_id=str(details["content_program_id"]),
        opportunity_id=str(details["opportunity_id"]),
        package_id=str(details["package_id"]),
        content=dict(details["content"]),
        claim_ids=list(details["claim_ids"]),
    )


def require_scope(required_scope: str):
    async def dependency(request: Request) -> RequestContext:
        if hasattr(request.app.state, "identity_boundary"):
            principal = getattr(request.state, "principal", None)
            if principal is None or required_scope not in principal.scopes:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)
            return RequestContext(scopes=principal.scopes)
        authorization = request.headers.get("Authorization", "")
        expected = request.app.state.control_token
        if authorization != f"Bearer {expected}":
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
        scopes = frozenset(
            scope.strip()
            for scope in request.headers.get("X-Salience-Scopes", "").split(",")
            if scope.strip()
        )
        if required_scope not in scopes:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)
        return RequestContext(scopes=scopes)

    return dependency
