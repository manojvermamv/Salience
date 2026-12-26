"""When each word of a line is said, taken from an ear where the voice does not tell.

An ear writes what it hears in its own way: "five dollars" for "$5", two words for a name. A caption shows the script. So the
times are laid on the script's own words, and where it is not plain which belongs to which, there are none at all: then the
caption is lit as a whole, which is never wrong.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterator, Sequence
from difflib import SequenceMatcher
from itertools import pairwise

from salience.studio.contracts import WordTime

_ALIKE_AT_LEAST = 0.5  # of the script's words have to be heard as they are written
_TOGETHER_AT_MOST = 4  # words that may share the time of others that were heard in their place

_Span = tuple[float, float]


def on_the_script(text: str, heard: Sequence[WordTime], seconds: float) -> tuple[WordTime, ...]:
    """The words of `text`, parted at its spaces, with the times of what was `heard` in a sound of so many seconds. Empty when
    the two cannot be laid on each other safely."""
    words = text.split()
    letters = [_letters(word) for word in words]
    said = [(at, one) for at, one in enumerate(letters) if one]  # a dash that stands alone is not said
    told = [(one, word) for word in heard if (one := _letters(word.text))]
    if not said or not told or not _is_in_order([word for _, word in told], seconds):
        return ()
    spans = _laid([one for _, one in said], [one for one, _ in told], [(word.start_ms, word.end_ms) for _, word in told])
    if spans is None:
        return ()
    by_place = dict(zip((at for at, _ in said), spans, strict=True))
    return tuple(_timed(words, by_place, seconds * 1000))


def _timed(words: Sequence[str], spans: dict[int, _Span], last: float) -> Iterator[WordTime]:
    reached = 0.0
    for at, word in enumerate(words):
        start, end = spans.get(at, (reached, reached))
        start = min(max(start, reached), last)
        reached = min(max(start, end), last)
        yield WordTime(text=word, start_ms=round(start), end_ms=round(reached))


def _letters(word: str) -> str:
    """What is compared of a word: its letters, the signs on them, and its figures."""
    return "".join(one for one in unicodedata.normalize("NFKC", word).casefold() if unicodedata.category(one)[0] in "LMN")


def _is_in_order(words: Sequence[WordTime], seconds: float) -> bool:
    return (
        all(word.start_ms <= word.end_ms for word in words)
        and all(one.start_ms <= after.start_ms for one, after in pairwise(words))
        and words[-1].start_ms < seconds * 1000  # else these are the times of something longer
    )


def _laid(script: Sequence[str], heard: Sequence[str], times: Sequence[_Span]) -> list[_Span] | None:
    """A time for every word of the script, or None."""
    spans: list[_Span] = []
    alike = here = there = 0
    for block in SequenceMatcher(None, script, heard, autojunk=False).get_matching_blocks():
        apart, instead = script[here : block.a], heard[there : block.b]
        between = times[there : block.b]
        if apart:
            is_the_same = "".join(apart) == "".join(instead)
            if not instead or (len(apart) != len(instead) and len(apart) > _TOGETHER_AT_MOST):
                return None
            spans += between if len(apart) == len(instead) else _shared(between[0][0], between[-1][1], apart)
            alike += len(apart) if is_the_same else 0
        spans += times[block.b : block.b + block.size]
        alike += block.size
        here, there = block.a + block.size, block.b + block.size
    return spans if alike >= _ALIKE_AT_LEAST * len(script) else None


def _shared(start: float, end: float, words: Sequence[str]) -> Iterator[_Span]:
    """The time from `start` to `end`, given out by how long each word is written."""
    whole, at = sum(map(len, words)), start
    for word in words:
        until = at + (end - start) * len(word) / whole
        yield at, until
        at = until
