"""The two runs of a video on real Temporal, PostgreSQL and FFmpeg, with stand-in tools."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from temporalio import activity
from temporalio.client import Client, WorkflowExecutionStatus, WorkflowHandle
from temporalio.service import RPCError
from temporalio.worker import Worker

from salience.base.store import utcnow
from salience.studio.bench import Bench
from salience.studio.contracts import Cancelled, Job, Option, Order, ToolBroken
from salience.studio.edit.master import check_master
from salience.studio.finish import assembled, edit_list
from salience.studio.maker import Maker
from salience.studio.postgres import PostgresStudioStore
from salience.studio.production import Production, RedoShot, VideoSettings
from salience.workflows.intelligence import HEARTBEAT_THROTTLE
from salience.workflows.persistence import CanonicalJobStore, CanonicalRun
from salience.workflows.video import (
    VideoActivities,
    VideoEnding,
    VideoFollowUpWorkflow,
    VideoRequest,
    VideoResult,
    VideoWorkflow,
    VideoWorkflowState,
)
from support.studio_bench import bench
from support.studio_clips import ffprobe, needs_ffmpeg
from support.studio_postgres import PostgresWorld, ledger, sql
from support.studio_productions import DOLLAR
from support.studio_standins import Footage
from support.studio_tools import PAID
from support.studio_whole import CLAIMS, Studio, moving_clips, wanted

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
TEMPORAL_TARGET = os.environ.get("TEST_TEMPORAL_TARGET", "")

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    return moving_clips(tmp_path_factory.mktemp("clips"))


class PaidMaker(Footage):
    """A maker of clips that takes money. Its jobs wait until the test lets them finish."""

    def __init__(self, clips: list[Path], cancel: str = "never", **card: Any) -> None:
        fields = {"name": "Paid maker", "origin": "generated", "charge": PAID, "same_key_same_job": False}
        super().__init__(clips, "paid-maker", cancel=cancel, **fields | card)
        self.finished = asyncio.Event()
        self.reached = asyncio.Event()
        self.cancels = 0

    async def plan(self, order: Order, out_dir: Path) -> Any:
        plan = await super().plan(order, out_dir)
        clip = self.clips[0 if order.wanted.startswith("A robot") else 1]  # type: ignore[union-attr]
        option = Option(settings={"clip": str(clip)}, price_micros=DOLLAR // 10)
        return plan.model_copy(update={"options": (option,)})

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        await super().start(order, option, key, out_dir)
        self.reached.set()
        return Job(job_id=key, state="working")

    async def look(self, job_id: str, out_dir: Path) -> Job:
        if not self.finished.is_set():
            return Job(job_id=job_id, state="working")
        job = await super().look(job_id, out_dir)
        return job.model_copy(update={"charged_micros": DOLLAR // 20})

    async def cancel(self, job_id: str) -> Cancelled:
        self.cancels += 1
        return Cancelled(result="cancelled" if self.card.cancel == "any_time" else "still_running")


class World:
    """One program with its own task queue. Every workflow it starts is ended with it."""

    def __init__(self, folder: Path, studio: Studio, client: Client, rows: PostgresWorld) -> None:
        self.folder, self.studio, self.client, self.rows = folder, studio, client, rows
        self.queue = f"studio-{uuid4().hex}"
        self.jobs = CanonicalJobStore(DATABASE_URL)
        self.handles: list[WorkflowHandle[Any, Any]] = []

    def new_bench(self) -> Bench:
        # The database's times are real, so the maker's clock has to be too.
        return bench(self.folder, self.studio.tools, store=self.rows.store, claims=CLAIMS, clock=utcnow)

    @asynccontextmanager
    async def worker(self) -> AsyncIterator[Maker]:
        """A worker that remembers nothing of the ones before it."""
        maker = Maker(self.new_bench())
        activities = VideoActivities(VideoWorkflowState(self.jobs, maker, beat_seconds=0.2))
        names = "begin write price speak shots shoot music edit inspect stop follow_up complete".split()
        async with Worker(
            self.client,
            task_queue=self.queue,
            workflows=[VideoWorkflow, VideoFollowUpWorkflow],
            activities=[getattr(activities, name) for name in names],
            max_heartbeat_throttle_interval=HEARTBEAT_THROTTLE,
        ):
            yield maker

    async def order(self, limit: int | None = None, **changes: Any) -> Production:
        empty = wanted(**changes).model_dump(exclude={"production_id", "workspace_id", "content_program_id"})
        return await self.rows.video(limit, **empty | changes)

    async def begin(
        self, video: Production, phase: str, revision: int | None = None
    ) -> tuple[WorkflowHandle[Any, VideoResult], CanonicalRun]:
        workflow_id = f"video-{uuid4()}"
        run = await self.jobs.create_video_run(
            workflow_run_id=workflow_id,
            task_queue=self.queue,
            workspace_id=video.workspace_id,
            content_program_id=video.content_program_id,
            production_id=video.production_id,
            phase=phase,
            revision=revision,
            idempotency_key=workflow_id,
            dry_run=False,
        )
        handle = await self.client.start_workflow(
            VideoWorkflow.run,
            VideoRequest(video.production_id, phase, revision),
            id=workflow_id,
            task_queue=self.queue,
        )
        self.handles += [handle, self.client.get_workflow_handle(f"{workflow_id}-jobs")]
        return handle, run

    async def run(self, video: Production, phase: str, revision: int | None = None) -> dict[str, Any]:
        handle, run = await self.begin(video, phase, revision)
        result = await asyncio.wait_for(handle.result(), 120)
        snapshot = await self.jobs.job_snapshot(str(run.job_id))
        assert snapshot is not None and snapshot.output_payload == result.output
        assert snapshot.state == result.state
        return result.output

    async def end(self) -> None:
        for handle in self.handles:
            try:
                await handle.terminate("the test has ended")
            except RPCError:
                pass  # it had ended, or was never there


@pytest_asyncio.fixture
async def world(tmp_path: Path, clips: list[Path]) -> AsyncIterator[World]:
    here = World(tmp_path, Studio(clips), await Client.connect(TEMPORAL_TARGET), await PostgresWorld.make())
    yield here
    await here.end()


async def until(what: Callable[[], Awaitable[bool]], seconds: float = 60) -> None:
    async with asyncio.timeout(seconds):
        while not await what():
            await asyncio.sleep(0.1)


async def test_a_brief_ends_in_a_real_video(world: World) -> None:
    video = await world.order()
    async with world.worker() as maker:
        plan = await world.run(video, "plan")
        assert (plan["state"], plan["denial_reason"], plan["plan"]["price_micros"]) == ("succeeded", None, 0)
        assert plan["revision"] == plan["plan"]["revision"] and plan["video_sha256"] is None
        made = await world.run(video, "make", plan["revision"])
        assert (made["state"], made["denial_reason"]) == ("succeeded", None)
        assert (made["seconds"], made["spent_micros"], made["revision"]) == (12.0, 0, plan["revision"])
        assert made["doing"] == "The video is made and checked."
        assert plan["took"].keys() == {"write", "price"}
        assert made["took"].keys() == {"speak", "shot-1", "shot-2", "music", "edit", "inspect"}
        assert all(0 < seconds < 120 for seconds in made["took"].values())
        assert {check["status"] for check in made["checks"]} == {"pass"} and len(made["credits"]) == 4
        path = maker.bench.files.path(made["video_sha256"])
        shape = ffprobe(path, "stream=codec_name,width,height,nb_frames", "-select_streams", "v")
        assert shape == ["h264", "1080", "1920", "360"]
        step = maker.step(video.production_id)
        whole = assembled(await step.video(), await step.takes())
        async with step.scratch() as folder:
            checks = await check_master(step.media, path, await edit_list(step, whole, folder))
        assert {check.status for check in checks} == {"pass"}

        # And one shot is made again by order: the others keep their files.
        before = {take.part: take.file_sha256 for take in await step.takes()}
        changed = await step.store.change(
            video.production_id,
            expected_revision=made["revision"],
            changes=[RedoShot(shot_id="shot-1")],
            changed_by="owner",
        )
        again = await world.run(changed, "make", changed.revision)
        assert again["state"] == "succeeded" and again["video_sha256"] != made["video_sha256"]
        takes = await step.takes()
        assert len(takes) == len(before) + 1
        assert {take.part: take.file_sha256 for take in takes[:-1]} == before


async def test_a_video_that_was_changed_since_the_yes_is_not_made(world: World) -> None:
    video = await world.order()
    async with world.worker():
        await world.run(video, "plan")
        made = await world.run(video, "make", 1)
        assert (made["state"], made["denial_reason"]) == (
            "denied",
            "The video was changed after it was approved. Look at the plan again before it is made.",
        )
        unplanned = await world.run(await world.order(), "make")
        assert unplanned["denial_reason"] == "This video has no plan yet, so it cannot be made."


async def test_a_worker_that_is_restarted_in_the_middle_goes_on_without_repeating(world: World) -> None:
    video = await world.order()
    async with world.worker():
        await world.run(video, "plan")
    second = asyncio.Event()

    async def hangs(order: Any) -> None:
        # The first shot is made. The worker is stopped while it fetches the second one.
        if order.wanted.startswith("A person"):
            second.set()
            await asyncio.sleep(600)

    async with world.worker():
        world.studio.footage.hook = hangs
        handle, _ = await world.begin(video, "make")

        async def first_is_ready() -> bool:
            takes = await world.rows.store.takes(video.production_id)
            return second.is_set() and any(take.part == "shot:shot-1" and take.state == "ready" for take in takes)

        await until(first_is_ready)
    world.studio.footage.hook = None
    before = {take.take_id: take.file_sha256 for take in await world.rows.store.takes(video.production_id)}
    async with world.worker():
        made = (await asyncio.wait_for(handle.result(), 120)).output
    assert made["state"] == "succeeded"
    takes = await world.rows.store.takes(video.production_id)
    ready = [take.part for take in takes if take.state == "ready"]
    assert sorted(ready) == ["line:line-1", "line:line-2", "music", "shot:shot-1", "shot:shot-2"]
    assert {take.take_id: take.file_sha256 for take in takes if take.take_id in before} == before
    assert len(world.studio.voice.orders) == 2


# --- Stops


@pytest.mark.parametrize("tool", ["writer", "voice", "search", "footage", "tunes", "titles", "ear"])
async def test_a_stop_reaches_whatever_is_being_done(
    world: World, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    planning = tool in ("writer", "voice", "search")
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    async with world.worker() as maker:
        if not planning:
            await world.run(video, "plan")
        reached, ended = asyncio.Event(), asyncio.Event()

        async def hangs(order: Any) -> None:
            reached.set()
            try:
                await asyncio.sleep(600)
            finally:
                ended.set()

        if tool == "search":
            # Looking for footage starts no job. It is the slowest thing that a plan waits for.
            monkeypatch.setattr(world.studio.footage, "plan", lambda order, _: hangs(order))
        else:
            getattr(world.studio, tool).hook = hangs
        handle, run = await world.begin(video, "plan" if planning else "make")
        await asyncio.wait_for(reached.wait(), 90)
        await handle.signal(VideoWorkflow.request_cancellation)
        result = await asyncio.wait_for(handle.result(), 30)
        assert (result.state, result.output["denial_reason"], ended.is_set()) == ("cancelled", None, True)
        snapshot = await world.jobs.job_snapshot(str(run.job_id))
        assert snapshot is not None and snapshot.state == "cancelled"
        # Nothing is left running, and nothing is left on the disk but what is kept.
        assert not any(take.unfinished for take in await world.rows.store.takes(video.production_id))
        assert not maker.bench.locks and list((maker.bench.folder / "scratch").iterdir()) == []


async def test_a_step_that_ends_well_in_the_moment_of_a_stop_leads_to_no_other(world: World) -> None:
    """Only the workflow is real here: the step in progress hears of the stop and finishes all the same."""
    done: list[str] = []
    reached = asyncio.Event()

    def quick(name: str) -> Any:
        @activity.defn(name=f"salience.video.{name}")
        async def step(request: Any) -> Any:
            done.append(name)
            return []

        return step

    @activity.defn(name="salience.video.speak")
    async def speak(request: Any) -> None:
        done.append("speak")
        reached.set()
        while not activity.is_cancelled():
            activity.heartbeat()
            try:
                await asyncio.sleep(0.1)
            except asyncio.CancelledError:
                return

    @activity.defn(name="salience.video.complete")
    async def complete(ending: VideoEnding) -> VideoResult:
        done.append(ending.state)
        return VideoResult(state=ending.state, job_id="", trace_id="", output={})

    async with Worker(
        world.client,
        task_queue=world.queue,
        workflows=[VideoWorkflow],
        activities=[*(quick(name) for name in ("begin", "shots", "stop")), speak, complete],
        max_heartbeat_throttle_interval=HEARTBEAT_THROTTLE,
    ):
        handle = await world.client.start_workflow(
            VideoWorkflow.run, VideoRequest("a-video", "make"), id=f"video-{uuid4()}", task_queue=world.queue
        )
        world.handles.append(handle)
        await asyncio.wait_for(reached.wait(), 20)
        await handle.signal(VideoWorkflow.request_cancellation)
        result = await asyncio.wait_for(handle.result(), 30)
    assert done == ["begin", "speak", "stop", "cancelled"] and result.state == "cancelled"


def paid() -> VideoSettings:
    tools: Any = {"shot": ("paid-maker",)}
    return VideoSettings(aspect="1:1", tools=tools, item_limit_micros=DOLLAR)


async def paid_video(world: World, maker: PaidMaker) -> Production:
    world.studio.footage = maker
    return await world.order(DOLLAR, settings=paid())


async def test_a_paid_job_that_can_be_cancelled_is_cancelled_and_costs_nothing(world: World, clips: list[Path]) -> None:
    service = PaidMaker(clips, cancel="any_time")
    video = await paid_video(world, service)
    async with world.worker():
        plan = await world.run(video, "plan")
        assert plan["plan"]["price_micros"] == 2 * DOLLAR // 10
        handle, _ = await world.begin(video, "make")
        await asyncio.wait_for(service.reached.wait(), 60)
        await until(lambda: _working(world, video))
        await handle.signal(VideoWorkflow.request_cancellation)
        output = (await asyncio.wait_for(handle.result(), 30)).output
    assert output["state"] == "cancelled" and output["spent_micros"] == 0
    assert {(one["result"], one["goes_on"]) for one in output["stopped"]} == {("cancelled", False)}
    assert output["stopped"][0]["says"].endswith("it was cancelled, and costs nothing.")


async def _working(world: World, video: Production) -> bool:
    takes = await world.rows.store.takes(video.production_id)
    return any(take.state == "working" for take in takes)


async def test_a_paid_job_that_goes_on_is_watched_to_its_end_by_any_worker(world: World, clips: list[Path]) -> None:
    service = PaidMaker(clips)
    video = await paid_video(world, service)
    async with world.worker():
        await world.run(video, "plan")
        handle, _ = await world.begin(video, "make")
        await until(lambda: _working(world, video))
        await handle.signal(VideoWorkflow.request_cancellation)
        output = (await asyncio.wait_for(handle.result(), 30)).output
        assert (output["state"], output["stopped"][0]["result"]) == ("cancelled", "still_running")
        assert output["spent_micros"] >= DOLLAR // 10  # what is still held counts
        jobs = world.client.get_workflow_handle(f"{handle.id}-jobs")
        assert (await jobs.describe()).status == WorkflowExecutionStatus.RUNNING
    # The worker is gone, and the job ends while nobody looks.
    service.finished.set()
    async with world.worker() as maker:
        await asyncio.wait_for(jobs.result(), 60)
        takes = [take for take in await world.rows.store.takes(video.production_id) if take.paid]
        assert takes and {(take.state, take.charged_micros) for take in takes} == {("ready", DOLLAR // 20)}
        for take in takes:
            assert take.file_sha256 is not None and maker.bench.files.path(take.file_sha256).is_file()
            assert ledger(take)["entries"] == [("settled", DOLLAR // 20)] or ledger(take)["status"] != "held"
    assert len(service.orders) == len(takes)


async def test_a_paid_take_whose_outcome_is_unknown_asks_a_person_once(world: World, clips: list[Path]) -> None:
    service = PaidMaker(clips)

    async def lost(order: Any) -> None:
        raise ToolBroken("Paid maker did not answer.", may_have_started=True)

    video = await paid_video(world, service)
    async with world.worker():
        await world.run(video, "plan")
        service.hook = lost
        for _ in range(2):
            output = await world.run(video, "make")
            assert output["state"] == "denied"
            assert "Nobody can tell whether Paid maker made this: Shot" in output["denial_reason"]
    takes = [take for take in await world.rows.store.takes(video.production_id) if take.paid]
    assert {take.state for take in takes} == {"unknown"} and len(service.orders) == len(takes)
    ((held,),) = sql(
        "SELECT count(*) FROM budget_reservations WHERE budget_id = %s AND status = 'reserved'", (video.budget_id,)
    )
    assert held == len(takes)


async def test_a_failure_says_why_and_ends_the_other_shot(world: World) -> None:
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    ended = asyncio.Event()

    async def one_hangs(order: Any) -> None:
        if order.wanted.startswith("A person"):
            try:
                await asyncio.sleep(600)
            finally:
                ended.set()

    async with world.worker():
        await world.run(video, "plan")
        world.studio.footage.hook = one_hangs
        world.studio.eye.by_itself = 0.0
        output = await world.run(video, "make")
    assert output["state"] == "denied" and ended.is_set()
    assert output["denial_reason"].startswith("Shot 1 (A robot arm welds a car door) could not be made.")
    assert output["video_sha256"] is None


async def test_a_job_row_belongs_to_one_request(world: World) -> None:
    video, other = await world.order(), await world.order()
    fields: dict[str, Any] = {
        "workflow_run_id": f"video-{uuid4()}",
        "task_queue": world.queue,
        "workspace_id": video.workspace_id,
        "content_program_id": video.content_program_id,
        "production_id": video.production_id,
        "phase": "plan",
        "revision": 1,
        "idempotency_key": f"key-{uuid4()}",
        "dry_run": False,
    }
    first = await world.jobs.create_video_run(**fields)
    again = await world.jobs.create_video_run(**fields | {"workflow_run_id": "another"})
    assert (again.job_id, again.workflow_run_id) == (first.job_id, first.workflow_run_id)
    assert (await world.jobs.run_for_workflow(first.workflow_run_id)).job_id == first.job_id
    assert sql("SELECT job_type, state FROM jobs WHERE id = %s", (first.job_id,)) == [("video_production", "running")]
    with pytest.raises(ValueError, match="different video request"):
        await world.jobs.create_video_run(**fields | {"production_id": other.production_id})
    with pytest.raises(KeyError):
        await world.jobs.create_video_run(**fields | {"production_id": str(uuid4()), "idempotency_key": "x"})
