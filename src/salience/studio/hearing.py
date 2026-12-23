"""Whether each line is heard as it was written, word by word.

A transcriber mishears a word here and there, which says nothing. But another number, or a "not" that is lost or
added, turns a line into another one, however few words that are.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal

MOST_DIFFERENT = 1 / 3  # of a line's words

# Words that turn a sentence round, in the languages that videos are made in.
_NOT = re.compile(
    r"not|no|never|none|nobody|nothing|neither|nor|without"
    r"|nicht|nichts|nie|niemals|niemand|kein\w*|ohne"
    r"|pas|jamais|rien|aucune?s?|sans"
    r"|nunca|jamás|nada|nadie|ning[uú]n\w*|sin"
    r"|non|mai|niente|nulla|nessun\w*|senza"
    r"|não|jamais|ninguém|nenhuma?s?|sem"
)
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
_WORD = re.compile(rf"\d+(?:st|nd|rd|th)\b|\d+(?:\.\d+)?|[{_SPACELESS}]|[^\W\d_{_SPACELESS}]+")
_PLACES = {
    word: f"{place}th"
    for place, word in enumerate(
        "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth".split(), 1
    )
}
_PARTS = {"2": "half", "3": "third", "4": "quarter", "5": "fifth", "10": "tenth"}
# What sounds the same as a number, and is no other one.
_SOUND_ALIKE = {("to", "2"), ("too", "2"), ("for", "4"), ("won", "1"), ("ate", "8")}


@dataclass(frozen=True)
class Heard:
    """How one line was heard."""

    meant: str  # the words of the script, as they are compared
    heard: str
    wrong: int  # how many words were heard otherwise, left out or added
    fault: str | None  # what makes it another line, as a clause, or None


_Pair = tuple[str | None, str | None]  # a word of the script, and what was heard in its place


def compared(lines: Sequence[str], heard: str, language: str = "en") -> list[Heard]:
    """Each line of a script beside the part of what was heard that belongs to it."""
    if not lines:
        return []
    script = [spoken_words(line) for line in lines]
    whose = [number for number, words in enumerate(script) for _ in words]
    beside: list[list[_Pair]] = [[] for _ in script]
    at = 0
    for meant, other in _aligned([word for words in script for word in words], spoken_words(heard)):
        at += meant is not None
        # A word that no line has belongs to the one that was being said.
        beside[whose[max(at, 1) - 1] if whose else 0].append((meant, other))
    return [_judged(pairs, reads_numbers=language.casefold().startswith("en")) for pairs in beside]


def difference(script: str, heard: str) -> float:
    """The share of the script's words that were heard otherwise, left out or added; 0 when all are the same."""
    (whole,) = compared([script], heard)
    words = len(whole.meant.split())
    return whole.wrong / words if words else float(bool(whole.heard))


def _judged(pairs: Sequence[_Pair], *, reads_numbers: bool) -> Heard:
    pairs = [
        (one, one) if (one, other) in _SOUND_ALIKE or (other, one) in _SOUND_ALIKE else (one, other)
        for one, other in pairs
    ]
    meant = [one for one, _ in pairs if one is not None]
    heard = [other for _, other in pairs if other is not None]
    wrong = sum(one != other for one, other in pairs)
    fault = None
    if _has_another_number(pairs, reads_numbers):
        fault = "another number is heard"
    elif _turns(meant) != _turns(heard):
        fault = "a word like “not” is lost or added"
    elif wrong > MOST_DIFFERENT * len(meant):
        fault = f"{wrong} of its {len(meant)} words are heard otherwise"
    return Heard(" ".join(meant), " ".join(heard), wrong, fault)


def _has_another_number(pairs: Sequence[_Pair], reads_numbers: bool) -> bool:
    """`reads_numbers`: whether number words are known in this language. Elsewhere a figure in the place of a word may
    well be that word, so only two figures, or a figure beside nothing, tell that something is wrong."""

    def is_figure(word: str | None) -> bool:
        return word is not None and word[0].isdigit()

    return any(
        one != other
        and (is_figure(one) or is_figure(other))
        and (reads_numbers or is_figure(one) == is_figure(other) or None in (one, other))
        for one, other in pairs
    )


def _turns(words: Sequence[str]) -> int:
    return sum(_NOT.fullmatch(word) is not None for word in words)


def _aligned(one: Sequence[str], other: Sequence[str]) -> list[_Pair]:
    """The words of two texts beside each other, with as few differences as can be. None where one of them has no
    word."""
    table = [list(range(len(other) + 1))]
    for row, word in enumerate(one, 1):
        line = [row]
        above = table[-1]
        for column, heard in enumerate(other, 1):
            line.append(min(above[column] + 1, line[-1] + 1, above[column - 1] + (word != heard)))
        table.append(line)
    return list(_way_back(table, one, other))[::-1]


def _way_back(table: Sequence[Sequence[int]], one: Sequence[str], other: Sequence[str]) -> Iterator[_Pair]:
    row, column = len(one), len(other)
    while row or column:
        here = table[row][column]
        if row and column and here == table[row - 1][column - 1] + (one[row - 1] != other[column - 1]):
            row, column = row - 1, column - 1
            yield one[row], other[column]
        elif row and here == table[row - 1][column] + 1:
            row -= 1
            yield one[row], None
        else:
            column -= 1
            yield None, other[column]


def spoken_words(text: str) -> list[str]:
    """The words of a text as they are compared: "$5", "5 dollars" and "five dollars" are the same."""
    text = re.sub(r"(?<=\d)[,\u00a0\u202f](?=\d{3}(?!\d))", "", text.casefold())
    text = re.sub(r"\bcannot\b", "can not", re.sub(r"n['’]t\b", " not", text))  # "doesn't" is "does not"
    text = re.sub(r"['’]", "", text)
    for sign, name in _MONEY.items():
        text = re.sub(
            rf"{re.escape(sign)}\s?(\d+(?:\.\d+)?(?:\s(?:hundred|thousand|million|billion))?)", rf"\1 {name} ", text
        )
    text = re.sub(r"(?<![\d/])([1-9])/(\d+)(?![\d/])", _part, text)
    for sign, name in _SIGNS.items():
        text = text.replace(sign, name)
    words = _with_figures([_in_one_form(word) for word in _WORD.findall(text)])
    parts = {*_PARTS.values(), *_PLACES.values()}
    # "One third" and "a third".
    after = [*words[1:], ""][: len(words)]
    return ["a" if word == "1" and one in parts else word for word, one in zip(words, after, strict=True)]


def _part(match: re.Match[str]) -> str:
    """ "2/3" as it is said."""
    name = _PARTS.get(match[2])
    return match[0] if name is None else f" {match[1]} {name}{'s' if match[1] != '1' else ''} "


def _in_one_form(word: str) -> str:
    """ "5th" and "fifth" as the same word."""
    place = re.fullmatch(r"(\d+)(?:st|nd|rd|th)", word)
    return f"{place[1]}th" if place else _PLACES.get(word, word)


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
        is_figure = word[0].isdigit() and not word.endswith("th")
        value = Decimal(_SMALL[word]) if word in _SMALL else Decimal(word) if is_figure else None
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
