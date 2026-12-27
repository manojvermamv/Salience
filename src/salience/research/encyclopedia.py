"""An encyclopedia as a source of research: its search is asked for the topic, and the pages it names are read like any
other article. It helps where a topic is always true and seldom in the news.

Each one here runs MediaWiki, whose search is described at https://www.mediawiki.org/wiki/API:Search. Another such site
is one more line in `ENCYCLOPEDIAS`.
"""

from __future__ import annotations

import html
import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from salience.research.contracts import FetchedSource, SourceFetchError, SourceFetchRequest
from salience.research.http import bounded_get, rate_limit_metadata

# The site of each, with the language of the video in place of {language}.
ENCYCLOPEDIAS = {"wikipedia": "{language}.wikipedia.org"}
_PAGES = 5  # the first that its search names; whether one is about the topic is decided afterwards
_LANGUAGE = re.compile(r"[a-z]{2,3}")
# Wikipedia answers nobody who does not say what is asking. It names no person and no installation.
_IDENTITY = "ArticleFinder/1.0 (automated; research for videos that name their sources)"
_NOT_A_SEARCH = "did not answer as an encyclopedia's search does"


# The sites above in any language, as the address of a page names them.
_REFERENCE_SITES = tuple(
    re.compile(re.escape(site).replace(r"\{language\}", "[a-z][a-z-]{1,11}")) for site in ENCYCLOPEDIAS.values()
)


def is_reference_page(address: str) -> bool:
    """Whether a page is of an encyclopedia here. Such a page is wide and long and names nobody, where news is narrow
    and names somebody, so its facts are looked for in another way."""
    try:
        site = httpx.URL(address).host
    except (httpx.InvalidURL, ValueError):
        return False
    return any(pattern.fullmatch(site) for pattern in _REFERENCE_SITES)


def site_of(name: str, language: str) -> str:
    """Where it is asked for a video in this language. English where the language cannot be a site's name."""
    first = language.split("-")[0].lower()
    return ENCYCLOPEDIAS[name].format(language=first if _LANGUAGE.fullmatch(first) else "en")


def search_address(name: str, language: str, topic: str) -> str:
    asked = {"action": "query", "list": "search", "format": "json", "srlimit": _PAGES, "srsearch": topic}
    return f"https://{site_of(name, language)}/w/api.php?{urlencode(asked)}"


class EncyclopediaConnector:
    def __init__(self, *, client: httpx.AsyncClient) -> None:
        self._client = client

    async def fetch(self, request: SourceFetchRequest) -> list[FetchedSource]:
        response = await bounded_get(self._client, request, accepted_content_types=frozenset({"application/json"}), identity=_IDENTITY)
        try:
            found = json.loads(response.content)["query"]["search"]
        except (ValueError, KeyError, TypeError):
            raise SourceFetchError("the encyclopedia's answer holds no search result", says=_NOT_A_SEARCH) from None
        if not isinstance(found, list):
            raise SourceFetchError("the encyclopedia's search result is no list", says=_NOT_A_SEARCH)
        site = httpx.URL(request.url).host
        fetched_at, raw_hash, limits = datetime.now(UTC), sha256(response.content).hexdigest(), rate_limit_metadata(response)
        pages = [one for one in found if isinstance(one, dict) and isinstance(one.get("title"), str) and one["title"]]
        return [_page(request, site, one, response.content, raw_hash, fetched_at, limits) for one in pages]


def _page(
    request: SourceFetchRequest, site: str, found: dict[str, Any], raw: bytes, raw_hash: str, fetched_at: datetime,
    rate_limit: dict[str, str],
) -> FetchedSource:  # fmt: skip
    title = found["title"]
    address = f"https://{site}/wiki/{quote(title.replace(' ', '_'), safe='')}"
    return FetchedSource(
        source_id=request.source_id,
        source_version=request.source_version,
        source_type="encyclopedia",
        resource_identity=address,
        canonical_url=address,
        raw_identity=address,
        raw_hash=raw_hash,
        fetched_at=fetched_at,
        published_at=_changed(found.get("timestamp")),
        title=title,
        content={"title": title, "summary": _plain(found.get("snippet"))},
        raw_payload=raw,
        features={},
        rate_limit=rate_limit,
        trust_level="untrusted_external",
        provenance={"connector": "encyclopedia", "request_url": request.url},
    )


def _plain(snippet: object) -> str | None:
    """The words of a snippet, without the marks around what was searched for."""
    if not isinstance(snippet, str):
        return None
    return html.unescape(re.sub(r"<[^>]*>", "", snippet)).strip() or None


def _changed(timestamp: object) -> datetime | None:
    """When the page was last changed, which is the nearest it has to a day of publishing."""
    try:
        return datetime.fromisoformat(timestamp.replace("Z", "+00:00")) if isinstance(timestamp, str) else None
    except ValueError:
        return None
