"""Articles that were read, a reader that gives them, and claim judges that answer as a test scripts it."""

from __future__ import annotations

import asyncio
import sys
import textwrap
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from hashlib import sha256
from pathlib import Path
from xml.sax.saxutils import escape

import httpx

from salience.research.articles import Article
from salience.research.claim_judge import BlameAnswer, ClaimVerdict, Compared, Picked
from salience.research.relevance import RelevanceTopic
from salience.research.rss import ConfiguredRssResearchConnector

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
        blame: Callable[[str], BlameAnswer] = lambda statement: "no",
    ) -> None:
        self._words = words
        self._bears = bears
        self._pick_fails = pick_fails
        self._compare_fails = compare_fails
        self._blame = blame
        self.shown: list[tuple[RelevanceTopic, tuple[str, ...]]] = []
        self.reference: list[bool] = []  # of each time it picked: whether it was told of a reference page
        self.compared: list[tuple[str, tuple[str, ...]]] = []
        self.blamed: list[tuple[str, str]] = []

    async def pick(self, topic: RelevanceTopic, sentences: Sequence[str], *, reference: bool = False) -> Picked:
        self.shown.append((topic, tuple(sentences)))
        self.reference.append(reference)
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

    async def blame(self, statement: str, language: str) -> BlameAnswer:
        self.blamed.append((statement, language))
        return self._blame(statement)


def feed_of(*articles: Article, year: int = 2026, oldest_first: bool = False) -> ConfiguredRssResearchConnector:
    """A feed that lists these articles, the first the most recent."""
    items = [
        f"<item><title>{escape(a.title)}</title><link>{escape(a.address)}</link><guid>{escape(a.address)}</guid>"
        f"<description>Read more about {escape(a.title)}.</description>"
        f"<pubDate>{format_datetime(datetime(year, 12, 21, 12, tzinfo=UTC) - timedelta(hours=n))}</pubDate></item>"
        for n, a in enumerate(articles)
    ]
    listed = "".join(items[::-1] if oldest_first else items)

    def answer(request: httpx.Request) -> httpx.Response:
        kind = {"content-type": "application/rss+xml"}
        return httpx.Response(200, text=f"<rss><channel>{listed}</channel></rss>", headers=kind)

    return ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/rss.xml",),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=100_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(answer)),
    )


def claim_judge_program(directory: Path, body: str) -> Path:
    """An executable claim judge: Python that reads the `request` and makes the `result`."""
    path = directory / "claim-judge"
    path.write_text(
        f"#!{sys.executable} -IS\nimport json, sys, time\nrequest = json.load(sys.stdin)\n"
        f"{textwrap.dedent(body)}\njson.dump(result, sys.stdout)\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path
