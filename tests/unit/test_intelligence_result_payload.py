"""A research run's output records the ids of the claims it proposed and, for a video run, its research plan's
status. A run whose stage fails is recorded failed, with the failure's own words as its reason."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from temporalio.exceptions import ActivityError, ApplicationError, RetryState, TimeoutError, TimeoutType

from salience.workflows.intelligence import (
    IntelligenceActivities,
    IntelligenceLoopResult,
    _failure_reason,
    _result_payload,
)


def test_result_payload_always_has_claim_ids() -> None:
    result = IntelligenceLoopResult(state="completed", job_id="j", trace_id="t")

    assert _result_payload(result)["claim_ids"] == []


def test_result_payload_keeps_claim_order() -> None:
    result = IntelligenceLoopResult(state="completed", job_id="j", trace_id="t", claim_ids=("b", "a"))

    assert _result_payload(result)["claim_ids"] == ["b", "a"]


def _complete(payload: dict[str, Any]) -> tuple[IntelligenceLoopResult, dict[str, object]]:
    stored: dict[str, object] = {}

    class Store:
        async def complete_with_output(self, run: object, *, status: str, output: dict[str, object]) -> None:
            stored.update(output)

    activities = IntelligenceActivities(SimpleNamespace(store=Store()))  # type: ignore[arg-type]

    async def run() -> SimpleNamespace:
        return SimpleNamespace(job_id="j", trace_context=SimpleNamespace(trace_id="t"))

    activities._run = run  # type: ignore[assignment, method-assign]
    payload = {"lead_agent_run_id": "lead", "research_agent_run_id": "research", **payload}
    return asyncio.run(activities.complete(payload)), stored


def test_complete_collects_claim_ids() -> None:
    result, output = _complete({"claims": [{"id": "c1"}, {"id": "c2"}]})

    assert result.claim_ids == ("c1", "c2")
    assert output["claim_ids"] == ["c1", "c2"]


def test_complete_of_a_denied_run_without_claims_records_an_empty_list() -> None:
    result, output = _complete({"denial_reason": "policy"})

    assert result.claim_ids == ()
    assert output["claim_ids"] == []


def test_result_payload_has_the_research_plan_status_of_a_video_run() -> None:
    result = IntelligenceLoopResult(state="completed", job_id="j", trace_id="t", research_plan_status="topic_only")

    assert _result_payload(result)["research_plan_status"] == "topic_only"


def test_result_payload_of_a_standard_run_has_no_research_plan_status() -> None:
    result = IntelligenceLoopResult(state="completed", job_id="j", trace_id="t")

    assert "research_plan_status" not in _result_payload(result)


def test_complete_records_the_research_plan_status() -> None:
    plan = {"topic": "tea", "status": "findings_unreviewed"}
    result, output = _complete({"research_plan": plan, "claims": [{"id": "c1"}]})

    assert result.research_plan_status == "findings_unreviewed"
    assert output["research_plan_status"] == "findings_unreviewed"


def test_complete_of_a_denied_video_run_records_that_it_found_nothing() -> None:
    _, output = _complete(
        {"denial_reason": "video_research_no_findings", "research_plan": {"topic": "tea", "status": "no_findings"}}
    )

    assert (output["claim_ids"], output["research_plan_status"]) == ([], "no_findings")


def test_complete_of_a_standard_run_records_no_research_plan_status() -> None:
    result, output = _complete({"claims": [{"id": "c1"}]})

    assert result.research_plan_status is None
    assert "research_plan_status" not in output


def test_fail_records_the_run_failed_with_its_cause() -> None:
    stored: list[tuple[str, dict[str, object]]] = []

    class Store:
        async def complete_with_output(self, run: object, *, status: str, output: dict[str, object]) -> None:
            stored.append((status, output))

    activities = IntelligenceActivities(SimpleNamespace(store=Store()))  # type: ignore[arg-type]

    async def run() -> SimpleNamespace:
        return SimpleNamespace(job_id="j", trace_context=SimpleNamespace(trace_id="t"))

    activities._run = run  # type: ignore[assignment, method-assign]
    result = asyncio.run(activities.fail("source request failed with HTTP 403"))

    assert stored == [("failed", {"denial_reason": "source request failed with HTTP 403"})]
    assert result == IntelligenceLoopResult(
        state="failed", job_id="j", trace_id="t", denial_reason="source request failed with HTTP 403"
    )


def _activity_error(*causes: BaseException) -> ActivityError:
    """An activity failure as the workflow sees it: each cause wraps the next."""
    error = ActivityError(
        "Activity task failed",
        scheduled_event_id=1,
        started_event_id=2,
        identity="worker",
        activity_type="salience.intelligence.fetch",
        activity_id="1",
        retry_state=RetryState.MAXIMUM_ATTEMPTS_REACHED,
    )
    outer: BaseException = error
    for cause in causes:
        outer.__cause__ = cause
        outer = cause
    return error


def test_failure_reason_is_the_activity_errors_own_words() -> None:
    error = _activity_error(ApplicationError("source request failed with HTTP 403", type="SourceFetchError"))

    assert _failure_reason(error) == "source request failed with HTTP 403"


def test_failure_reason_is_the_innermost_application_error() -> None:
    error = _activity_error(
        ApplicationError("research failed", type="RuntimeError"),
        ApplicationError("source request failed with HTTP 429", type="SourceFetchError"),
    )

    assert _failure_reason(error) == "source request failed with HTTP 429"


def test_failure_reason_skips_an_inner_error_without_words() -> None:
    # A time budget that ran out wraps Python's TimeoutError, which has no message.
    error = _activity_error(
        ApplicationError("structured RSS search exceeded its total time budget", type="SourceFetchError"),
        ApplicationError("", type="TimeoutError"),
    )

    assert _failure_reason(error) == "structured RSS search exceeded its total time budget"


def test_failure_reason_without_an_application_error_is_the_innermost_type() -> None:
    timeout = TimeoutError("activity StartToClose timeout", type=TimeoutType.START_TO_CLOSE, last_heartbeat_details=[])
    error = _activity_error(timeout)

    assert _failure_reason(error) == "TimeoutError"


def test_failure_reason_without_any_words_is_the_raised_types_name() -> None:
    # A bare assert reaches the workflow as an ApplicationError with no message and the raised type's name.
    error = _activity_error(
        ApplicationError("", type="RuntimeError"),
        ApplicationError("", type="AssertionError"),
    )

    assert _failure_reason(error) == "AssertionError"


def test_failure_reason_quotes_a_url_without_its_query_or_fragment() -> None:
    error = _activity_error(
        ApplicationError(
            "research URL is outside the configured network scope: "
            "https://user:secret@consent.example/agree?key=secret#secret",
            type="NetworkScopeDenied",
        )
    )

    assert _failure_reason(error) == (
        "research URL is outside the configured network scope: https://consent.example/agree"
    )
