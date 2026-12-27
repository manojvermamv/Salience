"""An encyclopedia beside the news: for a topic that is always true and seldom in the news."""

from __future__ import annotations

import json

import httpx
import pytest

from salience.config import Settings
from salience.research.contracts import VideoResearchRequest
from salience.research.encyclopedia import ENCYCLOPEDIAS
from salience.research.rss import ConfiguredRssResearchConnector

FOUND = {"query": {"search": [
    {"title": "Animal navigation", "pageid": 7, "snippet": 'How <span class="searchmatch">bees</span> &amp; birds find home.',
     "timestamp": "2026-03-01T10:00:00Z"},
    {"title": "Honey bee", "pageid": 9, "snippet": "", "timestamp": "2026-02-01T10:00:00Z"},
]}}  # fmt: skip
NEWS = b"<rss><channel><item><title>News</title><guid>n1</guid><link>https://news.example/1</link></item></channel></rss>"


def asked(language: str = "en", topic: str = "How bees find their way home") -> VideoResearchRequest:
    return VideoResearchRequest(topic=topic, audience="", language=language, region="US", questions=())


def connector(serve, *, sites: tuple[str, ...] = ("en.wikipedia.org", "news.example"), search: bool = True, **more):
    return ConfiguredRssResearchConnector(
        feed_urls=(), search_urls=("https://news.example/rss?q={topic}",) if search else (),
        encyclopedias=("wikipedia",), allowed_domains=frozenset(sites), timeout_seconds=2, max_response_bytes=100_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(serve)), **more,
    )  # fmt: skip


def both(seen: list[httpx.Request] | None = None, found: object = FOUND):
    def serve(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if request.url.host == "news.example":
            return httpx.Response(200, content=NEWS, headers={"content-type": "application/rss+xml"})
        return httpx.Response(200, content=json.dumps(found).encode(), headers={"content-type": "application/json"})

    return serve


@pytest.mark.asyncio
async def test_its_pages_come_after_the_news_as_sources_like_any_other() -> None:
    seen: list[httpx.Request] = []
    findings = await connector(both(seen)).research_video(asked())
    assert [finding.source_uri for finding in findings] == [
        "https://news.example/1",
        "https://en.wikipedia.org/wiki/Animal_navigation",
        "https://en.wikipedia.org/wiki/Honey_bee",
    ]
    page = findings[1]
    assert page.content["title"] == "Animal navigation" and page.content["summary"] == "How bees & birds find home."
    assert page.provenance["connector"] == "encyclopedia" and page.provenance["source_id"] == "encyclopedia-wikipedia"
    assert page.provenance["published_at"].startswith("2026-03-01") and page.trust_level == "untrusted_external"
    wiki = next(request for request in seen if request.url.host == "en.wikipedia.org")
    assert wiki.url.params["srsearch"] == "How bees find their way home" and wiki.url.params["list"] == "search"
    # Wikipedia answers nobody who does not say what is asking.
    assert "research" in wiki.headers["user-agent"].lower() and "python" not in wiki.headers["user-agent"].lower()
    news = next(request for request in seen if request.url.host == "news.example")
    assert news.headers["user-agent"].startswith("python-httpx")  # the feeds are asked as before


@pytest.mark.asyncio
@pytest.mark.parametrize(("language", "host"), [("hi-IN", "hi.wikipedia.org"), ("pt", "pt.wikipedia.org"), ("../x", "en.wikipedia.org")])
async def test_it_is_asked_in_the_language_of_the_video(language: str, host: str) -> None:
    seen: list[httpx.Request] = []
    await connector(both(seen), sites=(host, "news.example")).research_video(asked(language))
    assert host in {request.url.host for request in seen}


@pytest.mark.asyncio
async def test_a_site_that_is_not_allowed_is_not_asked_and_the_news_still_count(caplog) -> None:
    seen: list[httpx.Request] = []
    findings = await connector(both(seen), sites=("news.example",)).research_video(asked())
    assert [finding.source_uri for finding in findings] == ["https://news.example/1"]
    assert {request.url.host for request in seen} == {"news.example"}
    assert "en.wikipedia.org" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("found", [{"error": {"code": "x"}}, {"query": {"search": "no"}}, [1], {"query": {"search": [{"pageid": 1}]}}])
async def test_an_answer_that_is_not_a_list_of_pages_gives_none(found: object) -> None:
    findings = await connector(both(found=found)).research_video(asked())
    assert [finding.source_uri for finding in findings] == ["https://news.example/1"]


@pytest.mark.asyncio
async def test_it_also_works_alone_and_only_for_videos() -> None:
    alone = connector(both(), search=False)
    assert len(await alone.research_video(asked())) == 2
    with pytest.raises(Exception, match="feed"):
        await alone.research("bees")


def test_an_unknown_encyclopedia_is_refused_with_those_that_are_known() -> None:
    with pytest.raises(ValueError, match="wikipedia"):
        ConfiguredRssResearchConnector(
            feed_urls=(), search_urls=(), encyclopedias=("britannica",), allowed_domains=frozenset(),
            timeout_seconds=2, max_response_bytes=1000,
        )
    assert list(ENCYCLOPEDIAS) == ["wikipedia"]


def test_the_setting_names_them() -> None:
    assert Settings._settings({}).research_encyclopedias == ()
    assert Settings._settings({"RESEARCH_ENCYCLOPEDIAS": " Wikipedia , "}).research_encyclopedias == ("wikipedia",)
