"""Reads the numbers in a text by their value, so that "2,000", "2000" and "two thousand" are the same one.

Words are read in English only. "One" alone is left out, since it mostly stands for a thing: "a faulty one".
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from decimal import Decimal
from fractions import Fraction
from typing import NamedTuple

_SMALL = {
    word: value
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen".split()
    )
}
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_SMALL |= {word: 10 * tens for tens, word in enumerate(_TENS, 2)}
_SMALL |= {word[:-1] + "ies": 10 * tens for tens, word in enumerate(_TENS, 2)}  # "in the nineties"
_SCALES = {"dozen": 12, "hundred": 100, "thousand": 10**3, "million": 10**6, "billion": 10**9, "trillion": 10**12}
_PARTS = {"half": 2, "third": 3, "quarter": 4, "fourth": 4, "hundredth": 100, "thousandth": 1000}
_PARTS |= {word: parts for parts, word in enumerate("fifth sixth seventh eighth ninth tenth".split(), 5)}
_TIMES = dict.fromkeys("twice double doubled doubles doubling".split(), 2)
_TIMES |= dict.fromkeys("triple tripled triples tripling".split(), 3) | {"quadrupled": 4}

_UNIT = "one|two|three|four|five|six|seven|eight|nine"
_GAP = r"[\s\u00a0-]+"
# "Twenty twenty six", "nineteen ninety five", "twenty oh one". Neither "twenty six" nor "twenty twenty thousand".
_YEAR = re.compile(
    rf"(?<!hundred )(?<!thousand )(?<!hundred and )\b(?P<hundreds>eighteen|nineteen|twenty){_GAP}"
    rf"(?:(?:oh|o){_GAP}(?P<low>{_UNIT})"
    r"|(?P<teen>ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)"
    rf"|(?P<tens>{'|'.join(_TENS)})(?:{_GAP}(?P<unit>{_UNIT}))?)\b"
    rf"(?!{_GAP}(?:{_UNIT}|hundred|thousand|million|billion|trillion|years?)\b)",
    re.IGNORECASE,
)

_SIGN = "½⅓⅔¼¾⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞⅒"
_TOKEN = re.compile(
    rf"(?P<over>(?<![\d/.])\d{{1,2}}/\d{{1,3}}(?![\d/]))"
    rf"|(?P<figure>(?:\d{{1,3}}(?:[,\u00a0\u202f ]\d{{3}})+(?!\d)|\d+)(?:\.\d+)?)"
    rf"(?P<and_part>\s?[{_SIGN}])?(?P<decade>s\b)?"
    rf"|(?P<sign>[{_SIGN}])|(?P<percent>%|(?i:per\s?cent)\b)|(?P<word>[^\W\d_]+)|(?P<gap>[\s\u00a0–—-]+)|.",
    re.DOTALL,
)


class Said(NamedTuple):
    """One number of a text."""

    value: Fraction
    is_percent: bool = False
    is_decade: bool = False  # written as "1990s"

    def __str__(self) -> str:
        top, bottom = self.value.as_integer_ratio()
        rest = bottom
        for prime in (2, 5):
            while rest % prime == 0:
                rest //= prime
        return f"{top}/{bottom}" if rest > 1 else f"{(Decimal(top) / Decimal(bottom)).normalize():f}"


class _Token(NamedTuple):
    word: str = ""
    value: Fraction | None = None  # of a figure
    is_decade: bool = False


def with_years(text: str) -> str:
    """The text with every year that is said in two pairs as one figure."""

    def figure(match: re.Match[str]) -> str:
        rest = sum(_SMALL[word.casefold()] for word in match.group("low", "teen", "tens", "unit") if word)
        return str(100 * _SMALL[match["hundreds"].casefold()] + rest)

    return _YEAR.sub(figure, text)


def numbers(text: str) -> list[Said]:
    """Every number in the text, in order."""
    tokens = _tokens(with_years(text))
    found: list[Said] = []
    at = 0
    while at < len(tokens):
        value, end = _read(tokens, at)
        if value is None:
            at += 1
            continue
        is_bare_one = end == at + 1 and tokens[at].word == "one"
        if not is_bare_one:
            is_percent = end < len(tokens) and tokens[end].word == "%"
            found.append(Said(value, is_percent, tokens[at].is_decade))
        at = end
    return found


def new_numbers(text: str, known: Sequence[str]) -> list[Said]:
    """The numbers in a text that no known text has. A quarter and 25 percent are the same, and so are the nineties and
    the 1990s, but not the other way round: "the nineties" does not say of which century."""
    values: set[Fraction] = set()
    for source in known:
        for said in numbers(source):
            values.add(said.value)
            if said.is_percent:
                values.add(said.value / 100)
            if said.is_decade:
                values.add(said.value % 100)
    return [
        said
        for said in dict.fromkeys(numbers(text))
        if said.value not in values and not (said.is_percent and said.value / 100 in values)
    ]


def _tokens(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    for match in _TOKEN.finditer(text):
        if match["gap"]:
            continue
        if match["over"]:
            top, bottom = map(int, match["over"].split("/"))
            # "2/3" is a part, "24/7" and "9/11" are not.
            is_part = 0 < top < bottom <= 10
            tokens += [_Token(value=Fraction(top, bottom))] if is_part else [
                _Token(value=Fraction(top)), _Token(), _Token(value=Fraction(bottom)),
            ]  # fmt: skip
        elif match["figure"]:
            value = Fraction(re.sub(r"[,\u00a0\u202f ]", "", match["figure"]))
            value += _part(match["and_part"] or "")
            tokens.append(_Token(value=value, is_decade=bool(match["decade"]) and value % 10 == 0))
        elif match["sign"]:
            tokens.append(_Token(value=_part(match["sign"])))
        elif match["percent"]:
            tokens.append(_Token("%"))
        else:
            word = (match["word"] or "").casefold()
            stem = word.removesuffix("fold")
            tokens.append(_Token(stem if stem in _SMALL or stem in _SCALES else word))
    return tokens


def _part(sign: str) -> Fraction:
    sign = sign.strip()
    return Fraction(unicodedata.numeric(sign)).limit_denominator(20) if sign else Fraction(0)


def _read(tokens: Sequence[_Token], start: int) -> tuple[Fraction | None, int]:
    """The number that starts at this place, and the place after it."""
    closed = Fraction(0)  # the "two thousand" of "two thousand and twenty five"
    part: Fraction | None = None  # the "twenty" of it, that a "five" can still join
    at = start
    while at < len(tokens):
        word, value, _ = tokens[at]
        parts = _parts(word)
        if value is not None:
            if at > start:
                break
            part = value
        elif word in _SMALL:
            if part is not None and (tokens[at - 1].value is not None or not _joins(part, _SMALL[word])):
                break
            part = (part or 0) + Fraction(_SMALL[word])
        elif (scale := _SCALES.get(word.removesuffix("s"))) is not None:
            part = (1 if part is None else part) * Fraction(scale)
            if scale >= 1000:
                closed, part = closed + part, None
        elif parts is not None:
            if at == start:
                return _half_of(tokens, at + 1, parts)
            if closed or part is None or not (part == 1 or word.endswith(("s", "halves"))):
                break
            return part * parts, at + 1
        elif word in _TIMES and at == start:
            return Fraction(_TIMES[word]), at + 1
        elif word == "and" and at > start:
            more = _parts(tokens[at + 2].word) if at + 2 < len(tokens) and tokens[at + 1].word in ("a", "one") else None
            if more is not None and not closed and part is not None:
                part, at = part + more, at + 2  # "two and a half million"
            else:
                whole = closed + (part or 0)
                ahead, end = _read(tokens, at + 1)
                is_range = start > 0 and tokens[start - 1].word == "between"
                if ahead is None or is_range or tokens[start].value is not None or not 0 < ahead < _room(whole):
                    break
                return whole + ahead, end
        else:
            break
        at += 1
    if at == start:
        return None, start
    return closed + (part or 0), at


def _parts(word: str) -> Fraction | None:
    if word == "halves":
        return Fraction(1, 2)
    bottom = _PARTS.get(word.removesuffix("s"))
    return None if bottom is None else Fraction(1, bottom)


def _half_of(tokens: Sequence[_Token], at: int, parts: Fraction) -> tuple[Fraction, int]:
    """ "Half a million", when a scale follows, or the part by itself."""
    scale_at = at + 1 if at < len(tokens) and tokens[at].word == "a" else at
    scale = _SCALES.get(tokens[scale_at].word) if scale_at < len(tokens) else None
    return (parts, at) if scale is None else (parts * scale, scale_at + 1)


def _joins(part: Fraction, more: int) -> bool:
    """Whether "twenty" and "five", or "two hundred" and "forty", are one number."""
    return part > 0 and (part % 100 == 0 or (more < 10 and part % 10 == 0 and part % 100 >= 20))


def _room(whole: Fraction) -> int:
    """How large a number can still follow an "and": less than a hundred after "two hundred", none after "twenty"."""
    return next((scale for scale in (10**12, 10**9, 10**6, 10**3, 100) if whole and whole % scale == 0), 0)
