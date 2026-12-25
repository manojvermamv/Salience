"""A video that comes out clearly shorter than ordered says so."""

from __future__ import annotations

import pytest

from salience.base.videos import plan_sentence
from salience.studio.production import says_shorter


@pytest.mark.parametrize(("ordered", "seconds"), [(30, 30.0), (30, 25.6), (12, 12.0)])
def test_nothing_is_said_of_a_length_that_is_about_right(ordered: float, seconds: float) -> None:
    assert says_shorter(ordered, seconds) is None


def test_a_short_one_names_both_lengths() -> None:
    assert (says_shorter(30, 13.8) or "").startswith("It is 14 seconds long and not 30 as ordered")


def test_the_timeline_tells_how_long_it_will_be() -> None:
    plan = {"shots": [{}, {}], "seconds": 30, "lasts": 14, "most_micros": 0, "price_micros": 0}
    assert plan_sentence(plan, "The video is planned").startswith("The video is planned: 2 shots in 14 seconds.")
    del plan["lasts"]  # one that was made by an older version
    assert "in 30 seconds." in plan_sentence(plan, "The video is planned")
