"""A take is paid for once, whatever breaks: workers that die, answers that get lost, and a Mac that sleeps."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Bench, Held, Step, Trouble
from salience.studio.contracts import Check, Job, MadeFile, Option, Order, ToolBroken
from salience.studio.money import InMemoryTakeMoney, spent_micros
from salience.studio.production import Production, Take, recipe
from salience.studio.store import InMemoryStudioStore
from salience.studio.stops import follow_up, stop
from salience.studio.takes import Verdict, finish, make_take
from support.studio_bench import bench, step
from support.studio_productions import DOLLAR, ORDER, production
from support.studio_tools import FREE, PaidMaker, PretendService
from support.studio_worlds import Clock

pytestmark = pytest.mark.asyncio

PART = "shot:arm"
PRICE = 200_000
OPTION = Option(settings={"prompt": "A robot arm welds"}, price_micros=PRICE)


class Maker(PaidMaker):
    """A paid maker whose service finishes at once. Tests replace what `start`, `look` and `cancel` do."""

    def __init__(self, *, same_key: bool = False, free: bool = False, **card: Any) -> None:
        super().__init__(PretendService(), "a-secret-key")
        changes: dict[str, Any] = {"same_key_same_job": same_key, **card}
        if free:
            changes |= {"charge": FREE, "tool_id": "free-maker", "name": "Free maker"}
        self._own = self.CARD.model_copy(update=changes)
        self.starts: list[str] = []
        self.looks = 0
        self.before_start: Callable[[], Awaitable[None]] | None = None
        self.after_start: Callable[[], Awaitable[None]] | None = None
        self.on_look: Callable[[str, Path], Awaitable[Job | None]] | None = None

    @property
    def card(self) -> Any:
        return self._own

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        self.starts.append(key)
        if self.before_start is not None:
            await self.before_start()
        job = await super().start(order, option, key, out_dir)
        if self.after_start is not None:
            await self.after_start()
        return job

    async def look(self, job_id: str, out_dir: Path) -> Job:
        self.looks += 1
        if self.on_look is not None:
            answer = await self.on_look(job_id, out_dir)
            if answer is not None:
                return answer
        self.service.finish(job_id)
        return await super().look(job_id, out_dir)


async def good(step: Step, video: Production, take: Take, path: Path, job: Job) -> Verdict:
    return Verdict(True, seconds=4)


class World:
    def __init__(self, folder: Path, maker: Maker, limit: int | None = DOLLAR) -> None:
        self.maker, self.clock, self.folder = maker, Clock(), folder
        self.money = InMemoryTakeMoney({"budget": limit} if limit is not None else {})
        self.store = InMemoryStudioStore(money=self.money, clock=self.clock)
        self.video = production(budget_id="budget")
        self.bench = self.another_worker()

    def another_worker(self) -> Bench:
        """The same store and folder, and nothing of what a process only remembers."""
        return bench(self.folder, [self.maker], store=self.store, clock=self.clock)

    async def begin(self) -> World:
        self.video = await self.store.create(self.video)
        return self

    async def claim(self) -> Take:
        take, mine = await self.store.claim_take(
            self.video.production_id,
            PART,
            recipe(self.video, PART),
            try_number=1,
            card=self.maker.card,
            order=ORDER,
            option=self.option,
            run_job_id="run",
        )
        assert mine
        return take

    async def dies_starting(self, ordered: bool = True) -> Take:
        """What a worker leaves that dies in the middle of a start, with its order sent or not."""
        take = await self.claim()
        await self.store.start_begun(take.take_id)
        if ordered:
            await PaidMaker.start(self.maker, ORDER, OPTION, take.take_id, self.folder)
        return take

    @property
    def option(self) -> Option:
        return OPTION if not self.maker.card.free else OPTION.model_copy(update={"price_micros": 0})

    async def make(self, on: Bench | None = None) -> Take:
        return await make_take(
            step(on or self.bench, self.video), self.video, PART, self.maker, ORDER, self.option, good
        )

    async def finish(self, on: Bench | None = None) -> Take:
        (take,) = await self.takes()
        return await finish(step(on or self.bench, self.video), self.video, take, good)

    async def takes(self) -> tuple[Take, ...]:
        return await self.store.takes(self.video.production_id)

    async def cost(self) -> int:
        return spent_micros(await self.takes())

    @property
    def jobs(self) -> int:
        return self.maker.service.started()


@pytest.fixture
def world(tmp_path: Path) -> Callable[..., Awaitable[World]]:
    async def made(maker: Maker | None = None, **kwargs: Any) -> World:
        return await World(tmp_path, maker or Maker(), **kwargs).begin()

    return made


Worlds = Callable[..., Awaitable[World]]


async def test_a_take_is_ordered_waited_for_kept_and_settled(world: Worlds) -> None:
    here = await world()
    take = await here.make()
    assert (take.state, take.charged_micros, take.seconds, here.jobs) == ("ready", PRICE, 4, 1)
    assert take.file_sha256 is not None and here.bench.files.path(take.file_sha256).read_bytes() == b"moving picture"
    assert not (here.bench.folder / "takes" / take.take_id).exists()


# --- Workers that die


@pytest.mark.parametrize("same_key", [True, False])
async def test_a_worker_that_dies_between_the_claim_and_the_start(world: Worlds, same_key: bool) -> None:
    """The store knows that the tool was never called, so the next worker may do it."""
    here = await world(Maker(same_key=same_key))
    await here.claim()
    here.clock.pass_by(minutes=20)
    assert (await here.finish()).state == "ready"
    assert (len(here.maker.starts), here.jobs, await here.cost()) == (1, 1, PRICE)


@pytest.mark.parametrize("ordered", [True, False])
@pytest.mark.parametrize("same_key", [True, False])
async def test_a_worker_that_dies_in_the_middle_of_a_start(world: Worlds, same_key: bool, ordered: bool) -> None:
    """Nobody can see whether the order went out, so only the same key may be asked for again."""
    here = await world(Maker(same_key=same_key))
    take = await here.dies_starting(ordered)
    here.clock.pass_by(minutes=20)
    if same_key:
        assert (await here.finish()).state == "ready"
        assert here.jobs == 1
    else:
        with pytest.raises(Held, match="Nobody can tell whether Paid maker made this: Shot 1"):
            await here.finish()
        ((take),) = await here.takes()
        assert (take.state, here.maker.starts, here.jobs) == ("unknown", [], int(ordered))
    assert await here.cost() == PRICE  # charged, or held until a person says


async def test_a_worker_that_dies_after_the_file_was_made(world: Worlds) -> None:
    here = await world()

    async def dies(*_: Any) -> Verdict:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        await make_take(step(here.bench, here.video), here.video, PART, here.maker, ORDER, OPTION, dies)
    assert (await here.finish(here.another_worker())).state == "ready"
    assert (here.jobs, await here.cost()) == (1, PRICE)
    assert (await here.finish()).state == "ready"  # and once more changes nothing
    assert (here.jobs, await here.cost()) == (1, PRICE)


async def test_a_young_start_of_another_worker_is_left_alone(world: Worlds) -> None:
    here = await world(Maker(same_key=True))
    take = await here.claim()
    waiting = asyncio.create_task(here.finish())
    await asyncio.sleep(0.05)
    assert here.maker.starts == [] and not waiting.done()
    # The other worker was only slow.
    job = await PaidMaker.start(here.maker, ORDER, OPTION, take.take_id, here.folder)
    await here.store.job_started(take.take_id, job.job_id)
    assert (await waiting).state == "ready"
    assert here.maker.starts == []


async def test_two_workers_at_the_same_shot_start_it_once(world: Worlds) -> None:
    here = await world()
    takes = await asyncio.gather(*(here.make(here.another_worker()) for _ in range(3)))
    assert {take.take_id for take in takes} == {takes[0].take_id}
    assert (len(here.maker.starts), await here.cost()) == (1, PRICE)


# --- Lost answers


async def test_an_unknown_outcome_is_never_started_again(world: Worlds) -> None:
    here = await world()
    with here.maker.service.losing_answers(), pytest.raises(Held, match="up to \\$0.20"):
        await here.make()
    for _ in range(2):
        here.clock.pass_by(hours=1)
        with pytest.raises(Held):
            await here.make(here.another_worker())
    assert (here.maker.starts, here.jobs, await here.cost()) == ([(await here.takes())[0].take_id], 1, PRICE)


async def test_a_lost_answer_is_asked_for_again_with_the_same_key(world: Worlds) -> None:
    here = await world(Maker(same_key=True))

    async def lost_twice() -> None:
        if len(here.maker.starts) < 3:
            raise ToolBroken("Paid maker did not answer.", may_have_started=True)

    here.maker.after_start = lost_twice
    assert (await here.make()).state == "ready"
    assert (len(here.maker.starts), len(set(here.maker.starts)), here.jobs) == (3, 1, 1)


async def test_after_three_more_tries_a_person_is_asked(world: Worlds) -> None:
    here = await world(Maker(same_key=True))

    async def lost() -> None:
        raise ToolBroken("Paid maker did not answer.", may_have_started=True)

    here.maker.after_start = lost
    with pytest.raises(Held, match="say what it cost or that it did not run"):
        await here.make()
    assert (len(here.maker.starts), here.jobs) == (4, 1)
    assert [take.state for take in await here.takes()] == ["unknown"]


async def test_a_job_that_its_service_forgot_is_brought_back_by_its_key(world: Worlds) -> None:
    here = await world(Maker(same_key=True))

    async def forgets(job_id: str, out_dir: Path) -> Job | None:
        return Job(job_id=job_id, state="unknown", reason="It does not say.") if here.maker.looks < 3 else None

    here.maker.on_look = forgets
    assert (await here.make()).state == "ready"
    assert (here.jobs, await here.cost()) == (1, PRICE)


@pytest.mark.parametrize("says", ["raises", "failed", "cancelled"])
async def test_a_clear_no_after_a_lost_answer_is_not_believed(world: Worlds, says: Any) -> None:
    """The first start may have been accepted and paid for, whatever a later one is told."""
    here = await world(Maker(same_key=True))
    begin = here.maker.start

    async def start(order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if not here.maker.starts:
            await begin(order, option, key, out_dir)
            raise ToolBroken("It did not answer.", may_have_started=True)
        here.maker.starts.append(key)
        if says == "raises":
            raise ToolBroken("It is busy.", may_have_started=False)
        return Job(job_id=key, state=says, charged_micros=0, reason="It is busy.", again="later")

    here.maker.start = start  # type: ignore[method-assign]
    with pytest.raises(Held):
        await here.make()
    (take,) = await here.takes()
    assert (take.state, len(here.maker.starts), await here.cost()) == ("unknown", 4, PRICE)


@pytest.mark.parametrize("says", ["raises", "failed"])
async def test_a_no_to_the_worker_that_comes_after_a_crash_is_not_believed(world: Worlds, says: Any) -> None:
    here = await world(Maker(same_key=True))
    await here.dies_starting()
    here.clock.pass_by(minutes=20)

    async def refuses(order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if says == "raises":
            raise ToolBroken("It is busy.", may_have_started=False)
        return Job(job_id=key, state="failed", charged_micros=0, reason="It is busy.", again="later")

    here.maker.start = refuses  # type: ignore[method-assign]
    with pytest.raises(Held):
        await here.finish()
    assert ([one.state for one in await here.takes()], await here.cost()) == (["unknown"], PRICE)


@pytest.mark.parametrize(("charged", "cost"), [(0, 0), (50_000, 50_000), (None, PRICE)])
async def test_a_first_start_that_is_answered_with_a_failed_job(world: Worlds, charged: Any, cost: int) -> None:
    """It came to nothing, and costs what the tool says; when it does not say, the held price counts."""
    here = await world()

    async def fails(order: Order, option: Option, key: str, out_dir: Path) -> Job:
        here.maker.starts.append(key)
        return Job(job_id="", state="failed", charged_micros=charged, reason="It cannot draw this.", again="never")

    here.maker.start = fails  # type: ignore[method-assign]
    take = await here.make()
    assert (take.state, take.reason, await here.cost()) == ("failed", "It cannot draw this.", cost)
    assert take.charge_is_estimate == (charged is None)


@pytest.mark.parametrize("number", ["job-1", "the same job by another name"])
async def test_a_late_answer_to_the_first_start_is_not_lost(world: Worlds, number: str) -> None:
    """Another worker asked with the same key meanwhile. Two numbers then mean one job, so none is cancelled."""
    here = await world(Maker(same_key=True))
    slept, wake = asyncio.Event(), asyncio.Event()
    begin = here.maker.start

    async def start(order: Order, option: Option, key: str, out_dir: Path) -> Job:
        job = await begin(order, option, key, out_dir)
        if slept.is_set():
            return job
        here.clock.pass_by(hours=1)
        slept.set()
        await wake.wait()
        return job.model_copy(update={"job_id": number})

    here.maker.start = start  # type: ignore[method-assign]
    first = asyncio.create_task(here.make())
    await slept.wait()
    looked, look_on = asyncio.Event(), asyncio.Event()

    async def waits(job_id: str, out_dir: Path) -> Job | None:
        looked.set()
        await look_on.wait()
        return None

    here.maker.on_look = waits
    second = asyncio.create_task(here.finish(here.another_worker()))
    await looked.wait()
    wake.set()
    await asyncio.sleep(0.05)
    look_on.set()
    assert {(await first).state, (await second).state} == {"ready"}
    assert (here.jobs, await here.cost(), here.maker.service.jobs["job-1"].state) == (1, PRICE, "done")


async def test_the_end_of_another_job_does_not_end_the_take(world: Worlds) -> None:
    """While one job was looked at, its number was given up and another one took its place."""
    here = await world(Maker(same_key=True))
    take = await here.dies_starting()
    await here.store.job_started(take.take_id, "job-1")

    async def changes_hands(job_id: str, out_dir: Path) -> Job | None:
        if job_id == "job-1":
            await here.store.take_outcome_unknown(take.take_id, "It was lost.", job_id="job-1")
            here.maker.service.add("a-secret-key", take.take_id, PRICE)
            await here.store.job_started(take.take_id, "job-2")
        return None

    here.maker.on_look = changes_hands
    ended = await here.finish()
    assert (ended.state, ended.job_id, await here.cost()) == ("ready", "job-2", PRICE)


async def test_what_certainly_did_not_start_gives_its_money_back(world: Worlds) -> None:
    here = await world()

    async def refuses() -> None:
        raise ToolBroken("There is no room on the disk.", may_have_started=False)

    here.maker.before_start = refuses
    take = await here.make()
    assert (take.state, take.reason, await here.cost()) == ("failed", "There is no room on the disk.", 0)


# --- A Mac that sleeps


@pytest.mark.parametrize("same_key", [True, False])
async def test_an_hour_passes_inside_a_start(world: Worlds, same_key: bool) -> None:
    """The timers of this process stood still. Another worker sees a claim that is an hour old, and must not begin a
    second job; and this one, once awake, must not either."""
    here = await world(Maker(same_key=same_key))
    slept, wake = asyncio.Event(), asyncio.Event()

    async def sleeps() -> None:
        if not slept.is_set():
            here.clock.pass_by(hours=1)
            slept.set()
            await wake.wait()

    here.maker.after_start = sleeps
    first = asyncio.create_task(here.make())
    await slept.wait()
    if same_key:
        # The other worker asks with the same key and gets the same job.
        other = await here.finish(here.another_worker())
        assert other.state == "ready"
    else:
        with pytest.raises(Held):
            await here.finish(here.another_worker())
    wake.set()
    # What the first one brings back when it wakes up is not lost.
    assert (await first).state == "ready"
    assert (here.jobs, await here.cost()) == (1, PRICE)
    assert len(set(here.maker.starts)) == 1


async def test_an_hour_passes_inside_a_start_whose_answer_is_lost(world: Worlds) -> None:
    here = await world()

    async def sleeps_and_loses() -> None:
        here.clock.pass_by(hours=1)
        raise ToolBroken("Paid maker did not answer.", may_have_started=True)

    here.maker.after_start = sleeps_and_loses
    with pytest.raises(Held):
        await here.make()
    with pytest.raises(Held):
        await here.make()
    assert (len(here.maker.starts), here.jobs) == (1, 1)


async def test_an_hour_passes_between_the_claim_and_the_start(world: Worlds) -> None:
    """Meanwhile another worker saw an old claim and began it. The one that wakes up must not begin it too."""
    here = await world()
    claim = here.store.claim_take

    async def slow_claim(*args: Any, **kwargs: Any) -> tuple[Take, bool]:
        take, mine = await claim(*args, **kwargs)
        here.clock.pass_by(hours=1)
        assert (await here.finish(here.another_worker())).state == "ready"
        return take, mine

    here.store.claim_take = slow_claim  # type: ignore[method-assign]
    assert (await here.make()).state == "ready"
    assert (len(here.maker.starts), here.jobs, await here.cost()) == (1, 1, PRICE)


async def test_a_mac_that_wakes_before_its_network_does_not_give_a_job_up(world: Worlds) -> None:
    """The job is old by the clock, but nobody has said that it still works. So it is asked again for a while."""
    here = await world()

    async def no_network_yet(job_id: str, out_dir: Path) -> Job | None:
        if here.maker.looks == 1:
            here.clock.pass_by(hours=1)
        if here.maker.looks < 4:
            raise ToolBroken("Paid maker did not answer.")
        return None

    here.maker.on_look = no_network_yet
    assert ((await here.make()).state, here.maker.service.jobs["job-1"].state) == ("ready", "done")


async def test_a_service_that_never_answers_again_is_not_waited_for_all_day(world: Worlds) -> None:
    here = await world()

    async def silent(job_id: str, out_dir: Path) -> Job | None:
        here.clock.pass_by(hours=1)
        raise ToolBroken("Paid maker did not answer.")

    here.maker.on_look = silent
    take = await here.make()
    assert (take.state, take.charged_micros) == ("failed", 0)  # it still waited in the queue, so it could be cancelled


async def test_one_process_never_starts_a_take_twice_at_once(world: Worlds) -> None:
    here = await world(Maker(same_key=True))
    slept, wake = asyncio.Event(), asyncio.Event()

    async def sleeps() -> None:
        here.clock.pass_by(hours=1)
        slept.set()
        await wake.wait()

    here.maker.after_start = sleeps
    first = asyncio.create_task(here.make())
    await slept.wait()
    second = asyncio.create_task(here.finish())  # the same process, as after a retry
    await asyncio.sleep(0.05)
    assert len(here.maker.starts) == 1
    wake.set()
    assert {(await first).state, (await second).state} == {"ready"}
    assert (len(here.maker.starts), here.jobs, await here.cost()) == (1, 1, PRICE)


async def test_one_process_looks_at_and_keeps_a_take_once_at_a_time(world: Worlds) -> None:
    """A tool may write its file in place, so a second look would empty what the first one is reading."""
    here = await world()
    take = await here.claim()
    await here.store.start_begun(take.take_id)
    job = await PaidMaker.start(here.maker, ORDER, OPTION, take.take_id, here.folder)
    await here.store.job_started(take.take_id, job.job_id)
    at_once: list[int] = []

    async def slow(job_id: str, out_dir: Path) -> Job | None:
        at_once.append(1)
        await asyncio.sleep(0.02)
        assert len(at_once) == 1
        at_once.clear()
        return None

    here.maker.on_look = slow
    ended = await asyncio.gather(*(here.finish() for _ in range(4)))
    assert {take.state for take in ended} == {"ready"}
    assert (here.maker.looks, await here.cost()) == (1, PRICE)


# --- Stops


async def test_a_stop_during_a_paid_start_keeps_the_job_number(world: Worlds) -> None:
    here = await world()
    reached, answer = asyncio.Event(), asyncio.Event()

    async def slow() -> None:
        reached.set()
        await answer.wait()

    here.maker.after_start = slow
    making = asyncio.create_task(here.make())
    await reached.wait()
    making.cancel()
    await asyncio.sleep(0.02)
    making.cancel()  # a second stop is no reason to lose it either
    await asyncio.sleep(0.02)
    assert not making.done()
    answer.set()
    with pytest.raises(asyncio.CancelledError):
        await making
    (take,) = await here.takes()
    assert (take.state, take.job_id) == ("working", "job-1")
    told = await stop(step(here.bench, here.video), here.video, take)
    assert (told.result, told.goes_on) == ("cancelled", False)
    assert [(one.state, one.charged_micros) for one in await here.takes()] == [("cancelled", 0)]


async def test_a_stop_during_a_free_start_ends_it_at_once(world: Worlds) -> None:
    here = await world(Maker(free=True))
    reached = asyncio.Event()

    async def hangs() -> None:
        reached.set()
        await asyncio.sleep(60)

    here.maker.before_start = hangs
    making = asyncio.create_task(here.make())
    await reached.wait()
    making.cancel()
    with pytest.raises(asyncio.CancelledError):
        await making
    assert [take.state for take in await here.takes()] == ["cancelled"]
    here.maker.before_start = None
    assert (await here.make(here.another_worker())).state == "ready"  # and nobody has to wait


@pytest.mark.parametrize(
    ("state", "result", "goes_on"),
    [("queued", "cancelled", False), ("running", "still_running", True), ("done", "too_late", True)],
)
async def test_a_stop_says_what_became_of_each_job(world: Worlds, state: Any, result: str, goes_on: bool) -> None:
    here = await world()
    take = await here.claim()
    job = await PaidMaker.start(here.maker, ORDER, OPTION, take.take_id, here.folder)
    take = await here.store.job_started(take.take_id, job.job_id)
    here.maker.service.jobs[job.job_id].state = state
    told = await stop(step(here.bench, here.video), here.video, take)
    assert (told.result, told.goes_on) == (result, goes_on)
    assert told.says.startswith("Shot 1 (A robot arm welds a car door): ")
    if goes_on:
        # What cannot be stopped is watched until it ends. Then its file is kept and its cost is known.
        assert await follow_up(step(here.bench, here.video), here.video, take, good) is False
        assert [(one.state, one.charged_micros) for one in await here.takes()] == [("ready", PRICE)]


async def test_after_a_stop_nothing_is_begun_even_with_the_same_key(world: Worlds) -> None:
    here = await world(Maker(same_key=True))
    take = await here.dies_starting(ordered=False)
    assert (await stop(step(here.bench, here.video), here.video, take)).goes_on
    assert await follow_up(step(here.bench, here.video), here.video, take, good) is True
    here.clock.pass_by(hours=1)
    assert await follow_up(step(here.bench, here.video), here.video, take, good) is False
    assert ([one.state for one in await here.takes()], here.maker.starts) == (["unknown"], [])


async def test_a_stop_gives_back_what_was_claimed_and_never_ordered(world: Worlds) -> None:
    here = await world()
    take = await here.claim()
    told = await stop(step(here.bench, here.video), here.video, take)
    assert (told.result, told.goes_on, await here.cost()) == ("cancelled", False, 0)
    # A worker that wakes up only now does not order it any more.
    here.clock.pass_by(hours=1)
    ended = await finish(step(here.bench, here.video), here.video, take, good, claimed_now=True)
    assert (ended.state, here.maker.starts) == ("failed", [])


async def test_a_refusal_during_a_stop_is_not_forgotten(world: Worlds) -> None:
    here = await world()
    reached, answer = asyncio.Event(), asyncio.Event()

    async def refuses() -> None:
        reached.set()
        await answer.wait()
        raise ToolBroken("There is no credit left.", may_have_started=False)

    here.maker.before_start = refuses
    making = asyncio.create_task(here.make())
    await reached.wait()
    making.cancel()
    answer.set()
    with pytest.raises(asyncio.CancelledError):
        await making
    assert [(take.state, take.charged_micros) for take in await here.takes()] == [("failed", 0)]


async def test_what_was_paid_for_is_kept_when_nobody_can_check_it(world: Worlds) -> None:
    here = await world()
    take = await here.claim()
    job = await PaidMaker.start(here.maker, ORDER, OPTION, take.take_id, here.folder)
    take = await here.store.job_started(take.take_id, job.job_id)

    async def no_eye(*_: Any) -> Verdict:
        raise Trouble("The eye is busy.")

    assert await follow_up(step(here.bench, here.video), here.video, take, no_eye) is False
    (take,) = await here.takes()
    assert (take.state, take.charged_micros) == ("refused", PRICE)
    assert take.file_sha256 is not None and [check.status for check in take.checks] == ["not_checked"]


# --- Jobs that hang, and results that come late


async def test_a_job_that_does_not_move_is_cancelled_after_its_cards_time(world: Worlds) -> None:
    here = await world(Maker(quiet_seconds=600))

    async def waits(job_id: str, out_dir: Path) -> Job | None:
        here.clock.pass_by(minutes=4)
        return Job(job_id=job_id, state="working")

    here.maker.on_look = waits
    take = await here.make()
    assert (take.state, take.charged_micros) == ("failed", 0)
    assert take.reason == "Paid maker had not finished after 10 minutes, so it was cancelled."


async def test_a_job_that_hangs_and_cannot_be_stopped_is_left_to_be_watched(world: Worlds) -> None:
    here = await world()

    async def runs(job_id: str, out_dir: Path) -> Job | None:
        here.maker.service.run(job_id)
        here.clock.pass_by(hours=1)
        return Job(job_id=job_id, state="working")

    here.maker.on_look = runs
    with pytest.raises(Held, match="It is watched until it ends"):
        await here.make()
    (take,) = await here.takes()
    assert (take.state, here.maker.starts) == ("working", [take.take_id])


async def test_a_job_that_nobody_hears_of_for_a_day_is_a_persons_question(world: Worlds) -> None:
    here = await world()
    take = await here.claim()
    take = await here.store.job_started(take.take_id, "job-1")

    async def silent(job_id: str, out_dir: Path) -> Job | None:
        return Job(job_id=job_id, state="working")

    here.maker.on_look = silent
    assert await follow_up(step(here.bench, here.video), here.video, take, good) is True
    here.clock.pass_by(hours=25)
    assert await follow_up(step(here.bench, here.video), here.video, take, good) is False
    assert [one.state for one in await here.takes()] == ["unknown"]


async def test_a_change_of_the_video_stops_what_was_meant_for_the_old_wish(world: Worlds) -> None:
    here = await world()
    old = here.video
    shot = old.shots[0].model_copy(update={"wanted": "A robot arm paints a car door"})
    here.video = await here.store.save(old.model_copy(update={"shots": (shot, *old.shots[1:])}))
    with pytest.raises(Held, match="changed while it was being made"):
        await make_take(step(here.bench, old), old, PART, here.maker, ORDER, OPTION, good)
    assert (here.maker.starts, await here.takes()) == ([], ())


async def test_more_than_is_left_is_not_ordered(world: Worlds) -> None:
    here = await world(limit=PRICE - 1)
    with pytest.raises(Held, match=r"Shot 1 \(A robot arm welds a car door\) was not ordered. This could cost up to"):
        await here.make()
    assert here.maker.starts == []


async def test_a_failed_check_is_kept_with_its_reason(world: Worlds) -> None:
    here = await world()
    found = Check(name="not_frozen", status="fail", says="It is still for 4 seconds.", by="ffmpeg")

    async def bad(*_: Any) -> Verdict:
        return Verdict(False, found.says, checks=(found,))

    take = await make_take(step(here.bench, here.video), here.video, PART, here.maker, ORDER, OPTION, bad)
    assert (take.state, take.reason, take.checks, take.charged_micros) == ("refused", found.says, (found,), PRICE)


async def test_a_file_that_is_still_being_written_is_looked_at_again(world: Worlds) -> None:
    """A tool may write its clip in place while another worker looks. What was paid for must not be called failed."""
    here = await world()

    async def not_yet(job_id: str, out_dir: Path) -> Job | None:
        if here.maker.looks > 3:
            return None
        (out_dir / "clip.mp4").write_bytes(b"")
        return Job(job_id=job_id, state="done", files=(MadeFile(path=out_dir / "clip.mp4", media_type="video/mp4"),))

    here.maker.on_look = not_yet
    take = await here.make()
    assert (take.state, take.charged_micros, here.maker.looks) == ("ready", PRICE, 4)


async def test_a_file_that_changes_while_it_is_copied_is_not_kept_half(world: Worlds) -> None:
    here = await world()
    keep, copies = here.bench.files.keep, 0

    async def slow_copy(path: Path) -> str:
        nonlocal copies
        copies += 1
        if copies == 1:
            path.write_bytes(b"moving")  # as another worker's tool leaves it for a moment
            sha256 = await keep(path)
            path.write_bytes(b"moving picture")
            return sha256
        return await keep(path)

    here.bench.files.keep = slow_copy  # type: ignore[method-assign]
    take = await here.make()
    assert take.file_sha256 is not None
    assert here.bench.files.path(take.file_sha256).read_bytes() == b"moving picture"


async def test_a_paid_clip_without_a_usable_file_is_never_called_failed(world: Worlds) -> None:
    here = await world()

    async def empty(job_id: str, out_dir: Path) -> Job | None:
        (out_dir / "clip.mp4").write_bytes(b"")
        return Job(job_id=job_id, state="done", files=(MadeFile(path=out_dir / "clip.mp4", media_type="video/mp4"),))

    here.maker.on_look = empty
    with pytest.raises(Trouble, match="there is nothing in it"):
        await here.make()
    assert [take.state for take in await here.takes()] == ["working"]
    here.maker.on_look = None  # later it is there after all
    assert ((await here.finish()).state, len(here.maker.starts), await here.cost()) == ("ready", 1, PRICE)


async def test_two_processes_that_keep_one_take_end_it_well(world: Worlds) -> None:
    here = await world()
    take = await here.claim()
    await here.store.start_begun(take.take_id)
    job = await PaidMaker.start(here.maker, ORDER, OPTION, take.take_id, here.folder)
    await here.store.job_started(take.take_id, job.job_id)
    ended = await asyncio.gather(*(here.finish(here.another_worker()) for _ in range(4)))
    assert {one.state for one in ended} == {"ready"} and await here.cost() == PRICE


async def test_a_free_tool_that_makes_the_wrong_kind_of_file_has_failed(world: Worlds) -> None:
    here = await world(Maker(free=True))

    async def sound(job_id: str, out_dir: Path) -> Job | None:
        (out_dir / "a.wav").write_bytes(b"RIFF")
        return Job(job_id=job_id, state="done", files=(MadeFile(path=out_dir / "a.wav", media_type="audio/wav"),))

    here.maker.on_look = sound
    assert (await here.make()).reason == "Free maker made nothing that can be used here."
