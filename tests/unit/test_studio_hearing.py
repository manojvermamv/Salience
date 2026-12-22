"""What a transcriber writes down is compared with the script by words and not by spelling."""

from __future__ import annotations

import pytest

from salience.studio.hearing import MOST_DIFFERENT, difference, spoken_words


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("It costs $5.", "it costs five dollars"),
        ("It costs $2.5 million now", "It costs 2.5 million dollars now"),
        ("2,000 robots", "two thousand robots"),
        ("Two thousand and twenty five parts", "2025 parts"),
        ("85% of them", "eighty-five percent of them"),
        ("one hundred and twenty arms", "120 arms"),
        ("Bread and two eggs", "bread and 2 eggs"),
        ("It’s Maya's arm", "its mayas arm"),
        ("three, four and five", "3 4 and 5"),
        ("twenty and ten", "20 and 10"),
    ],
)
def test_the_same_words_in_another_spelling(one: str, other: str) -> None:
    assert spoken_words(one) == spoken_words(other)
    assert difference(one, other) == 0


def test_how_much_differs() -> None:
    script = "the robot arm learned to weld in forty hours"
    assert difference(script, "the robot arm learned to weld in fourteen hours") == pytest.approx(1 / 9)
    assert difference(script, "") == 1
    assert difference(script, script + " and then some more words") == pytest.approx(5 / 9)
    assert difference("", "somebody speaks") == 1
    assert difference("", "") == 0
    assert difference(script, "the robot learned to weld") > MOST_DIFFERENT


def test_scripts_without_spaces_are_compared_letter_by_letter() -> None:
    assert difference("机器人焊接车门", "机器人焊接车") == pytest.approx(1 / 7)
