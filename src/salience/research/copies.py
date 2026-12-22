"""Which articles are copies of each other, so that one press release printed by many counts as one source."""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import combinations

from salience.research.articles import Article

_WORDS_IN_A_GROUP = 5
_COPY = 0.6
# When both name the same agency or company as their origin, less is enough.
_COPY_WITH_SAME_CREDIT = 0.3


def groups(articles: Sequence[Article]) -> tuple[int, ...]:
    """A group number for each article: copies of each other share one. Numbers follow the articles' order.

    A copy of a copy is in the same group, even when the first and the last share little.
    """
    word_groups = [_word_groups(article.text) for article in articles]
    credits = [" ".join(_words(article.credit)) for article in articles]
    group = list(range(len(articles)))
    for first, second in combinations(range(len(articles)), 2):
        needed = _COPY_WITH_SAME_CREDIT if credits[first] and credits[first] == credits[second] else _COPY
        if _shared(word_groups[first], word_groups[second]) >= needed:
            joined, left = group[first], group[second]
            group = [joined if number == left else number for number in group]
    numbers: dict[int, int] = {}
    return tuple(numbers.setdefault(number, len(numbers)) for number in group)


def _shared(first: frozenset[tuple[str, ...]], second: frozenset[tuple[str, ...]]) -> float:
    """How much of the smaller one is in the other, from 0 to 1."""
    smaller = min(len(first), len(second))
    return len(first & second) / smaller if smaller else 0.0


def _word_groups(text: str) -> frozenset[tuple[str, ...]]:
    words = _words(text)
    if not words:
        return frozenset()
    # A text of fewer words is one group.
    last = max(1, len(words) - _WORDS_IN_A_GROUP + 1)
    return frozenset(tuple(words[start : start + _WORDS_IN_A_GROUP]) for start in range(last))


def _words(text: str) -> list[str]:
    """Words alone: a copy often has other quotation marks, capitals or spaces."""
    return re.findall(r"[^\W_]+", text.casefold())
