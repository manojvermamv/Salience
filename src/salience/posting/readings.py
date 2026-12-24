"""Reads how live posts do, at the ages at which numbers are fair to compare, and writes down how each video did.

Before each reading the place is asked whether the post is still there and who can see it, so that a post which was
taken down is not read, and one that only the owner sees is not compared. A reading that fails is tried again until it
would no longer be fair, and is never shown as zero.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta

from salience.posting.contracts import Numbers, Place, PlaceBroken, PlaceCard
from salience.posting.ledger import Ledger, Row
from salience.posting.loans import Asking
from salience.posting.records import PostRecords, Reading, seen_only_by_owner
from salience.posting.results import READING_HOURS, at_age, in_utc, next_reading, reading_times, standing

logger = logging.getLogger(__name__)

DECIDES_AT = 72  # hours: a video's result is what its post had at this age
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
        call_seconds: float = 60.0,
    ) -> None:
        self._places = places
        self._records = store
        self._clock = clock
        self._look = look or ledger.get
        self._asking = Asking(clock)
        self._call_seconds = call_seconds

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
        age = due_age(row.live_at, await self._records.readings(row.row_id), self._clock())
        if age is None:
            return False
        row = await self._look(row.row_id)
        if row.state != "live" or row.handle is None:
            return False
        now = self._clock()
        numbers = await self._numbers(place, row.handle, now)
        if numbers is None:
            await self._records.failed(row.row_id, age, now)
            return False
        how_it_did = await self._standing(row, place.card, numbers) if age == DECIDES_AT else None
        await self._records.keep(row.row_id, age, now, numbers, how_it_did)
        return True

    async def _numbers(self, place: Place, handle: str, now: datetime) -> Numbers | None:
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
        return numbers.model_copy(update={"read_at": now})  # by one clock, so that ages can be compared

    async def _standing(self, row: Row, card: PlaceCard, numbers: Numbers) -> float | None:
        """How the video did against the goal's usual, when this is the post that says so."""
        choice = await self._records.choice_of(row.cycle_id)
        if choice is None or choice.post_id != row.row_id or seen_only_by_owner(row):
            return None
        value = _judged(card, numbers)
        earlier = [_judged(card, one) for one in await self._records.earlier(row, DECIDES_AT)]
        return None if value is None else standing(value, [one for one in earlier if one is not None])


def due_age(live_at: datetime, kept: Sequence[Reading], now: datetime) -> int | None:
    """The age whose numbers are to be read now, or None. Tries that failed count for their own age only."""
    now = in_utc(now)
    by_age = {reading.age_hours: reading for reading in kept}
    read = [reading.read_at for reading in kept if reading.read_at is not None]
    for hours, due in zip(READING_HOURS, reading_times(live_at), strict=True):
        tried = by_age.get(hours, Reading(hours))
        if tried.numbers is not None:
            continue
        if now < due:
            return None
        if at_age([Numbers(read_at=now)], live_at, hours) is None:
            continue  # too late to be fair
        at = next_reading(live_at, read, tried.failures, tried.last_failed_at, now)
        return hours if at is not None and at <= now else None
    return None


def _judged(card: PlaceCard, numbers: Numbers) -> float | None:
    value: float | None = getattr(numbers, card.judged_by) if card.judged_by is not None else None
    return value
