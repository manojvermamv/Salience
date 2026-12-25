from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from itertools import pairwise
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
    assert next_reading(live, list(times[:2]), 0, None, read) == times[3]


def test_a_time_without_a_zone_is_refused() -> None:
    with pytest.raises(ValueError, match="time zone"):
        reading_times(datetime(2026, 12, 1, 9, 0))


def test_the_next_reading_follows_the_ones_made() -> None:
    assert next_reading(LIVE, [], 0, None, LIVE) == after(1)
    for made in range(1, len(AGES)):
        read = [after(hours) for hours in AGES[:made]]
        assert next_reading(LIVE, read, 0, None, read[-1]) == after(AGES[made])


def test_a_reading_that_is_due_stays_due_until_it_is_made() -> None:
    assert next_reading(LIVE, [after(1)], 0, None, after(6.2)) == after(6)
    assert next_reading(LIVE, [after(1), after(6.2)], 0, None, after(6.2)) == after(24)


def test_no_reading_is_left_after_the_last() -> None:
    assert next_reading(LIVE, [after(hours) for hours in AGES], 0, None, after(28 * 24)) is None


def test_a_reading_too_late_to_be_fair_is_left_out() -> None:
    assert next_reading(LIVE, [], 0, None, after(5)) == after(6)
    assert next_reading(LIVE, [after(1), after(6)], 0, None, after(80)) == after(7 * 24)
    assert next_reading(LIVE, [], 0, None, after(40 * 24)) is None


def test_a_reading_a_moment_early_by_the_place_s_clock_counts() -> None:
    assert next_reading(LIVE, [after(1), after(6), after(23.99)], 0, None, after(24)) == after(72)


def tries(first: datetime, read: Sequence[datetime], *, failures: int = 0) -> list[datetime]:
    """When a reading is tried from `first` on when every try fails, up to when the next age is due."""
    tried = [first]
    due = max(time for time in reading_times(LIVE) if time <= first)
    while (at := next_reading(LIVE, read, failures + len(tried), tried[-1], tried[-1])) is not None:
        if at > due + timedelta(hours=24):
            break
        assert at > tried[-1], "a reading that just failed is tried again at once"
        tried.append(at)
    return tried


def gaps(times: Sequence[datetime]) -> list[float]:
    return [(later - earlier) / timedelta(minutes=1) for earlier, later in pairwise(times)]


def test_a_failed_reading_is_tried_again_later_and_less_and_less_often() -> None:
    waits = gaps(tries(after(72), [after(1), after(6), after(24)]))
    assert waits[:8] == [1, 2, 4, 8, 16, 32, 60, 60]
    assert set(waits[8:]) == {60}


def test_a_reading_first_tried_late_still_waits_after_each_failure() -> None:
    # The system was off, so the first try comes 3 hours after the reading was due.
    waits = gaps(tries(after(75), [after(1), after(6), after(24)]))
    assert waits[:7] == [1, 2, 4, 8, 16, 32, 60]


def test_when_to_try_again_does_not_move_as_time_passes() -> None:
    read = [after(1), after(6), after(24)]
    asked = {next_reading(LIVE, read, 3, after(75), after(75) + timedelta(minutes=minutes)) for minutes in range(60)}
    assert asked == {after(75) + timedelta(minutes=4)}


def test_a_reading_that_keeps_failing_is_given_up_and_the_next_one_waits_for_its_time() -> None:
    assert next_reading(LIVE, [], 3, after(1.05), after(1.05)) == after(6)
    assert next_reading(LIVE, [], 12, after(26), after(26)) == after(72)
    assert next_reading(LIVE, [], 500, after(28 * 24 + 67), after(28 * 24 + 67)) is None
    assert max(tries(after(72), [])) <= after(72 * 1.1)


def test_failures_at_an_earlier_age_do_not_put_off_the_next_one() -> None:
    assert next_reading(LIVE, [], 40, after(26), after(72)) == after(72)
    assert tries(after(72), [], failures=40)[1] == after(73)


def test_a_failure_without_its_time_is_refused() -> None:
    with pytest.raises(ValueError, match="when it failed"):
        next_reading(LIVE, [], 1, None, after(1))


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


def test_on_a_young_channel_one_of_something_is_more_than_the_usual_nothing() -> None:
    assert standing(0, [0, 0, 0, 50]) == 1
    assert standing(2, [0, 0, 0, 50]) == 3
