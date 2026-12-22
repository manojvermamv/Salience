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
_WORDS_BETWEEN = r"(?:[\w'’.,-]+ ){0,25}?"

_WORD = re.compile(r"\w+")
_STOP = re.compile(r"[.!?…]+[\")\]]*(?=\s|$)")
_PARAGRAPH_END = re.compile(r"\n\s*\n")
# A stop after one of these ends no sentence. One after a short word with a capital, such as "Gen.", only does when a
# small word follows.
_SHORT_FORMS = frozenset(
    "approx art bzw ca cf dept est etc evtl ggf inkl max min nr núm pág resp sog std tel usw vgl vs zzgl".split()
)
_LONGEST_TITLE = 5
_SMALL = frozenset(word for listed in SMALL_WORDS.values() for word in listed.split())
# The first word of a sentence that speaks of the one before.
_POINTS_BACK = frozenset(
    "that this these those it he she they so such the das dies diese dieser er sie es so der die cela ce ceci c il elle "
    "ils elles le la les eso esto ese esa él ella ellos ellas el los así lo ciò questo questa quello lui lei loro il gli "
    "così isso isto esse essa ele ela eles elas o a os as".split()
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

    def words(self, text: str) -> set[str]:
        """The beginnings of what it finds, so that "plans" and "planned" are the same word."""
        return {found[0][:4].casefold() for found in self.pattern.finditer(text)}


_WITHOUT_WORDS = (
    _Mark(_DISTANCE["told"], False, re.compile(r'"[^"]{20,}"')),
    _Mark(_DISTANCE["open"], False, re.compile(r"\?")),
)


def drops_reserve(said: str, stated: str) -> bool:
    """Whether `stated` gives as a fact what `said` only alleges, fears, plans, denies, passes on or makes depend.

    Only the sentences of `said` that carry the words of `stated` count. The marks of a reserve are known in English,
    German, French, Spanish, Italian and Portuguese; in any other language the answer is yes, unless both are the same.
    """
    said, stated = _plain(said), _plain(stated)
    if said == stated and said:
        return False
    languages = _languages(said)
    if not languages:
        return True
    said = _without_false_marks(_what_carries(stated, said, languages), languages)
    # Its own language, but when that is not clear the one of what was said.
    own = _languages(stated)
    own = own & languages or own or languages
    stated = _without_false_marks(stated, own)
    found = {mark: words for mark in _marks(languages) if (words := mark.words(said))}
    if not found:
        return False
    # Another word for the same reserve is as good, and so is the very same word, whatever else it can mean.
    kept = {mark for mark in _marks(own) if mark.is_sure and mark.words(stated)}
    kept |= {mark for mark, words in found.items() if words & mark.words(stated)}
    return max((mark.distance for mark in kept), default=-1) < max(mark.distance for mark in found)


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
    lines = (line.strip().replace("~ ", _WORDS_BETWEEN) for line in listed.split("\n") if line.strip())
    return tuple(re.compile(rf"(?<!\w)(?:{line})(?!\w)", re.IGNORECASE) for line in lines)


def _without_false_marks(text: str, languages: frozenset[str]) -> str:
    for language in sorted(languages):
        for pattern in _patterns(NO_MARKS[language]):
            text = pattern.sub(" ", text)
    return text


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


def _what_carries(stated: str, said: str, languages: frozenset[str]) -> str:
    """The sentences of `said` that say what `stated` does, or all of it when no sentence has a word of it."""
    sentences = _sentences(said, languages)
    wanted = _keys(stated)
    shared = [_keys(sentence) & wanted for sentence in sentences]
    most = max(map(len, shared), default=0)
    if not most:
        return said
    best = next(found for found in shared if len(found) == most)
    # What is told in two sentences needs both. One word more is not enough: it can be chance.
    places = {place for place, found in enumerate(shared) if len(found) == most or len(found - best) >= 2}
    for place in sorted(places):
        after = place + 1
        if after < len(sentences) and _takes_back(sentences[after]):
            places.add(after)
    return " ".join(sentences[place] for place in sorted(places))


def _keys(text: str) -> set[str]:
    """What the text is about: the beginnings of its main words, so that "bribes" and "bribery" are the same."""
    words = (word for word in _WORD.findall(text.casefold()) if len(word) > 2 and word not in _SMALL)
    return {word if word.isdigit() else word[:4] for word in words}


def _takes_back(sentence: str) -> bool:
    """Whether it says of the sentence before it that this is only alleged, or denied: "She denies it.\""""
    first = _WORD.search(sentence.casefold())
    if first is None or first[0] not in _POINTS_BACK:
        return False
    marks = _marks(_languages(sentence) or frozenset(SURE))
    return any(mark.distance == 3 and mark.is_sure and mark.pattern.search(sentence) for mark in marks)


def _sentences(text: str, languages: frozenset[str]) -> list[str]:
    """The text's sentences. Where it is not clear that one ends, two are left together."""
    found: list[str] = []
    for paragraph in _PARAGRAPH_END.split(text):
        start = quotes = seen = 0
        for stop in _STOP.finditer(paragraph):
            quotes += paragraph.count('"', seen, stop.end())
            seen = stop.end()
            if quotes % 2 == 0 and _ends_here(paragraph, start, stop, languages):
                found.append(paragraph[start : stop.end()].strip())
                start = stop.end()
        found.append(paragraph[start:].strip())
    return [sentence for sentence in found if sentence]


def _ends_here(text: str, start: int, stop: re.Match[str], languages: frozenset[str]) -> bool:
    follows = _WORD.search(text, stop.end())
    if follows is None:
        return True
    if follows[0][0].islower():
        return False
    if stop[0][0] != ".":
        return True
    word = re.split(r"[\s(\"'-]", text[max(start, stop.start() - 30) : stop.start()])[-1]
    # "Am 3. Mai": only in German does a stop make a number the third.
    is_ordinal = "de" in languages and word.isdigit() and len(word) < 3
    if is_ordinal or word.casefold() in _SHORT_FORMS:
        return False
    is_sure = follows[0].casefold() in _SMALL | _POINTS_BACK
    return is_sure or not ("." in word or len(word) < 2 or word[:1].isupper() and len(word) <= _LONGEST_TITLE)
