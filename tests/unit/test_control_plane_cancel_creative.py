from dataclasses import replace

import pytest

from salience.api.dependencies import ControlCreativeRun, InMemoryControlPlane


@pytest.mark.asyncio
async def test_in_memory_cancel_creative_marks_cancelled_once() -> None:
    plane = InMemoryControlPlane()
    run = ControlCreativeRun(job_id="job-1", state="running", dry_run=True, trace_id="t", output={})
    plane._creative_runs["job-1"] = run
    first = await plane.cancel_creative("job-1")
    assert first is not None and first.state == "cancelled"
    second = await plane.cancel_creative("job-1")
    assert second == first
    assert await plane.cancel_creative("missing") is None
    assert replace(run, state="cancelled") == first
