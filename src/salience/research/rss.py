"""RSS/Atom source adapter with bounded transport and stable source identity."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import logging
import re
from email.utils import parsedate_to_datetime
from hashlib import sha256
from string import Formatter
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

import httpx

from salience.research.contracts import (
    FeedsEmpty,
    FeedsNotUsable,
    FeedsUnreachable,
    FetchedSource,
    NetworkScopeDenied,
    ResearchFinding,
    SourceFetchError,
    SourceFetchRequest,
    SourceOutOfReach,
    VideoResearchRequest,
    with_hosts_only,
)
from salience.research.encyclopedia import ENCYCLOPEDIAS, EncyclopediaConnector, search_address
from salience.research.http import NOT_A_FEED, bounded_get, rate_limit_metadata
from salience.research.tools import ResearchTools, ToolSearchConnector

logger = logging.getLogger(__name__)

CONNECTING_WORDS: frozenset[str] = frozenset(
    {"a", "an", "and", "or", "the", "of", "for", "in", "on", "to", "with", "at", "by", "from"}
)


# For all of one research request's feeds together.
_TOTAL_FETCH_SECONDS = 60
# Of these, what a research tool leaves for the others: a slow one must not cost what the news gave.
_KEPT_FREE_SECONDS = 10
_TOOK_TOO_LONG = "The news sources took too long to answer."
_MOST_TOLD = 3  # failed sources that a person reads of by name

# The number of a feed, the name of an encyclopedia, or the search of a research tool.
_Asked = int | str | ToolSearchConnector


def words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold()))


def main_words(topic: str) -> set[str]:
    """A topic's words without the connecting ones, unless it has no others."""
    found = words(topic)
    return found - CONNECTING_WORDS or found


class RssAtomConnector:
    def __init__(self, *, client: httpx.AsyncClient) -> None:
        self._client = client

    async def fetch(self, request: SourceFetchRequest) -> list[FetchedSource]:
        response = await bounded_get(
            self._client,
            request,
            accepted_content_types=frozenset(
                {"application/rss+xml", "application/atom+xml", "application/xml", "text/xml"}
            ),
        )
        try:
            root = ElementTree.fromstring(response.content)
        except ElementTree.ParseError as error:
            raise SourceFetchError("source feed is not valid XML", says=NOT_A_FEED) from error
        entries = root.findall("./channel/item") or root.findall("{http://www.w3.org/2005/Atom}entry")
        fetched_at = datetime.now(UTC)
        return [
            _rss_item(request, entry, response.content, fetched_at, rate_limit_metadata(response))
            for entry in entries
        ]


class ConfiguredRssResearchConnector:
    """Convert operator-configured public feeds into the native Research contract."""

    def __init__(
        self,
        *,
        feed_urls: tuple[str, ...],
        allowed_domains: frozenset[str],
        timeout_seconds: int,
        max_response_bytes: int,
        client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
        search_urls: tuple[str, ...] = (),
        encyclopedias: tuple[str, ...] = (),
        tools: ResearchTools | None = None,
    ) -> None:
        if not feed_urls and not search_urls and not encyclopedias:
            raise ValueError("at least one RSS/Atom feed, search URL or encyclopedia is required")
        unknown = [name for name in encyclopedias if name not in ENCYCLOPEDIAS]
        if unknown:
            raise ValueError(f"no encyclopedia is called {', '.join(unknown)}; known are {', '.join(ENCYCLOPEDIAS)}")
        for template in search_urls:
            parts = urlsplit(template)
            fields = {field for _, field, _, _ in Formatter().parse(parts.query) if field}
            if (
                parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or "{" in parts.netloc or "{" in parts.path or parts.fragment
                or "topic" not in fields or fields - {"topic", "language", "region"}
                or any(spec or conversion for _, _, spec, conversion in Formatter().parse(parts.query))
            ):
                raise ValueError("search URL must use HTTPS and bounded topic or locale query placeholders")
        self._feed_urls = feed_urls
        self._search_urls = search_urls
        self._encyclopedias = encyclopedias
        self._tools = tools
        self._allowed_domains = allowed_domains
        self._timeout_seconds = timeout_seconds
        self._max_response_bytes = max_response_bytes
        self._client_factory = client_factory

    async def research_video(self, request: VideoResearchRequest) -> list[ResearchFinding]:
        # Every item is returned: whether one is about the topic is the relevance judge's decision.
        searches = tuple(
            url.format(
                topic=quote(request.topic, safe=""),
                language=quote(request.language, safe=""),
                region=quote(request.region, safe=""),
            )
            for url in self._search_urls
        )
        numbered = _numbered(self._feed_urls + searches)
        feeds = len(self._feed_urls)
        # Search results first: only so many sources are judged, and a big feed must not crowd out the search.
        sources: list[tuple[_Asked, str]] = [*numbered[feeds:], *numbered[:feeds]]
        # After the news: a topic that is in the news is told from the news.
        if self._tools is not None:
            sources += [
                (ToolSearchConnector(self._tools, tool.name, request.topic, request.language), tool.url)
                for tool in self._tools.that_do("search")
            ]
        sources += [(name, search_address(name, request.language, request.topic)) for name in self._encyclopedias]
        try:
            async with asyncio.timeout(_TOTAL_FETCH_SECONDS):
                return await self._research(request.topic, sources, allow_empty=True)
        except TimeoutError as error:
            raise FeedsUnreachable(_TOOK_TOO_LONG) from error

    async def research(self, niche: str) -> list[ResearchFinding]:
        if not self._feed_urls:
            raise FeedsNotUsable(
                "Only a search is set up, and that is for goals with a video. This goal needs a feed in "
                "RESEARCH_RSS_FEED_URLS."
            )
        try:
            async with asyncio.timeout(_TOTAL_FETCH_SECONDS):
                return await self._research(niche, [*_numbered(self._feed_urls)])
        except TimeoutError as error:
            raise FeedsUnreachable(_TOOK_TOO_LONG) from error

    def _told(self, asked: _Asked, url: str, error: SourceFetchError | httpx.HTTPError | NetworkScopeDenied) -> str:
        """What became of one source, as a sentence for a person."""
        if isinstance(asked, ToolSearchConnector) and isinstance(error, SourceFetchError):
            return f"The research tool {asked.name} {error.says}."
        site = urlsplit(url).hostname
        if isinstance(error, SourceFetchError):
            says = error.says
        elif isinstance(error, httpx.TimeoutException):
            says = "did not answer in time"
        elif isinstance(error, httpx.HTTPError):
            says = "could not be reached"
        elif site in self._allowed_domains:
            says = "sends on to a site that is not in RESEARCH_ALLOWED_DOMAINS"
        else:
            says = "is not in RESEARCH_ALLOWED_DOMAINS, so it was not asked"
        return f"The news source {site} {says}."

    async def _research(
        self, niche: str, sources: list[tuple[_Asked, str]], *, allow_empty: bool = False,
    ) -> list[ResearchFinding]:
        """`sources` are addresses, each with what is asked there."""
        clock = asyncio.get_running_loop().time
        tools_end = clock() + _TOTAL_FETCH_SECONDS - _KEPT_FREE_SECONDS
        findings: list[ResearchFinding] = []
        failures: list[tuple[int | str, str]] = []
        told: list[str] = []
        out_of_reach = False
        async with self._client_factory() as client:
            feeds, pages = RssAtomConnector(client=client), EncyclopediaConnector(client=client)
            for number, url in sources:
                seconds: float = self._timeout_seconds
                connector: RssAtomConnector | EncyclopediaConnector | ToolSearchConnector
                if isinstance(number, ToolSearchConnector):
                    connector, source_id = number, number.source_id
                    seconds = max(0.0, min(seconds, tools_end - clock()))
                elif isinstance(number, int):
                    connector, source_id = feeds, f"configured-rss-{number}"
                else:
                    connector, source_id = pages, f"encyclopedia-{number}"
                try:
                    items = await connector.fetch(
                        SourceFetchRequest(
                            source_id=source_id,
                            source_version="1.0.0",
                            url=url,
                            allowed_domains=self._allowed_domains,
                            timeout_seconds=seconds,
                            max_response_bytes=self._max_response_bytes,
                        )
                    )
                except (SourceFetchError, httpx.HTTPError, NetworkScopeDenied) as error:
                    # One URL that cannot be read (refused, unreachable, or redirected off the list) is one failed
                    # source; the others are still read.
                    out_of_reach |= isinstance(error, SourceOutOfReach | httpx.HTTPError)
                    told.append(self._told(number, url, error))
                    says = with_hosts_only(str(error)) or type(error).__name__
                    called = source_id if isinstance(number, ToolSearchConnector) else number
                    failures.append((called, f"{with_hosts_only(url)}: {says}"))
                    continue
                findings.extend(_research_finding(item, niche) for item in items)
        if not findings and (failures or not allow_empty):
            # A URL that failed may have had something, so this is not the same as finding nothing.
            if not failures:
                raise FeedsEmpty("There is nothing in any of the news sources.")
            # One that is only out of reach may have had something, so it decides.
            failure = FeedsUnreachable if out_of_reach else FeedsNotUsable
            for number, reason in failures:
                logger.warning("research could not read news source %s, %s", number, reason)
            raise failure(_together(told))
        for number, reason in failures:
            logger.warning("research went on without news source %s, %s", number, reason)
        return findings


def _together(told: list[str]) -> str:
    """What became of the sources, as sentences. A site with several addresses is told once."""
    each = list(dict.fromkeys(told))
    more = len(each) - _MOST_TOLD
    left = [f"{more} more news {'source' if more == 1 else 'sources'} could not be read either."] if more > 0 else []
    return " ".join([*each[:_MOST_TOLD], *left])


def _numbered(urls: tuple[str, ...]) -> list[tuple[int, str]]:
    """Each URL with its place in the settings, feeds before searches. Stored source ids depend on the number, so
    it does not change with the order the URLs are read in."""
    return list(enumerate(urls, start=1))


def _rss_item(
    request: SourceFetchRequest,
    entry: ElementTree.Element,
    raw_feed: bytes,
    fetched_at: datetime,
    rate_limit: dict[str, str],
) -> FetchedSource:
    is_atom = entry.tag.endswith("entry")
    title = _text(entry, "title")
    raw_identity = _text(entry, "id" if is_atom else "guid") or _text(entry, "link")
    if not raw_identity:
        raise SourceFetchError("feed item has no stable GUID or link")
    canonical_url = _atom_link(entry) if is_atom else _text(entry, "link")
    if not canonical_url:
        raise SourceFetchError("feed item has no canonical link")
    published_at = _parse_date(
        _text(entry, "published" if is_atom else "pubDate")
        or _text(entry, "updated" if is_atom else "date")
    )
    content: dict[str, Any] = {
        "title": title,
        "summary": _text(entry, "summary" if is_atom else "description"),
    }
    return FetchedSource(
        source_id=request.source_id,
        source_version=request.source_version,
        source_type="rss_atom",
        resource_identity=raw_identity,
        canonical_url=canonical_url,
        raw_identity=raw_identity,
        raw_hash=sha256(raw_feed).hexdigest(),
        fetched_at=fetched_at,
        published_at=published_at,
        title=title,
        content=content,
        raw_payload=raw_feed,
        features={},
        rate_limit=rate_limit,
        trust_level="untrusted_external",
        provenance={"connector": "rss_atom", "request_url": request.url},
    )


def _research_finding(item: FetchedSource, niche: str) -> ResearchFinding:
    content = {
        **item.content,
        "niche": niche,
        "features": _available_features(item),
    }
    return ResearchFinding(
        source_uri=item.canonical_url,
        fetched_at=item.fetched_at,
        content=content,
        trust_level="untrusted_external",
        verification_status="unverified",
        source_identity=item.resource_identity,
        provenance={
            "connector": "rss_atom",
            **item.provenance,
            "source_id": item.source_id,
            "source_version": item.source_version,
            "raw_hash": item.raw_hash,
            # Freshness is the same for everything older than a month.
            **({"published_at": item.published_at.isoformat()} if item.published_at else {}),
        },
        raw_content_classification="external",
    )


def _available_features(item: FetchedSource) -> dict[str, float]:
    if item.published_at is None:
        return {"confidence": 0.5}
    age_days = max(0.0, (item.fetched_at - item.published_at).total_seconds() / 86_400)
    return {"freshness": max(0.0, min(1.0, 1 - (age_days / 30))), "confidence": 0.5}


def _text(element: ElementTree.Element, local_name: str) -> str | None:
    direct = element.findtext(local_name)
    if direct:
        return direct.strip()
    namespaced = element.findtext(f"{{http://www.w3.org/2005/Atom}}{local_name}")
    return namespaced.strip() if namespaced else None


def _atom_link(element: ElementTree.Element) -> str | None:
    link = element.find("{http://www.w3.org/2005/Atom}link")
    return link.get("href") if link is not None else None


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return parsed.replace(tzinfo=parsed.tzinfo or UTC).astimezone(UTC)
