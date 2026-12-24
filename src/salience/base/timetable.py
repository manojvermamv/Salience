"""When a goal's next cycle starts by itself, and what keeps it from starting.

Nothing here reads a clock or starts anything. A time that was missed is never caught up: whatever happened since the
last start, there is one next start, and it lies ahead.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from typing import Literal
from zoneinfo import ZoneInfo, available_timezones

from salience.told import Refused

_EVERY = re.compile(r"([1-9][0-9]{0,2})([hd])")
_AT = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
_MOST = {"h": 720, "d": 31}
_DAY = timedelta(days=1)
_SECOND = timedelta(seconds=1)
_IN_A_ROW = 3
_CLOCKS_DIFFER = timedelta(minutes=5)
LATEST = timedelta(hours=1)  # after its time a start is left out, as when the computer slept

SkipReason = Literal["stopped", "paused", "late", "unfinished", "limit_too_low", "month_limit"]
# What became of one start. `unfinished`: its cycle is still going, waiting or held, so nothing can be said yet.
# `month_limit`, `stopped` and `paused` are skips too, but no failures of the goal.
StartResult = Literal["unfinished", "result", "no_result", "skipped", "month_limit", "stopped", "paused"]


@dataclass(frozen=True)
class Timetable:
    """`every` is `1h` to `720h` or `1d` to `31d`. `at` is a time of day such as `09:00`, only with days.

    Without `at`, a day is 24 hours. With it, a day is one of the zone's days, which may be 23 or 25 hours long.
    """

    every: str
    at: str | None
    time_zone: str

    def __post_init__(self) -> None:
        found = _EVERY.fullmatch(self.every)
        if found is None or int(found[1]) > _MOST[found[2]]:
            raise Refused(
                "Say how often as a number of hours or days, from 1h to 720h or from 1d to 31d, such as 6h or 1d."
            )
        if self.at is not None and _AT.fullmatch(self.at) is None:
            raise Refused("Give the time of day as hours and minutes, such as 09:00.")
        if self.at is not None and found[2] != "d":
            raise Refused("A time of day goes only with days, such as every 1d at 09:00.")
        _zone(self.time_zone)

    @property
    def step(self) -> timedelta:
        count = int(self.every[:-1])
        return timedelta(days=count) if self.every.endswith("d") else timedelta(hours=count)


@dataclass(frozen=True)
class Skipped:
    """Why no cycle was started at its time."""

    reason: SkipReason
    sentence: str

    @property
    def result(self) -> StartResult:
        """How this counts for `should_pause`."""
        if self.reason in ("month_limit", "stopped", "paused"):
            return self.reason
        return "skipped"


def next_start(
    timetable: Timetable, after: datetime, last: datetime | None, stored: datetime | None = None
) -> datetime:
    """The next start later than `after`, in UTC. `last` is when the last one was due, or None before the first.

    Starts keep their distance from `last`, so a late one does not move those that follow. The first comes at the next
    `at`, or one step from `after`.

    `stored` is the next start as it was worked out before, for the same timetable. It stays until it has come. One
    that lies further ahead than one step was worked out while the clock was wrong. It would never come, so ask here
    in every round, and not only when `stored` has come.
    """
    after, step = in_utc(after), timetable.step
    last = None if last is None else in_utc(last)
    if stored is not None:
        stored = in_utc(stored)
        if after < stored and _can_be_true(timetable, stored, after):
            return stored
        if stored <= after:
            last = stored
    if last is not None and last > after + step:
        last = None  # Written by a clock that was wrong. Counting on from there could mean years without a start.
    if timetable.at is None:
        if last is None:
            return after + step
        return last + step * max(1, (after - last) // step + 1)
    at, zone = time.fromisoformat(timetable.at), _zone(timetable.time_zone)
    today, days = after.astimezone(zone).date(), step
    if last is None:
        day, days = today, _DAY
    else:
        started = _day_of(last, at, zone)
        day = started + step * max(1, (today - started) // step)
    while (start := _moment(day, at, zone)) <= after:
        day += days
    return start


def _can_be_true(timetable: Timetable, stored: datetime, after: datetime) -> bool:
    """Whether a start that was worked out before can lie as far ahead as it does.

    With a time of day the days of the zone are counted, since a day in which the clocks change is longer or shorter. The
    clock that is asked now may also be a little behind the one that `stored` was worked out with.
    """
    now = after + _CLOCKS_DIFFER
    if timetable.at is None:
        return stored <= now + timetable.step
    zone = _zone(timetable.time_zone)
    day = _day_of(stored, time.fromisoformat(timetable.at), zone)
    return day <= now.astimezone(zone).date() + timetable.step


def _day_of(start: datetime, at: time, zone: ZoneInfo) -> date:
    """The day that a start counts for. When the clocks jump over the end of a day, its start comes as the next begins."""
    day = start.astimezone(zone).date()
    return day - _DAY if _moment(day - _DAY, at, zone) == start else day


def month_start(now: datetime, time_zone: str) -> datetime:
    """The first moment, in UTC, of the month that it is in that zone."""
    zone = _zone(time_zone)
    return _moment(in_utc(now).astimezone(zone).date().replace(day=1), time(), zone)


def may_start(
    *,
    stopped: bool,
    paused: bool,
    unfinished: int,
    month_committed_micros: int,
    month_limit_micros: int | None,
    cycle_limit_micros: int,
    late: timedelta = timedelta(),
) -> Skipped | None:
    """Why no cycle may start now, or None when one may. A cycle is counted with the most that it may cost.

    `late` is how long ago the start was due.
    """
    if stopped:
        return Skipped("stopped", "This goal is stopped, so no cycle was started.")
    if paused:
        return Skipped("paused", "This goal's timetable is paused, so no cycle was started.")
    if late > LATEST:
        return Skipped(
            "late",
            "The time for this cycle passed more than an hour ago, so it was not started. Nothing was running at that "
            "time, for example because the computer was asleep or off.",
        )
    if unfinished:
        earlier = (
            "An earlier cycle of this goal is" if unfinished == 1 else f"{unfinished} earlier cycles of this goal are"
        )
        return Skipped("unfinished", f"{earlier} not finished, so no new one was started.")
    if month_limit_micros is not None and cycle_limit_micros > month_limit_micros:
        # No new month helps here, so this counts as a failure and the owner is asked.
        return Skipped(
            "limit_too_low",
            f"This month's limit is {dollars(month_limit_micros)}, but one cycle may cost up to "
            f"{dollars(cycle_limit_micros)}, so no cycle can ever start. Raise the goal's limit for a month, or lower "
            "what one cycle may cost.",
        )
    if month_limit_micros is not None and cycle_limit_micros > max(0, month_limit_micros - month_committed_micros):
        return Skipped(
            "month_limit",
            f"This month's limit is {dollars(month_limit_micros)} and {dollars(month_committed_micros)} of it is "
            f"spent or set aside. That does not cover another cycle, which may cost up to "
            f"{dollars(cycle_limit_micros)}, so none was started. The timetable goes on by itself next month.",
        )
    return None


def should_pause(results: Sequence[StartResult]) -> bool:
    """Whether the timetable stops and the owner is asked: the last three starts, newest last, led to nothing.

    Starts skipped for the month's limit, or while the goal was stopped or paused, are left out first: they neither
    add to a row nor break one. So do not cut the list to three before asking. Best never keep such starts at all, and
    empty the list when the owner lets the timetable go on.
    """
    counted = [result for result in results if result not in ("month_limit", "stopped", "paused")]
    last = counted[-_IN_A_ROW:]
    return len(last) == _IN_A_ROW and all(result in ("skipped", "no_result") for result in last)


def in_utc(moment: datetime) -> datetime:
    """The same moment in UTC, because hours added in a local time are wrong on days when the clocks change."""
    if moment.utcoffset() is None:
        raise Refused("A moment needs a time zone.")
    return moment.astimezone(UTC)


@cache
def _zone(name: str) -> ZoneInfo:
    # Asked by its exact name: this computer's files may also answer to names that another computer does not know.
    if name not in available_timezones() or name == "Factory":
        raise Refused("Give a time zone by its name, such as Europe/Berlin.")
    return ZoneInfo(name)


def _moment(day: date, at: time, zone: ZoneInfo) -> datetime:
    """When the clocks in `zone` first show this time on this day, or the first moment after it if they skip it."""
    wall = datetime.combine(day, at, zone)
    moment = wall.astimezone(UTC)
    if moment.astimezone(zone).replace(tzinfo=None) == wall.replace(tzinfo=None):
        return moment
    # The clocks jump over this time. Read with the offset from before the jump it lies after it, and the other way
    # round, so the jump is searched for between the two.
    before, offset = wall.replace(fold=1).astimezone(UTC), moment.astimezone(zone).utcoffset()
    while moment - before > _SECOND:
        middle = before + (moment - before) // _SECOND // 2 * _SECOND
        if middle.astimezone(zone).utcoffset() == offset:
            moment = middle
        else:
            before = middle
    return moment


def dollars(micros: int) -> str:
    """An exact amount: more than two digits are shown when cents alone would not be true."""
    whole, rest = divmod(micros, 1_000_000)
    digits = f"{rest:06d}".rstrip("0").ljust(2, "0")
    return f"${whole:,}.{digits}"
