"""Which articles are one source: one release printed by many, or one report that many retell, counts once."""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import combinations

from salience.research.articles import Article
from salience.research.origins import company_credited, names_of_publisher, outlets_named

_WORDS_IN_A_GROUP = 5
_COPY = 0.6
# When both name the same agency or company as their origin, less is enough.
_COPY_WITH_SAME_CREDIT = 0.3


def groups(articles: Sequence[Article]) -> tuple[int, ...]:
    """A group number for each article: those that are one source share one. Numbers follow the articles' order.

    One source are copies of each other, pages of one publisher, and articles that rest on the same outlet's report,
    with that outlet's own. It goes on through others: what is one with a second is one with the second's others.
    """
    copies = word_copies(articles)
    published_by = [_publishers(article) for article in articles]
    publishers = frozenset[str]().union(*published_by)
    rests_on = [
        outlets_named(article.text, title=article.title, credit=article.credit, publishers=publishers)
        for article in articles
    ]
    companies = [frozenset({company_credited(article.credit)} - {""}) for article in articles]
    group = list(range(len(articles)))
    for first, second in combinations(range(len(articles)), 2):
        has_same_origin = (
            (published_by[first] | rests_on[first]) & (published_by[second] | rests_on[second])
            # A release printed elsewhere, and its company's own page.
            or companies[first] & published_by[second]
            or companies[second] & published_by[first]
        )
        if has_same_origin or (first, second) in copies:
            joined, left = group[first], group[second]
            group = [joined if number == left else number for number in group]
    numbers: dict[int, int] = {}
    return tuple(numbers.setdefault(number, len(numbers)) for number in group)


def word_copies(articles: Sequence[Article]) -> frozenset[tuple[int, int]]:
    """The pairs of places, the lower one first, whose articles are mostly the same words."""
    word_groups = [_word_groups(article.text) for article in articles]
    credits = [" ".join(_words(article.credit)) for article in articles]
    found = set()
    for first, second in combinations(range(len(articles)), 2):
        needed = _COPY_WITH_SAME_CREDIT if credits[first] and credits[first] == credits[second] else _COPY
        if _shared(word_groups[first], word_groups[second]) >= needed:
            found.add((first, second))
    return frozenset(found)


def _publishers(article: Article) -> frozenset[str]:
    """The names of who published the article. One that was not read, or whose publisher is not known, has none: the
    site of a news search would be "google", which many articles are about."""
    if article.state != "read" or not article.publisher:
        return frozenset()
    # By the name it gives itself. Two sites with the same one are taken for one, which can only cost support: what
    # contradicts a claim is looked for in its own group too.
    return names_of_publisher(article.calls_itself or article.publisher, article.address)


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
