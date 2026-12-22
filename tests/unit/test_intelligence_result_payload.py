"""A research run's output records the ids of the claims it proposed and, for a video run, its research plan's
status."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from salience.workflows.intelligence import (
    IntelligenceActivities,
    IntelligenceLoopResult,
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
