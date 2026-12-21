"""The brief run a control plane starts keeps the goal's video intent."""

from typing import Any
from unittest.mock import AsyncMock

import pytest

from salience.api.dependencies import ControlIntelligenceRun, InMemoryControlPlane, TemporalControlPlane

INTENT: dict[str, object] = {"contract_version": "VideoIntent@v1", "objective": "o"}


@pytest.mark.asyncio
async def test_in_memory_brief_run_carries_video_intent() -> None:
    plane = InMemoryControlPlane()
    workspace = await plane.create_workspace(slug="w", display_name="W")
    program = await plane.create_content_program(
        workspace_id=workspace.workspace_id, slug="p", name="P", niche="tea"
    )
    run = await plane.start_content_brief(
        opportunity_id="opp-1",
        content_program_id=program.content_program_id,
        idempotency_key="k1",
        dry_run=True,
        video_intent=INTENT,
    )
    assert run.output["video_intent"] == INTENT
    plain = await plane.start_content_brief(
        opportunity_id="opp-1", content_program_id=program.content_program_id, idempotency_key="k2", dry_run=True
    )
    assert "video_intent" not in plain.output


@pytest.mark.asyncio
@pytest.mark.parametrize("intent", [INTENT, None])
async def test_temporal_brief_run_forwards_video_intent(intent: dict[str, object] | None) -> None:
    plane = TemporalControlPlane(database_url="postgresql://unused", temporal_target="unused", task_queue="q")
    plane._intelligence = AsyncMock()  # type: ignore[assignment]
    plane._intelligence.opportunity_details = AsyncMock(return_value={"workspace_id": "w1", "niche": "tea"})
    seen: dict[str, Any] = {}

    async def start_intelligence(**kwargs: Any) -> ControlIntelligenceRun:
        seen.update(kwargs)
        return ControlIntelligenceRun(job_id="j1", state="running", dry_run=True, trace_id="t")

    plane.start_intelligence = start_intelligence  # type: ignore[method-assign]
    await plane.start_content_brief(
        opportunity_id="opp-1", content_program_id="p1", idempotency_key="k", dry_run=True, video_intent=intent
    )
    assert seen == {
        "workspace_id": "w1",
        "content_program_id": "p1",
        "niche": "tea",
        "dry_run": True,
        "idempotency_key": "k",
        "selected_opportunity_id": "opp-1",
        "video_intent": intent,
    }
