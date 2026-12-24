"""What is around every step of a video run: beats, one try at a time, and an end that a person can read."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.exceptions import TimeoutError as StepTimeout
from temporalio.exceptions import TimeoutType
from temporalio.testing import ActivityEnvironment

from salience.studio.bench import Held, Step, Trouble
from salience.studio.contracts import ToolBroken
from salience.studio.maker import Maker
from salience.studio.production import SetLook
from salience.studio.pulse import Pulse
from salience.workflows import video, video_steps
from salience.workflows.video import ShotRequest, VideoRequest, _how_it_ended, _pause, _was_lost, _why
from salience.workflows.video_steps import VideoActivities, VideoWorkflowState
from support.studio_bench import bench
from support.studio_productions import production

pytestmark = pytest.mark.asyncio


class World:
    def __init__(self, folder: Path) -> None:
        self.maker = Maker(bench(folder, []))
        self.jobs = SimpleNamespace(run_for_workflow=self._run)
        self.activities = VideoActivities(VideoWorkflowState(self.jobs, self.maker, beat_seconds=0.01))  # type: ignore[arg-type]
        self.production_id = ""
        self.beats = 0

    async def _run(self, workflow_id: str) -> Any:
        return SimpleNamespace(job_id=uuid4(), dry_run=False)

    async def begin(self) -> World:
        self.production_id = (await self.maker.bench.store.create(production())).production_id
        return self

    async def shoot(self, *, limit: timedelta | None = None, revision: int | None = None) -> None:
        """The step that makes a shot, as Temporal calls it."""
        environment = ActivityEnvironment()
        environment.info = environment.default_info()
        if limit is not None:
            environment.info = SimpleNamespace(**{**vars(environment.info), "start_to_close_timeout": limit})  # type: ignore[assignment]

        def beat(*_: Any) -> None:
            self.beats += 1

        environment.on_heartbeat = beat
        await environment.run(self.activities.shoot, ShotRequest(VideoRequest(self.production_id, "make", revision), "arm"))


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path


def making(world: World, monkeypatch: pytest.MonkeyPatch, work: Any) -> None:
    async def shoot(step: Step, shot_id: str) -> None:
        await work(step)

    monkeypatch.setattr(world.maker, "shoot", shoot)


async def test_a_second_try_waits_until_the_first_one_has_ended(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """After a sleep, Temporal gives a step out again while the first try still hangs in this very process."""
    world = await World(folder).begin()
    at_once, most, tries = 0, 0, 0
    reached = asyncio.Event()

    async def work(step: Step) -> None:
        nonlocal at_once, most, tries
        tries += 1
        at_once += 1
        most = max(most, at_once)
        reached.set()
        try:
            if tries == 1:
                await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.03)
            at_once -= 1

    making(world, monkeypatch, work)
    first = asyncio.create_task(world.shoot())
    await reached.wait()
    await asyncio.wait_for(world.shoot(), 5)
    assert (tries, most) == (2, 1)
    with pytest.raises(asyncio.CancelledError):
        await first


async def test_a_step_beats_while_it_works_and_stops_when_it_hangs(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await World(folder).begin()
    monkeypatch.setattr(video_steps, "Pulse", lambda tell: Pulse(tell, quiet_seconds=0.1))

    async def hangs(step: Step) -> None:
        await step.pulse.doing("Making shot 1 of 3: looking for footage.")
        await asyncio.sleep(60)

    making(world, monkeypatch, hangs)
    with pytest.raises(ApplicationError, match="Nothing has moved for 0.1 seconds") as failure:
        await world.shoot()
    assert (failure.value.type, failure.value.non_retryable) == ("Trouble", False)
    assert world.beats >= 3
    assert (await world.maker.bench.store.get(world.production_id)).doing == "Making shot 1 of 3: looking for footage."


async def test_a_step_ends_itself_before_temporal_gives_it_away(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = await World(folder).begin()
    ended = asyncio.Event()

    async def endless(step: Step) -> None:
        try:
            while True:
                step.pulse.moved()
                await asyncio.sleep(0.01)
        finally:
            ended.set()

    making(world, monkeypatch, endless)
    monkeypatch.setattr(video_steps, "_END_ROOM_SECONDS", 9.9)
    with pytest.raises(ApplicationError, match="took longer than"):
        await world.shoot(limit=timedelta(seconds=10))
    assert ended.is_set()


async def test_the_status_stays_fresh_while_a_long_call_goes_well(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whoever watches a video sees by its progress time that somebody is at it, also when a search takes minutes."""
    world = await World(folder).begin()
    monkeypatch.setattr(video_steps, "_STATUS_SECONDS", 0.03)
    store, written = world.maker.bench.store, []
    progress = store.progress

    async def note(production_id: str, doing: str) -> None:
        written.append(doing)
        await progress(production_id, doing)

    monkeypatch.setattr(store, "progress", note)

    async def slow(step: Step) -> None:
        await step.pulse.doing("Looking for music.")
        await asyncio.sleep(0.2)

    making(world, monkeypatch, slow)
    await world.shoot()
    assert len(written) >= 3 and set(written) == {"Looking for music."}


async def test_a_status_that_cannot_be_written_does_not_stop_the_work(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await World(folder).begin()

    async def broken(*_: Any) -> None:
        raise OSError("the database is away")

    monkeypatch.setattr(world.maker.bench.store, "progress", broken)

    async def fine(step: Step) -> None:
        await step.pulse.doing("Looking for music.")

    making(world, monkeypatch, fine)
    await world.shoot()


@pytest.mark.parametrize(
    ("error", "kind", "final", "says"),
    [
        (Held("Choose a voice."), "Held", True, "Choose a voice."),
        (Trouble("The eye is busy."), "Trouble", False, "The eye is busy."),
        (ToolBroken("It did not answer."), "Trouble", False, "It did not answer."),
        (RuntimeError("password=hunter2 at 10.0.0.1"), "Error", False, "RuntimeError"),
    ],
)
async def test_what_goes_wrong_is_told_without_what_nobody_should_read(
    folder: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, kind: str, final: bool, says: str
) -> None:
    world = await World(folder).begin()

    async def fails(step: Step) -> None:
        raise error

    making(world, monkeypatch, fails)
    with pytest.raises(ApplicationError) as failure:
        await world.shoot()
    told = failure.value
    assert (told.type, told.non_retryable, told.message) == (kind, final, says)
    assert told.__cause__ is None


async def test_an_error_is_logged_by_its_kind_and_place_only(
    folder: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    world = await World(folder).begin()

    async def fails(step: Step) -> None:
        raise ConnectionError("https://maker.example/?key=hunter2")

    making(world, monkeypatch, fails)
    with caplog.at_level(logging.DEBUG), pytest.raises(ApplicationError):
        await world.shoot()
    assert "hunter2" not in caplog.text
    assert "ConnectionError" in caplog.text and "test_video_steps.py" in caplog.text


async def test_a_step_works_on_the_revision_of_its_run_only(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = await World(folder).begin()

    async def reads(step: Step) -> None:
        await step.video()

    making(world, monkeypatch, reads)
    await world.shoot(revision=1)
    store = world.maker.bench.store
    changes = [SetLook(pace="calm")]
    await store.change(world.production_id, expected_revision=1, changes=changes, changed_by="owner")
    with pytest.raises(ApplicationError, match="The video was changed while it was being made") as failure:
        await world.shoot(revision=1)
    assert failure.value.non_retryable
    await world.shoot(revision=2)


async def test_what_is_looked_at_after_a_stop_is_told_to_nobody(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = await World(folder).begin()

    async def looks(step: Step) -> bool:
        await step.pulse.doing("Making shot 1: looking at take 1.")
        return False

    monkeypatch.setattr(world.maker, "follow_up", looks)
    assert await ActivityEnvironment().run(
        world.activities.follow_up, VideoRequest(world.production_id, "make")
    ) is False
    video = await world.maker.bench.store.get(world.production_id)
    assert (video.doing, video.progress_at) == ("", None)


async def test_a_clip_that_comes_after_a_stop_can_still_be_a_persons_to_take(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Else they would have to have it made, and paid for, again."""
    world = await World(folder).begin()
    decides: list[bool] = []

    async def looks(step: Step) -> bool:
        decides.append(step.a_person_decides)
        return False

    monkeypatch.setattr(world.maker, "follow_up", looks)
    asked: list[Any] = []

    async def execute(name: str, argument: Any, *_: Any) -> Any:
        asked.append(argument)
        return await ActivityEnvironment().run(getattr(world.activities, name), argument)

    async def at_once(_: float) -> None:
        pass

    monkeypatch.setattr(video, "_execute", execute)
    monkeypatch.setattr(video.asyncio, "sleep", at_once)
    for a_person in (True, False):
        await video.VideoFollowUpWorkflow().run(world.production_id, 0, None, a_person)
    assert decides == [True, False]


async def test_the_run_tells_its_follow_up_whether_a_person_decides(monkeypatch: pytest.MonkeyPatch) -> None:
    given: list[Any] = []

    async def still_runs(*_: Any) -> Any:
        return [{"goes_on": True}]

    async def start(_: Any, *, args: list[Any], **__: Any) -> None:
        given.append(args)

    monkeypatch.setattr(video, "_execute", still_runs)
    monkeypatch.setattr(video.workflow, "info", lambda: SimpleNamespace(workflow_id="w"))
    monkeypatch.setattr(video.workflow, "start_child_workflow", start)
    await video.VideoWorkflow()._stop_what_still_runs(VideoRequest("p", "make", a_person_decides=True))
    assert given == [["p", 0, None, True]]


async def test_a_step_gives_up_waiting_for_a_busy_tool_before_its_time_is_over(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await World(folder).begin()
    told: list[tuple[bool, bool]] = []

    async def looks(step: Step) -> None:
        told.append((step.has_time_for(60), step.has_time_for(3600)))

    making(world, monkeypatch, looks)
    await world.shoot(limit=timedelta(minutes=30))
    assert told == [(True, False)]


async def test_a_video_that_is_not_there_is_no_reason_to_try_again(folder: Path) -> None:
    world = World(folder)
    world.production_id = str(uuid4())
    with pytest.raises(ApplicationError, match="There is no such video.") as failure:
        await world.shoot()
    assert failure.value.non_retryable


def failed(cause: BaseException) -> ActivityError:
    ids: dict[str, Any] = {"scheduled_event_id": 1, "started_event_id": 2, "identity": "", "activity_id": "1"}
    error = ActivityError("Activity error", activity_type="salience.video.shoot", retry_state=None, **ids)
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    ("cause", "lost"),
    [
        (StepTimeout("", type=TimeoutType.HEARTBEAT, last_heartbeat_details=[]), True),
        (ApplicationError("Worker is shutting down", type="WorkerShutdown"), True),
        (StepTimeout("", type=TimeoutType.START_TO_CLOSE, last_heartbeat_details=[]), False),
        (ApplicationError("The eye is busy.", type="Trouble"), False),
        (None, False),
    ],
)
async def test_only_what_ended_with_its_worker_counts_as_lost(cause: BaseException | None, lost: bool) -> None:
    assert _was_lost(cause) is lost


@pytest.mark.parametrize(
    ("cause", "told"),
    [
        (ApplicationError("Choose a voice.", type="Held"), ("denied", "Choose a voice.")),
        (ApplicationError("The eye is busy.", type="Trouble"), ("failed", "The eye is busy.")),
        (ApplicationError("KeyError", type="Error"), ("failed", "Making the video stopped with an error.")),
        (
            StepTimeout("", type=TimeoutType.HEARTBEAT, last_heartbeat_details=[]),
            ("failed", "The worker that made the video stopped again and again."),
        ),
        (
            StepTimeout("", type=TimeoutType.START_TO_CLOSE, last_heartbeat_details=[]),
            ("failed", "A step of making the video took too long."),
        ),
    ],
)
async def test_a_run_ends_with_a_sentence(cause: BaseException, told: tuple[str, str]) -> None:
    assert _why(failed(cause)) == told


async def test_how_a_run_ends_when_it_is_stopped_or_out_of_time() -> None:
    async def fails() -> str | None:
        raise failed(ApplicationError("Shot 1 was not ordered.", type="Held"))

    async def hangs() -> str | None:
        await asyncio.sleep(60)
        return None

    broken, stopped = asyncio.create_task(fails()), asyncio.create_task(hangs())
    await asyncio.sleep(0)
    stopped.cancel()
    await asyncio.wait([broken, stopped])
    # Whoever stops it does not have to hear what went wrong because of that.
    assert _how_it_ended(broken, stop_asked=True, out_of_time=False, missing="Shot 2 is missing.") == ("cancelled", None)
    assert _how_it_ended(broken, stop_asked=False, out_of_time=False, missing="Shot 2 is missing.") == ("denied", "Shot 1 was not ordered.")
    # A computer that slept uses up the time too. Nothing is broken then.
    late = (
        "The video was not finished within 2 hours, so it was stopped. "
        "What is made already is kept: start it again, and it goes on where it was."
    )
    assert _how_it_ended(stopped, stop_asked=False, out_of_time=True, missing="") == ("denied", late)
    missing = "Shot 2 is missing."
    assert _how_it_ended(stopped, stop_asked=False, out_of_time=True, missing=missing) == ("denied", f"{late} {missing}")


async def test_a_request_names_a_video_and_a_phase() -> None:
    assert VideoRequest("id", "plan").revision is None
    for wrong in (("", "plan"), ("id", "publish")):
        with pytest.raises(ValueError, match="either 'plan' or 'make'"):
            VideoRequest(*wrong)
    with pytest.raises(ValueError, match="unsupported"):
        VideoRequest("id", "plan", contract_version="VideoRunRequest@v9")


async def test_jobs_are_looked_at_often_at_first_and_then_seldom() -> None:
    assert [_pause(looks) for looks in (0, 29, 30, 89, 90, 900)] == [10, 10, 60, 60, 300, 300]


async def test_the_time_limit_of_a_run_is_not_changed_without_a_patch_marker() -> None:
    """A run that began before keeps its old timer. With another number in the code its replay breaks, again and again,
    until the new limit is over too."""
    lines = Path(video.__file__).read_text(encoding="utf-8").splitlines()
    is_marked = any('workflow.patched("video-limit' in line.partition("#")[0] for line in lines)
    assert video.VIDEO_LIMIT == timedelta(hours=2) or is_marked, (
        "Runs that are under way have a timer of 2 hours. Keep it for them, with workflow.patched(\"video-limit-...\")."
    )
