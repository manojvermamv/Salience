"""Once a run is to end, nothing is begun any more, whatever breaks or restarts in that moment."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from temporalio.client import Client, WorkflowHandle
from temporalio.worker import UnsandboxedWorkflowRunner

from salience.studio.bench import Held, Trouble
from salience.studio.contracts import Job
from salience.studio.maker import Maker
from salience.studio.production import Production
from salience.workflows import video as video_module
from salience.workflows.video import VideoWorkflow
from support.studio_clips import needs_ffmpeg
from support.studio_postgres import PostgresWorld, sql
from support.studio_runs import TEMPORAL_TARGET, PaidMaker, World, paid_video, until
from support.studio_whole import Studio, moving_clips

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]

LIMIT = timedelta(seconds=15)
ENDINGS = pytest.mark.parametrize("ending", ["stop", "limit"])
AT_THE_END = {"ending", "stop", "complete"}


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    return moving_clips(tmp_path_factory.mktemp("clips"))


@pytest_asyncio.fixture
async def world(tmp_path: Path, clips: list[Path]) -> AsyncIterator[World]:
    here = World(tmp_path, Studio(clips), await Client.connect(TEMPORAL_TARGET), await PostgresWorld.make())
    yield here
    await here.end()


class Making:
    """A run whose two paid clips are being made, and that is about to be stopped or to reach its limit."""

    def __init__(self, world: World, ending: str, monkeypatch: pytest.MonkeyPatch, clips: list[Path]) -> None:
        self.world, self.ending, self.patch = world, ending, monkeypatch
        self.service = world.studio.footage = PaidMaker(clips)  # before there is a worker, which looks at it once
        self.video: Production
        self.handle: WorkflowHandle[Any, Any]
        self.job_id = ""
        self.began = 0.0

    def worker(self) -> Any:
        # Without the sandbox, so that the short limit counts in it too.
        return self.world.worker(workflow_runner=UnsandboxedWorkflowRunner())

    async def plan(self) -> None:
        self.video = await paid_video(self.world, self.service)
        assert (await self.world.run(self.video, "plan"))["state"] == "succeeded"
        if self.ending == "limit":
            self.patch.setattr(video_module, "VIDEO_LIMIT", LIMIT)

    async def begin(self) -> None:
        self.began = asyncio.get_running_loop().time()
        self.handle, run = await self.world.begin(self.video, "make")
        self.job_id = str(run.job_id)

    async def both_are_working(self) -> bool:
        takes = await self.world.rows.store.takes(self.video.production_id)
        return sum(take.state == "working" for take in takes) == 2

    async def end(self) -> None:
        """Ask for the stop, or let the limit pass."""
        if self.ending == "stop":
            await self.handle.signal(VideoWorkflow.request_cancellation)
        else:
            left = self.began + LIMIT.total_seconds() - asyncio.get_running_loop().time()
            assert left > 0, "the limit was over before the test got here"
            await asyncio.sleep(left)

    async def is_marked(self) -> bool:
        return sql("SELECT state FROM jobs WHERE id = %s", (self.job_id,)) == [("stopping",)]

    async def result(self) -> dict[str, Any]:
        output: dict[str, Any] = (await asyncio.wait_for(self.handle.result(), 90)).output
        return output

    async def begun_after_the_end(self) -> list[str]:
        """The steps that were given out once the run knew that it was over."""
        known, late, first = False, [], None
        async for event in self.handle.fetch_history_events():
            first = first or event.event_time.ToDatetime()
            known = known or event.HasField("workflow_execution_signaled_event_attributes")
            if self.ending == "limit":
                known = event.event_time.ToDatetime() - first >= LIMIT
            if known and event.HasField("activity_task_scheduled_event_attributes"):
                name = event.activity_task_scheduled_event_attributes.activity_type.name
                late.append(name.removeprefix("salience.video."))
        return [name for name in late if name not in AT_THE_END]


Makes = Callable[[str], Making]


@pytest.fixture
def making(world: World, monkeypatch: pytest.MonkeyPatch, clips: list[Path]) -> Makes:
    return lambda ending: Making(world, ending, monkeypatch, clips)


def ended_well(ending: str, output: dict[str, Any]) -> bool:
    if ending == "stop":
        return output["state"] == "cancelled"
    return output["state"] == "denied" and "not finished within 2 hours" in output["denial_reason"]


@ENDINGS
@pytest.mark.parametrize("moment", ["before", "at", "after"])
async def test_a_worker_that_restarts_around_the_end_begins_nothing(making: Makes, ending: str, moment: str) -> None:
    run = making(ending)
    async with run.worker():
        await run.plan()
        await run.begin()
        await until(run.both_are_working)
        if moment == "at":
            await run.end()
        elif moment == "after":
            await run.end()
            await asyncio.sleep(0.5)
    if moment == "before":
        await run.end()
    ordered = len(run.service.orders)
    async with run.worker():
        output = await run.result()
    assert await run.begun_after_the_end() == []
    assert (len(run.service.orders), ended_well(ending, output)) == (ordered, True)


@ENDINGS
async def test_a_step_that_breaks_when_it_is_ended_is_not_tried_again(making: Makes, ending: str) -> None:
    run = making(ending)
    tries: list[str] = []

    async def breaks(self: Maker, step: Any, shot_id: str) -> None:
        tries.append(shot_id)
        try:
            await asyncio.sleep(600)
        except asyncio.CancelledError:
            raise Trouble("The clip could not be fetched.") from None

    async with run.worker():
        await run.plan()
        run.patch.setattr(Maker, "shoot", breaks)
        # A step that is told to stop is over whatever it raises. One that breaks by itself at that moment is not.
        run.patch.setattr("salience.workflows.video_steps.watched", _plain)
        await run.begin()
        await until(lambda: _has(tries, 2))
        await run.end()
        output = await run.result()
    assert await run.begun_after_the_end() == []
    assert (sorted(tries), ended_well(ending, output)) == (["shot-1", "shot-2"], True)


async def _has(tries: list[str], count: int) -> bool:
    return len(tries) >= count


async def _plain(work: Awaitable[Any], pulse: Any, *, beat: Callable[[], None], **_: Any) -> Any:
    """Runs a step with beats, and hands on whatever it raises."""
    step = asyncio.ensure_future(work)
    while not step.done():
        beat()
        try:
            await asyncio.wait({step}, timeout=0.2)
        except asyncio.CancelledError:
            step.cancel()
    return step.result()


@ENDINGS
async def test_a_clip_that_fails_after_the_end_is_not_ordered_again(making: Makes, ending: str) -> None:
    """The step may not have heard of it yet, but the store has."""
    run = making(ending)
    failing = False
    look = run.service.look

    async def fails(job_id: str, out_dir: Path) -> Job:
        if not failing:
            return await look(job_id, out_dir)
        return Job(job_id=job_id, state="failed", reason="It could not make this.", again="now", charged_micros=0)

    run.service.look = fails  # type: ignore[method-assign]
    async with run.worker():
        await run.plan()
        await run.begin()
        await until(run.both_are_working)
        await run.end()
        await until(run.is_marked, 10)
        failing = True
        output = await run.result()
    assert await run.begun_after_the_end() == []
    assert (len(run.service.orders), ended_well(ending, output)) == (2, True)


async def test_a_shot_that_breaks_because_another_one_failed_is_not_tried_again(making: Makes) -> None:
    run = making("stop")
    tries: list[str] = []

    async def shoot(self: Maker, step: Any, shot_id: str) -> None:
        tries.append(shot_id)
        if shot_id == "shot-1":
            await until(lambda: _has(tries, 2))
            raise Held("Shot 1 could not be made.")
        try:
            await asyncio.sleep(600)
        except asyncio.CancelledError:
            raise Trouble("The clip could not be fetched.") from None

    async with run.worker():
        await run.plan()
        run.patch.setattr(Maker, "shoot", shoot)
        run.patch.setattr("salience.workflows.video_steps.watched", _plain)
        await run.begin()
        output = await run.result()
    assert (output["state"], output["denial_reason"]) == ("denied", "Shot 1 could not be made.")
    assert sorted(tries) == ["shot-1", "shot-2"]


class Away(OSError):
    pass


@pytest.mark.parametrize("another_run", [False, True], ids=["alone", "beside a new run"])
async def test_a_stop_that_the_store_was_away_for_is_done_by_the_follow_up(
    making: Makes, clips: list[Path], another_run: bool
) -> None:
    run = making("stop")
    run.service = run.world.studio.footage = PaidMaker(clips, cancel="any_time")
    run.patch.setattr(video_module, "_LONGEST_PAUSE_SECONDS", 0.5)
    store, jobs = type(run.world.rows.store), type(run.world.jobs)
    is_away = False

    def away(real: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        async def asked(*args: Any, **named: Any) -> Any:
            if is_away:
                raise Away
            return await real(*args, **named)

        return asked

    async with run.worker():
        await run.plan()
        await run.begin()
        await until(run.both_are_working)
        for owner, name in ((store, "get"), (store, "takes"), (jobs, "run_for_workflow")):
            run.patch.setattr(owner, name, away(getattr(owner, name)))
        is_away = True
        await run.end()
        follow_up = run.world.client.get_workflow_handle(f"{run.handle.id}-jobs")

        async def is_followed() -> bool:
            events = [event async for event in run.handle.fetch_history_events()]
            return any(event.HasField("start_child_workflow_execution_initiated_event_attributes") for event in events)

        await until(is_followed)
        assert run.service.cancels == 0  # every try of the stop itself was in vain
        if another_run:
            other = await run.world.book(run.video, "make", None)
            sql("UPDATE jobs SET state = 'running' WHERE id = %s", (str(other.job_id),))
        is_away = False
        output = await run.result()
        assert (output["state"], output["stopped"][0]["result"]) == ("cancelled", "not_known")
        if another_run:
            await asyncio.sleep(13)  # longer than the first pause
            assert run.service.cancels == 0  # what is being made may be wanted by the new run
            return
        await asyncio.wait_for(follow_up.result(), 60)
    takes = await run.world.rows.store.takes(run.video.production_id)
    assert run.service.cancels == 2 == len(run.service.orders)
    assert [take.state for take in takes if take.part.startswith("shot")] == ["cancelled"] * 2
    assert sum(take.charged_micros or 0 for take in takes) == 0
