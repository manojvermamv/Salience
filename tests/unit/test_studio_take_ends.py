"""Jobs that end badly: cancelled by their service, lost by their number, without a file, or that a stop cannot reach."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Held, Trouble
from salience.studio.contracts import Cancelled, Check, Job, MadeFile, Option, Order, ToolBroken
from salience.studio.edit.ffmpeg import EditFailed
from salience.studio.maker import Maker as WholeMaker
from salience.studio.production import SettleUnknown, Take, recipe
from salience.studio.stops import follow_up, stop
from salience.studio.takes import Verdict, make_take, part_made
from support.studio_bench import step
from support.studio_one_shot import OPTION, PART, PRICE, Maker, World, good
from support.studio_productions import DOLLAR, ORDER
from support.studio_tools import PaidMaker

pytestmark = pytest.mark.asyncio


@pytest.fixture
def world(tmp_path: Path) -> Callable[..., Awaitable[World]]:
    async def made(maker: Maker | None = None, **kwargs: Any) -> World:
        return await World(tmp_path, maker or Maker(), **kwargs).begin()

    return made


Worlds = Callable[..., Awaitable[World]]


async def working(here: World) -> Take:
    """A paid take whose job its service is making."""
    take = await here.claim()
    await here.store.start_begun(take.take_id)
    job = await PaidMaker.start(here.maker, ORDER, OPTION, take.take_id, here.folder)
    return await here.store.job_started(take.take_id, job.job_id)


async def working_at_the_second_shot(here: World) -> Take:
    part = f"shot:{here.video.shots[1].shot_id}"
    take, _ = await here.store.claim_take(
        here.video.production_id,
        part,
        recipe(here.video, part),
        try_number=1,
        card=here.maker.card,
        order=ORDER,
        option=OPTION,
        run_job_id="run",
    )
    await here.store.start_begun(take.take_id)
    job_id = here.maker.service.submit("a-secret-key", take.take_id, PRICE)
    return await here.store.job_started(take.take_id, job_id)


# --- Cancelled by the service itself


@pytest.mark.parametrize(("charged", "free"), [(None, False), (0, False), (0, True)])
async def test_a_job_that_its_service_cancels_is_ordered_three_times_at_most(
    world: Worlds, charged: int | None, free: bool
) -> None:
    here = await world(Maker(free=free), limit=5 * DOLLAR)

    async def cancelled(job_id: str, out_dir: Path) -> Job:
        return Job(job_id=job_id, state="cancelled", charged_micros=charged)

    here.maker.on_look = cancelled
    at = step(here.bench, here.video)

    async def attempt(takes: Sequence[Take], failed: Sequence[Take]) -> None:
        assert len(here.maker.starts) < 10, "it is ordered without end"
        await make_take(at, here.video, PART, here.maker, ORDER, here.option, good)

    with pytest.raises(Held, match="could not be made in 3 tries"):
        await part_made(at, here.video, PART, good, attempt)
    assert len(here.maker.starts) == 3
    assert {take.state for take in await here.takes()} == {"failed"}


async def test_a_job_that_ends_after_our_own_stop_uses_up_no_try(world: Worlds) -> None:
    here = await world()
    take = await working(here)
    here.maker.service.jobs["job-1"].state = "cancelled"
    here.maker.on_look = lambda job_id, _: _answer(Job(job_id=job_id, state="cancelled", charged_micros=0))
    assert await follow_up(step(here.bench, here.video), here.video, take, good) is False
    assert [one.state for one in await here.takes()] == ["cancelled"]


async def _answer(job: Job) -> Job:
    return job


# --- Stops


async def test_one_cancel_that_breaks_keeps_no_other_job_from_being_stopped(
    world: Worlds, caplog: pytest.LogCaptureFixture
) -> None:
    here = await world()
    await working(here)
    await working_at_the_second_shot(here)
    asked: list[str] = []

    async def cancel(job_id: str) -> Cancelled:
        asked.append(job_id)
        if job_id == "job-1":
            raise ConnectionError("https://maker.example/?key=hunter2")
        return Cancelled(result="cancelled")

    here.maker.cancel = cancel  # type: ignore[method-assign]
    whole = WholeMaker(here.bench)
    with caplog.at_level(logging.DEBUG):
        told = await whole.stop(whole.step(here.video.production_id))
    assert asked == ["job-1", "job-2"]
    assert [(one.result, one.goes_on) for one in told] == [("not_known", True), ("cancelled", False)]
    assert "hunter2" not in caplog.text


async def test_a_store_that_breaks_at_one_take_does_not_leave_the_others_running(world: Worlds) -> None:
    here = await world()
    first = await working(here)
    second = await working_at_the_second_shot(here)
    whole = WholeMaker(here.bench)
    end = here.store.take_ended

    async def breaks_at_the_first(take_id: str, *args: Any, **kwargs: Any) -> Take:
        if take_id == first.take_id:
            raise OSError("the database is away")
        return await end(take_id, *args, **kwargs)

    here.store.take_ended = breaks_at_the_first  # type: ignore[method-assign]
    with pytest.raises(OSError):
        await whole.stop(whole.step(here.video.production_id))
    states = {one.take_id: one.state for one in await here.takes()}
    assert states == {first.take_id: "working", second.take_id: "cancelled"}


# --- How long a job may take


@pytest.mark.parametrize("quiet", [180, 420, 600, 1800])
async def test_a_job_that_was_started_late_has_all_the_time_of_its_card(world: Worlds, quiet: int) -> None:
    """Its worker died after the claim, and the next one starts it. That says nothing of how long the job takes."""
    here = await world(Maker(quiet_seconds=quiet))
    await here.claim()
    here.clock.pass_by(seconds=min(quiet, 600) + 15 + 31)

    async def three_looks(job_id: str, out_dir: Path) -> Job | None:
        return Job(job_id=job_id, state="working") if here.maker.looks < 3 else None

    here.maker.on_look = three_looks
    assert ((await here.finish()).state, here.maker.looks) == ("ready", 3)


async def test_a_job_that_its_key_brought_back_has_all_the_time_of_its_card(world: Worlds) -> None:
    here = await world(Maker(same_key=True, quiet_seconds=180))

    async def lost() -> None:
        if len(here.maker.starts) == 1:
            here.clock.pass_by(seconds=180 + 15 + 20)
            raise ToolBroken("Paid maker took too long to answer.", may_have_started=True)

    async def look(job_id: str, out_dir: Path) -> Job | None:
        here.maker.service.run(job_id)
        return Job(job_id=job_id, state="working") if here.maker.looks < 3 else None

    here.maker.after_start, here.maker.on_look = lost, look
    assert (await here.make()).state == "ready"


# --- Before and after the tool is called


async def test_a_folder_that_cannot_be_made_is_no_start(world: Worlds) -> None:
    """The tool never heard of it, so nobody has to be asked whether it did."""
    here = await world()
    blocked = here.bench.folder / "takes"
    blocked.parent.mkdir(parents=True, exist_ok=True)
    blocked.write_text("in the way")
    with pytest.raises(Trouble, match="could not be made on this computer's disk"):
        await here.make()
    assert (here.maker.starts, [take.starts_begun for take in await here.takes()]) == ([], [0])
    blocked.unlink()
    here.clock.pass_by(hours=1)
    assert ((await here.finish()).state, len(here.maker.starts)) == ("ready", 1)


async def test_a_new_number_for_a_lost_job_is_followed(world: Worlds) -> None:
    """The service lost the job by its number, and the same key brings the same job back under another one."""
    here = await world(Maker(same_key=True))
    begin = here.maker.start

    async def start(order: Order, option: Option, key: str, out_dir: Path) -> Job:
        job = await begin(order, option, key, out_dir)
        return job.model_copy(update={"job_id": "old"}) if len(here.maker.starts) == 1 else job

    async def look(job_id: str, out_dir: Path) -> Job | None:
        return Job(job_id=job_id, state="unknown", reason="It does not know this job.") if job_id == "old" else None

    here.maker.start, here.maker.on_look = start, look  # type: ignore[method-assign]
    take = await here.make()
    assert (take.state, take.job_id, here.jobs, await here.cost()) == ("ready", "job-1", 1, PRICE)


# --- What a stopped video paid for


async def test_a_clip_that_never_comes_whole_becomes_a_persons_question_after_a_day(world: Worlds) -> None:
    here = await world()
    take = await working(here)

    async def empty(job_id: str, out_dir: Path) -> Job:
        (out_dir / "clip.mp4").write_bytes(b"")
        files = (MadeFile(path=out_dir / "clip.mp4", media_type="video/mp4"),)
        return Job(job_id=job_id, state="done", charged_micros=PRICE, files=files)

    here.maker.on_look = empty
    at = step(here.bench, here.video)
    assert await follow_up(at, here.video, take, good) is True
    here.clock.pass_by(hours=25)
    assert await follow_up(at, here.video, take, good) is False
    (take,) = await here.takes()
    assert take.state == "unknown" and "could not be kept" in str(take.reason)
    # And now a person can say what it cost.
    await here.store.change(
        here.video.production_id,
        expected_revision=here.video.revision,
        changes=[SettleUnknown(take_id=take.take_id, charged_micros=PRICE)],
        changed_by="owner",
    )
    assert [one.charged_micros for one in await here.takes()] == [PRICE]


@pytest.mark.parametrize("error", [EditFailed("The disk is nearly full."), ToolBroken("The eye did not answer.")])
async def test_a_paid_clip_is_settled_even_when_judging_it_breaks(world: Worlds, error: Exception) -> None:
    here = await world()
    take = await working(here)

    async def breaks(*_: Any) -> Verdict:
        raise error

    assert await follow_up(step(here.bench, here.video), here.video, take, breaks) is False
    (take,) = await here.takes()
    assert (take.state, take.charged_micros) == ("refused", PRICE)
    assert take.checks == (
        Check(
            name="looked_at",
            status="not_checked",
            says=f"It was made after the video was stopped, and could not be checked. {error}",
            by="studio",
        ),
    )


async def test_a_stop_does_not_wait_for_a_cancel_for_ever(world: Worlds, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("salience.studio.bench._CANCEL_SECONDS", 0.05)
    here = await world()
    take = await working(here)

    async def hangs(job_id: str) -> Cancelled:
        await asyncio.sleep(60)
        raise AssertionError

    here.maker.cancel = hangs  # type: ignore[method-assign]
    told = await asyncio.wait_for(stop(step(here.bench, here.video), here.video, take), 5)
    assert (told.result, told.goes_on) == ("not_known", True)
