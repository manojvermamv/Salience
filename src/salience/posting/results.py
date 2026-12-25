"""When a post's numbers are read, and what one post's number says next to the goal's other posts there.

A number is only fair to compare with one read at the same age, so numbers are read at fixed ages. A reading that
was missed by more than a tenth of its age is left out. It is never shown as zero or filled in from another age.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from statistics import median

from salience.posting.contracts import Numbers

READING_HOURS = (1, 6, 24, 72, 7 * 24, 28 * 24)
_COMPARED_WITH = 10
_FEWEST_TO_COMPARE_WITH = 3
_LONGEST_WAIT_MINUTES = 60


def reading_times(live_at: datetime) -> tuple[datetime, ...]:
    """When to read a post's numbers: at 1, 6, 24 and 72 hours, and 7 and 28 days. In UTC."""
    live = in_utc(live_at)
    return tuple(live + timedelta(hours=hours) for hours in READING_HOURS)


def next_reading(
    live_at: datetime, read: Sequence[datetime], failures: int, last_failed_at: datetime | None, now: datetime
) -> datetime | None:
    """When to read the numbers next, which is now or earlier when a reading is due. None when no reading is left.

    `read` is when the numbers were read, `failures` how many tries in a row have failed since then, and
    `last_failed_at` when the last of them did. After a failure the next try waits 1, 2, 4, 8, 16 and 32 minutes, and
    then an hour each time, always from that failure, so a place that is down is not asked over and over.
    """
    waited: datetime | None = None
    if failures > 0:
        if last_failed_at is None:
            raise ValueError("a failed reading needs the time when it failed")
        waited = in_utc(last_failed_at) + _wait(failures)
    for hours, due in zip(READING_HOURS, reading_times(live_at), strict=True):
        if any(_off(time, due) <= _allowed(hours) for time in read):
            continue
        try_at = due if waited is None else max(due, waited)
        if max(try_at, in_utc(now)) <= due + _allowed(hours):
            return try_at
    return None


def at_age(numbers: Sequence[Numbers], live_at: datetime, hours: float) -> Numbers | None:
    """The numbers read nearest to when the post was this old, or None when none were read within a tenth of that."""
    aimed_at = in_utc(live_at) + timedelta(hours=hours)
    nearest = min(numbers, key=lambda one: _off(one.read_at, aimed_at), default=None)
    if nearest is None or _off(nearest.read_at, aimed_at) > _allowed(hours):
        return None
    return nearest


def standing(value: float, earlier: Sequence[float]) -> float | None:
    """How a post did against the goal's usual there: 2.0 is twice the middle value of the last 10 before it.

    `earlier` holds the values of the posts before it, oldest first, all at the same age. None when there are fewer
    than 3. Where the usual is nothing at all, as on a young channel, one of something counts as twice that.
    """
    compared_with = earlier[-_COMPARED_WITH:]
    if len(compared_with) < _FEWEST_TO_COMPARE_WITH:
        return None
    usual = median(compared_with)
    return value / usual if usual > 0 else 1 + value


def _wait(failures: int) -> timedelta:
    return timedelta(minutes=min(2 ** (failures - 1), _LONGEST_WAIT_MINUTES))


def _allowed(hours: float) -> timedelta:
    return timedelta(hours=hours) / 10


def _off(time: datetime, aimed_at: datetime) -> timedelta:
    return abs(in_utc(time) - aimed_at)


def in_utc(time: datetime) -> datetime:
    """The same moment in UTC. Local times cannot be compared or added to safely when the clocks change."""
    if time.utcoffset() is None:
        raise ValueError("a time needs its time zone")
    return time.astimezone(UTC)
