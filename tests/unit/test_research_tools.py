"""Outside research tools that are reached by MCP: they find sources after the news, and read a page that shows nothing
to a plain reader. Every tool here is a stand-in on this computer."""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest

from salience.research import rss
from salience.research.articles import Article, ArticleReader
from salience.research.contracts import SourceFetchError, VideoResearchRequest
from salience.research.page_notices import NO_ARTICLE, PAID
from salience.research.rss import ConfiguredRssResearchConnector
from salience.research.tool_profiles import FetchJob, SearchJob
from salience.research.tools import ReaderWithTools, ResearchTools, address_problem, plain_words
from support.research_tool_server import KEY, PAID_TOOL, KeptInMemory, research_tool_server, tool_at

NEWS = b"<rss><channel><item><title>News</title><guid>n1</guid><link>https://news.example/1</link></item></channel></rss>"
WIKI = b'{"query": {"search": [{"title": "Honey bee", "pageid": 9}]}}'
PAGE = "https://bees.example/home"
TITLE = "Bees find their way home by the sun"
STORY = (
    "Honey bees find their way home by the sun, a study in Ghent showed on Monday. The team followed 300 bees.\n\n"
    "The bees flew up to nine kilometres and came back within an hour, also when the wind was strong that day.\n\n"
    "“We did not expect that they would do so well on cloudy days,” said Ana Ruiz, who led the study for two years.\n\n"
    "On days without sun the bees flew along roads and hedges that they knew. Older bees did it better than young ones.\n\n"
    "The team wants to follow the same hives again next summer, with lighter tags and with cameras at the doors."
)


def asked(topic: str = "How bees find home") -> VideoResearchRequest:
    return VideoResearchRequest(topic=topic, audience="", language="en-US", region="US", questions=())


def serve(request: httpx.Request) -> httpx.Response:
    if request.url.host == "news.example":
        return httpx.Response(200, content=NEWS, headers={"content-type": "application/rss+xml"})
    return httpx.Response(200, content=WIKI, headers={"content-type": "application/json"})


def news_with(tools: ResearchTools, *, timeout_seconds: int = 5) -> ConfiguredRssResearchConnector:
    return ConfiguredRssResearchConnector(
        feed_urls=(), search_urls=("https://news.example/rss?q={topic}",), encyclopedias=("wikipedia",), tools=tools,
        allowed_domains=frozenset({"news.example", "en.wikipedia.org"}), timeout_seconds=timeout_seconds, max_response_bytes=100_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(serve)),
    )  # fmt: skip


def ours(caplog: pytest.LogCaptureFixture) -> str:
    """All that was logged, but for what the stand-in itself logs, which is another program."""
    return "\n".join(
        logging.Formatter().format(record) for record in caplog.records if not record.name.startswith(("mcp.server", "uvicorn"))
    )


# --- Search


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["http", "sse"])
async def test_what_a_tool_finds_comes_after_the_news_and_before_the_encyclopedia(transport: Any) -> None:
    with research_tool_server(transport=transport) as server:
        findings = await news_with(ResearchTools(KeptInMemory(tool_at(server.url)))).research_video(asked())
    assert [(one.source_uri, one.provenance["source_id"]) for one in findings] == [
        ("https://news.example/1", "configured-rss-1"),
        ("https://bees.example/home", "tool-finder"),
        ("https://maps.example/bees", "tool-finder"),
        ("https://en.wikipedia.org/wiki/Honey_bee", "encyclopedia-wikipedia"),
    ]
    found = findings[1]
    assert found.provenance["connector"] == "research_tool" and found.trust_level == "untrusted_external"
    assert found.content["title"] == "How bees find home" and found.content["summary"] == "They use the sun."
    assert found.provenance["published_at"].startswith("2026-03-01") and "published_at" not in findings[2].provenance
    assert server.calls == [("search", {"query": "How bees find home"})]
    assert server.keys == {f"Bearer {KEY}"}


@pytest.mark.asyncio
async def test_several_tools_are_asked_in_the_owners_order() -> None:
    with research_tool_server() as first, research_tool_server(found=[{"title": "B", "link": "https://b.example/"}]) as second:
        tools = ResearchTools(KeptInMemory(tool_at(second.url, "later"), tool_at(first.url, "finder")))
        findings = await news_with(tools).research_video(asked())
    ids = [one.provenance["source_id"] for one in findings]
    assert ids == ["configured-rss-1", "tool-later", "tool-finder", "tool-finder", "encyclopedia-wikipedia"]


@pytest.mark.asyncio
async def test_a_tool_that_fails_is_one_failed_source_and_is_logged_without_its_own_words(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    with research_tool_server(broken=f"no luck with {KEY}") as broken, research_tool_server() as works:
        tools = ResearchTools(KeptInMemory(tool_at(broken.url, "broken"), tool_at(works.url)))
        findings = await news_with(tools).research_video(asked())
    assert [one.provenance["source_id"] for one in findings] == [
        "configured-rss-1", "tool-finder", "tool-finder", "encyclopedia-wikipedia",
    ]  # fmt: skip
    assert "research went on without news source tool-broken" in ours(caplog)
    assert KEY not in ours(caplog) and "no luck" not in ours(caplog)


@pytest.mark.asyncio
async def test_a_wrong_key_is_said_and_never_shown(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    with research_tool_server(key="another") as server:
        tools = ResearchTools(KeptInMemory(tool_at(server.url)))
        with pytest.raises(SourceFetchError) as failed:
            await tools.search_with("finder", "bees", "en", seconds=5)
    assert failed.value.says == "did not accept the key"
    assert KEY not in ours(caplog) + str(failed.value) + repr(failed.value.__cause__)


@pytest.mark.asyncio
async def test_a_server_that_speaks_nonsense_is_not_quoted_in_the_log(caplog: pytest.LogCaptureFixture) -> None:
    with research_tool_server(nonsense=f'{{"you sent": "{KEY}"}}') as server:
        assert await ResearchTools(KeptInMemory(tool_at(server.url))).search("bees", "en") == []
    assert "research tool finder was passed over" in ours(caplog) and KEY not in ours(caplog)


@pytest.mark.asyncio
async def test_a_slow_tool_takes_no_more_than_its_time_and_the_news_still_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rss, "_TOTAL_FETCH_SECONDS", 3)
    monkeypatch.setattr(rss, "_KEPT_FREE_SECONDS", 2)
    with research_tool_server(slow_seconds=20) as server:
        findings = await news_with(ResearchTools(KeptInMemory(tool_at(server.url))), timeout_seconds=30).research_video(asked())
    assert [one.source_uri for one in findings] == ["https://news.example/1", "https://en.wikipedia.org/wiki/Honey_bee"]


@pytest.mark.asyncio
async def test_a_tool_that_is_not_there_is_said_with_those_that_are() -> None:
    with research_tool_server() as server:
        tools = ResearchTools(KeptInMemory(tool_at(server.url, search=SearchJob(tool="web_search"))))
        with pytest.raises(SourceFetchError) as failed:
            await tools.search_with("finder", "bees", "en", seconds=5)
    assert failed.value.says == f"has no tool web_search. It has: fetch_content, {PAID_TOOL}, search"
    assert server.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("found", ["Title: a page", {"answer": "42"}, 7])
async def test_an_answer_that_holds_no_list_of_pages_is_a_failure_that_is_said(found: object) -> None:
    with research_tool_server(found=found) as server:
        with pytest.raises(SourceFetchError) as failed:
            await ResearchTools(KeptInMemory(tool_at(server.url))).search_with("finder", "bees", "en", seconds=5)
    assert failed.value.says == "gave an answer that cannot be read"


@pytest.mark.asyncio
async def test_only_results_with_a_web_address_and_a_title_are_taken() -> None:
    found = {"data": {"web": [
        {"title": "Good", "url": "https://good.example/"}, {"title": "No address"}, {"url": "https://no-title.example/"},
        {"title": "Script", "url": "javascript:alert(1)"}, {"title": "File", "url": "file:///etc/passwd"}, "text",
    ]}}  # fmt: skip
    with research_tool_server(found=found) as server:
        results = await ResearchTools(KeptInMemory(tool_at(server.url))).search("bees", "en")
    assert [(one.tool, one.address, one.title) for one in results] == [("finder", "https://good.example/", "Good")]


@pytest.mark.asyncio
async def test_after_the_most_calls_of_a_day_the_tool_is_passed_over_and_says_so(caplog: pytest.LogCaptureFixture) -> None:
    with research_tool_server() as server:
        tools = ResearchTools(KeptInMemory(tool_at(server.url, most_a_day=1)))
        assert len(await tools.search("bees", "en")) == 2
        findings = await news_with(tools).research_video(asked())
    assert [one.provenance["source_id"] for one in findings] == ["configured-rss-1", "encyclopedia-wikipedia"]
    assert len(server.calls) == 1
    assert "had its 1 calls for today" in ours(caplog)


@pytest.mark.asyncio
async def test_results_that_come_as_parts_of_their_own_are_all_taken() -> None:
    found = [{"title": "A", "url": "https://a.example/"}, {"title": "B", "url": "https://b.example/"}]
    with research_tool_server(found=found) as server:
        results = await ResearchTools(KeptInMemory(tool_at(server.url))).search("bees", "en")
    assert [one.title for one in results] == ["A", "B"]


@pytest.mark.asyncio
async def test_a_tool_that_only_fetches_is_not_asked_to_search() -> None:
    with research_tool_server() as server:
        findings = await news_with(ResearchTools(KeptInMemory(tool_at(server.url, search=None)))).research_video(asked())
    assert len(findings) == 2 and server.calls == []


@pytest.mark.asyncio
async def test_choices_that_cannot_be_read_do_not_stop_the_news(caplog: pytest.LogCaptureFixture) -> None:
    class Unreadable(KeptInMemory):
        def on(self) -> Any:
            raise RuntimeError(KEY)

    assert len(await news_with(ResearchTools(Unreadable())).research_video(asked())) == 2
    assert "RuntimeError" in ours(caplog) and KEY not in ours(caplog)


# --- Where a tool may be


@pytest.mark.parametrize("url", ["https://tools.example/mcp", "http://localhost:11235/mcp/sse", "http://127.0.0.1:1/mcp"])
def test_a_tool_may_be_on_the_internet_or_on_this_computer(url: str) -> None:
    assert address_problem(url) is None


@pytest.mark.parametrize(
    ("url", "why"),
    [
        ("http://tools.example/mcp", "https"), ("http://192.168.1.4/mcp", "https"), ("http://localhost.evil.example/", "https"),
        ("ftp://tools.example/", "https"), ("not an address", "https"), ("https:///mcp", "https"),
        ("https://192.168.1.4/mcp", "private"), ("https://169.254.169.254/", "private"), ("https://[fd00::1]/mcp", "private"),
        (f"https://tools.example/mcp?key={KEY}", "key"), (f"https://me:{KEY}@tools.example/mcp", "key"),
    ],
)  # fmt: skip
def test_any_other_address_is_refused_without_repeating_it(url: str, why: str) -> None:
    problem = address_problem(url)
    assert problem is not None and why in problem and KEY not in problem


@pytest.mark.asyncio
async def test_a_name_that_leads_to_a_private_network_is_not_connected_to() -> None:
    async def private(host: str) -> tuple[str, ...]:
        return ("93.184.216.34", "10.0.0.7")

    tools = ResearchTools(KeptInMemory(tool_at("https://tools.example/mcp")), resolve=private)
    with pytest.raises(SourceFetchError) as failed:
        await tools.search_with("finder", "bees", "en", seconds=5)
    assert failed.value.says == "leads to a private network, so it was not asked"


# --- Fetch


class Pages(ArticleReader):
    """The project's own reader, with sites from memory."""

    def __init__(self, body: str, *, robots: str = "", status: int = 200) -> None:
        self.asked: list[str] = []

        def answer(request: httpx.Request) -> httpx.Response:
            self.asked.append(request.url.path)
            if request.url.path == "/robots.txt":
                return httpx.Response(200, text=robots)
            return httpx.Response(status, text=body, headers={"content-type": "text/html; charset=utf-8"})

        async def public(host: str) -> tuple[str, ...]:
            return ("10.0.0.1",) if host == "private.example" else ("93.184.216.34",)

        super().__init__(resolve=public, connect_client=lambda _: httpx.AsyncClient(transport=httpx.MockTransport(answer)))


EMPTY = "<html><body><div id='app'></div><script>draw()</script></body></html>"


async def read(pages: Pages, url: str, *, title: str = TITLE, address: str = PAGE, **more: Any) -> Article:
    tools = ResearchTools(KeptInMemory(tool_at(url, **more)), pages)
    return await ReaderWithTools(pages, tools).read(address, title=title, feed_text="")


@pytest.mark.asyncio
async def test_a_page_that_shows_no_text_is_read_by_the_tool() -> None:
    with research_tool_server(pages={PAGE: {"url": PAGE, "text": STORY}}) as server:
        article = await read(Pages(EMPTY), server.url)
    assert (article.state, article.text, article.reason, article.read_by) == ("read", STORY, "", "finder")
    assert (article.address, article.publisher, article.title) == (PAGE, "bees.example", TITLE)
    assert server.calls == [("fetch_content", {"urls": [PAGE]})]


@pytest.mark.asyncio
async def test_a_self_hosted_reader_gives_markdown_and_only_its_words_are_kept() -> None:
    marked = "# " + TITLE + "\n![a bee](https://bees.example/bee.jpg)\n\n" + STORY.replace("a study", "[a study](https://x.example/s)")
    with research_tool_server(transport="sse", fetch_tool="md", pages={PAGE: {"success": True, "markdown": marked}}) as server:
        article = await read(Pages(EMPTY), server.url, search=None, fetch=FetchJob(tool="md"))
    assert article.state == "read" and article.text == STORY
    assert server.calls == [("md", {"url": PAGE})]


PLAIN = "<html><body><main>" + "".join(f"<p>{part}</p>" for part in STORY.split("\n\n")) + "</main></body></html>"
WALL = "<html><body><main><p>Subscribe to continue reading this article.</p></main></body></html>"
CHECK = "<html><body><p>Please verify you are a human to go on.</p></body></html>"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("pages", "state"),
    [
        (Pages(PLAIN), "read"),
        (Pages(WALL), "not_read"),
        (Pages(CHECK), "not_read"),
        (Pages(EMPTY, robots="User-agent: *\nDisallow: /"), "not_read"),
        (Pages(EMPTY, robots="Content-Signal: ai-input=no"), "not_read"),
        *((Pages(EMPTY, status=status), "not_read") for status in (401, 402, 403, 404, 429, 500)),
    ],
)  # fmt: skip
async def test_no_tool_is_asked_when_the_page_was_read_or_the_site_said_no(pages: Pages, state: str) -> None:
    with research_tool_server(pages={PAGE: {"text": STORY}}) as server:
        article = await read(pages, server.url)
    assert article.state == state and article.read_by == ""
    assert server.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("address", [PAGE, "https://private.example/x", "http://bees.example/home", "http://127.0.0.1/admin"])
async def test_the_interface_itself_asks_for_nothing_that_the_reader_may_not_read(address: str) -> None:
    pages = Pages(EMPTY, robots="User-agent: *\nDisallow: /home")
    with research_tool_server(pages={address: {"text": STORY}}) as server:
        assert await ResearchTools(KeptInMemory(tool_at(server.url)), pages).fetch(address) is None
    assert server.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "title", "reason"),
    [
        (STORY.split("\n\n")[0] + "\n\nSubscribe to continue reading this article.", TITLE, PAID),
        (STORY, "Parliament votes about new taxes for airlines", "The page that opened is not the article with this headline."),
    ],
)
async def test_what_a_tool_gives_goes_through_the_same_rules_as_a_page(text: str, title: str, reason: str) -> None:
    with research_tool_server(pages={PAGE: {"text": text}}) as server:
        article = await read(Pages(EMPTY), server.url, title=title)
    assert (article.state, article.text, article.reason) == ("not_read", "", reason)
    assert len(server.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "promotion"),
    [("Press release", "release"), ("Sponsored content", "paid"), ("Paid content by Acme", "paid"), ("Science", "")],
)
async def test_what_somebody_paid_for_is_still_known_and_menus_are_no_part_of_the_story(label: str, promotion: str) -> None:
    text = f"Home\n\nNews\n\n{label}\n\n{STORY}\n\nMore stories"
    with research_tool_server(pages={PAGE: {"text": text}}) as server:
        article = await read(Pages(EMPTY), server.url)
    assert (article.state, article.promotion, article.text) == ("read", promotion, STORY)


@pytest.mark.asyncio
async def test_a_menu_without_a_story_is_no_article() -> None:
    with research_tool_server(pages={PAGE: {"text": "\n\n".join(f"Bees, home and sun, part {n}" for n in range(60))}}) as server:
        article = await read(Pages(EMPTY), server.url)
    assert (article.state, article.reason) == ("not_read", NO_ARTICLE)


@pytest.mark.asyncio
@pytest.mark.parametrize("more", [{"broken": KEY}, {"pages": {}}])
async def test_when_no_tool_can_read_it_the_readers_own_answer_stands(more: dict[str, Any], caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    with research_tool_server(**more) as server:
        article = await read(Pages(EMPTY), server.url)
    assert (article.state, article.reason, article.read_by) == ("not_read", NO_ARTICLE, "")
    assert KEY not in ours(caplog)


@pytest.mark.asyncio
async def test_the_next_tool_is_asked_when_the_first_gives_nothing() -> None:
    with research_tool_server(pages={}) as first, research_tool_server(pages={PAGE: {"text": STORY}}) as second:
        pages = Pages(EMPTY)
        tools = ResearchTools(KeptInMemory(tool_at(first.url, "first"), tool_at(second.url, "second")), pages)
        article = await ReaderWithTools(pages, tools).read(PAGE, title=TITLE, feed_text="")
    assert (article.state, article.read_by) == ("read", "second")
    assert pages.asked.count("/robots.txt") == 1


# --- What is called


@pytest.mark.asyncio
async def test_the_paid_tool_is_never_called_whatever_is_asked() -> None:
    with research_tool_server(pages={PAGE: {"text": STORY}}) as server:
        kept = KeptInMemory(tool_at(server.url))
        pages = Pages(EMPTY)
        tools = ResearchTools(kept, pages)
        await tools.search("bees", "en")
        await tools.fetch(PAGE)
        await tools.check(kept.on()[0])
        await news_with(tools).research_video(asked())
        await ReaderWithTools(pages, tools).read(PAGE, title=TITLE, feed_text="")
    assert {name for name, _ in server.calls} == {"search", "fetch_content"}
    assert server.called(PAID_TOOL) == []


@pytest.mark.asyncio
async def test_a_check_says_what_is_there_and_searches_nothing() -> None:
    with research_tool_server() as server:
        kept = KeptInMemory()
        good = await ResearchTools(kept).check(tool_at(server.url))
        wrong = await ResearchTools(kept).check(
            tool_at(server.url, search=SearchJob(tool="search", question="q"), fetch=FetchJob(tool="read_page"))
        )
    assert good == {"search": "works with its tool search", "fetch": "works with its tool fetch_content"}
    assert wrong["search"] == "its tool search takes no q. It takes: query"
    assert wrong["fetch"] == f"it has no tool read_page. It has: fetch_content, {PAID_TOOL}, search"
    assert server.calls == [] and kept.taken == {}


def test_the_status_says_who_does_what_and_how_much_is_left() -> None:
    (state,) = ResearchTools(KeptInMemory(tool_at("https://tools.example/mcp"))).status()
    assert (state.name, state.does, state.has_key, state.used_today, state.most_a_day) == ("finder", ("search", "fetch"), True, 0, 200)


@pytest.mark.parametrize(
    ("marked", "plain"),
    [
        ("**Bees** fly *home* by [the sun](https://x.example/a_(b)).", "Bees fly home by the sun."),
        ("## Title\nText.", "Title\n\nText."),
        ("- One.\n- Two.", "One.\n\nTwo."),
        ("Nine * three is 27 and snake_case_name stays.", "Nine * three is 27 and snake_case_name stays."),
    ],
)
def test_marks_are_taken_out_and_words_stay(marked: str, plain: str) -> None:
    assert plain_words(marked).strip() == plain


@pytest.mark.parametrize("piece", ["[", "[a](", "*", "![", "\\", "[a]((x)"])
def test_text_that_is_built_to_take_long_does_not(piece: str) -> None:
    import time

    began = time.monotonic()
    plain_words(piece * 50_000)
    assert time.monotonic() - began < 2


