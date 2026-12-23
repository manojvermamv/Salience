"""What is around every step of a video run: beats, one try at a time, and an end that a person can read."""

from __future__ import annotations

import asyncio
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
from salience.studio.pulse import Pulse
from salience.workflows import video as video_module
from salience.workflows.video import ShotRequest, VideoActivities, VideoRequest, VideoWorkflowState, _pause, _why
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
        return SimpleNamespace(job_id=uuid4())

    async def begin(self) -> World:
        self.production_id = (await self.maker.bench.store.create(production())).production_id
        return self

    async def shoot(self, *, limit: timedelta | None = None) -> None:
        """The step that makes a shot, as Temporal calls it."""
        environment = ActivityEnvironment()
        environment.info = environment.default_info()
        if limit is not None:
            environment.info = SimpleNamespace(**{**vars(environment.info), "start_to_close_timeout": limit})  # type: ignore[assignment]

        def beat(*_: Any) -> None:
            self.beats += 1

        environment.on_heartbeat = beat
        await environment.run(self.activities.shoot, ShotRequest(self.production_id, "arm"))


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
    monkeypatch.setattr(video_module, "Pulse", lambda tell: Pulse(tell, quiet_seconds=0.1))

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
    monkeypatch.setattr(video_module, "_END_ROOM_SECONDS", 9.9)
    with pytest.raises(ApplicationError, match="took longer than"):
        await world.shoot(limit=timedelta(seconds=10))
    assert ended.is_set()


async def test_the_status_stays_fresh_while_a_long_call_goes_well(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whoever watches a video sees by its progress time that somebody is at it, also when a search takes minutes."""
    world = await World(folder).begin()
    monkeypatch.setattr(video_module, "_STATUS_SECONDS", 0.03)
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
    ("cause", "told"),
    [
        (ApplicationError("Choose a voice.", type="Held"), ("denied", "Choose a voice.")),
        (ApplicationError("The eye is busy.", type="Trouble"), ("failed", "The eye is busy.")),
        (ApplicationError("KeyError", type="Error"), ("failed", "Making the video stopped with an error.")),
        (
            StepTimeout("", type=TimeoutType.HEARTBEAT, last_heartbeat_details=[]),
            ("failed", "The worker that made the video stopped responding."),
        ),
        (
            StepTimeout("", type=TimeoutType.START_TO_CLOSE, last_heartbeat_details=[]),
            ("failed", "A step of making the video took too long."),
        ),
    ],
)
async def test_a_run_ends_with_a_sentence(cause: BaseException, told: tuple[str, str]) -> None:
    assert _why(failed(cause)) == told


async def test_a_request_names_a_video_and_a_phase() -> None:
    assert VideoRequest("id", "plan").revision is None
    for wrong in (("", "plan"), ("id", "publish")):
        with pytest.raises(ValueError, match="either 'plan' or 'make'"):
            VideoRequest(*wrong)
    with pytest.raises(ValueError, match="unsupported"):
        VideoRequest("id", "plan", contract_version="VideoRunRequest@v9")


async def test_jobs_are_looked_at_often_at_first_and_then_seldom() -> None:
    assert [_pause(looks) for looks in (0, 29, 30, 89, 90, 900)] == [10, 10, 60, 60, 300, 300]
