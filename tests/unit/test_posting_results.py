from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from salience.posting.contracts import Numbers
from salience.posting.results import at_age, next_reading, reading_times, standing

LIVE = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
AGES = (1, 6, 24, 72, 7 * 24, 28 * 24)


def after(hours: float) -> datetime:
    return LIVE + timedelta(hours=hours)


def counted(hours: float, views: int = 5) -> Numbers:
    return Numbers(read_at=after(hours), views=views)


def test_a_post_is_read_at_six_ages() -> None:
    assert reading_times(LIVE) == tuple(after(hours) for hours in AGES)


def test_ages_are_real_hours_when_the_clocks_change() -> None:
    # Berlin goes back one hour on 25 October 2026, so this day has 25 hours.
    live = datetime(2026, 10, 24, 12, 0, tzinfo=ZoneInfo("Europe/Berlin"))
    times = reading_times(live)
    assert times[2] == datetime(2026, 10, 25, 10, 0, tzinfo=UTC)
    read = datetime(2026, 10, 27, 11, 0, tzinfo=ZoneInfo("Europe/Berlin"))
    assert at_age([Numbers(read_at=read, views=5)], live, 72) is not None
    assert next_reading(live, list(times[:2]), 0, read) == times[3]


def test_a_time_without_a_zone_is_refused() -> None:
    with pytest.raises(ValueError, match="time zone"):
        reading_times(datetime(2026, 12, 1, 9, 0))


def test_the_next_reading_follows_the_ones_made() -> None:
    assert next_reading(LIVE, [], 0, LIVE) == after(1)
    for made in range(1, len(AGES)):
        read = [after(hours) for hours in AGES[:made]]
        assert next_reading(LIVE, read, 0, read[-1]) == after(AGES[made])


def test_a_reading_that_is_due_stays_due_until_it_is_made() -> None:
    assert next_reading(LIVE, [after(1)], 0, after(6.2)) == after(6)
    assert next_reading(LIVE, [after(1), after(6.2)], 0, after(6.2)) == after(24)


def test_no_reading_is_left_after_the_last() -> None:
    assert next_reading(LIVE, [after(hours) for hours in AGES], 0, after(28 * 24)) is None


def test_a_reading_too_late_to_be_fair_is_left_out() -> None:
    assert next_reading(LIVE, [], 0, after(5)) == after(6)
    assert next_reading(LIVE, [after(1), after(6)], 0, after(80)) == after(7 * 24)
    assert next_reading(LIVE, [], 0, after(40 * 24)) is None


def test_a_reading_a_moment_early_by_the_place_s_clock_counts() -> None:
    assert next_reading(LIVE, [after(1), after(6), after(23.99)], 0, after(24)) == after(72)


def test_a_failed_reading_is_tried_again_later_and_less_and_less_often() -> None:
    read = [after(1), after(6), after(24)]
    tries = [next_reading(LIVE, read, failures, after(72)) for failures in range(8)]
    waits = [(time - after(72)) / timedelta(minutes=1) for time in tries if time is not None]
    assert waits == [0, 1, 3, 7, 15, 31, 63, 123]


def test_when_to_try_again_does_not_move_as_time_passes() -> None:
    read = [after(1), after(6), after(24)]
    asked = {next_reading(LIVE, read, 3, after(72) + timedelta(minutes=minutes)) for minutes in range(0, 60, 5)}
    assert asked == {after(72) + timedelta(minutes=7)}


def test_a_reading_that_keeps_failing_is_given_up_and_the_next_one_waits_for_its_time() -> None:
    assert next_reading(LIVE, [], 3, after(1.06)) == after(6)
    assert next_reading(LIVE, [], 12, after(40)) == after(72)
    assert next_reading(LIVE, [], 500, after(28 * 24 + 1)) is None


def test_the_reading_nearest_an_age_is_used() -> None:
    numbers = [counted(66, 1), counted(73, 2), counted(78, 3)]
    found = at_age(numbers, LIVE, 72)
    assert found is not None and found.views == 2
    assert at_age(list(reversed(numbers)), LIVE, 72) == found


@pytest.mark.parametrize(("hours", "used"), [(64.7, False), (64.8, True), (79.2, True), (79.3, False)])
def test_a_reading_more_than_a_tenth_away_is_not_used(hours: float, used: bool) -> None:
    assert (at_age([counted(hours)], LIVE, 72) is not None) is used


def test_without_readings_there_is_none_at_any_age() -> None:
    assert at_age([], LIVE, 72) is None


def test_a_result_is_compared_with_the_middle_of_the_last_ten() -> None:
    assert standing(30, [10, 20, 30]) == 1.5
    assert standing(30, [10, 20, 40, 1000]) == 1
    assert standing(6, [1000, 1000, *([3] * 10)]) == 2
    assert standing(0, [10, 20, 30]) == 0


def test_a_result_with_nothing_fair_to_compare_with_has_no_standing() -> None:
    assert standing(30, [10, 20]) is None
    assert standing(30, []) is None
    assert standing(30, [0, 0, 0, 50]) is None
