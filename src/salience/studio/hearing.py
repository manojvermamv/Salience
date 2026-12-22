"""Whether what was heard is what the script says, word by word."""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal

MOST_DIFFERENT = 0.2

_SMALL = {
    word: value
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen".split()
    )
} | {word: 10 * tens for tens, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_SCALES = {"hundred": 100, "thousand": 10**3, "million": 10**6, "billion": 10**9}
_SIGNS = {"%": " percent ", "&": " and ", "+": " plus ", "°": " degrees "}
_MONEY = {"$": "dollars", "€": "euros", "£": "pounds"}
# Scripts that are written without spaces, so that every letter counts as a word.
_SPACELESS = "\u0e00-\u0eff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff"
_WORD = re.compile(rf"\d+(?:\.\d+)?|[{_SPACELESS}]|[^\W\d_{_SPACELESS}]+")


def difference(script: str, heard: str) -> float:
    """The share of the script's words that were heard otherwise, left out or added; 0 when all are the same."""
    wanted, said = spoken_words(script), spoken_words(heard)
    if not wanted:
        return 1.0 if said else 0.0
    return _changes(wanted, said) / len(wanted)


def spoken_words(text: str) -> list[str]:
    """The words of a text as they are compared: "$5", "5 dollars" and "five dollars" are the same."""
    text = re.sub(r"(?<=\d)[,\u00a0\u202f](?=\d{3}(?!\d))", "", text.casefold())
    text = re.sub(r"['’]", "", text)
    for sign, name in _MONEY.items():
        text = re.sub(
            rf"{re.escape(sign)}\s?(\d+(?:\.\d+)?(?:\s(?:hundred|thousand|million|billion))?)", rf"\1 {name} ", text
        )
    for sign, name in _SIGNS.items():
        text = text.replace(sign, name)
    return _with_figures(_WORD.findall(text))


def _with_figures(words: Sequence[str]) -> list[str]:
    """The same words with every number as one figure: "two thousand and five" becomes "2005"."""
    found: list[str] = []
    whole, part = Decimal(0), None  # "two thousand", and the "five" that is still open
    joined = False  # an "and" was passed over that may belong to the number

    def end() -> None:
        nonlocal whole, part, joined
        if part is not None or whole:
            found.append(f"{(whole + (part or 0)).normalize():f}")
        if joined:
            found.append("and")
        whole, part, joined = Decimal(0), None, False

    for word in words:
        value = Decimal(_SMALL[word]) if word in _SMALL else Decimal(word) if word[0].isdigit() else None
        if value is not None:
            fits = part is None or (part % 100 == 0 and value < 100) or (part % 10 == 0 and part % 100 and value < 10)
            if not fits or (joined and part is None and not whole):
                end()
            part, joined = (part or Decimal(0)) + value, False
        elif word in _SCALES and (part is not None or whole):
            scaled = (Decimal(1) if part is None else part) * _SCALES[word]
            if word == "hundred":
                part = scaled
            else:
                whole, part = whole + scaled, None
        elif word == "and" and (whole or (part is not None and part >= 100)) and not joined:
            joined = True
        else:
            end()
            found.append(word)
    end()
    return found


def _changes(one: Sequence[str], other: Sequence[str]) -> int:
    """How many words have to be changed, left out or added to turn one into the other."""
    above = list(range(len(other) + 1))
    for row, word in enumerate(one, 1):
        line = [row]
        for column, heard in enumerate(other, 1):
            line.append(min(above[column] + 1, line[-1] + 1, above[column - 1] + (word != heard)))
        above = line
    return above[-1]
