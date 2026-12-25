"""The two runs of a video on real Temporal, PostgreSQL and FFmpeg, with stand-in tools."""

from __future__ import annotations

import asyncio
import gc
from collections.abc import AsyncIterator
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from temporalio import activity
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.worker import UnsandboxedWorkflowRunner, Worker

from salience.studio.bench import Held, NotMade, Trouble, WaitsForOthers
from salience.studio.contracts import Job, ToolBroken
from salience.studio.edit.master import check_master
from salience.studio.finish import assembled, edit_list
from salience.studio.maker import Maker
from salience.studio.production import AcceptVideo, RedoShot, VideoSettings
from salience.studio.shoot import Offer
from salience.workflows.intelligence import HEARTBEAT_THROTTLE
from salience.workflows.video import VideoEnding, VideoRequest, VideoResult, VideoWorkflow
from support.studio_clips import ffprobe, needs_ffmpeg
from support.studio_postgres import PostgresWorld, ledger, sql
from support.studio_productions import DOLLAR
from support.studio_runs import TEMPORAL_TARGET, PaidMaker, World, is_working, paid_video, until
from support.studio_standins import Graphics
from support.studio_whole import Studio, moving_clips

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    return moving_clips(tmp_path_factory.mktemp("clips"))


@pytest_asyncio.fixture
async def world(tmp_path: Path, clips: list[Path]) -> AsyncIterator[World]:
    here = World(tmp_path, Studio(clips), await Client.connect(TEMPORAL_TARGET), await PostgresWorld.make())
    yield here
    await here.end()


async def test_a_brief_ends_in_a_real_video(world: World) -> None:
    video = await world.order()
    async with world.worker() as maker:
        plan = await world.run(video, "plan")
        assert (plan["state"], plan["denial_reason"], plan["plan"]["price_micros"]) == ("succeeded", None, 0)
        assert plan["revision"] == plan["plan"]["revision"] and plan["video_sha256"] is None
        made = await world.run(video, "make", plan["revision"])
        assert (made["state"], made["denial_reason"]) == ("succeeded", None)
        assert (made["spent_micros"], made["revision"]) == (0, plan["revision"])
        assert made["doing"] == "The video is made and checked."
        assert plan["took"].keys() == {"write", "price"}
        assert made["took"].keys() == {"speak", "preview", "shot-1", "shot-2", "music", "edit", "inspect"}
        assert all(0 <= seconds < 120 for seconds in made["took"].values())
        assert {check["status"] for check in made["checks"]} == {"pass"} and len(made["credits"]) == 4
        path = maker.bench.files.path(made["video_sha256"])
        shape = ffprobe(path, "stream=codec_name,width,height,nb_frames", "-select_streams", "v")
        step = maker.step(video.production_id)
        whole = assembled(await step.video(), await step.takes())
        # As long as what is said, of the 12 seconds that the goal allows.
        assert shape == ["h264", "1080", "1920", str(round(made["seconds"] * 30))]
        assert made["seconds"] == whole.laid.places.seconds < 12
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
        # The plan was for the video as it was, so its yes does not count for this one.
        stale = await world.run(changed, "make", changed.revision)
        assert stale["denial_reason"].startswith("The video was changed after it was approved.")
        assert stale["video_sha256"] is None and stale["revision"] is None
        # Free tools need no yes to an amount of money.
        world.plans.clear()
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
        assert unplanned["denial_reason"] == "This video has no whole plan yet, so it cannot be made."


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


@pytest.mark.parametrize("tool", ["writer", "voice", "preview", "search", "footage", "tunes", "titles", "ear"])
async def test_a_stop_reaches_whatever_is_being_done(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tool: str
) -> None:
    planning = tool in ("writer", "voice")
    graphics = Graphics()
    if tool == "preview":
        world.studio.more = [graphics]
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
            # Looking for footage starts no job.
            monkeypatch.setattr(world.studio.footage, "plan", lambda order, _: hangs(order))
        else:
            (graphics if tool == "preview" else getattr(world.studio, tool)).hook = hangs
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
    gc.collect()
    # An operator who reads the log is not told of errors where there were none.
    assert "was never retrieved" not in caplog.text


async def test_a_preview_is_there_while_the_shots_are_made(world: World) -> None:
    world.studio.more = [Graphics()]
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    seen: list[str | None] = []

    async def looks(_: Any) -> None:
        seen.append(await world.rows.store.preview(video.production_id))

    async with world.worker() as maker:
        await world.run(video, "plan")
        world.studio.footage.hook = looks
        made = await world.run(video, "make")
        assert made["state"] == "succeeded" and seen[0] is not None and seen[0] != made["video_sha256"]
        assert maker.bench.files.path(seen[0]).is_file()


async def test_a_preview_that_cannot_be_made_holds_nothing_up(world: World) -> None:
    graphics = Graphics()
    world.studio.more = [graphics]
    video = await world.order(settings=VideoSettings(aspect="1:1"))

    async def breaks(_: Any) -> None:
        raise OSError("The disk is full.")

    graphics.hook = breaks
    async with world.worker():
        await world.run(video, "plan")
        made = await world.run(video, "make")
    assert made["state"] == "succeeded" and len(graphics.orders) == 1  # nor is it tried again
    assert await world.rows.store.preview(video.production_id) is None


async def test_a_step_that_ends_well_in_the_moment_of_a_stop_leads_to_no_other(world: World) -> None:
    """Only the workflow is real here: the step in progress hears of the stop and finishes all the same."""
    done: list[str] = []
    reached = asyncio.Event()

    def quick(name: str) -> Any:
        @activity.defn(name=f"salience.video.{name}")
        async def step(request: Any) -> Any:
            done.append(name)
            return 1 if name == "begin" else []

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
        activities=[*(quick(name) for name in ("begin", "ending", "shots", "stop")), speak, complete],
        max_heartbeat_throttle_interval=HEARTBEAT_THROTTLE,
    ):
        handle = await world.client.start_workflow(
            VideoWorkflow.run, VideoRequest("a-video", "make"), id=f"video-{uuid4()}", task_queue=world.queue
        )
        world.handles.append(handle)
        await asyncio.wait_for(reached.wait(), 20)
        await handle.signal(VideoWorkflow.request_cancellation)
        result = await asyncio.wait_for(handle.result(), 30)
    assert done == ["begin", "speak", "ending", "stop", "cancelled"] and result.state == "cancelled"


async def test_a_paid_job_that_can_be_cancelled_is_cancelled_and_costs_nothing(world: World, clips: list[Path]) -> None:
    service = PaidMaker(clips, cancel="any_time")
    video = await paid_video(world, service)
    async with world.worker():
        plan = await world.run(video, "plan")
        assert plan["plan"]["price_micros"] == 2 * DOLLAR // 10
        handle, _ = await world.begin(video, "make")
        await asyncio.wait_for(service.reached.wait(), 60)
        await until(lambda: is_working(world, video))
        await handle.signal(VideoWorkflow.request_cancellation)
        output = (await asyncio.wait_for(handle.result(), 30)).output
    assert output["state"] == "cancelled" and output["spent_micros"] == 0
    assert {(one["result"], one["goes_on"]) for one in output["stopped"]} == {("cancelled", False)}
    assert output["stopped"][0]["says"].endswith("it was cancelled, and costs nothing.")


async def test_a_paid_job_that_goes_on_is_watched_to_its_end_by_any_worker(world: World, clips: list[Path]) -> None:
    service = PaidMaker(clips)
    video = await paid_video(world, service)
    async with world.worker():
        await world.run(video, "plan")
        handle, _ = await world.begin(video, "make")
        await until(lambda: is_working(world, video))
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


async def test_a_shot_that_cannot_be_made_is_told_once_the_others_are(world: World) -> None:
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    async with world.worker():
        await world.run(video, "plan")
        world.studio.eye.sees = lambda wanted, _: not wanted.startswith("A robot")
        output = await world.run(video, "make")
    assert (output["state"], output["video_sha256"]) == ("denied", None)
    assert output["denial_reason"].startswith("Shot 1 (A robot arm welds a car door) could not be made.")
    assert "show something else, or allow another tool for it." in output["denial_reason"]
    assert output["took"].keys() == {"speak", "preview", "shot-1", "shot-2", "music"}
    ready = {take.part for take in await world.rows.store.takes(video.production_id) if take.state == "ready"}
    assert {"shot:shot-2", "music"} <= ready and "shot:shot-1" not in ready


async def test_every_shot_that_needs_something_is_told_at_once(world: World) -> None:
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    async with world.worker():
        await world.run(video, "plan")
        world.studio.eye.by_itself = 0.0
        output = await world.run(video, "make")
    says = output["denial_reason"]
    assert output["state"] == "denied" and says.startswith("2 shots need something")
    assert says.index("Shot 1 (") < says.index("Shot 2 (") and says.count("show something else") == 1


async def test_one_list_of_shots_goes_one_by_one_and_a_failure_stops_the_paying(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    told: list[tuple[str, str]] = []

    async def together(self: Maker, step: Any) -> tuple[tuple[str, ...], ...]:
        return (("shot-1", "shot-3"), ("shot-2",))

    async def shoot(self: Maker, step: Any, shot_id: str) -> None:
        told.append(("begins", shot_id))
        await asyncio.sleep(0.5 if shot_id == "shot-2" else 0.2)
        told.append(("ends", shot_id))
        if shot_id != "shot-2":
            raise NotMade(f"Shot {shot_id[-1]} waits.", asks=shot_id == "shot-3")

    async with world.worker():
        await world.run(video, "plan")
        monkeypatch.setattr(Maker, "shots_by_wish", together)
        monkeypatch.setattr(Maker, "shoot", shoot)
        output = await world.run(video, "make")
    assert output["denial_reason"] == (
        "2 shots need something. Shot 1 waits. Shot 3 waits. "
        "Let what cannot be made show something else, or allow another tool for it."
    )
    assert told.index(("ends", "shot-1")) < told.index(("begins", "shot-3"))
    assert told.index(("begins", "shot-2")) < told.index(("ends", "shot-1"))


async def test_a_line_that_cannot_be_spoken_is_told_as_such(world: World) -> None:
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    async with world.worker():
        await world.run(video, "plan")
        text = "Another line."
        await world.rows.store.save(
            (now := await world.rows.store.get(video.production_id)).model_copy(
                update={"lines": (now.lines[0].model_copy(update={"text": text}), *now.lines[1:])}
            )
        )
        world.plans.clear()
        world.studio.voice.hook = _has_no_words
        output = await world.run(video, "make")
    assert output["state"] == "denied"
    assert output["denial_reason"] == "Line 1 could not be made in 3 tries. It has no words for this."


async def _has_no_words(_: Any) -> Job:
    return Job(job_id="no", state="failed", reason="It has no words for this.", again="never", charged_micros=0)


async def test_a_worker_that_was_lost_pays_nothing_after_a_shot_had_failed(world: World, clips: list[Path]) -> None:
    """The step that goes on afterwards is given the request from before."""
    service = PaidMaker(clips)
    service.finished.set()
    video = await paid_video(world, service)
    async with world.worker():
        await world.run(video, "plan")
    # No worker is there. The one that is gone had given up the first shot.
    handle, run = await world.begin(video, "make")
    await world.rows.store.give_up(video.production_id, "shot:shot-1", str(run.job_id))
    async with world.worker():
        output = (await asyncio.wait_for(handle.result(), 120)).output
    assert [order.wanted[:7] for order in service.orders] == ["A robot"]
    assert output["denial_reason"].startswith("Shot 2 (") and "nothing more is paid for" in output["denial_reason"]


async def test_clips_are_offered_after_every_shot_had_its_turn_while_there_is_time(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []

    async def each(self: Maker, step: Any) -> tuple[tuple[str, ...], ...]:
        return (("shot-1",), ("shot-2",), ("shot-3",), ("shot-4",))

    async def shoot(self: Maker, step: Any, shot_id: str) -> None:
        told.append(f"shoot {shot_id}")
        if shot_id == "shot-4":
            raise WaitsForOthers("Shot 4 waits for the others.")
        raise NotMade(f"Shot {shot_id[-1]} is missing.")

    async def offer(self: Maker, step: Any, shot_id: str) -> Offer:
        told.append(f"offer {shot_id}")
        if shot_id == "shot-2":
            raise Trouble("The eye is away.")
        return Offer(False, f"Look at it, then take it ({shot_id}).")

    monkeypatch.setattr(Maker, "shots_by_wish", each)
    monkeypatch.setattr(Maker, "shoot", shoot)
    monkeypatch.setattr(Maker, "offer", offer)
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    async with world.worker(workflow_runner=UnsandboxedWorkflowRunner()):
        await world.run(video, "plan")
        says = (await world.run(video, "make"))["denial_reason"]
        assert sorted(told[:4]) == ["shoot shot-1", "shoot shot-2", "shoot shot-3", "shoot shot-4"]
        # One that breaks is not tried again, since the time is short.
        assert told[4:] == ["offer shot-1", "offer shot-2", "offer shot-3"]
        assert says.startswith(
            "4 shots need something. Shot 1 is missing. Look at it, then take it (shot-1). "
            "Shot 2 is missing. Shot 3 is missing. Look at it, then take it (shot-3). "
            "Shot 4 waits for the others. "
        )
        # How to do it is said once, for all of them.
        assert says.count("choose-take VIDEO ID") == 1 and says.count("you are asked before the video goes out") == 1
        # Without enough time, and where a person decides, nothing is looked at for that.
        for path, value in (
            ("salience.workflows.video._TIME_FOR_OFFERS", timedelta(hours=3)),
            ("support.studio_runs.VideoRequest", partial(VideoRequest, a_person_decides=True)),
        ):
            told.clear()
            with monkeypatch.context() as patch:
                patch.setattr(path, value)
                await world.run(video, "make")
            assert not [one for one in told if one.startswith("offer")] and len(told) == 4


async def test_a_run_whose_time_ends_during_an_offer_tells_what_is_missing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    offering = asyncio.Event()

    async def shoot(self: Maker, step: Any, shot_id: str) -> None:
        raise NotMade(f"Shot {shot_id[-1]} is missing.")

    async def offer(self: Maker, step: Any, shot_id: str) -> Offer:
        offering.set()
        await asyncio.sleep(120)
        raise AssertionError("the run was to end before")

    monkeypatch.setattr(Maker, "shoot", shoot)
    monkeypatch.setattr(Maker, "offer", offer)
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    async with world.worker(workflow_runner=UnsandboxedWorkflowRunner()):
        await world.run(video, "plan")
        monkeypatch.setattr("salience.workflows.video._TIME_FOR_OFFERS", timedelta())
        monkeypatch.setattr("salience.workflows.video.VIDEO_LIMIT", timedelta(seconds=15))
        output = await world.run(video, "make")
    says = output["denial_reason"]
    assert offering.is_set() and output["state"] == "denied"
    assert "not finished within 2 hours" in says and "Shot 1 is missing. Shot 2 is missing." in says


async def test_music_is_looked_for_again_when_an_offer_made_the_last_shot(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []

    async def shoot(self: Maker, step: Any, shot_id: str) -> None:
        raise NotMade(f"Shot {shot_id[-1]} is missing.")

    async def offer(self: Maker, step: Any, shot_id: str) -> Offer:
        told.append("offer")
        return Offer(is_made=True)

    async def find_music(self: Maker, step: Any) -> bool:
        told.append("music")
        return False

    async def edit(self: Maker, step: Any) -> None:
        told.append("edit")
        raise Held("Enough for this test.")

    for name, stand_in in (("shoot", shoot), ("offer", offer), ("find_music", find_music), ("edit", edit)):
        monkeypatch.setattr(Maker, name, stand_in)
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    async with world.worker():
        await world.run(video, "plan")
        assert (await world.run(video, "make"))["denial_reason"] == "Enough for this test."
    assert told[0] == "music" and set(told[1:-2]) == {"offer"} and told[-2:] == ["music", "edit"]


async def test_a_person_takes_the_finished_file_and_nothing_in_it_is_looked_at_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("support.studio_runs.VideoRequest", partial(VideoRequest, a_person_decides=True))
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    async with world.worker():
        await world.run(video, "plan")
        # What was judged in the clips is only judged again where the finished file differs.
        monkeypatch.setattr("salience.studio.inspect._is_as_judged", _is_another)
        world.studio.eye.sees = lambda wanted, picture: not picture.parent.parent.name.startswith("shot-")
        refused = await world.run(video, "make")
        assert refused["state"] == "denied" and "not clearly seen" in refused["denial_reason"]
        assert "content base video accept VIDEO --reason" in refused["denial_reason"]
        now = await world.rows.store.get(video.production_id)
        changed = await world.rows.store.change(
            video.production_id,
            expected_revision=now.revision,
            changes=[AcceptVideo(file_sha256=refused["video_sha256"], reason="I see them.")],
            changed_by="owner",
        )
        looked = len(world.studio.eye.orders)
        plan = await world.run(changed, "plan")
        made = await world.run(changed, "make", plan["revision"])
    assert (made["state"], made["video_sha256"]) == ("succeeded", refused["video_sha256"])
    assert len(world.studio.eye.orders) == looked
    told = " ".join(made["notes"])
    assert "took it as it is: “I see them.”" in told and "not clearly seen in it" in told


async def _is_another(*_: Any) -> bool:
    return False


async def test_an_outage_ends_the_run_and_the_other_shot(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    video = await world.order(settings=VideoSettings(aspect="1:1"))
    ended, shoot = asyncio.Event(), Maker.shoot

    async def breaks(self: Maker, step: Any, shot_id: str) -> Any:
        if shot_id == "shot-1":
            raise Held("The goal names only tools that cost money to look at pictures.")
        try:
            await asyncio.sleep(600)
        finally:
            ended.set()
        return await shoot(self, step, shot_id)

    async with world.worker():
        await world.run(video, "plan")
        monkeypatch.setattr(Maker, "shoot", breaks)
        output = await world.run(video, "make")
    assert output["denial_reason"] == "The goal names only tools that cost money to look at pictures."
    assert ended.is_set() and output["state"] == "denied"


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
    assert sql("SELECT job_type, state FROM jobs WHERE id = %s", (first.job_id,)) == [("video_production", "queued")]
    with pytest.raises(ValueError, match="different video request"):
        await world.jobs.create_video_run(**fields | {"production_id": other.production_id})
    with pytest.raises(KeyError):
        await world.jobs.create_video_run(**fields | {"production_id": str(uuid4()), "idempotency_key": "x"})
