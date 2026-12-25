"""Reads how live posts do, at the ages at which numbers are fair to compare, and writes down how each video did.

Before each reading the place is asked whether the post is still there and who can see it, so that a post which was
taken down is not read, and one that only the owner sees is not compared. A reading that fails is tried again until it
would no longer be fair, and is never shown as zero.

The age counts from when the post went live. A post can be found long after that, as when the computer slept. Then the
place is asked since when it is there. Where it does not say, an age is only read when the longest time that the post can
have been there is still fair for it.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta

from salience.posting.contracts import Numbers, Place, PlaceBroken, PlaceCard
from salience.posting.ledger import Ledger, Row
from salience.posting.loans import Asking
from salience.posting.records import PostRecords, Reading, seen_only_by_owner
from salience.posting.results import READING_HOURS, at_age, next_reading, reading_times, standing
from salience.shared.clock import in_utc

logger = logging.getLogger(__name__)

DECIDES_AT = 72  # hours: a video's result is what its post had at this age
_ABOUT_THAT_TIME = timedelta(hours=1)
_CLOCKS_DIFFER = timedelta(seconds=10)
_ASK_SINCE_EVERY = timedelta(hours=1)
_OLDEST = timedelta(hours=READING_HOURS[-1]) * 1.1  # after that no reading is fair any more


class Readings:
    """`look` asks a post's place where it stands now and gives its row, as `Sender.look` does. Without it the row is
    taken as the ledger has it."""

    def __init__(
        self,
        ledger: Ledger,
        places: Mapping[str, Place],
        store: PostRecords,
        clock: Callable[[], datetime],
        *,
        look: Callable[[str], Awaitable[Row]] | None = None,
        asking: Asking | None = None,
        call_seconds: float = 60.0,
    ) -> None:
        self._places = places
        self._ledger = ledger
        self._records = store
        self._clock = clock
        self._look = look or ledger.get
        self._asking = asking or Asking(clock)
        self._call_seconds = call_seconds
        self._asked_since: dict[str, datetime] = {}

    async def read_due(self) -> int:
        """Read the numbers that are due; returns how many readings were kept."""
        read = 0
        for row in await self._records.live_since(self._clock() - _OLDEST):
            try:
                read += await self._read(row)
            except Exception as error:
                # Only the type: the text of an error can hold an address or a key.
                logger.error("Reading a post's numbers had a fault of its own (%s).", type(error).__name__)
        return read

    async def _read(self, row: Row) -> bool:
        place = self._places.get(row.place_id)
        if place is None or not place.card.gives_numbers or row.live_at is None:
            return False
        kept = await self._records.readings(row.row_id)
        row = await self._with_its_time(place, row)
        age = _age(row, kept, self._clock())
        if age is None:
            return False
        row = await self._look(row.row_id)
        if row.state != "live" or row.handle is None:
            return False
        if _age(row, kept, self._clock()) != age:
            return False  # The look took so long that it is not fair any more.
        numbers = await self._numbers(place, row.handle)
        now = self._clock()
        if _age(row, kept, now) != age:
            return False
        if numbers is None:
            await self._records.failed(row.row_id, age, now)
            return False
        numbers = numbers.model_copy(update={"read_at": now})  # by one clock, so that ages can be compared
        how_it_did = await self._standing(row, place.card, numbers) if age == DECIDES_AT else None
        await self._records.keep(row.row_id, age, now, numbers, how_it_did, on_time=_went_out_on_time(row))
        return True

    async def _with_its_time(self, place: Place, row: Row) -> Row:
        """The row with the place's own word on since when the post is there, if it was found too late to tell. Places
        may answer `there_since`; it is no part of the contract."""
        tells = getattr(place, "there_since", None)
        now, before = self._clock(), self._asked_since.get(row.row_id)
        if tells is None or not left_out_ages(row) or row.handle is None:
            return row
        if before is not None and now - before < _ASK_SINCE_EVERY:
            return row
        self._asked_since[row.row_id] = now
        handle = row.handle
        try:
            since: datetime | None = await self._asking.ask(place.card, lambda: tells(handle), self._call_seconds)
        except Exception as error:
            logger.warning("Since when a post is there could not be asked (%s).", type(error).__name__)
            return row
        earliest = row.there_since_at_the_earliest
        if since is None or since.utcoffset() is None or row.live_at is None or earliest is None:
            return row
        at = in_utc(since)
        if earliest - _CLOCKS_DIFFER <= at < earliest:
            at = in_utc(earliest)
        if not earliest <= at <= row.live_at:
            # Our own record shows that this cannot be: its clock is wrong, or it means the upload. The age stays in
            # doubt.
            return row
        # Both, since from now on it is known.
        await self._ledger.change(row.row_id, ("live",), lambda one: replace(one, live_at=at, not_yet_at=at))
        return await self._ledger.get(row.row_id)

    async def _numbers(self, place: Place, handle: str) -> Numbers | None:
        """What the place counted, or None when it said nothing."""
        try:
            numbers = await self._asking.ask(place.card, lambda: place.numbers(handle), self._call_seconds)
        except PlaceBroken as broken:
            logger.warning("A post's numbers could not be read: %s", broken)
            return None
        except Exception as error:
            logger.error("Reading a post's numbers had a fault of its own (%s).", type(error).__name__)
            return None
        if not numbers.model_dump(exclude={"read_at", "counted_until"}, exclude_none=True):
            return None
        return numbers

    async def _standing(self, row: Row, card: PlaceCard, numbers: Numbers) -> float | None:
        """How the video or text did against the goal's usual, when this is the post that says so."""
        if seen_only_by_owner(row) or not await self._records.decides(row):
            return None
        value = _judged(card, numbers)
        earlier = [_judged(card, one) for one in await self._records.earlier(row, DECIDES_AT)]
        return None if value is None else standing(value, [one for one in earlier if one is not None])


def _went_out_on_time(row: Row) -> bool:
    """Whether it went out at the time of day that was planned, so that its result says something about that time."""
    if row.moved or row.send_at is None or row.live_at is None:
        return False
    return abs(row.live_at - row.send_at) <= _ABOUT_THAT_TIME


def left_out_ages(row: Row) -> tuple[int, ...]:
    """The ages for which it is not known closely enough since when the post is there."""
    if row.live_at is None or row.there_since_at_the_earliest is None:
        return ()
    in_doubt = row.live_at - row.there_since_at_the_earliest
    return tuple(hours for hours in READING_HOURS if in_doubt > timedelta(hours=hours) / 10)


def _age(row: Row, kept: Sequence[Reading], now: datetime) -> int | None:
    return None if row.live_at is None else due_age(row.live_at, kept, now, row.there_since_at_the_earliest)


def due_age(
    live_at: datetime, kept: Sequence[Reading], now: datetime, earliest: datetime | None = None
) -> int | None:
    """The age whose numbers are to be read now, or None. Tries that failed count for their own age only. `earliest` is
    since when the post can have been there; the reading has to be fair for that too."""
    now, earliest = in_utc(now), in_utc(earliest or live_at)
    by_age = {reading.age_hours: reading for reading in kept}
    read = [reading.read_at for reading in kept if reading.read_at is not None]
    for hours, due in zip(READING_HOURS, reading_times(live_at), strict=True):
        tried = by_age.get(hours, Reading(hours))
        if tried.numbers is not None:
            continue
        if now < due:
            return None
        if at_age([Numbers(read_at=now)], live_at, hours) is None or now - earliest > timedelta(hours=hours) * 1.1:
            continue  # too late to be fair
        at = next_reading(live_at, read, tried.failures, tried.last_failed_at, now)
        return hours if at is not None and at <= now else None
    return None


def _judged(card: PlaceCard, numbers: Numbers) -> float | None:
    value: float | None = getattr(numbers, card.judged_by) if card.judged_by is not None else None
    return value
