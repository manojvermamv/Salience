"""TemporalControlPlane.cancel_creative against the local Temporal: what counts as nothing to cancel."""

import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from temporalio.service import RPCError, RPCStatusCode

from salience.api.dependencies import ControlCreativeRun, TemporalControlPlane

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
TEMPORAL_TARGET = os.environ.get("TEST_TEMPORAL_TARGET", "")


def plane(workflow_run_id: str | None) -> TemporalControlPlane:
    """A control plane whose job row is running and points at `workflow_run_id`."""
    control = TemporalControlPlane(
        database_url=DATABASE_URL, temporal_target=TEMPORAL_TARGET, task_queue=f"base-cancel-{uuid4().hex}"
    )
    running = ControlCreativeRun(job_id="job-1", state="running", dry_run=True, trace_id="t", output={})
    control.get_creative = AsyncMock(return_value=running)  # type: ignore[method-assign]
    control._store = SimpleNamespace(workflow_run_id_for_job=AsyncMock(return_value=workflow_run_id))
    return control


@pytest.mark.asyncio
async def test_cancel_creative_whose_workflow_never_started_sends_nothing() -> None:
    # The job row exists but Temporal has no such workflow: NOT_FOUND means there is nothing to cancel.
    assert await plane(f"control-creative-missing-{uuid4()}").cancel_creative("job-1") is None


@pytest.mark.asyncio
async def test_cancel_creative_without_a_workflow_id_sends_nothing(monkeypatch) -> None:
    monkeypatch.setattr(
        "salience.api.dependencies.Client.connect",
        AsyncMock(side_effect=AssertionError("nothing to signal, so Temporal is not called")),
    )
    assert await plane(None).cancel_creative("job-1") is None


@pytest.mark.asyncio
async def test_cancel_creative_still_raises_other_temporal_errors(monkeypatch) -> None:
    handle = SimpleNamespace(
        signal=AsyncMock(side_effect=RPCError("temporal is down", RPCStatusCode.UNAVAILABLE, b""))
    )
    client = SimpleNamespace(get_workflow_handle=lambda workflow_id: handle)
    monkeypatch.setattr("salience.api.dependencies.Client.connect", AsyncMock(return_value=client))
    with pytest.raises(RPCError):
        await plane("control-creative-unreachable").cancel_creative("job-1")
