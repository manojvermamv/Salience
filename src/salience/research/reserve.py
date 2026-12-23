"""Whether something that was only alleged, feared, planned or passed on is given as a plain fact.

"Prosecutors accuse the mayor of taking bribes" is not "The mayor took bribes". A model that reads for meaning lets
this pass, so it is a rule of words. When in doubt the answer is that the reserve was dropped: a fact held back too
often costs little, an accusation given as a fact a lot.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from functools import cache
from typing import NamedTuple

from salience.research.reserve_marks import LOOSE, NO_MARKS, OTHER_SMALL_WORDS, SMALL_WORDS, SURE, Level

# How far each is from a fact.
_DISTANCE: dict[Level, int] = {"doubted": 3, "open": 2, "coming": 1, "told": 0}
# A text of fewer words can be without any small word, so nothing is concluded from that.
_FEWEST_WORDS_TO_TELL_A_LANGUAGE = 8
_SMALL_WORDS_IN_TEN = 1.2
_SMALL = frozenset(word for listed in SMALL_WORDS.values() for word in listed.split())

# What the signs in the lists stand for: a few words in between, and the start of a sentence.
_SIGNS = {"~ ": r"(?:[\w'’.,-]+ ){0,25}?", "@": r"(?<![\w,;:)%\"'-] )(?<![\w,;:)%\"'-])"}
_WORD = re.compile(r"\w+")
_PARAGRAPH_END = re.compile(r"\n\s*\n")
_CLAUSE_END = re.compile(
    r"[.,;:!?…]+[\")]?\s|[()]|\s-\s|\s(?:and|but|while|und|aber|während|et|mais|tandis|y|pero|mientras|e|ma|mentre|mas)\s"
)
_PLAIN = str.maketrans(
    dict.fromkeys("“”„‟«»", '"') | dict.fromkeys("‘’‚‛`´", "'") | dict.fromkeys("‐‑‒–—―−", "-")
    # Not seen on a page: soft hyphen, zero-width space, word joiner and byte order mark.
    | dict.fromkeys("\u00ad\u200b\u2060\ufeff")
)  # fmt: skip


class _Mark(NamedTuple):
    distance: int
    is_sure: bool
    pattern: re.Pattern[str]


class _Found(NamedTuple):
    start: int
    end: int
    word: str  # its beginning, so that "plans" and "planned" are the same word
    distance: int
    is_sure: bool


_WITHOUT_WORDS = (
    _Mark(_DISTANCE["told"], False, re.compile(r'"[^"]{20,}"')),
    _Mark(_DISTANCE["open"], False, re.compile(r"\?")),
)


def drops_reserve(said: str, stated: str) -> bool:
    """Whether `stated` gives as a fact what `said` only alleges, fears, plans, denies, passes on or makes depend.

    All of `said` counts, as nobody can tell from the words which sentence a reserve is about. `stated` must hold as
    much back: a mark as far from a fact, and as many of them, or one about another matter would do for this one. The
    marks are known in English, German, French, Spanish, Italian and Portuguese; in any other language the answer is
    yes, unless both are the same.
    """
    said, stated = _plain(said), _plain(stated)
    if said == stated and said:
        return False
    languages = _languages(said)
    if not languages:
        return True
    said = _without_false_marks(said, languages)
    # Its own language, but when that is not clear the one of what was said.
    own = _languages(stated)
    own = own & languages or own or languages
    stated = _without_false_marks(stated, own)
    in_stated = _find(stated, own)
    # A word that is only sometimes a mark says nothing when both have it: "falsified" can be the deed itself.
    in_both = {found.word for found in in_stated if not found.is_sure}
    in_said = [found for found in _find(said, languages) if found.is_sure or found.word not in in_both]
    if not in_said:
        return False
    in_stated = [found for found in in_stated if found.is_sure]
    farthest = max((found.distance for found in in_stated), default=-1)
    if farthest < max(found.distance for found in in_said):
        return True
    # That it will happen does not say whose word that is.
    if farthest == _DISTANCE["coming"] and _is_told(in_said) and not _is_told(in_stated):
        return True
    # What is only sometimes a mark is not counted, or a second "trial" would weigh as much as a second charge.
    in_said = [found for found in in_said if found.is_sure]
    if _count(said, in_said, "doubted") > _count(stated, in_stated, "doubted"):
        return True
    # A plan in a clause that has nothing of what is stated is about something else: "and hopes to raise 700 million".
    wanted = _keys(stated)
    in_said = [found for found in in_said if found.distance == 3 or _carries(said, found, wanted)]
    return _count(said, in_said, "coming") > _count(stated, in_stated, "coming")


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFC", text).translate(_PLAIN)
    return "\n\n".join(" ".join(paragraph.split()) for paragraph in _PARAGRAPH_END.split(text)).strip()


@cache
def _marks(languages: frozenset[str]) -> tuple[_Mark, ...]:
    marks = [
        _Mark(_DISTANCE[level], lists is SURE, pattern)
        for lists in (SURE, LOOSE)
        for language in sorted(languages)
        for level, listed in lists[language].items()
        for pattern in _patterns(listed)
    ]
    return (*marks, *_WITHOUT_WORDS)


@cache
def _patterns(listed: str) -> tuple[re.Pattern[str], ...]:
    """One for each line of a list."""
    patterns: list[re.Pattern[str]] = []
    for line in listed.split("\n"):
        expression = line.strip()
        for sign, meaning in _SIGNS.items():
            expression = expression.replace(sign, meaning)
        if expression:
            patterns.append(re.compile(rf"(?<!\w)(?:{expression})(?!\w)", re.IGNORECASE))
    return tuple(patterns)


def _without_false_marks(text: str, languages: frozenset[str]) -> str:
    for language in sorted(languages):
        for pattern in _patterns(NO_MARKS[language]):
            text = pattern.sub(" ", text)
    return text


def _find(text: str, languages: frozenset[str]) -> list[_Found]:
    return sorted(
        _Found(found.start(), found.end(), found[0][:4].casefold(), mark.distance, mark.is_sure)
        for mark in _marks(languages)
        for found in mark.pattern.finditer(text)
    )


def _is_told(marks: list[_Found]) -> bool:
    return any(mark.distance == _DISTANCE["told"] for mark in marks)


def _count(text: str, marks: list[_Found], nearest: Level) -> int:
    """How often something is held back, at least so far from a fact.

    Two words for a doubt that stand side by side are one: "prosecutors have accused".
    """
    count, end, last = 0, 0, -1
    for mark in marks:
        if mark.distance < _DISTANCE[nearest] or mark.end <= end:
            continue
        between = text[end : mark.start]
        is_beside = mark.distance == last == _DISTANCE["doubted"] and re.fullmatch(r"\s*(?:[\w'-]+\s+)?", between)
        count += not is_beside and mark.start >= end
        end, last = mark.end, mark.distance
    return count


def _carries(text: str, mark: _Found, wanted: set[str]) -> bool:
    """Whether the clause with this mark has a word of what is wanted."""
    ends = [found.start() for found in _CLAUSE_END.finditer(text)]
    start = max((end for end in ends if end < mark.start), default=0)
    stop = min((end for end in ends if end >= mark.end), default=len(text))
    return bool(_keys(text[start:stop]) & wanted)


def _languages(text: str) -> frozenset[str]:
    """The languages that the text can be in, out of those whose marks are known. Empty when it is in another one."""
    letters = [letter for letter in text if letter.isalpha()]
    if not letters or sum(unicodedata.name(letter, "").startswith("LATIN") for letter in letters) * 2 < len(letters):
        return frozenset()
    words = Counter(word for word in _WORD.findall(text.casefold()) if not word.isdigit())
    known = {language: _hits(words, small) for language, small in SMALL_WORDS.items()}
    most = max(known.values())
    if words.total() >= _FEWEST_WORDS_TO_TELL_A_LANGUAGE:
        others = max(_hits(words, small) for small in OTHER_SMALL_WORDS.values())
        if others > most or most * 10 < words.total() * _SMALL_WORDS_IN_TEN:
            return frozenset()
    return frozenset(language for language, hits in known.items() if hits == most)


def _hits(words: Counter[str], small: str) -> int:
    return sum(words[word] for word in set(small.split()))


def _keys(text: str) -> set[str]:
    """What the text is about: the beginnings of its main words, so that "bribes" and "bribery" are the same."""
    words = (word for word in _WORD.findall(text.casefold()) if len(word) > 2 and word not in _SMALL)
    return {word if word.isdigit() else word[:4] for word in words}
