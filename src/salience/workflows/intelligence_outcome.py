"""What a research run is asked for, how it ended, and why, as it is kept and told to a person."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from temporalio.exceptions import ApplicationError
from temporalio.exceptions import TimeoutError as StageTimeoutError, TimeoutType

from salience.research.contracts import feed_failure_code

TOOK_TOO_LONG = "it took too long"
STOPPED_RESPONDING = "its worker stopped responding"


@dataclass(frozen=True)
class IntelligenceLoopRequest:
    workspace_id: str
    content_program_id: str
    niche: str
    idempotency_key: str
    dry_run: bool = True
    selected_opportunity_id: str | None = None
    contract_version: str = "IntelligenceRunRequest@v1"
    video_intent: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.contract_version != "IntelligenceRunRequest@v1":
            raise ValueError("unsupported intelligence request contract")
        if not self.workspace_id or not self.content_program_id or not self.niche.strip():
            raise ValueError("workspace, content program, and niche are required")
        if not self.idempotency_key:
            raise ValueError("idempotency_key is required")


@dataclass(frozen=True)
class IntelligenceLoopResult:
    state: str
    job_id: str
    trace_id: str
    lead_agent_run_id: str | None = None
    research_agent_run_id: str | None = None
    strategy_agent_run_id: str | None = None
    strategy_version_id: str | None = None
    opportunity_ids: tuple[str, ...] = ()
    queue_entry_id: str | None = None
    selected_package_id: str | None = None
    content_brief_id: str | None = None
    denial_reason: str | None = None
    claim_ids: tuple[str, ...] = ()
    # A video run's research plan status (`topic_only`, `no_findings` or `findings_unreviewed`); None otherwise.
    research_plan_status: str | None = None
    # Which sources were about the topic, as the research agent recorded it; None when none was judged.
    research_relevance: dict[str, Any] | None = None
    # What was read of those sources and what came of it; None for a run whose sources nobody judged.
    research_reading: dict[str, Any] | None = None


def _result_payload(result: IntelligenceLoopResult) -> dict[str, object]:
    return {
        "state": result.state,
        **({"denial_reason": result.denial_reason} if result.denial_reason else {}),
        "lead_agent_run_id": result.lead_agent_run_id,
        "research_agent_run_id": result.research_agent_run_id,
        "strategy_agent_run_id": result.strategy_agent_run_id,
        "strategy_version_id": result.strategy_version_id,
        "opportunity_ids": list(result.opportunity_ids),
        "queue_entry_id": result.queue_entry_id,
        "selected_package_id": result.selected_package_id,
        "content_brief_id": result.content_brief_id,
        "claim_ids": list(result.claim_ids),
        **(
            {"research_plan_status": result.research_plan_status}
            if result.research_plan_status is not None
            else {}
        ),
        **({"research_relevance": result.research_relevance} if result.research_relevance is not None else {}),
        **({"research_reading": result.research_reading} if result.research_reading is not None else {}),
    }


def _failure_reason(error: BaseException) -> str:
    """Why a stage failed, for a person. A stage Temporal gave up waiting for took too long, unless it was the heartbeats
    that stopped: then its worker is gone or stuck, however little time had passed.

    Otherwise it is what `PlainFailures` made of what the stage raised. A failure that came past it, as from an older
    worker, says nothing of its own."""
    cause: BaseException | None = error
    raised: list[str | None] = []
    while cause is not None:
        if isinstance(cause, StageTimeoutError):
            return STOPPED_RESPONDING if cause.type == TimeoutType.HEARTBEAT else TOOK_TOO_LONG
        if isinstance(cause, ApplicationError):
            if tuple(cause.details) == (_TOLD,):
                return cause.message
            raised.append(cause.type)
        cause = cause.__cause__
    return TOOK_TOO_LONG if "TimeoutError" in raised else "The research step stopped with an error. It is in the worker's log."


_TOLD = "written for a person"


def _failure_code(error: BaseException) -> str | None:
    """What kind of failure it was, when the step raised one that says so."""
    raised: list[str] = []
    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, ApplicationError) and cause.type:
            raised.append(cause.type)
        cause = cause.__cause__
    return feed_failure_code(raised)


def _research_plan_status(payload: dict[str, Any]) -> str | None:
    """The status of the research plan a video run's fetch recorded; None for a standard run."""
    plan = payload.get("research_plan")
    status = plan.get("status") if isinstance(plan, dict) else None
    return status if isinstance(status, str) else None


def _nothing_fetched_reason(request: IntelligenceLoopRequest, payload: dict[str, Any]) -> str | None:
    """Why a run whose fetch kept no source is refused; None when a standard run goes on as it always has.

    A payload recorded before sources were checked has no `research_relevance`, and gets the reason it had then.
    """
    relevance = payload.get("research_relevance")
    if relevance is None:
        return "video_research_no_findings" if request.video_intent is not None else None
    return relevance_refusal(relevance.get("outcome"))


def relevance_refusal(outcome: object) -> str:
    """The code a run left with no source is refused with, by the outcome of checking them. An outcome that cannot
    be read shows no source was checked."""
    return "research_none_about_topic" if outcome == "none_about_topic" else "research_relevance_not_checked"
