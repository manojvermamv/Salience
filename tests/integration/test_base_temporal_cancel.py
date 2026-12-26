"""TemporalControlPlane.cancel_intelligence and cancel_creative against the local Temporal: what counts as nothing
to cancel."""

import os
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from temporalio.service import RPCError, RPCStatusCode

from salience.api.dependencies import ControlCreativeRun, ControlIntelligenceRun, TemporalControlPlane

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
TEMPORAL_TARGET = os.environ.get("TEST_TEMPORAL_TARGET", "")
KINDS = pytest.mark.parametrize("kind", ["intelligence", "creative"])


def cancel(kind: str, workflow_run_id: str | None, state: str = "running") -> Callable[[str], Awaitable[object]]:
    """The way to cancel a run of this kind, in a control plane whose job row is in `state` and points at
    `workflow_run_id`."""
    control = TemporalControlPlane(
        database_url=DATABASE_URL, temporal_target=TEMPORAL_TARGET, task_queue=f"base-cancel-{uuid4().hex}"
    )
    run_type = ControlIntelligenceRun if kind == "intelligence" else ControlCreativeRun
    run = run_type(job_id="job-1", state=state, dry_run=True, trace_id="t", output={})
    setattr(control, f"get_{kind}", AsyncMock(return_value=run))
    control._store = SimpleNamespace(
        workflow_run_id_for_job=AsyncMock(return_value=workflow_run_id),
        end_lost_run=AsyncMock(return_value=False),  # it was booked just now
    )
    control._has_a_worker = AsyncMock(return_value=True)
    return getattr(control, f"cancel_{kind}")


@KINDS
@pytest.mark.asyncio
async def test_cancel_a_run_whose_workflow_never_started_sends_nothing(kind: str) -> None:
    # The job row exists but Temporal has no such workflow: NOT_FOUND means there is nothing to cancel.
    assert await cancel(kind, f"control-{kind}-missing-{uuid4()}")("job-1") is None


@KINDS
@pytest.mark.parametrize("state", ["running", "succeeded", "cancelled"])
@pytest.mark.asyncio
async def test_cancel_a_run_without_a_workflow_or_already_finished_sends_nothing(
    monkeypatch, kind: str, state: str
) -> None:
    monkeypatch.setattr(
        "salience.workflows.control_plane.Client.connect",
        AsyncMock(side_effect=AssertionError("nothing to signal, so Temporal is not called")),
    )
    answer = await cancel(kind, None if state == "running" else "control-finished", state)("job-1")
    assert answer is None if state == "running" else answer.state == state


# Only research has a workflow of its own to signal: a video is stopped by its own way, and nothing else runs.
@pytest.mark.parametrize("kind", ["intelligence"])
@pytest.mark.asyncio
async def test_cancel_sends_the_workflows_own_signal(monkeypatch, kind: str) -> None:
    handle = SimpleNamespace(signal=AsyncMock())
    client = SimpleNamespace(get_workflow_handle=lambda workflow_id: handle)
    monkeypatch.setattr("salience.workflows.control_plane.Client.connect", AsyncMock(return_value=client))
    answer = await cancel(kind, "control-running")("job-1")
    assert answer.state == "running"
    (signal,), _ = handle.signal.await_args
    assert signal.__qualname__ == "IntelligenceLoopWorkflow.request_cancellation"


@pytest.mark.parametrize("kind", ["intelligence"])
@pytest.mark.asyncio
async def test_cancel_still_raises_other_temporal_errors(monkeypatch, kind: str) -> None:
    handle = SimpleNamespace(
        signal=AsyncMock(side_effect=RPCError("temporal is down", RPCStatusCode.UNAVAILABLE, b""))
    )
    client = SimpleNamespace(get_workflow_handle=lambda workflow_id: handle)
    monkeypatch.setattr("salience.workflows.control_plane.Client.connect", AsyncMock(return_value=client))
    with pytest.raises(RPCError):
        await cancel(kind, f"control-{kind}-unreachable")("job-1")
