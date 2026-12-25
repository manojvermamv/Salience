"""What still goes on is asked of the work, whatever its cycle says, and a run that is gone for good counts as ended."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from support.steady import OWNER, WS, Env
from support.video_pipeline import WS as VIDEO_WS
from support.video_pipeline import build
from unit.test_base_stop_proof import SPENDING, making_with_a_paid_job, of

OVER: Any = ("completed", "ended_at_ceiling", "ended_empty", "rejected", "failed", "stopped")


@pytest.mark.asyncio
@pytest.mark.parametrize("state", OVER)
@pytest.mark.parametrize("lost", [True, False])
async def test_a_paid_job_without_an_end_is_never_quiet(state: Any, lost: bool) -> None:
    env = await build("draft", **SPENDING)
    env.pipeline.shot_micros = 400_000
    cycle, take = await making_with_a_paid_job(env)
    if lost:
        await env.videos.take_outcome_unknown(take.take_id, "The service forgot it.", job_id="job-1")
    await env.store.save_cycle(replace(await env.store.get_cycle(cycle.cycle_id), state=state), [])
    status = await env.panic.status(VIDEO_WS)
    assert status.all_quiet is False
    run, paid = of(status.work, "cannot_stop")
    assert "this goes on although it was to be over" in run.says
    assert paid.may_cost_micros == 400_000 and paid.says.endswith("may still cost up to $0.40.")
    # A stop has the run stopped, and names what it cannot stop.
    result = await env.panic.stop_all(VIDEO_WS, OWNER, "Enough")
    assert of(result.work, "cannot_stop") == [paid]
    assert (await env.panic.status(VIDEO_WS)).all_quiet is False


@pytest.mark.asyncio
async def test_open_work_that_cannot_be_read_is_not_quiet(monkeypatch: Any) -> None:
    env = Env()
    await env.start()

    async def broken(workspace_id: str) -> Any:
        raise RuntimeError("no")

    monkeypatch.setattr(env.panic._open_work, "takes", broken)
    status = await env.panic.status(WS)
    assert status.all_quiet is False and "could not be read" in status.work[0].says


async def stopped_with_a_lost_run(env: Env) -> Any:
    env.pipeline.stall.add("research")
    env.pipeline.slow_cancel = True
    cycle = await env.start()
    await env.panic.stop_all(WS, OWNER, "Enough")
    env.pipeline.lost.add(cycle.data["research_job_id"])
    return cycle


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["stop all", "end the cycle"])
async def test_a_run_that_was_lost_after_it_was_asked_to_stop_is_ended_by_the_next_stop(how: str) -> None:
    env = Env()
    cycle = await stopped_with_a_lost_run(env)
    env.clock.forward(hours=1)
    status = await env.panic.status(WS)
    assert status.all_quiet is False and "Stop it again to have it looked for." in status.work[0].says
    for _ in range(2):
        if how == "stop all":
            await env.panic.stop_all(WS, OWNER, "Again")
        else:
            await env.orch.end(cycle.cycle_id, OWNER)
    status = await env.panic.status(WS)
    assert status.all_quiet is True and status.work == []
    lines = [line for line in await env.lines(cycle) if "was lost" in line]
    assert lines == [
        "The run of the research step was lost: the program that runs the steps does not know it any more, so it has stopped."
    ]


@pytest.mark.asyncio
async def test_a_run_that_only_takes_long_to_stop_is_not_ended_and_writes_nothing_new() -> None:
    env = Env()
    cycle = await stopped_with_a_lost_run(env)
    env.pipeline.lost.clear()
    before = await env.lines(cycle)
    env.clock.forward(hours=1)
    await env.orch.end(cycle.cycle_id, OWNER)
    assert await env.lines(cycle) == before and (await env.panic.status(WS)).all_quiet is False


@pytest.mark.asyncio
async def test_a_lost_run_is_forgotten_and_the_step_is_begun_anew_at_once() -> None:
    env = Env()
    env.pipeline.stall.add("research")
    env.pipeline.slow_cancel = True
    cycle = await env.start()
    env.pipeline.lost.add(cycle.data["research_job_id"])
    env.pipeline.stall.clear()
    cycle = await env.tick(cycle, minutes=16)
    cycle = await env.tick(cycle, times=3, minutes=2)
    assert (cycle.state, len(env.pipeline.research_keys)) == ("completed", 2)
    assert sum("was lost" in line for line in await env.lines(cycle)) == 1


@pytest.mark.asyncio
async def test_a_stop_that_cannot_be_sent_is_tried_with_growing_waits_and_told_once(monkeypatch: Any) -> None:
    env = Env()
    env.pipeline.stall.add("research")
    cycle = await env.start()
    tries: list[Any] = []

    async def refused(job_id: str) -> Any:
        tries.append(env.clock())
        raise RuntimeError("no")

    monkeypatch.setattr(env.pipeline, "cancel_intelligence", refused)
    cycle = await env.tick(cycle, minutes=16)
    for _ in range(300):
        cycle = await env.tick(cycle, minutes=2)
    assert (cycle.state, cycle.hold_cause, cycle.retry_at) == ("held", "needs_owner", None)
    assert len(tries) < 8 and len(env.pipeline.research_keys) == 1
    waits = [later - earlier for earlier, later in zip(tries, tries[1:], strict=False)]
    assert waits == sorted(waits)
    lines = await env.lines(cycle)
    assert sum("could not be asked to stop" in line for line in lines) <= 2 and len(lines) < 9
    assert len(await env.notices()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [0, 1, 9])
async def test_one_press_of_stop_all_says_once_that_a_run_could_not_be_asked(monkeypatch: Any, fails: int) -> None:
    """The runner comes to the cycle after its goal was stopped, and before stop-all does."""
    env = Env()
    env.pipeline.stall.add("research")
    env.pipeline.slow_cancel = True
    cycle = await env.start()
    asked: list[str] = []
    cancel, end = env.pipeline.cancel_intelligence, env.orch.end

    async def away(job_id: str) -> Any:
        asked.append(job_id)
        if len(asked) <= fails:
            raise RuntimeError("no")
        return await cancel(job_id)

    async def runner_first(*args: Any, **kwargs: Any) -> Any:
        await env.orch.tick()
        return await end(*args, **kwargs)

    monkeypatch.setattr(env.pipeline, "cancel_intelligence", away)
    monkeypatch.setattr(env.orch, "end", runner_first)
    await env.panic.stop_all(WS, OWNER, "Enough")
    failed, went_out = "could not be asked to stop", "was asked to stop"

    async def told() -> list[int]:
        lines = await env.lines(cycle)
        return [sum(words in line for line in lines) for words in (failed, went_out)]

    assert len(asked) == (2 if fails else 1)  # one that failed is tried once more
    assert await told() == {0: [0, 1], 1: [1, 1], 9: [1, 0]}[fails]
    if fails == 9:
        env.clock.forward(seconds=5)
        await env.panic.stop_all(WS, OWNER, "Again")
        assert await told() == [2, 0]  # a new press is answered anew
