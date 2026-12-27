"""One program on real Temporal and PostgreSQL, with stand-in tools and a maker that takes money."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from temporalio.client import Client, WorkflowHandle
from temporalio.service import RPCError
from temporalio.worker import Worker

from salience.shared.clock import utcnow
from salience.studio.bench import Bench
from salience.studio.contracts import Cancelled, Job, Option, Order
from salience.studio.maker import Maker
from salience.studio.production import Production, VideoSettings
from salience.workflows.intelligence import HEARTBEAT_THROTTLE
from salience.workflows.persistence import CanonicalJobStore, CanonicalRun
from salience.workflows.video import VideoFollowUpWorkflow, VideoRequest, VideoResult, VideoWorkflow
from salience.workflows.video_steps import VideoActivities, VideoWorkflowState
from support.studio_bench import bench
from support.studio_postgres import PostgresWorld
from support.studio_productions import DOLLAR
from support.studio_standins import Footage
from support.studio_tools import PAID
from support.studio_whole import CLAIMS, Studio, wanted

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
TEMPORAL_TARGET = os.environ.get("TEST_TEMPORAL_TARGET", "")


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
        self.plans: dict[str, str] = {}  # by production, the job of the plan that the next "make" has a yes to
        self.dry_run = False

    def new_bench(self) -> Bench:
        # The database's times are real, so the maker's clock has to be too.
        return bench(self.folder, self.studio.tools, store=self.rows.store, claims=CLAIMS, clock=utcnow)

    @asynccontextmanager
    async def worker(self, **options: Any) -> AsyncIterator[Maker]:
        """A worker that remembers nothing of the ones before it."""
        maker = Maker(self.new_bench())
        activities = VideoActivities(VideoWorkflowState(self.jobs, maker, beat_seconds=0.2))
        names = (
            "begin ending write price speak preview shots shoot offer music edit inspect stop stop_late follow_up complete"
        ).split()
        async with Worker(
            self.client,
            task_queue=self.queue,
            workflows=[VideoWorkflow, VideoFollowUpWorkflow],
            activities=[getattr(activities, name) for name in names],
            max_heartbeat_throttle_interval=HEARTBEAT_THROTTLE,
            **options,
        ):
            yield maker

    async def order(self, limit: int | None = None, **changes: Any) -> Production:
        empty = wanted(**changes).model_dump(exclude={"production_id", "workspace_id", "content_program_id"})
        return await self.rows.video(limit, **empty | changes)

    async def begin(
        self, video: Production, phase: str, revision: int | None = None
    ) -> tuple[WorkflowHandle[Any, VideoResult], CanonicalRun]:
        run = await self.book(video, phase, revision)
        return await self.start(run, video, phase, revision), run

    async def book(self, video: Production, phase: str, revision: int | None = None) -> CanonicalRun:
        """Write the job of a run whose workflow is not started yet."""
        workflow_id = f"video-{uuid4()}"
        plan_job_id = self.plans.get(video.production_id) if phase == "make" else None
        return await self.jobs.create_video_run(
            workflow_run_id=workflow_id,
            task_queue=self.queue,
            workspace_id=video.workspace_id,
            content_program_id=video.content_program_id,
            production_id=video.production_id,
            phase=phase,
            revision=revision,
            idempotency_key=workflow_id,
            dry_run=self.dry_run,
            plan_job_id=plan_job_id,
        )

    async def start(
        self, run: CanonicalRun, video: Production, phase: str, revision: int | None = None
    ) -> WorkflowHandle[Any, VideoResult]:
        workflow_id = run.workflow_run_id
        plan_job_id = self.plans.get(video.production_id) if phase == "make" else None
        handle = await self.client.start_workflow(
            VideoWorkflow.run,
            VideoRequest(video.production_id, phase, revision, plan_job_id),
            id=workflow_id,
            task_queue=self.queue,
        )
        self.handles += [handle, self.client.get_workflow_handle(f"{workflow_id}-jobs")]
        return handle

    async def run(self, video: Production, phase: str, revision: int | None = None) -> dict[str, Any]:
        handle, run = await self.begin(video, phase, revision)
        result = await asyncio.wait_for(handle.result(), 120)
        snapshot = await self.jobs.job_snapshot(str(run.job_id))
        assert snapshot is not None and snapshot.output_payload == result.output
        assert snapshot.state == result.state
        if phase == "plan" and result.state == "succeeded":
            self.plans[video.production_id] = str(run.job_id)
        return result.output

    async def end(self) -> None:
        for handle in self.handles:
            try:
                await handle.terminate("the test has ended")
            except RPCError:
                pass  # it had ended, or was never there


async def until(what: Callable[[], Awaitable[bool]], seconds: float = 60) -> None:
    async with asyncio.timeout(seconds):
        while not await what():
            await asyncio.sleep(0.1)


async def is_working(world: World, video: Production) -> bool:
    takes = await world.rows.store.takes(video.production_id)
    return any(take.state == "working" for take in takes)


def paid() -> VideoSettings:
    tools: Any = {"shot": ("paid-maker",)}
    return VideoSettings(aspect="1:1", tools=tools, item_limit_micros=DOLLAR)


async def paid_video(world: World, maker: PaidMaker) -> Production:
    world.studio.footage = maker
    return await world.order(DOLLAR, settings=paid())
