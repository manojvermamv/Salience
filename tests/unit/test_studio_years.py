"""A year is one number, however it is said."""

from __future__ import annotations

import pytest

from salience.studio.figures import new_numbers, numbers
from salience.studio.hearing import compared

UNITS = "one two three four five six seven eight nine".split()
TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = {2: "twenty", 3: "thirty", 9: "ninety"}


def below_hundred(number: int, joined: str = " ") -> str:
    if number < 10:
        return UNITS[number - 1]
    if number < 20:
        return TEENS[number - 10]
    tens, unit = divmod(number, 10)
    return TENS[tens] + (joined + UNITS[unit - 1] if unit else "")


def spoken(year: int) -> set[str]:
    """Every way in which the year is said."""
    rest = year % 100
    if year < 2000:
        return {f"nineteen {below_hundred(rest)}", f"nineteen {below_hundred(rest, '-')}"}
    if not rest:
        return {"two thousand", "twenty hundred"}
    pair = below_hundred(rest) if rest > 9 else f"oh {below_hundred(rest)}"
    whole = {f"two thousand{joined}{below_hundred(rest, '-')}" for joined in (" ", " and ")}
    return whole | {f"twenty {pair}", f"Twenty {below_hundred(rest, '-') if rest > 9 else pair}"}


SAID = [(year, words) for year in range(1995, 2036) for words in sorted(spoken(year))]


@pytest.mark.parametrize(("year", "words"), SAID)
def test_a_year_in_words_is_one_number(year: int, words: str) -> None:
    line, heard = f"According to CIO in May {year}: It opened.", f"According to CIO in May {words}, it opened."
    assert [said.value for said in numbers(heard)] == [year]
    assert new_numbers(heard, [line]) == [] == new_numbers(line, [heard])
    for one, other in ((line, heard), (heard, line)):
        (found,) = compared([one], other)
        assert (found.wrong, found.fault, found.is_sure) == (0, None, True)


@pytest.mark.parametrize("words", ["twenty twenty seven", "twenty sixteen", "two thousand twenty", "twenty six"])
def test_another_year_is_another_number(words: str) -> None:
    (found,) = compared(["It opened in May 2026."], f"It opened in May {words}.")
    assert found.fault == "another number is heard"
    assert new_numbers(f"It opened in May {words}.", ["It opened in May 2026."])


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("in twenty twenty six 40 plants", [2026, 40]),
        ("in twenty twenty six forty plants", [2026, 40]),
        ("twenty six plants", [26]),
        ("twenty, twenty six and thirty", [20, 26, 30]),
        ("two thousand twenty six plants", [2026]),
        ("one hundred twenty twenty litre cans", [120, 20]),
        ("nineteen twenty thousand litre tanks", [19, 20000]),
        ("twenty twenty-year-old welders", [20, 20]),
        ("nineteen of twenty six", [19, 26]),
    ],
)
def test_what_is_a_year_and_what_is_not(text: str, values: list[int]) -> None:
    assert [said.value for said in numbers(text)] == values
    (found,) = compared([text], text)
    assert [word for word in found.meant.split() if word[0].isdigit()] == [str(value) for value in values]
