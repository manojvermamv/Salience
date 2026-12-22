"""A row lent to this worker, and the watch over it while a place is asked.

A computer can sleep in the middle of a call. The clock that limits calls stands still then, while the loan runs out
and another worker may take the row. So a loan is short and renewed all the while, and before every outside call and
every result the worker checks that it still holds: by the clock on the wall, by the clock that cannot be set back,
and by the loan's number in the ledger.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Protocol, TypeVar

from salience.posting.contracts import PlaceBroken
from salience.posting.ledger import Ledger, LoanLost, Notice, Purpose, Row

T = TypeVar("T")


class Ask(Protocol):
    """Call a place, for a limited time. Whatever takes too long ends as PlaceBroken."""

    def __call__(self, name: str, call: Callable[[], Awaitable[T]], seconds: float) -> Awaitable[T]: ...


async def ask(name: str, call: Callable[[], Awaitable[T]], seconds: float) -> T:
    """Call a place about no row in particular."""
    async with _limited(name, seconds):
        return await call()


@asynccontextmanager
async def _limited(name: str, seconds: float) -> AsyncIterator[asyncio.Timeout]:
    try:
        async with asyncio.timeout(seconds) as limit:
            yield limit
    except TimeoutError:
        raise PlaceBroken(f"{name} did not answer in time.", may_have_sent=True) from None


class Loan:
    """A row that this worker has for now. `row` is the row as it was lent, or as its send began."""

    def __init__(
        self, ledger: Ledger, row: Row, seconds: float, clock: Callable[[], datetime], since: tuple[datetime, float]
    ) -> None:
        self.row = row
        self._ledger = ledger
        self._seconds = seconds
        self._clock = clock
        self._lost = False
        self._limit: asyncio.Timeout | None = None
        self._count_from(since)

    @property
    def over(self) -> bool:
        return self._lost or self._clock() >= self._wall_end or time.monotonic() >= self._steady_end

    async def ask(self, name: str, call: Callable[[], Awaitable[T]], seconds: float) -> T:
        """Call a place about the row. Raises LoanLost instead of calling when the loan no longer holds."""
        await self.check()
        async with _limited(name, seconds) as limit:
            self._limit = limit
            try:
                return await call()
            finally:
                self._limit = None

    async def check(self) -> None:
        """Make sure that the row is still ours, and renew the loan. Raises LoanLost when it is not."""
        if self.over:
            raise LoanLost
        since = _now(self._clock)
        try:
            await self._ledger.renew(self.row, self._seconds)
        except LoanLost:
            self._lost = True
            raise
        self._count_from(since)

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

    async def save(self, row: Row, notice: Notice | None = None) -> None:
        """Write down what was found out, and give the row back."""
        if self.over:
            raise LoanLost
        await self._ledger.save(*once(replace(row, faults=0), notice))

    async def give_back(self, row: Row) -> None:
        """Give the row back although the loan's time may be over. It works as long as nobody else had the row."""
        await self._ledger.save(row)

    async def keep(self) -> None:
        """Renew the loan for as long as the work goes on, and end a call as soon as the loan no longer holds."""
        while True:
            await asyncio.sleep(min(1.0, self._seconds / 10))
            if not self.over and time.monotonic() >= self._renew_at:
                with suppress(Exception):  # If it cannot be renewed, it is over soon enough.
                    await self.check()
            if self.over and self._limit is not None and not self._limit.expired():
                self._limit.reschedule(asyncio.get_running_loop().time())

    def _count_from(self, since: tuple[datetime, float]) -> None:
        wall, steady = since
        self._wall_end = wall + timedelta(seconds=self._seconds)
        self._steady_end = steady + self._seconds
        self._renew_at = steady + self._seconds / 4


def _now(clock: Callable[[], datetime]) -> tuple[datetime, float]:
    return clock(), time.monotonic()


def once(row: Row, notice: Notice | None) -> tuple[Row, Notice | None]:
    """Leave out a notice that says what the owner was told last."""
    if notice is None or notice.sentence == row.told:
        return row, None
    return replace(row, told=notice.sentence), notice


@asynccontextmanager
async def lent(
    ledger: Ledger, row_id: str, purpose: Purpose, seconds: float, clock: Callable[[], datetime]
) -> AsyncIterator[Loan | None]:
    """The row for as long as the block runs, or None when it is not to be had."""
    since = _now(clock)  # Before it is asked for, so that our end of the loan is never later than the ledger's.
    row = await ledger.take(row_id, seconds, to=purpose)
    if row is None:
        yield None
        return
    loan = Loan(ledger, row, seconds, clock, since)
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
