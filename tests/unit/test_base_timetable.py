"""When a goal's next cycle starts by itself, and when it does not."""

from __future__ import annotations

from bisect import bisect_right
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from zoneinfo import ZoneInfo

import pytest

from salience.base.timetable import (
    Skipped,
    StartResult,
    Timetable,
    in_utc,
    may_start,
    month_start,
    next_start,
    should_pause,
)

# In Nuuk the clocks jump from 23:00 to midnight, so a late start of that day falls into the next one.
ZONES = ("Europe/Berlin", "America/New_York", "Asia/Kolkata", "Australia/Lord_Howe", "America/Nuuk")
HOUR = timedelta(hours=1)
YEAR = datetime(2026, 1, 1, tzinfo=UTC)
HOURS = [YEAR + n * HOUR for n in range(365 * 24)]


def berlin(*parts: int, fold: int = 0) -> datetime:
    return datetime(*parts, tzinfo=ZoneInfo("Europe/Berlin"), fold=fold)  # type: ignore[misc,arg-type]


# --- What a timetable may be


@pytest.mark.parametrize("every", ["1h", "6h", "720h", "1d", "31d"])
def test_every_is_hours_or_days(every: str) -> None:
    assert Timetable(every, None, "UTC").every == every


@pytest.mark.parametrize(
    "every",
    ["", "0h", "721h", "0d", "32d", "01h", "1.5h", "-1h", "1 h", "1H", "h", "1w", "1h\n", "٣h", "1000h", "1h1d"],
)
def test_any_other_every_is_refused_in_a_sentence(every: str) -> None:
    with pytest.raises(ValueError, match="from 1h to 720h or from 1d to 31d, such as 6h or 1d"):
        Timetable(every, None, "UTC")


@pytest.mark.parametrize("at", ["", "9:00", "24:00", "09:60", "09:00:00", "0900", "09:00\n", "noon"])
def test_a_time_of_day_is_hours_and_minutes(at: str) -> None:
    with pytest.raises(ValueError, match="such as 09:00"):
        Timetable("1d", at, "UTC")


def test_a_time_of_day_needs_days() -> None:
    with pytest.raises(ValueError, match="only with days"):
        Timetable("24h", "09:00", "UTC")


@pytest.mark.parametrize(
    "zone",
    ["", "Mars/Base", "europe/berlin", "Europe", "../UTC", "/etc/localtime", "localtime", "Factory", "right/UTC", "\0"],
)
def test_a_zone_that_is_not_a_real_one_is_refused(zone: str) -> None:
    """Also one that this computer's files would give, but another computer's would not."""
    with pytest.raises(ValueError, match="such as Europe/Berlin"):
        Timetable("1d", "09:00", zone)


# --- The next start


@cache
def _local_times(zone: str) -> list[tuple[datetime, datetime]]:
    """Every fifth minute of a year and a bit, with what the clock on the wall shows then."""
    place, first = ZoneInfo(zone), YEAR - timedelta(days=3)
    moments = [first + n * timedelta(minutes=5) for n in range(400 * 24 * 12)]
    return [(moment, moment.astimezone(place)) for moment in moments]


@cache
def starts(zone: str, at: str) -> list[datetime]:
    """The one start of each day, found by looking at the clock: the first moment that shows `at` or later."""
    day, found = date(2025, 12, 30), list[datetime]()
    for moment, wall in _local_times(zone):
        if wall.replace(tzinfo=None) >= datetime.combine(day, time.fromisoformat(at)):
            found.append(moment)
            day += timedelta(days=1)
    return found


@pytest.mark.parametrize("zone", ZONES)
@pytest.mark.parametrize("at", ["00:00", "02:00", "02:15", "02:30", "03:00", "09:00", "23:30", "23:55"])
def test_a_daily_start_from_every_hour_of_a_year(zone: str, at: str) -> None:
    timetable, days = Timetable("1d", at, zone), starts(zone, at)
    for after in HOURS:
        expected = days[bisect_right(days, after)]
        before = days[bisect_right(days, after) - 1]
        assert next_start(timetable, after, None) == expected, after
        assert next_start(timetable, after, before) == expected, after


@pytest.mark.parametrize("zone", ZONES)
def test_a_start_every_third_day_from_every_hour_of_a_year(zone: str) -> None:
    """One start is known, and the system was off since."""
    timetable, days = Timetable("3d", "02:30", zone), starts(zone, "02:30")
    for after in HOURS[5 * 24 :]:
        upcoming = next(day for day in days[bisect_right(days, after) :] if days.index(day) % 3 == 2)
        assert next_start(timetable, after, days[2]) == upcoming, after


@pytest.mark.parametrize("zone", ZONES)
@pytest.mark.parametrize(("every", "step"), [("1h", 1), ("7h", 7), ("720h", 720), ("2d", 48)])
def test_hours_are_real_hours_from_every_hour_of_a_year(zone: str, every: str, step: int) -> None:
    timetable, last = Timetable(every, None, zone), YEAR - timedelta(minutes=20)
    for n, after in enumerate(HOURS):
        found = next_start(timetable, after, last)
        assert after < found <= after + step * HOUR, after
        assert (found - last) % (step * HOUR) == timedelta(0), after
        assert next_start(timetable, after, None) == after + step * HOUR, n


@pytest.mark.parametrize("zone", ZONES)
def test_a_year_of_daily_starts_has_one_for_each_day(zone: str) -> None:
    timetable, made = Timetable("1d", "02:30", zone), [starts(zone, "02:30")[0]]
    while made[-1] < YEAR + timedelta(days=370):
        made.append(next_start(timetable, made[-1], made[-1]))
    assert made == starts(zone, "02:30")[: len(made)]


def test_a_time_that_does_not_exist_is_the_first_moment_after_the_gap() -> None:
    found = next_start(Timetable("1d", "02:30", "Europe/Berlin"), berlin(2026, 3, 28, 12), None)
    assert found == berlin(2026, 3, 29, 3)
    following = next_start(Timetable("1d", "02:30", "Europe/Berlin"), found, found)
    assert following == berlin(2026, 3, 30, 2, 30)


def test_a_time_that_exists_twice_is_the_first_and_only_once() -> None:
    timetable = Timetable("1d", "02:30", "Europe/Berlin")
    first = next_start(timetable, berlin(2026, 10, 24, 12), None)
    # In UTC, because Python calls a doubled hour in a zone unequal to every time outside that zone.
    assert first == datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    assert next_start(timetable, first, first) == berlin(2026, 10, 26, 2, 30)


def test_a_day_that_a_place_left_out_starts_when_the_next_one_begins() -> None:
    samoa = ZoneInfo("Pacific/Apia")  # It went from 29 December 2011 straight to the 31st.
    found = next_start(Timetable("1d", "09:00", "Pacific/Apia"), datetime(2011, 12, 29, 12, tzinfo=samoa), None)
    assert found == datetime(2011, 12, 31, tzinfo=samoa)


def test_however_long_the_system_was_off_there_is_one_next_start() -> None:
    last, now = berlin(2020, 1, 1, 9), berlin(2026, 12, 23, 10, 17)
    assert next_start(Timetable("1d", "09:00", "Europe/Berlin"), now, last) == berlin(2026, 12, 24, 9)
    assert next_start(Timetable("1h", None, "Europe/Berlin"), now, last) == berlin(2026, 12, 23, 11)


def test_a_new_time_of_day_counts_from_the_same_day() -> None:
    last = berlin(2026, 12, 23, 9)
    assert next_start(Timetable("1d", "20:00", "Europe/Berlin"), berlin(2026, 12, 23, 12), last) == berlin(
        2026, 12, 24, 20
    )


@pytest.mark.parametrize(("every", "at"), [("1h", None), ("2d", None), ("1d", "09:00")])
def test_a_clock_set_back_a_little_does_not_repeat_the_last_start(every: str, at: str | None) -> None:
    timetable, last = Timetable(every, at, "Europe/Berlin"), berlin(2026, 12, 23, 9)
    now = last - timedelta(seconds=30)
    assert next_start(timetable, now, last) == next_start(timetable, last, last) > last


@pytest.mark.parametrize(("every", "at"), [("1h", None), ("2d", None), ("1d", "09:00")])
def test_a_last_start_far_in_the_future_was_a_wrong_clock_and_does_not_silence_the_goal(
    every: str, at: str | None
) -> None:
    timetable, now = Timetable(every, at, "Europe/Berlin"), berlin(2026, 12, 23, 10)
    assert next_start(timetable, now, berlin(2031, 1, 1, 9)) == next_start(timetable, now, None)


@pytest.mark.parametrize(("every", "at"), [("1h", None), ("2d", None), ("1d", "09:00"), ("3d", "09:00")])
def test_a_clock_that_was_years_ahead_and_came_back_does_not_silence_the_goal(every: str, at: str | None) -> None:
    timetable, last = Timetable(every, at, "Europe/Berlin"), berlin(2026, 12, 23, 9)
    stored = next_start(timetable, last, last)
    ahead = next_start(timetable, berlin(2031, 1, 1, 12), last, stored)
    assert ahead > berlin(2031, 1, 1, 12)
    now = last + timedelta(minutes=10)
    assert next_start(timetable, now, last, ahead) == stored
    # Also when a cycle was started meanwhile, so that both times are from the wrong clock.
    assert now < next_start(timetable, now, ahead, ahead + timedelta(days=1)) <= now + timetable.step


@pytest.mark.parametrize(("every", "at"), [("1h", None), ("2d", None), ("1d", "09:00")])
def test_a_stored_start_that_can_be_true_stays_until_it_has_come(every: str, at: str | None) -> None:
    timetable, last = Timetable(every, at, "Europe/Berlin"), berlin(2026, 12, 23, 9)
    stored = next_start(timetable, last, last)
    assert next_start(timetable, last + timedelta(minutes=5), None, stored) == stored
    assert next_start(timetable, stored, last, stored) == next_start(timetable, stored, stored)


def test_a_long_day_is_no_wrong_clock() -> None:
    timetable, last = Timetable("1d", "09:00", "Europe/Berlin"), berlin(2026, 10, 24, 9)
    stored = next_start(timetable, last, last)
    assert stored - in_utc(last) == timedelta(hours=25)
    assert next_start(timetable, last, last, stored) == stored


def test_a_weekly_start_keeps_its_day_when_the_clocks_jump_over_the_end_of_it() -> None:
    nuuk = ZoneInfo("America/Nuuk")
    timetable = Timetable("7d", "23:30", "America/Nuuk")
    jumped = next_start(timetable, datetime(2026, 3, 27, tzinfo=nuuk), datetime(2026, 3, 21, 23, 30, tzinfo=nuuk))
    assert jumped == datetime(2026, 3, 29, tzinfo=nuuk)
    assert next_start(timetable, jumped, jumped) == datetime(2026, 4, 4, 23, 30, tzinfo=nuuk)


def test_a_start_is_given_in_utc_and_a_time_without_a_zone_is_refused() -> None:
    timetable = Timetable("1d", "09:00", "Europe/Berlin")
    assert next_start(timetable, berlin(2026, 12, 23, 10), None).tzinfo is UTC
    with pytest.raises(ValueError, match="time zone"):
        next_start(timetable, datetime(2026, 12, 23), None)
    with pytest.raises(ValueError, match="time zone"):
        next_start(timetable, YEAR, datetime(2026, 12, 23))
    with pytest.raises(ValueError, match="time zone"):
        in_utc(datetime(2026, 12, 23))


# --- Whether it may start


def ask(**changes: object) -> Skipped | None:
    fields: dict[str, object] = {
        "stopped": False,
        "paused": False,
        "unfinished": 0,
        "month_committed_micros": 0,
        "month_limit_micros": None,
        "cycle_limit_micros": 2_000_000,
    }
    return may_start(**{**fields, **changes})  # type: ignore[arg-type]


def test_a_free_way_ahead_starts() -> None:
    assert ask() is None
    assert ask(month_committed_micros=900_000_000) is None  # no limit is set


def test_the_months_limit_has_to_cover_a_whole_cycle() -> None:
    assert ask(month_limit_micros=20_000_000, month_committed_micros=18_000_000) is None
    assert ask(month_limit_micros=20_000_000, month_committed_micros=18_000_001) == Skipped(
        "month_limit",
        "This month's limit is $20.00 and $18.000001 of it is spent or set aside. That does not cover another cycle, "
        "which may cost up to $2.00, so none was started. The timetable goes on by itself next month.",
    )


@pytest.mark.parametrize("committed", [0, 5_000_000])
def test_a_months_limit_that_never_covers_a_cycle_is_said_to_need_a_change(committed: int) -> None:
    assert ask(month_limit_micros=1_000_000, month_committed_micros=committed) == Skipped(
        "limit_too_low",
        "This month's limit is $1.00, but one cycle may cost up to $2.00, so no cycle can ever start. "
        "Raise the goal's limit for a month, or lower what one cycle may cost.",
    )
    skipped = ask(month_limit_micros=2_000_000, month_committed_micros=1)
    assert skipped is not None
    assert skipped.reason == "month_limit"


def test_a_start_that_is_more_than_an_hour_late_is_left_out() -> None:
    assert ask(late=timedelta(hours=1)) is None
    assert ask(late=timedelta(hours=1, seconds=1)) == Skipped(
        "late",
        "The time for this cycle passed more than an hour ago, so it was not started. Nothing was running at that time, "
        "for example because the computer was asleep or off.",
    )


@pytest.mark.parametrize(
    ("changes", "result"),
    [
        ({"stopped": True}, "stopped"),
        ({"paused": True}, "paused"),
        ({"month_limit_micros": 2_000_000, "month_committed_micros": 1}, "month_limit"),
        ({"month_limit_micros": 1}, "skipped"),
        ({"unfinished": 1}, "skipped"),
        ({"late": timedelta(days=1)}, "skipped"),
    ],
)
def test_each_skip_says_how_it_counts(changes: dict[str, object], result: StartResult) -> None:
    skipped = ask(**changes)
    assert skipped is not None
    assert skipped.result == result


def test_a_cycle_that_costs_nothing_is_always_covered() -> None:
    assert ask(month_limit_micros=0, cycle_limit_micros=0) is None
    assert ask(month_limit_micros=5, month_committed_micros=9, cycle_limit_micros=0) is None


@pytest.mark.parametrize(
    ("changes", "reason", "sentence"),
    [
        ({"stopped": True}, "stopped", "This goal is stopped, so no cycle was started."),
        ({"paused": True}, "paused", "This goal's timetable is paused, so no cycle was started."),
        (
            {"unfinished": 1},
            "unfinished",
            "An earlier cycle of this goal is not finished, so no new one was started.",
        ),
        (
            {"unfinished": 3},
            "unfinished",
            "3 earlier cycles of this goal are not finished, so no new one was started.",
        ),
    ],
)
def test_what_keeps_a_cycle_from_starting(changes: dict[str, object], reason: str, sentence: str) -> None:
    skipped = ask(**changes)
    assert skipped is not None
    assert (skipped.reason, skipped.sentence) == (reason, sentence)


def test_what_the_owner_decided_is_told_first() -> None:
    everything = {"stopped": True, "paused": True, "unfinished": 1, "month_limit_micros": 2_000_000}
    everything["month_committed_micros"] = 1
    order = []
    for name in ("stopped", "paused", "unfinished", "month_limit_micros"):
        skipped = ask(**everything)
        assert skipped is not None
        order.append(skipped.reason)
        del everything[name]
    assert order == ["stopped", "paused", "unfinished", "month_limit"]


# --- The month


@pytest.mark.parametrize(
    ("zone", "now", "expected"),
    [
        ("Europe/Berlin", datetime(2026, 12, 31, 22, 59, tzinfo=UTC), datetime(2026, 11, 30, 23, tzinfo=UTC)),
        ("Europe/Berlin", datetime(2026, 12, 31, 23, 0, tzinfo=UTC), datetime(2026, 12, 31, 23, tzinfo=UTC)),
        ("America/New_York", datetime(2026, 3, 20, tzinfo=UTC), datetime(2026, 3, 1, 5, tzinfo=UTC)),
        ("Australia/Lord_Howe", datetime(2026, 4, 30, 14, 0, tzinfo=UTC), datetime(2026, 4, 30, 13, 30, tzinfo=UTC)),
        # Midnight comes twice in Havana on 1 November 2015. The month starts with the first.
        ("America/Havana", datetime(2015, 11, 1, 5, 30, tzinfo=UTC), datetime(2015, 11, 1, 4, tzinfo=UTC)),
        # In Asuncion the clocks went from midnight straight to 1 o'clock on 1 October 2017.
        ("America/Asuncion", datetime(2017, 10, 9, tzinfo=UTC), datetime(2017, 10, 1, 4, tzinfo=UTC)),
    ],
)
def test_a_month_starts_at_midnight_in_the_goals_zone(zone: str, now: datetime, expected: datetime) -> None:
    assert month_start(now, zone) == expected


def test_a_month_needs_a_moment_and_a_real_zone() -> None:
    with pytest.raises(ValueError, match="time zone"):
        month_start(datetime(2026, 12, 1), "UTC")
    with pytest.raises(ValueError, match="such as Europe/Berlin"):
        month_start(YEAR, "Mars/Base")


# --- Pausing


@pytest.mark.parametrize(
    ("results", "pause"),
    [
        ([], False),
        (["skipped", "skipped"], False),
        (["skipped", "skipped", "skipped"], True),
        (["no_result", "skipped", "no_result"], True),
        (["result", "no_result", "no_result", "no_result"], True),
        (["skipped", "skipped", "skipped", "result"], False),
        (["skipped", "skipped", "skipped", "result", "skipped", "skipped"], False),
        # A cycle that is still going says nothing yet, but the starts skipped because of it do.
        (["skipped", "skipped", "unfinished"], False),
        (["unfinished", "skipped", "skipped"], False),
        (["unfinished", "skipped", "skipped", "skipped"], True),
        # The month's limit and the owner's own doing are no failures. They neither add to a row nor break one.
        (["month_limit"] * 3, False),
        (["stopped"] * 3, False),
        (["paused"] * 3, False),
        (["no_result", "no_result", "month_limit"], False),
        (["no_result", "no_result", "month_limit", "no_result"], True),
        (["skipped", "paused", "no_result", "stopped", "month_limit", "skipped", *["month_limit"] * 50], True),
        (["skipped", "skipped", "month_limit", "result", "skipped"], False),
    ],
)
def test_three_starts_in_a_row_without_a_result_pause_the_timetable(
    results: list[StartResult], pause: bool
) -> None:
    assert should_pause(results) is pause


# --- Rounds over the changes of the clock

ZONES = ["Europe/Berlin", "America/New_York", "Australia/Lord_Howe", "Asia/Kolkata"]
CHANGES = [datetime(2026, *day) for day in ((3, 8), (3, 29), (4, 5), (10, 4), (10, 25), (11, 1))]


def rounds(timetable: Timetable, begin: datetime, end: datetime, step: timedelta) -> list[datetime]:
    """When cycles start, as the runner finds out: it looks again and again, with the time that it noted before."""
    now, started = begin, []
    stored = next_start(timetable, now, None)
    while now < end:
        now += step
        if now >= stored:
            started.append(stored)
        for asked in (now, now - timedelta(seconds=30), now):  # one clock is a little behind the other
            stored = next_start(timetable, asked, None, stored)
    return started


@pytest.mark.parametrize("zone", ZONES)
@pytest.mark.parametrize("days", range(1, 14))
def test_each_day_that_is_due_has_one_start_over_every_change_of_the_clock(zone: str, days: int) -> None:
    place = ZoneInfo(zone)
    for change in CHANGES:
        for at in ("00:30", "02:15", "09:00", "23:45"):
            first = (change - timedelta(days=days)).replace(tzinfo=place)
            begin = first.astimezone(UTC) - timedelta(minutes=1)
            end = begin + timedelta(days=2 * days + 3)
            begun = rounds(Timetable(f"{days}d", at, zone), begin, end, timedelta(minutes=60))
            dates = [start.astimezone(place).date() for start in begun]
            assert dates == [first.date() + timedelta(days=days * number) for number in range(len(dates))]
            assert len(dates) >= 3


@pytest.mark.parametrize("zone", ZONES)
@pytest.mark.parametrize("every", ["1h", "5h", "24h", "7d"])
def test_hours_and_days_without_a_time_stay_equally_long_over_every_change(zone: str, every: str) -> None:
    timetable = Timetable(every, None, zone)
    for change in CHANGES:
        begin = (change - timedelta(days=8)).replace(tzinfo=UTC)
        begun = rounds(timetable, begin, begin + timedelta(days=16), timedelta(minutes=30))
        assert len(begun) == timedelta(days=16) // timetable.step
        assert {later - earlier for earlier, later in zip(begun, begun[1:], strict=False)} <= {timetable.step}


@pytest.mark.parametrize("every", ["1d", "7d", "13d"])
def test_a_start_that_a_wrong_clock_wrote_is_still_noticed(every: str) -> None:
    timetable = Timetable(every, "09:00", "Europe/Berlin")
    now = datetime(2026, 10, 20, 7, 30, tzinfo=UTC)
    wrong = next_start(timetable, now, None) + timetable.step * 2
    assert next_start(timetable, now, None, wrong) == next_start(timetable, now, None)
