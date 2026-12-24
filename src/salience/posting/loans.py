"""A row lent to this worker, and the watch over it while a place is asked.

A computer can sleep in the middle of a call. The clock that limits calls stands still then, while the loan runs out
and another worker may take the row. So a loan is short and renewed all the while, and before every outside call and
every result the worker checks that it still holds: by the clock on the wall, by the clock that cannot be set back,
and by the loan's number in the ledger.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, Protocol, TypeVar

from salience.posting.contracts import NotAllowedNow, PlaceBroken, PlaceCard, Usable
from salience.posting.ledger import Ledger, LoanLost, Notice, Purpose, Row

T = TypeVar("T")
LONGEST_WAIT = 7 * 86_400.0  # seconds; what a place asks for beyond that is not believed


class Ask(Protocol):
    """Call a place, for a limited time. Whatever takes too long ends as PlaceBroken."""

    def __call__(self, card: PlaceCard, call: Callable[[], Awaitable[T]], seconds: float) -> Awaitable[T]: ...


class Asking:
    """Calls to places, about a row or not. A place that asked to be left alone is not called until then."""

    def __init__(self, clock: Callable[[], datetime]) -> None:
        self._clock = clock
        self._rests: dict[str, tuple[datetime, float, str]] = {}  # until when, how long that was, and its words

    async def ask(self, card: PlaceCard, call: Callable[[], Awaitable[T]], seconds: float) -> T:
        """Call a place about no row in particular."""
        async with self.limited(card, seconds):
            return self.heard(card, await call())

    @asynccontextmanager
    async def limited(self, card: PlaceCard, seconds: float) -> AsyncIterator[asyncio.Timeout]:
        self._leave_alone(card)
        try:
            async with asyncio.timeout(seconds) as limit:
                yield limit
        except TimeoutError:
            raise PlaceBroken(f"{card.name} did not answer in time.", may_have_sent=True) from None
        except PlaceBroken as broken:
            self._rest(card, broken.wait_seconds, str(broken))
            raise

    def heard(self, card: PlaceCard, answer: T) -> T:
        """An answer, after taking note of a wish to be left alone in it."""
        if isinstance(answer, Usable) and answer.problem is not None:
            self._rest(card, answer.wait_seconds, answer.problem)
        return answer

    def _rest(self, card: PlaceCard, seconds: float | None, sentence: str) -> None:
        if seconds:
            seconds = min(seconds, LONGEST_WAIT)
            self._rests[card.place_id] = (self._clock() + timedelta(seconds=seconds), seconds, sentence)

    def _leave_alone(self, card: PlaceCard) -> None:
        until, asked, sentence = self._rests.get(card.place_id, (None, 0.0, ""))
        if until is None:
            return
        left = (until - self._clock()).total_seconds()
        if 0 < left <= asked:  # More than it asked for means that the clock was set back.
            raise PlaceBroken(sentence, wait_seconds=left)
        del self._rests[card.place_id]


class Loan:
    """A row that this worker has for now. `row` is the row as it was lent, or as its send began."""

    def __init__(
        self,
        ledger: Ledger,
        row: Row,
        seconds: float,
        clock: Callable[[], datetime],
        asking: Asking,
        since: tuple[datetime, float],
    ) -> None:
        self.row = row
        self._asking = asking
        self._ledger = ledger
        self._seconds = seconds
        self._clock = clock
        self._lost = False
        self._limit: asyncio.Timeout | None = None
        self._renew_at: float
        self._count_from(since)

    @property
    def over(self) -> bool:
        return self._lost or self._clock() >= self._wall_end or time.monotonic() >= self._steady_end

    async def ask(self, card: PlaceCard, call: Callable[[], Awaitable[T]], seconds: float) -> T:
        """Call a place about the row. Raises LoanLost instead of calling when the loan no longer holds."""
        await self.check()
        async with self._asking.limited(card, seconds) as limit:
            self._limit = limit
            try:
                return self._asking.heard(card, await call())
            finally:
                self._limit = None

    async def check(self) -> None:
        """Make sure that the row is still ours, and renew the loan. Raises LoanLost when it is not."""
        if self.over:
            raise LoanLost
        since = _now(self._clock)
        try:
            in_time = await _done_within(self._left / 2, self._ledger.renew(self.row, self._seconds))
        except LoanLost:
            self._lost = True
            raise
        if in_time:
            self._count_from(since)
        if not in_time or self.over:  # It may have slept while it asked.
            raise LoanLost

    async def start(self, row: Row) -> Row | None:
        """Put on record that the row is being sent. None when its cycle may not send it."""
        if self.over:
            raise LoanLost
        since = _now(self._clock)
        started = await self._ledger.start(row, self._seconds)
        if started is not None:
            self.row = started
            self._count_from(since)
        return started

    async def note(self, name: str, value: str) -> None:
        if self.over:
            raise LoanLost
        await self._ledger.note(self.row, name, value)
        if self.over:
            raise LoanLost

    async def may_post(self) -> None:
        """Raises NotAllowedNow when the post that is being sent may not be made any more, and LoanLost as `check` does."""
        await self.check()
        leave = await self._ledger.may_go_on(self.row)
        if self.over:
            raise LoanLost
        if leave != "open":
            raise NotAllowedNow(is_over=leave == "over")

    async def save(self, row: Row, notice: Notice | None = None) -> None:
        """Write down what was found out, and give the row back."""
        if self.over:
            raise LoanLost
        await self._ledger.save(*once(replace(row, faults=0), notice))

    async def give_back(self, row: Row) -> None:
        """Give the row back although the loan's time may be over. It works as long as nobody else had the row."""
        await self._ledger.save(row)

    async def keep(self) -> None:
        """Renew the loan for as long as the work goes on, and end a call as soon as the loan no longer holds.

        Renewing goes on beside this watch, which never waits for it: a database that hangs must not hide the end.
        """
        renewing: asyncio.Task[None] | None = None
        try:
            while True:
                await asyncio.sleep(min(1.0, self._seconds / 10))
                if self.over:
                    if self._limit is not None and not self._limit.expired():
                        self._limit.reschedule(asyncio.get_running_loop().time())
                elif time.monotonic() >= self._renew_at and (renewing is None or renewing.done()):
                    self._renew_at = time.monotonic() + self._seconds / 8  # When to try once more if this fails.
                    renewing = asyncio.create_task(self._renewed())
        finally:
            if renewing is not None:
                renewing.cancel()

    async def _renewed(self) -> None:
        with suppress(Exception):  # If it cannot be renewed, it is over soon enough.
            await self.check()

    @property
    def _left(self) -> float:
        return min((self._wall_end - self._clock()).total_seconds(), self._steady_end - time.monotonic())

    def _count_from(self, since: tuple[datetime, float]) -> None:
        wall, steady = since
        self._wall_end = wall + timedelta(seconds=self._seconds)
        self._steady_end = steady + self._seconds
        self._renew_at = steady + self._seconds / 4


async def _done_within(seconds: float, work: Coroutine[Any, Any, None]) -> bool:
    """Whether `work` was done in time. If not, it is told to end, but nobody waits until it has."""
    task = asyncio.create_task(work)
    try:
        await asyncio.wait({task}, timeout=seconds)
        if task.done():
            task.result()
            return True
        return False
    finally:
        if not task.done():
            task.add_done_callback(lambda late: late.cancelled() or late.exception())  # Nobody asks for it any more.
            task.cancel()


def _now(clock: Callable[[], datetime]) -> tuple[datetime, float]:
    return clock(), time.monotonic()


def once(row: Row, notice: Notice | None) -> tuple[Row, Notice | None]:
    """Leave out a notice that says what the owner was told last."""
    if notice is None or notice.sentence == row.told:
        return row, None
    return replace(row, told=notice.sentence), notice


@asynccontextmanager
async def lent(
    ledger: Ledger, row_id: str, purpose: Purpose, seconds: float, clock: Callable[[], datetime], asking: Asking
) -> AsyncIterator[Loan | None]:
    """The row for as long as the block runs, or None when it is not to be had."""
    since = _now(clock)  # Before it is asked for, so that our end of the loan is never later than the ledger's.
    row = await ledger.take(row_id, seconds, to=purpose)
    if row is None:
        yield None
        return
    loan = Loan(ledger, row, seconds, clock, asking, since)
    keeper = asyncio.create_task(loan.keep())
    try:
        yield loan
    finally:
        keeper.cancel()


class LoanNotes:
    """A place's notes for one row. They check the loan first, so a place that turns to them cannot go on too late."""

    def __init__(self, loan: Loan) -> None:
        self._loan = loan
        self._kept = dict(loan.row.notes)

    async def read(self) -> dict[str, str]:
        await self._loan.check()
        return dict(self._kept)

    async def write(self, name: str, value: str) -> None:
        await self._loan.note(name, value)
        self._kept[name] = value

    async def may_post(self) -> None:
        await self._loan.may_post()


class NoNotes:
    """For a look about a post that is not known to be ours: there is nothing to remember yet."""

    async def read(self) -> dict[str, str]:
        return {}

    async def write(self, name: str, value: str) -> None:
        return None

    async def may_post(self) -> None:
        raise NotAllowedNow(is_over=True)  # A look never posts.
