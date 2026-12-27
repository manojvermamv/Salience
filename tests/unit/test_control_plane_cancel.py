from dataclasses import replace
from typing import Any

import pytest

from salience.api.dependencies import ControlCreativeRun, ControlIntelligenceRun, InMemoryControlPlane
from salience.base.store_memory import InMemoryEvidence
from support.base_fakes import FakePipeline


def _with_run(plane: InMemoryControlPlane, kind: str) -> tuple[Any, Any]:
    """A run of this kind that is still going in `plane`, and the plane's way to cancel one."""
    run_type = ControlIntelligenceRun if kind == "intelligence" else ControlCreativeRun
    run = run_type(job_id="job-1", state="running", dry_run=True, trace_id="t", output={})
    getattr(plane, f"_{kind}_runs")["job-1"] = run
    return run, getattr(plane, f"cancel_{kind}")


KINDS = pytest.mark.parametrize("kind", ["intelligence", "creative"])


@KINDS
@pytest.mark.asyncio
async def test_in_memory_cancel_marks_a_run_cancelled_once(kind: str) -> None:
    run, cancel = _with_run(InMemoryControlPlane(), kind)
    first = await cancel("job-1")
    assert first is not None and first.state == "cancelled"
    second = await cancel("job-1")
    assert second == first
    assert await cancel("missing") is None
    assert replace(run, state="cancelled") == first


@KINDS
@pytest.mark.parametrize("state", ["succeeded", "denied", "failed"])
@pytest.mark.asyncio
async def test_in_memory_cancel_leaves_a_finished_run_as_it_is(kind: str, state: str) -> None:
    plane = InMemoryControlPlane()
    run, cancel = _with_run(plane, kind)
    finished = getattr(plane, f"_{kind}_runs")["job-1"] = replace(run, state=state)
    assert await cancel("job-1") == finished


@KINDS
@pytest.mark.asyncio
async def test_a_fake_run_told_to_stop_slowly_keeps_going(kind: str) -> None:
    # Like a Temporal workflow, it ends only when its work in progress has.
    pipeline = FakePipeline(InMemoryEvidence())
    pipeline.slow_cancel = True
    run, cancel = _with_run(pipeline, kind)
    assert await cancel("job-1") == run
    assert pipeline.calls == [(f"cancel_{kind}", "job-1")]
