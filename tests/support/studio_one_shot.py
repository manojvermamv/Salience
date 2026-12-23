"""One shot of a video with a paid maker whose service a test can break, and workers that come one after the other."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from salience.studio.bench import Bench, Step
from salience.studio.contracts import Job, Option, Order
from salience.studio.money import InMemoryTakeMoney, spent_micros
from salience.studio.production import Production, Take, recipe
from salience.studio.store import InMemoryStudioStore
from salience.studio.takes import Verdict, finish, make_take
from support.studio_bench import bench, step
from support.studio_productions import DOLLAR, ORDER, production
from support.studio_tools import FREE, PaidMaker, PretendService
from support.studio_worlds import Clock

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
