"""The words of a script at the times at which an ear heard them, or no times at all."""

from __future__ import annotations

import pytest

from salience.studio.contracts import WordTime
from salience.studio.timed import on_the_script


def heard(text: str, each: int = 500) -> tuple[WordTime, ...]:
    return tuple(
        WordTime(text=word, start_ms=at * each, end_ms=at * each + each - 100) for at, word in enumerate(text.split())
    )


def on(script: str, words: tuple[WordTime, ...], seconds: float = 60) -> list[tuple[str, int, int]]:
    return [(word.text, word.start_ms, word.end_ms) for word in on_the_script(script, words, seconds)]


def test_the_scripts_own_words_get_the_times() -> None:
    assert on("The arm welds.", heard("the arm welds")) == [("The", 0, 400), ("arm", 500, 900), ("welds.", 1000, 1400)]
    assert on("यह car चलती है।", heard("यह Car चलती है"))[1:] == [("car", 500, 900), ("चलती", 1000, 1400), ("है।", 1500, 1900)]


def test_what_is_written_in_another_way_shares_its_time() -> None:
    # "$5" stands where "five dollars" was heard, and "Dragonwing" where two words were.
    assert on("It costs $5 at Dragonwing today.", heard("it costs five dollars at dragon wing today")) == [
        ("It", 0, 400), ("costs", 500, 900), ("$5", 1000, 1900), ("at", 2000, 2400), ("Dragonwing", 2500, 3400),
        ("today.", 3500, 3900),
    ]  # fmt: skip
    # Two words for one that was heard share its time by their length.
    assert on("a web site here now", heard("a website here now"))[1:3] == [("web", 500, 671), ("site", 671, 900)]


def test_a_sign_that_nobody_says_has_no_time_of_its_own() -> None:
    assert on("It moves – fast.", heard("it moves fast")) == [("It", 0, 400), ("moves", 500, 900), ("–", 900, 900), ("fast.", 1000, 1400)]


def test_a_word_more_that_was_heard_changes_nothing() -> None:
    assert on("The arm welds.", heard("uh the arm welds"))[0] == ("The", 500, 900)


@pytest.mark.parametrize(
    ("script", "words"),
    [
        ("The arm welds a car.", ()),
        ("The arm welds a car.", heard("the arm a car")),  # one word was not heard, so nobody knows when it is said
        ("The arm welds a car.", heard("die maschine baut a car")),  # most of it is something else
        ("The arm welds.", heard("the arm welds")[::-1]),
        ("The arm welds.", tuple(one.model_copy(update={"end_ms": 0}) for one in heard("the arm welds"))),
        ("–", heard("so")),
    ],
)
def test_no_times_rather_than_wrong_ones(script: str, words: tuple[WordTime, ...]) -> None:
    assert on(script, words) == []


def test_no_word_is_later_than_the_sound() -> None:
    assert on("The arm welds.", heard("the arm welds"), 1.2)[-1] == ("welds.", 1000, 1200)
    assert on("The arm welds.", heard("the arm welds"), 0.8) == []  # these are the times of another sound
