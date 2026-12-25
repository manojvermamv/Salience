import asyncio
from datetime import UTC, datetime
import gzip

import httpx
import pytest

from salience.research.contracts import FeedsUnreachable, SourceFetchError, SourceFetchRequest
from salience.research.fixtures import FixtureResearchConnector
from salience.research.hacker_news import HackerNewsConnector
from salience.research.http import bounded_get
from salience.research.rss import ConfiguredRssResearchConnector, RssAtomConnector


@pytest.mark.asyncio
async def test_fixture_research_connector_returns_repeatable_evidence() -> None:
    connector = FixtureResearchConnector()

    first = await connector.research("Personal Finance")
    second = await connector.research("Personal Finance")

    assert first == second


@pytest.mark.asyncio
async def test_bounded_get_stops_reading_and_closes_an_oversize_stream() -> None:
    chunks_read = []
    closed = False

    class FeedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for chunk in (b"1234", b"5678", b"unneeded"):
                chunks_read.append(chunk)
                yield chunk

        async def aclose(self):
            nonlocal closed
            closed = True

    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, stream=FeedStream()),
    )) as client:
        with pytest.raises(SourceFetchError, match="exceeded configured byte limit"):
            await bounded_get(
                client,
                SourceFetchRequest("feed", "v1", "https://feeds.example/rss.xml",
                                   frozenset({"feeds.example"}), 2, 5),
                accepted_content_types=frozenset({"application/rss+xml"}),
            )

    assert chunks_read == [b"1234", b"5678"]
    assert closed


@pytest.mark.asyncio
async def test_bounded_get_preserves_decoded_body_at_byte_limit() -> None:
    body = b"<rss><channel/></rss>"
    headers = {
        "content-type": "application/rss+xml",
        "content-encoding": "gzip",
        "retry-after": "5",
    }

    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, stream=httpx.ByteStream(gzip.compress(body)), headers=headers),
    )) as client:
        response = await bounded_get(
            client,
            SourceFetchRequest("feed", "v1", "https://feeds.example/rss.xml",
                               frozenset({"feeds.example"}), 2, len(body)),
            accepted_content_types=frozenset({"application/rss+xml"}),
        )

    assert response.content == body
    assert response.headers["content-encoding"] == "gzip"
    assert response.headers["retry-after"] == "5"


@pytest.mark.asyncio
async def test_rss_connector_preserves_guid_pubdate_and_raw_hash() -> None:
    feed = b"""<?xml version="1.0"?><rss><channel><item>
      <title>Garden trends</title><link>https://feeds.example/posts/42</link>
      <guid>guid-42</guid><pubDate>Tue, 10 Sep 2026 12:00:00 +0000</pubDate>
    </item></channel></rss>"""
    connector = RssAtomConnector(
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, content=feed, headers={"content-type": "application/rss+xml"}
                )
            )
        )
    )

    items = await connector.fetch(
        SourceFetchRequest(
            source_id="publisher-rss",
            source_version="v1",
            url="https://feeds.example/rss.xml",
            allowed_domains=frozenset({"feeds.example"}),
            timeout_seconds=2,
            max_response_bytes=10_000,
        )
    )

    assert items[0].raw_identity == "guid-42"
    assert items[0].published_at == datetime(2026, 9, 10, 12, tzinfo=UTC)
    assert len(items[0].raw_hash) == 64
    assert items[0].trust_level == "untrusted_external"


@pytest.mark.asyncio
async def test_hn_connector_maps_item_id_and_available_engagement() -> None:
    connector = HackerNewsConnector(
        client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    json={
                        "id": 123,
                        "type": "story",
                        "title": "Garden tools",
                        "url": "https://example.test/gardens",
                        "time": 1_789_041_600,
                        "score": 50,
                        "descendants": 8,
                    },
                )
            )
        )
    )

    item = (
        await connector.fetch(
            SourceFetchRequest(
                source_id="hacker-news",
                source_version="v0",
                url="https://hacker-news.firebaseio.com/v0/item/123.json",
                allowed_domains=frozenset({"hacker-news.firebaseio.com"}),
                timeout_seconds=2,
                max_response_bytes=10_000,
            )
        )
    )[0]

    assert item.raw_identity == "123"
    assert item.features["engagement"] == 50
    assert item.features["comments"] == 8
    assert item.canonical_url == "https://example.test/gardens"


@pytest.mark.asyncio
async def test_configured_rss_research_uses_the_native_research_result_contract() -> None:
    feed = b"""<rss><channel><item><title>Garden trends</title>
    <link>https://feeds.example/posts/42</link><guid>guid-42</guid>
    <pubDate>Sat, 12 Sep 2026 05:15:00 +0200</pubDate></item><item><title>No date</title>
    <link>https://feeds.example/posts/43</link><guid>guid-43</guid></item></channel></rss>"""
    connector = ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/rss.xml",),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, content=feed, headers={"content-type": "application/rss+xml"}
                )
            )
        ),
    )

    findings = await connector.research("urban gardening")

    assert findings[0].trust_level == "untrusted_external"
    assert findings[0].provenance["connector"] == "rss_atom"
    # Freshness cannot tell two old articles apart, so the date itself goes along.
    assert findings[0].provenance["published_at"] == "2026-09-12T03:15:00+00:00"
    assert "published_at" not in findings[1].provenance


@pytest.mark.asyncio
async def test_structured_rss_research_returns_every_item_the_feed_gave():
    from salience.research.contracts import VideoResearchRequest

    feed = b"""<rss><channel>
      <item><title>Seasonal office plants</title><guid>unrelated</guid>
      <link>https://feeds.example/1</link></item>
      <item><title>Repairing a bicycle chain</title><guid>relevant</guid>
      <link>https://feeds.example/2</link></item>
    </channel></rss>"""
    connector = ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/rss.xml",),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(
                200, content=feed, headers={"content-type": "application/rss+xml"},
            )),
        ),
    )
    findings = await connector.research_video(VideoResearchRequest(
        topic="Bicycle chain", audience="beginners", language="en", region="GB",
        questions=("Which chain maintenance steps can be verified?",),
    ))
    # Whether an item is about the topic is the judge's decision, not the connector's.
    assert [finding.source_identity for finding in findings] == ["unrelated", "relevant"]
    assert findings[0].verification_status == "unverified"


@pytest.mark.asyncio
async def test_structured_rss_search_uses_encoded_topic_and_locale():
    from salience.research.contracts import VideoResearchRequest

    seen = []

    def serve(request):
        seen.append(request.url)
        return httpx.Response(200, content=b"""<rss><channel>
          <item><title>Bicycle chain repair</title><guid>chain</guid>
          <link>https://search.example/item</link></item>
        </channel></rss>""", headers={"content-type": "application/rss+xml"})

    connector = ConfiguredRssResearchConnector(
        feed_urls=(),
        search_urls=("https://search.example/rss?q={topic}&lang={language}&region={region}",),
        allowed_domains=frozenset({"search.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(serve)),
    )
    findings = await connector.research_video(VideoResearchRequest(
        topic="bicycle & chain", audience="beginners", language="pt-BR", region="BR",
        questions=("Which maintenance steps are supported?",),
    ))
    assert dict(seen[0].params) == {"q": "bicycle & chain", "lang": "pt-BR", "region": "BR"}
    assert [finding.source_identity for finding in findings] == ["chain"]


@pytest.mark.asyncio
async def test_video_search_results_come_before_fixed_feed_items_and_keep_their_source_numbers() -> None:
    from salience.research.contracts import VideoResearchRequest

    def serve(request: httpx.Request) -> httpx.Response:
        name = request.url.path.strip("/")
        items = "".join(
            f"<item><title>{name} {n}</title><guid>{name}-{n}</guid><link>https://feeds.example/{name}/{n}</link></item>"
            for n in (1, 2)
        )
        return httpx.Response(
            200, text=f"<rss><channel>{items}</channel></rss>", headers={"content-type": "application/rss+xml"},
        )

    connector = ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/fixed-a", "https://feeds.example/fixed-b"),
        search_urls=("https://feeds.example/search-a?q={topic}", "https://feeds.example/search-b?q={topic}"),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(serve)),
    )

    findings = await connector.research_video(VideoResearchRequest(
        topic="Bicycle chain", audience="beginners", language="en", region="GB", questions=(),
    ))

    # At most 20 sources are judged and ties keep this order, so a big feed must not come before the search. A
    # stored source is found again by its number, which is its URL's place in the settings: feeds, then searches.
    assert [(finding.source_identity, finding.provenance["source_id"]) for finding in findings] == [
        ("search-a-1", "configured-rss-3"), ("search-a-2", "configured-rss-3"),
        ("search-b-1", "configured-rss-4"), ("search-b-2", "configured-rss-4"),
        ("fixed-a-1", "configured-rss-1"), ("fixed-a-2", "configured-rss-1"),
        ("fixed-b-1", "configured-rss-2"), ("fixed-b-2", "configured-rss-2"),
    ]


@pytest.mark.asyncio
async def test_structured_search_accepts_valid_empty_feed():
    from salience.research.contracts import VideoResearchRequest

    connector = ConfiguredRssResearchConnector(
        feed_urls=(), search_urls=("https://search.example/rss?q={topic}",),
        allowed_domains=frozenset({"search.example"}), timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200, content=b"<rss><channel/></rss>", headers={"content-type": "application/rss+xml"},
            ),
        )),
    )
    assert await connector.research_video(VideoResearchRequest(
        topic="Bicycle chain", audience="beginners", language="en", region="GB", questions=(),
    )) == []


FEED_WITH_ONE_ITEM = b"""<rss><channel><item><title>Garden trends</title>
<link>https://good.example/posts/1</link><guid>good-1</guid></item></channel></rss>"""


def _feeds(serve) -> ConfiguredRssResearchConnector:
    """A connector over a feed on bad.example, served by `serve`, then a good feed on good.example."""
    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "bad.example":
            return serve(request)
        return httpx.Response(200, content=FEED_WITH_ONE_ITEM, headers={"content-type": "application/rss+xml"})

    return ConfiguredRssResearchConnector(
        feed_urls=("https://bad.example/rss.xml", "https://good.example/rss.xml"),
        allowed_domains=frozenset({"bad.example", "good.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(route)),
    )


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


def _redirected_off_the_list(request: httpx.Request) -> httpx.Response:
    return httpx.Response(302, headers={"location": "https://consent.example/agree"})


@pytest.mark.asyncio
@pytest.mark.parametrize("serve", [_unreachable, _redirected_off_the_list], ids=["unreachable", "redirect-off-list"])
async def test_one_feed_that_fails_does_not_hide_the_others(serve) -> None:
    findings = await _feeds(serve).research("garden")

    assert [finding.source_identity for finding in findings] == ["good-1"]


@pytest.mark.asyncio
async def test_every_feed_failing_is_told_in_plain_words_and_the_log_has_each_cause(caplog) -> None:
    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "bad.example":
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(302, headers={"location": "https://consent.example/agree"})

    connector = ConfiguredRssResearchConnector(
        feed_urls=("https://bad.example/rss.xml", "https://good.example/rss.xml"),
        allowed_domains=frozenset({"bad.example", "good.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(route)),
    )

    with pytest.raises(SourceFetchError) as failed:
        await connector.research("garden")
    assert str(failed.value) == (
        "The news source bad.example could not be reached. "
        "The news source good.example sends on to a site that is not in RESEARCH_ALLOWED_DOMAINS."
    )
    assert "connection refused" in caplog.text and "https://consent.example" in caplog.text and "/agree" not in caplog.text


@pytest.mark.asyncio
async def test_a_source_out_of_reach_is_told_without_the_words_of_the_system(caplog) -> None:
    def route(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("[Errno 8] nodename nor servname provided, or not known", request=request)

    connector = ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/rss.xml",),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(route)),
    )
    with pytest.raises(FeedsUnreachable) as failed:
        await connector.research("garden")
    assert str(failed.value) == "The news source feeds.example could not be reached."
    assert "[Errno 8] nodename nor servname provided" in caplog.text


@pytest.mark.asyncio
async def test_many_failed_sources_are_not_all_told() -> None:
    def route(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    hosts = [f"feed-{number}.example" for number in range(6)]
    connector = ConfiguredRssResearchConnector(
        feed_urls=tuple(f"https://{host}/rss.xml" for host in hosts),
        allowed_domains=frozenset(hosts),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(route)),
    )
    with pytest.raises(FeedsUnreachable) as failed:
        await connector.research("garden")
    assert str(failed.value).startswith("The news source feed-0.example answered with an error (HTTP 503). ")
    assert str(failed.value).endswith(" 3 more news sources could not be read either.")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "location",
    [
        "https://consent.example/agree?key=secret",
        "https://consent.example/agree#secret",
        # A redirect header is not necessarily encoded.
        "https://consent.example/agree?q=two words&key=secret",
        "https://name:secret@consent.example/agree?key=secret",
        "https://consent.example/services/secret/feed",
    ],
    ids=["query", "fragment", "query-with-spaces", "user-info", "path"],
)
async def test_a_refused_redirect_is_logged_without_what_could_be_a_credential(
    location: str, caplog
) -> None:
    connector = _feeds(lambda request: httpx.Response(302, headers={"location": location}))
    connector._feed_urls = ("https://bad.example/rss.xml", "https://bad.example/other.xml")

    with pytest.raises(SourceFetchError) as failed:
        await connector.research("garden")

    # A person reads the site's name once. Each failed URL is in the log.
    assert str(failed.value) == (
        "The news source bad.example sends on to a site that is not in RESEARCH_ALLOWED_DOMAINS."
    )
    assert [record.getMessage() for record in caplog.records if record.name.startswith("salience.")] == [
        f"research could not read news source {number}, https://bad.example: "
        "research URL is outside the configured network scope: https://consent.example"
        for number in (1, 2)
    ]


@pytest.mark.asyncio
async def test_a_source_that_is_silent_is_said_to_be_slow() -> None:
    def route(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("", request=request)

    connector = ConfiguredRssResearchConnector(
        feed_urls=("https://bad.example/rss.xml",),
        allowed_domains=frozenset({"bad.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(route)),
    )

    with pytest.raises(SourceFetchError, match="^The news source bad.example did not answer in time.$"):
        await connector.research("garden")


@pytest.mark.asyncio
async def test_a_video_search_that_failed_next_to_an_empty_feed_is_not_nothing_found() -> None:
    from salience.research.contracts import VideoResearchRequest

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "search.example":
            raise httpx.ConnectError("connection refused", request=request)
        return httpx.Response(200, content=b"<rss><channel/></rss>", headers={"content-type": "application/rss+xml"})

    connector = ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/rss.xml",),
        search_urls=("https://search.example/rss?q={topic}",),
        allowed_domains=frozenset({"feeds.example", "search.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(route)),
    )

    with pytest.raises(SourceFetchError, match="^The news source search.example could not be reached.$"):
        await connector.research_video(VideoResearchRequest(
            topic="Bicycle chain", audience="beginners", language="en", region="GB", questions=(),
        ))


@pytest.mark.asyncio
@pytest.mark.parametrize("video", [True, False], ids=["video", "standard"])
async def test_a_feed_that_failed_next_to_one_with_sources_is_logged_without_secrets(video: bool, caplog) -> None:
    from salience.research.contracts import VideoResearchRequest

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/bad":
            return httpx.Response(302, headers={"location": "https://name:secret@consent.example/agree?key=secret"})
        return httpx.Response(200, content=FEED_WITH_ONE_ITEM, headers={"content-type": "application/rss+xml"})

    connector = ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/bad?key=secret", "https://feeds.example/good"),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(route)),
    )

    if video:
        findings = await connector.research_video(VideoResearchRequest(
            topic="Garden", audience="beginners", language="en", region="GB", questions=(),
        ))
    else:
        findings = await connector.research("garden")

    assert [finding.source_identity for finding in findings] == ["good-1"]
    assert [(record.levelname, record.getMessage()) for record in caplog.records
            if record.name.startswith("salience.")] == [(
        "WARNING",
        "research went on without news source 1, https://feeds.example: research URL is outside the configured network "
        "scope: https://consent.example",
    )]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("video", "message"),
    [
        (True, "The news sources took too long to answer."),
        (False, "The news sources took too long to answer."),
    ],
    ids=["video", "standard"],
)
async def test_research_has_a_total_time_limit(video: bool, message: str, monkeypatch) -> None:
    from salience.research import rss
    from salience.research.contracts import VideoResearchRequest

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.5)
        return httpx.Response(200, content=FEED_WITH_ONE_ITEM, headers={"content-type": "application/rss+xml"})

    assert rss._TOTAL_FETCH_SECONDS == 60
    monkeypatch.setattr(rss, "_TOTAL_FETCH_SECONDS", 0.01)
    connector = ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/rss.xml",),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(slow)),
    )

    with pytest.raises(SourceFetchError, match=f"^{message}$"):
        if video:
            await connector.research_video(VideoResearchRequest(
                topic="Garden", audience="beginners", language="en", region="GB", questions=(),
            ))
        else:
            await connector.research("garden")


def _answers(*answers: object):
    """One feed for each answer: a status, an error, or the content of a feed."""

    def route(request: httpx.Request) -> httpx.Response:
        answer = answers[int(request.url.path[1:])]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer)
        return httpx.Response(200, content=answer, headers={"content-type": "application/rss+xml"})

    return ConfiguredRssResearchConnector(
        feed_urls=tuple(f"https://feeds.example/{number}" for number in range(len(answers))),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(route)),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answers", "code"),
    [
        ((503,), "feeds_unreachable"),
        ((429,), "feeds_unreachable"),
        ((408,), "feeds_unreachable"),
        ((httpx.ConnectError("refused"),), "feeds_unreachable"),
        ((httpx.ReadTimeout(""),), "feeds_unreachable"),
        ((401,), "feeds_not_usable"),
        ((404,), "feeds_not_usable"),
        ((302,), "feeds_not_usable"),
        ((b"no feed",), "feeds_not_usable"),
        # What is only out of reach may have had something, so it is worth another try.
        ((404, 503), "feeds_unreachable"),
        ((404, b"<rss><channel/></rss>"), "feeds_not_usable"),
        ((b"<rss><channel/></rss>",), "feeds_empty"),
    ],
)
async def test_a_failed_search_says_what_kind_of_failure_it_was(answers: tuple[object, ...], code: str) -> None:
    from salience.research.contracts import feed_failure_code

    with pytest.raises(SourceFetchError) as failed:
        await _answers(*answers).research("garden")

    assert feed_failure_code([type(failed.value).__name__]) == code


@pytest.mark.asyncio
async def test_a_search_whose_time_ran_out_may_be_tried_again_and_no_feed_at_all_has_to_be_set_up(monkeypatch) -> None:
    from salience.research import rss
    from salience.research.contracts import FeedsNotUsable, FeedsUnreachable, feed_failure_code

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.5)
        return httpx.Response(200)

    monkeypatch.setattr(rss, "_TOTAL_FETCH_SECONDS", 0.01)
    connector = _answers(200)
    connector._client_factory = lambda: httpx.AsyncClient(transport=httpx.MockTransport(slow))
    with pytest.raises(FeedsUnreachable):
        await connector.research("garden")
    connector._feed_urls = ()
    with pytest.raises(FeedsNotUsable):
        await connector.research("garden")
    # A failure of any other kind has no code, so nobody takes it for one that passes.
    assert feed_failure_code(["SourceFetchError", "RuntimeError"]) is None
