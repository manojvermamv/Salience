"""What a run of a video may do: keep to one revision, pay for no more than was approved, and be the only one."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from temporalio.client import Client
from temporalio.worker import Replayer

from salience.studio.contracts import Job, Option, Order, Plan
from salience.studio.production import Production, SetShot, VideoSettings
from salience.workflows.video import VideoFollowUpWorkflow, VideoWorkflow
from support.studio_clips import needs_ffmpeg
from support.studio_postgres import PostgresWorld, sql
from support.studio_productions import DOLLAR
from support.studio_runs import TEMPORAL_TARGET, PaidMaker, World, is_working, paid_video, until
from support.studio_whole import Studio, moving_clips

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]

DIME = DOLLAR // 10
CHANGED = "The video was changed while it was being made, so this was stopped."


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    return moving_clips(tmp_path_factory.mktemp("clips"))


@pytest_asyncio.fixture
async def world(tmp_path: Path, clips: list[Path]) -> AsyncIterator[World]:
    here = World(tmp_path, Studio(clips), await Client.connect(TEMPORAL_TARGET), await PostgresWorld.make())
    yield here
    await here.end()


async def change_shot_2(world: World, video: Production) -> int:
    """A person wants something else now, whatever is being done. The revision after it."""
    now = await world.rows.store.get(video.production_id)
    changed = await world.rows.store.change(
        video.production_id,
        expected_revision=now.revision,
        changes=[SetShot(shot_id="shot-2", wanted="A person dances on the beach")],
        changed_by="owner",
    )
    return changed.revision


class Gate:
    """Holds a tool up at its next order until the test lets it go on."""

    def __init__(self) -> None:
        self.reached, self.open = asyncio.Event(), asyncio.Event()

    async def __call__(self, order: Any) -> None:
        self.reached.set()
        await self.open.wait()


# --- One revision


async def test_a_change_while_it_is_made_ends_the_run_before_the_next_paid_clip(
    world: World, clips: list[Path]
) -> None:
    service = PaidMaker(clips)
    video = await paid_video(world, service)
    async with world.worker():
        plan = await world.run(video, "plan")
        gate = Gate()
        world.studio.eye.hook = gate  # the first clip is made, and is being looked at
        service.finished.set()
        handle, _ = await world.begin(video, "make", plan["revision"])
        await asyncio.wait_for(gate.reached.wait(), 60)
        paid_for = len(service.orders)
        await change_shot_2(world, video)
        world.studio.eye.by_itself = 0.0  # so another clip would be bought
        gate.open.set()
        made = (await asyncio.wait_for(handle.result(), 60)).output
    assert (made["state"], made["revision"], made["video_sha256"]) == ("denied", plan["revision"], None)
    assert made["denial_reason"].startswith(CHANGED)
    assert len(service.orders) == paid_for and all("beach" not in order.wanted for order in service.orders)


async def test_a_change_while_it_is_planned_leaves_no_plan_to_say_yes_to(world: World, clips: list[Path]) -> None:
    video = await paid_video(world, PaidMaker(clips))
    gate, plan_tune = Gate(), world.studio.tunes.plan

    async def waits(order: Order, out_dir: Path) -> Plan:
        await gate(order)
        return await plan_tune(order, out_dir)

    world.studio.tunes.plan = waits  # type: ignore[method-assign]
    async with world.worker():
        handle, run = await world.begin(video, "plan")
        await asyncio.wait_for(gate.reached.wait(), 60)
        revision = await change_shot_2(world, video)
        gate.open.set()
        output = (await asyncio.wait_for(handle.result(), 60)).output
        assert (output["state"], output["plan"]) == ("denied", None)
        assert output["denial_reason"].startswith(CHANGED) and output["revision"] < revision
        # Whoever names it as the approved plan all the same is refused.
        world.plans[video.production_id] = str(run.job_id)
        made = await world.run(video, "make", revision)
        assert made["denial_reason"] == "The plan that was approved cannot be found, so the video is not made."


async def test_a_change_while_the_file_is_checked_is_told_with_the_file_that_was_made(world: World) -> None:
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    async with world.worker():
        plan = await world.run(video, "plan")
        gate = Gate()
        world.studio.ear.hook = gate
        handle, _ = await world.begin(video, "make", plan["revision"])
        await asyncio.wait_for(gate.reached.wait(), 100)
        await change_shot_2(world, video)
        gate.open.set()
        made = (await asyncio.wait_for(handle.result(), 60)).output
    assert (made["state"], made["revision"]) == ("denied", plan["revision"])
    assert made["denial_reason"].startswith(CHANGED)
    assert made["video_sha256"] is not None and made["checks"]


async def test_a_step_that_is_done_again_goes_on_with_what_it_saved_itself(world: World) -> None:
    """Its first try ended between the save and the answer. No person changed anything, so nothing is wrong."""
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    store, saves = world.rows.store, 0
    save = store.save

    async def breaks_once_after_saving(production: Production) -> Production:
        nonlocal saves
        saved = await save(production)
        saves += 1
        if saves == 1:
            raise OSError("the connection was lost")
        return saved

    store.save = breaks_once_after_saving  # type: ignore[method-assign]
    async with world.worker():
        plan = await world.run(video, "plan")
    assert (plan["state"], plan["denial_reason"]) == ("succeeded", None)
    assert plan["revision"] == (await store.get(video.production_id)).revision


# --- What may be paid for


async def test_a_dry_run_pays_for_nothing(world: World, clips: list[Path]) -> None:
    service = PaidMaker(clips)
    service.finished.set()
    video = await paid_video(world, service)
    async with world.worker():
        await world.run(video, "plan")
        world.dry_run = True
        made = await world.run(video, "make")
        planned = await world.run(video, "plan")
    assert (made["state"], made["spent_micros"], service.orders) == ("denied", 0, [])
    assert planned["state"] == "denied" and "Paid maker: It would cost $0.10" in planned["denial_reason"]
    # The same with a free tool beside the paid one is a video.
    free = Studio(clips).footage
    world.studio.footage = free
    video = await world.order(DOLLAR, settings=VideoSettings(aspect="1:1"))
    async with world.worker():
        await world.run(video, "plan")
        assert (await world.run(video, "make"))["state"] == "succeeded"


async def test_without_an_approved_plan_only_free_tools_are_used(world: World, clips: list[Path]) -> None:
    service = PaidMaker(clips)
    video = await paid_video(world, service)
    async with world.worker():
        await world.run(video, "plan")
        world.plans.clear()
        made = await world.run(video, "make")
    assert (made["state"], service.orders) == ("denied", [])
    assert "No money was approved for this video, so only free tools can be used." in made["denial_reason"]
    assert made["denial_reason"].startswith("2 shots need something. Shot 1 ")


async def test_a_run_whose_job_was_ended_elsewhere_orders_nothing_more(world: World, clips: list[Path]) -> None:
    """The base marks the job first when it stops a cycle, and a worker may not have heard of the stop yet."""
    service = PaidMaker(clips)
    video = await paid_video(world, service)
    async with world.worker():
        await world.run(video, "plan")
        gate = Gate()
        world.studio.voice.hook = gate
        world.studio.voice.rate = 2.3  # nothing is spoken yet, so the run begins with that
        sql("DELETE FROM base_takes WHERE production_id = %s", (video.production_id,))
        handle, run = await world.begin(video, "make")
        await asyncio.wait_for(gate.reached.wait(), 60)
        sql("UPDATE jobs SET state = 'cancelled' WHERE id = %s", (run.job_id,))
        gate.open.set()
        made = (await asyncio.wait_for(handle.result(), 60)).output
    assert service.orders == [] and "has been stopped, so it begins nothing more" in made["denial_reason"]


class DearMaker(PaidMaker):
    """The goal's second choice, at four times the price."""

    def __init__(self, clips: list[Path]) -> None:
        super().__init__(clips)
        self.card = self.card.model_copy(update={"tool_id": "dear-maker", "name": "Dear maker"})

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        plan = await super().plan(order, out_dir)
        dear = [Option(settings=one.settings, price_micros=4 * DIME) for one in plan.options]
        return Plan(options=tuple(dear))

    async def look(self, job_id: str, out_dir: Path) -> Job:
        job = await super().look(job_id, out_dir)
        return job.model_copy(update={"charged_micros": 4 * DIME}) if job.state == "done" else job


class TwoMakers(Studio):
    def __init__(self, clips: list[Path]) -> None:
        super().__init__(clips)
        self.footage, self.dear = PaidMaker(clips), DearMaker(clips)
        for one in (self.footage, self.dear):
            one.finished.set()

    @property
    def tools(self) -> list[Any]:
        return [*super().tools, self.dear]


def two_makers(limit: int) -> dict[str, Any]:
    tools: Any = {"shot": ("paid-maker", "dear-maker")}
    return {"limit": limit, "settings": VideoSettings(aspect="1:1", tools=tools, item_limit_micros=DOLLAR)}


async def test_the_yes_covers_the_tool_that_may_step_in_and_the_video_says_that_it_did(
    world: World, clips: list[Path]
) -> None:
    world.studio = studio = TwoMakers(clips)
    video = await world.order(**two_makers(3 * DOLLAR))
    async with world.worker():
        plan = (await world.run(video, "plan"))["plan"]
        assert [(shot["tool"], shot["price_micros"], shot["may_step_in"]) for shot in plan["shots"]] == [
            ("Paid maker", DIME, [{"tool": "Dear maker", "price_micros": 4 * DIME}])
        ] * 2
        # One take of each with the first tool, and three takes of each with the dearest.
        assert (plan["price_micros"], plan["most_micros"]) == (2 * DIME, 2 * 3 * 4 * DIME)

        async def down() -> str:
            return "It cannot be reached."

        studio.footage.check = down  # type: ignore[method-assign]
        made = await world.run(video, "make", plan["revision"])
    assert (made["state"], made["spent_micros"]) == ("succeeded", 8 * DIME)
    told = [check["says"] for check in made["checks"] if check["name"] == "made_as_planned"]
    assert told == [
        f"Shot {number} ({wanted}) was made by Dear maker for $0.40 and not by Paid maker for $0.10, "
        "so it cost $0.30 more. Paid maker: It cannot be reached."
        for number, wanted in ((1, "A robot arm welds a car door"), (2, "A person checks the weld"))
    ]


async def test_a_service_that_cancels_every_job_is_paid_no_more_than_was_approved(
    world: World, clips: list[Path]
) -> None:
    service = PaidMaker(clips)
    video = await paid_video(world, service)

    async def cancelled(job_id: str, out_dir: Path) -> Job:
        return Job(job_id=job_id, state="cancelled")  # and it does not say what it took

    service.look = cancelled  # type: ignore[method-assign]
    async with world.worker():
        plan = (await world.run(video, "plan"))["plan"]
        made = await world.run(video, "make", plan["revision"])
    assert (made["video_sha256"], plan["most_micros"]) == (None, 6 * DIME)
    assert len(service.orders) <= 6 and made["spent_micros"] <= plan["most_micros"]


# --- One run at a time


async def test_a_second_run_is_refused_and_leaves_the_first_one_alone(world: World, clips: list[Path]) -> None:
    service = PaidMaker(clips, cancel="any_time")
    video = await paid_video(world, service)
    async with world.worker():
        await world.run(video, "plan")
        first, _ = await world.begin(video, "make")
        await until(lambda: is_working(world, video))
        for phase in ("make", "plan"):
            refused = await world.run(video, phase)
            assert (refused["state"], refused["stopped"]) == ("denied", [])
            assert refused["denial_reason"].startswith("Another run of this video is still going, or still being")
        now = await world.rows.store.get(video.production_id)
        assert now.doing.startswith("Making shot") and service.cancels == 0
        service.finished.set()
        assert (await asyncio.wait_for(first.result(), 60)).output["state"] == "succeeded"
        assert len(service.orders) == 2
        # And when it is over, the next one may begin.
        assert (await world.run(video, "make"))["state"] == "succeeded"


async def test_a_run_that_was_lost_with_its_server_does_not_block_the_video_for_ever(world: World) -> None:
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    lost, run = await world.begin(video, "plan")  # there is no worker yet
    await lost.terminate("the server was set up anew")
    async with world.worker():
        assert (await world.run(video, "plan"))["state"] == "succeeded"
    assert sql("SELECT state FROM jobs WHERE id = %s", (run.job_id,)) == [("queued",)]


async def test_a_worker_that_is_started_again_often_uses_up_no_tries(world: World) -> None:
    """More often than a step that breaks may be tried. Nothing is wrong with this one."""
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    async with world.worker():
        await world.run(video, "plan")
    handle = None
    for _ in range(6):
        gate = Gate()
        world.studio.footage.hook = gate
        async with world.worker():
            if handle is None:
                handle, _ = await world.begin(video, "make")
            await asyncio.wait_for(gate.reached.wait(), 60)
    assert handle is not None
    world.studio.footage.hook = None
    async with world.worker():
        made = (await asyncio.wait_for(handle.result(), 120)).output
    assert (made["state"], made["denial_reason"]) == ("succeeded", None)


async def test_a_run_that_was_booked_long_ago_and_starts_late_leaves_the_other_alone(
    world: World, clips: list[Path]
) -> None:
    """Whoever booked it was cut off before the start. By now another run has the video."""
    service = PaidMaker(clips, cancel="any_time")
    video = await paid_video(world, service)
    async with world.worker():
        await world.run(video, "plan")
        old = await world.book(video, "make")
        sql("UPDATE jobs SET created_at = created_at - INTERVAL '10 minutes' WHERE id = %s", (old.job_id,))
        going, _ = await world.begin(video, "make")
        await until(lambda: is_working(world, video))
        late = (await asyncio.wait_for((await world.start(old, video, "make")).result(), 30)).output
        assert (late["state"], late["stopped"], service.cancels) == ("denied", [], 0)
        service.finished.set()
        assert (await asyncio.wait_for(going.result(), 60)).output["state"] == "succeeded"
    assert len(service.orders) == 2


async def test_of_two_runs_that_were_booked_together_the_earlier_one_goes(world: World) -> None:
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    booked = [await world.book(video, "plan") for _ in range(2)]
    handles = [await world.start(run, video, "plan") for run in reversed(booked)]
    async with world.worker():
        second, first = [(await asyncio.wait_for(one.result(), 60)).output for one in handles]
    assert (first["state"], second["state"]) == ("succeeded", "denied")
    assert second["denial_reason"].startswith("Another run of this video is still going")


# --- After a stop


async def test_after_a_stop_nothing_says_that_the_video_is_being_made(world: World, clips: list[Path]) -> None:
    service = PaidMaker(clips)
    video = await paid_video(world, service)
    async with world.worker():
        await world.run(video, "plan")
        handle, _ = await world.begin(video, "make")
        await until(lambda: is_working(world, video))
        await handle.signal(VideoWorkflow.request_cancellation)
        assert (await asyncio.wait_for(handle.result(), 30)).output["state"] == "cancelled"
        before = await world.rows.store.get(video.production_id)
        service.finished.set()
        jobs = world.client.get_workflow_handle(f"{handle.id}-jobs")
        await asyncio.wait_for(jobs.result(), 60)
    after = await world.rows.store.get(video.production_id)
    assert (after.doing, after.progress_at) == ("The video was stopped.", before.progress_at)
    assert all(not take.unfinished for take in await world.rows.store.takes(video.production_id))


async def test_every_history_can_be_replayed(world: World, clips: list[Path]) -> None:
    """A worker that takes a run over goes through its history again, and has to come to the same place."""
    service = PaidMaker(clips)
    video = await paid_video(world, service)
    async with world.worker():
        await world.run(video, "plan")
        stopped, _ = await world.begin(video, "make")
        await until(lambda: is_working(world, video))
        await stopped.signal(VideoWorkflow.request_cancellation)
        await asyncio.wait_for(stopped.result(), 30)
        service.finished.set()
        await asyncio.wait_for(world.client.get_workflow_handle(f"{stopped.id}-jobs").result(), 60)
        await world.run(video, "make")
    replayer, replayed = Replayer(workflows=[VideoWorkflow, VideoFollowUpWorkflow]), 0
    for handle in world.handles:
        if not handle.id.endswith("-jobs") or handle.id.startswith(stopped.id):
            await replayer.replay_workflow(await handle.fetch_history())
            replayed += 1
    assert replayed == 4
