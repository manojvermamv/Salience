"""Articles that were read, a reader that gives them, and claim judges that answer as a test scripts it."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from hashlib import sha256

from salience.research.articles import Article
from salience.research.claim_judge import ClaimVerdict, Compared, Picked
from salience.research.relevance import RelevanceTopic

FORBIDDEN = "The page asks programs not to read it."


def article(
    publisher: str,
    *paragraphs: str,
    address: str = "",
    title: str = "",
    published_at: datetime | None = datetime(2026, 12, 21, 9, tzinfo=UTC),
    credit: str = "",
) -> Article:
    """An article that was read."""
    text = "\n\n".join(paragraphs)
    return Article(
        address=address or f"https://{publisher.lower().replace(' ', '')}.example/story",
        title=title or f"{publisher} on chips",
        publisher=publisher,
        published_at=published_at,
        state="read",
        text=text,
        sha256=sha256(text.encode()).hexdigest(),
        reason="",
        credit=credit,
    )


def not_read(publisher: str, reason: str = FORBIDDEN) -> Article:
    return Article(
        address=f"https://{publisher.lower().replace(' ', '')}.example/story",
        title=f"{publisher} on chips",
        publisher=publisher,
        published_at=None,
        state="not_read",
        text="",
        sha256="",
        reason=reason,
        credit="",
    )


class ScriptedReader:
    """Gives the articles it was made with, by address. An address it does not know fails as a broken page would."""

    def __init__(self, *articles: Article, slow: Mapping[str, float] | None = None) -> None:
        self._articles = {article.address: article for article in articles}
        self._slow = slow or {}
        self.asked: list[tuple[str, str, str]] = []

    async def read(self, address: str, *, title: str, feed_text: str) -> Article:
        self.asked.append((address, title, feed_text))
        await asyncio.sleep(self._slow.get(address, 0))
        return self._articles[address]


class ScriptedClaimJudge:
    """Picks the sentences that hold one of the words, and says of a passage what `bears` does. Records what it saw."""

    def __init__(
        self,
        *words: str,
        bears: Callable[[str, str], ClaimVerdict] = lambda claim, passage: "neither",
        pick_fails: Callable[[Sequence[str]], Exception | None] = lambda sentences: None,
        compare_fails: Exception | None = None,
    ) -> None:
        self._words = words
        self._bears = bears
        self._pick_fails = pick_fails
        self._compare_fails = compare_fails
        self.shown: list[tuple[RelevanceTopic, tuple[str, ...]]] = []
        self.compared: list[tuple[str, tuple[str, ...]]] = []

    async def pick(self, topic: RelevanceTopic, sentences: Sequence[str]) -> Picked:
        self.shown.append((topic, tuple(sentences)))
        failure = self._pick_fails(sentences)
        if failure is not None:
            raise failure
        chosen = [n for n, sentence in enumerate(sentences, 1) if any(word in sentence for word in self._words)]
        return Picked("scripted-claims", tuple(chosen[:3]))

    async def compare(self, claim: str, passages: Sequence[str]) -> Compared:
        self.compared.append((claim, tuple(passages)))
        if self._compare_fails is not None:
            raise self._compare_fails
        return Compared("scripted-claims", tuple(self._bears(claim, passage) for passage in passages))
