"""Outside research tools that the owner connected, asked by MCP: one finds sources, one reads a page in a browser.

What they answer is material from outside: data, never an instruction. Of all that a tool's server offers only the two
jobs `search` and `fetch` are ever called. A tool that fails is passed over, and is logged by the kind of the failure
only, since its own words can hold a key or the text of a page.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from hashlib import sha256
from ipaddress import ip_address
from typing import TYPE_CHECKING, Any, Literal, Protocol
from urllib.parse import urlsplit

import anyio

from salience.research.articles import Article, ArticleReader, Resolve, ask_system, believable_date, publisher_address, told_article
from salience.research.checked_client import is_public
from salience.research.contracts import FetchedSource, SourceFetchError, SourceFetchRequest, SourceOutOfReach
from salience.research.page_notices import NO_ARTICLE
from salience.research.tool_profiles import FetchJob, ResearchTool, SearchJob

if TYPE_CHECKING:
    import httpx2
    from mcp import Client
    from mcp.types import CallToolResult, Tool

logger = logging.getLogger(__name__)
# The package logs answers that it cannot read, with all their words.
for _name in ("mcp.client", "mcp.shared"):
    logging.getLogger(_name).setLevel(logging.CRITICAL)

LOOPBACK = ("127.0.0.1", "localhost")
_SEARCH_SECONDS = 15.0
_FETCH_SECONDS = 25.0
_ALL_FETCH_SECONDS = 40.0  # of all tools for one page, so that the plain reader's answer is still told in time
_CHECK_SECONDS = 20.0
_MOST_RESULTS = 10  # of one tool; whether one is about the topic is decided afterwards
_LONGEST_TITLE = 300
_LONGEST_SUMMARY = 2_000
_LONGEST_ADDRESS = 4_000
_MOST_NAMES = 40  # of a server's tools, told to a person
_LISTS = ("results", "items", "data", "web", "news")  # where an answer keeps its results

_CANNOT_BE_READ = "gave an answer that cannot be read"
# Why a page was not read that a browser could mend: it was shown to a program, and holds no text without its scripts.
# Not a payment, not a check for people, and not a refusal: those are the site's no.
_MENDABLE = frozenset({NO_ARTICLE})


class ConnectedTools(Protocol):
    """What the owner chose, read anew each time. Any of these may raise a RuntimeError when it cannot be read."""

    def on(self) -> Sequence[ResearchTool]:
        """The tools that are on, in the owner's order."""

    def key_of(self, name: str) -> str | None: ...

    def used_today(self, name: str) -> int: ...

    def take(self, name: str) -> bool:
        """Count a call before it is made. False when the day's calls are used up."""


@dataclass(frozen=True)
class Found:
    """A page that a tool's search names."""

    tool: str
    address: str
    title: str
    text: str
    published_at: datetime | None


@dataclass(frozen=True)
class Fetched:
    tool: str
    text: str


@dataclass(frozen=True)
class ToolState:
    name: str
    does: tuple[str, ...]
    url: str
    has_key: bool
    used_today: int
    most_a_day: int


def address_problem(url: str) -> str | None:
    """Why a tool may not be at this address, as a sentence for a person, or None. It does not repeat the address."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        _ = parts.port
    except ValueError:
        host, parts = "", urlsplit("")
    if not host or not (parts.scheme == "https" or (parts.scheme == "http" and host in LOOPBACK)):
        return "A tool's address begins with https://. Only one on this computer (localhost or 127.0.0.1) may have http://."
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        return "The address may hold no name, password, ? or #, because a key could stand there. The key is typed in by itself."
    try:
        ip_address(host)
    except ValueError:
        return None
    if host in LOOPBACK or is_public(host):
        return None
    return "The address is in a private network. A tool is on the internet, or on this computer (localhost or 127.0.0.1)."


class ResearchTools:
    """The one way to the connected tools, for research now and for a brain that asks by itself later.

    `pages` knows the rules of sites: a page that this project may not read is not asked for through a tool either.
    """

    def __init__(self, kept: ConnectedTools, pages: ArticleReader | None = None, *, resolve: Resolve = ask_system) -> None:
        self._kept = kept
        self._pages = pages or ArticleReader()
        self._resolve = resolve

    def that_do(self, job: Literal["search", "fetch"]) -> tuple[ResearchTool, ...]:
        """The tools that are on and do this job, in the owner's order."""
        return tuple(tool for tool in self._on() if job in tool.does)

    def status(self) -> tuple[ToolState, ...]:
        """The tools that are on. Asks nobody."""
        return tuple(
            ToolState(
                name=tool.name, does=tool.does, url=tool.url, has_key=self._kept.key_of(tool.name) is not None,
                used_today=self._kept.used_today(tool.name), most_a_day=tool.most_a_day,
            )
            for tool in self._on()
        )  # fmt: skip

    async def search(self, question: str, language: str) -> list[Found]:
        """What all tools that search find, in their order, each page once. One that fails is passed over."""

        async def one(name: str) -> list[Found]:
            try:
                return await self.search_with(name, question, language, seconds=_SEARCH_SECONDS)
            except SourceFetchError as failed:
                _pass_over(name, failed)
                return []

        answers = await asyncio.gather(*(one(tool.name) for tool in self.that_do("search")))
        return list({found.address: found for answer in reversed(answers) for found in reversed(answer)}.values())[::-1]

    async def search_with(self, name: str, question: str, language: str, *, seconds: float) -> list[Found]:
        """What one tool finds. A failure is a `SourceFetchError`, whose `says` is for a person."""
        tool = self._get(name)
        job = tool.search
        if job is None:
            raise SourceFetchError(f"the research tool {name} does not search", says="does not search")
        asked: dict[str, Any] = {**job.more, job.question: question}
        if job.language is not None:
            asked[job.language] = language.split("-")[0].lower()
        found = _results(await self._call(tool, job, asked, optional=job.language, seconds=seconds), job.address)
        if found is None:
            raise SourceFetchError(f"the research tool {name} gave no list of results", says=_CANNOT_BE_READ)
        results = [_found(name, job, one) for one in found]
        return [one for one in results if one is not None][:_MOST_RESULTS]

    async def fetch(self, address: str) -> Fetched | None:
        """A page's text from the first tool that gives one; None when none does, or when the page may not be read."""
        tools = self.that_do("fetch")
        if not tools or not await self._pages.may_ask_for(address):
            return None
        for tool in tools:
            if (job := tool.fetch) is None:
                continue
            try:
                answer = await self._call(tool, job, {**job.more, job.address: address}, seconds=_FETCH_SECONDS)
            except SourceFetchError as failed:
                _pass_over(tool.name, failed)
                continue
            if text := _page_text(answer, job):
                return Fetched(tool.name, text)
        return None

    async def check(self, tool: ResearchTool) -> dict[str, str]:
        """For each job, whether the server has the tool for it. It reads the server's list and calls nothing."""

        async def look(client: Client) -> dict[str, str]:
            offered = await _offered(client)
            said = {}
            for does, (job, asks) in zip(tool.does, _jobs(tool), strict=True):
                problem = _problem(offered, job.tool, asks)
                if problem is None:
                    said[does] = f"works with its tool {job.tool}"
                else:
                    said[does] = f"its tool {job.tool} {problem}" if job.tool in offered else f"it {problem}"
            return said

        return await self._with(tool, look, _CHECK_SECONDS)

    def _on(self) -> Sequence[ResearchTool]:
        try:
            return self._kept.on()
        except RuntimeError as fault:
            logger.warning("no research tool is asked, because what was chosen cannot be read: %s", type(fault).__name__)
            return ()

    def _get(self, name: str) -> ResearchTool:
        tool = next((tool for tool in self._on() if tool.name == name), None)
        if tool is None:
            raise SourceFetchError(f"the research tool {name} is not on", says="is not on any more")
        return tool

    async def _call(
        self, tool: ResearchTool, job: SearchJob | FetchJob, asked: dict[str, Any], *, optional: str | None = None, seconds: float
    ) -> object:
        """What the tool for a job answers. This is the only place that calls one."""
        try:
            may = self._kept.take(tool.name)
        except RuntimeError as fault:
            raise _failure(tool, "could not be asked, because its calls of today cannot be read", type(fault).__name__) from None
        if not may:
            raise _failure(tool, f"had its {tool.most_a_day} calls for today, and goes on tomorrow")

        async def call(client: Client) -> object:
            offered = await _offered(client)
            needed = [one for one in asked if one != optional]
            if (problem := _problem(offered, job.tool, needed)) is not None:
                return _failure(tool, problem if job.tool not in offered else f"cannot be asked: its tool {job.tool} {problem}")
            takes = _arguments(offered[job.tool])
            given = {name: value for name, value in asked.items() if name != optional or name in (takes or {})}
            if isinstance(job, FetchJob) and (takes or {}).get(job.address) == "array":
                given[job.address] = [given[job.address]]
            result = await client.call_tool(job.tool, given)
            return _failure(tool, "answered with an error") if result.is_error else _data(result)

        answer = await self._with(tool, call, seconds)
        if isinstance(answer, SourceFetchError):
            raise answer
        return answer

    async def _with[T](self, tool: ResearchTool, work: Callable[[Client], Awaitable[T]], seconds: float) -> T:
        """Connect, do the work, and close, all within the time. Raises only a `SourceFetchError`."""
        statuses: list[int] = []
        try:
            # Not asyncio's own: this one also ends what a slow server does while the connection is closed.
            with anyio.fail_after(seconds):
                if not await self._is_where_it_may_be(tool.url):
                    raise PermissionError
                async with _connected(tool, self._kept.key_of(tool.name), statuses, seconds) as client:
                    return await work(client)
        except TimeoutError:
            raise _failure(tool, "did not answer in time", passes=True) from None
        except PermissionError:
            raise _failure(tool, "leads to a private network, so it was not asked") from None
        except Exception as fault:
            # Nothing of it is told but its kind, and nothing is chained to it.
            kind = _kind(fault)
        if {401, 403} & set(statuses):
            raise _failure(tool, "did not accept the key", kind)
        if 402 in statuses:
            raise _failure(tool, "wants to be paid first", kind)
        raise _failure(tool, "could not be reached, or is no MCP server", kind, passes=True)

    async def _is_where_it_may_be(self, url: str) -> bool:
        if address_problem(url) is not None:
            return False
        host = urlsplit(url).hostname or ""
        return host in LOOPBACK or all(map(is_public, await self._resolve(host)))


class ToolSearchConnector:
    """One tool's search as a source beside the feeds, for one question."""

    def __init__(self, tools: ResearchTools, name: str, question: str, language: str) -> None:
        self._tools = tools
        self._question = question
        self._language = language
        self.name = name
        self.source_id = f"tool-{name}"

    async def fetch(self, request: SourceFetchRequest) -> list[FetchedSource]:
        found = await self._tools.search_with(self.name, self._question, self._language, seconds=request.timeout_seconds)
        fetched_at = datetime.now(UTC)
        return [_source(request, one, fetched_at) for one in found]


class ReaderWithTools:
    """Reads a page as the project's own reader does, and asks a tool only for one that shows nothing without a browser."""

    def __init__(self, pages: ArticleReader, tools: ResearchTools) -> None:
        self._pages = pages
        self._tools = tools

    async def read(self, address: str, *, title: str, feed_text: str) -> Article:
        article = await self._pages.read(address, title=title, feed_text=feed_text)
        target = publisher_address(address)
        if article.state != "not_read" or article.reason not in _MENDABLE or target is None:
            return article
        fetched = None
        with anyio.move_on_after(_ALL_FETCH_SECONDS):
            fetched = await self._tools.fetch(target)
        if fetched is None:
            return article
        # Away from the event loop: a big page takes a second or more.
        return await asyncio.to_thread(_told, target, title, fetched)


def _told(address: str, title: str, fetched: Fetched) -> Article:
    return told_article(address, title=title, text=plain_words(fetched.text), read_by=fetched.tool)


# --- The server of a tool --------------------------------------------------------------------------------------------


@asynccontextmanager
async def _connected(tool: ResearchTool, key: str | None, statuses: list[int], seconds: float) -> AsyncIterator[Client]:
    """`statuses` gets the HTTP status of every answer, which the package does not tell."""
    # Only here, so that nothing of it is loaded where no tool is on. httpx2 is what the package itself asks with.
    import httpx2
    from mcp import Client
    from mcp.client.sse import sse_client
    from mcp.client.streamable_http import streamable_http_client

    async def note(response: httpx2.Response) -> None:
        statuses.append(response.status_code)

    def web(
        headers: dict[str, str] | None = None, timeout: httpx2.Timeout | None = None, auth: httpx2.Auth | None = None
    ) -> httpx2.AsyncClient:
        shown = {"Authorization": f"Bearer {key}"} if key else {}
        # No proxy and no .netrc from the environment: the key goes to this server only.
        return httpx2.AsyncClient(headers={**(headers or {}), **shown}, timeout=seconds, trust_env=False, event_hooks={"response": [note]})

    if tool.transport == "sse":
        # The older way in, whose servers know only the older greeting.
        async with Client(sse_client(tool.url, httpx_client_factory=web), mode="legacy") as client:
            yield client
        return
    async with web() as http, Client(streamable_http_client(tool.url, http_client=http)) as client:
        yield client


async def _offered(client: Client) -> dict[str, Tool]:
    offered: dict[str, Tool] = {}
    cursor = None
    while True:
        page = await client.list_tools(cursor=cursor)
        offered |= {tool.name: tool for tool in page.tools}
        cursor = page.next_cursor
        if not cursor:
            return offered


def _jobs(tool: ResearchTool) -> list[tuple[SearchJob | FetchJob, list[str]]]:
    """Each job, with the arguments that its tool has to take."""
    jobs: list[tuple[SearchJob | FetchJob, list[str]]] = []
    if tool.search is not None:
        jobs.append((tool.search, [tool.search.question, *tool.search.more]))
    if tool.fetch is not None:
        jobs.append((tool.fetch, [tool.fetch.address, *tool.fetch.more]))
    return jobs


def _problem(offered: dict[str, Tool], name: str, asks: Sequence[str]) -> str | None:
    """Why a job cannot be done, as the end of a sentence that begins with who cannot do it."""
    if name not in offered:
        return f"has no tool {name}. It has: {_listed(offered)}"
    takes = _arguments(offered[name])
    missing = [one for one in asks if takes is not None and one not in takes]
    return f"takes no {', '.join(missing)}. It takes: {_listed(takes or ())}" if missing else None


def _arguments(tool: Tool) -> dict[str, object] | None:
    """The arguments that a tool takes, each with its kind; None when the server does not say."""
    takes = tool.input_schema.get("properties")
    if not isinstance(takes, dict):
        return None
    return {str(name): about.get("type") if isinstance(about, dict) else None for name, about in takes.items()}


def _listed(names: Any) -> str:
    """Names from outside, made fit to show: letters, figures and few marks only."""
    known = sorted({re.sub(r"[^\w./-]", "", str(name))[:60] for name in names} - {""})
    more = [f"and {len(known) - _MOST_NAMES} more"] if len(known) > _MOST_NAMES else []
    return ", ".join([*known[:_MOST_NAMES], *more]) or "none"


def _failure(tool: ResearchTool, says: str, kind: str = "", *, passes: bool = False) -> SourceFetchError:
    text = f"the research tool {tool.name} {says}{f' ({kind})' if kind else ''}"
    return SourceOutOfReach(text, says=says) if passes else SourceFetchError(text, says=says)


def _kind(fault: BaseException) -> str:
    while isinstance(fault, BaseExceptionGroup):
        fault = fault.exceptions[0]
    return type(fault).__name__


def _pass_over(name: str, failed: SourceFetchError) -> None:
    logger.warning("research tool %s was passed over: %s", name, failed)


# --- What a tool answers ---------------------------------------------------------------------------------------------


def _data(result: CallToolResult) -> object:
    """The answer as data where it is some, else as its text."""
    data: object = result.structured_content
    if isinstance(data, dict) and list(data) == ["result"]:
        data = data["result"]  # how servers wrap an answer that is no object
    if data is not None:
        return _parsed(data) if isinstance(data, str) else data
    texts = [part.text for part in result.content if part.type == "text"]
    parsed = [_parsed(text) for text in texts]
    if len(parsed) == 1:
        return parsed[0]
    # Some servers send each result of a list as a part of its own.
    return parsed if parsed and all(isinstance(one, dict) for one in parsed) else "\n\n".join(texts)


def _parsed(text: str) -> object:
    if text.lstrip()[:1] not in ("{", "["):
        return text
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return text


def _results(data: object, marks: Sequence[str]) -> list[dict[str, Any]] | None:
    """The list of results in an answer, at most a few steps deep; None when there is none. `marks` are the names of
    which a result has one, by which an answer that is a single result is known."""
    for _ in range(4):
        if isinstance(data, list):
            return [one for one in data if isinstance(one, dict)]
        if not isinstance(data, dict):
            return None
        inner = next((data[name] for name in _LISTS if isinstance(data.get(name), dict | list)), None)
        data = [data] if inner is None and _first(data, marks) else inner
    return None


def _first(one: dict[str, Any], names: Sequence[str]) -> str:
    return next((value.strip() for name in names if isinstance(value := one.get(name), str) and value.strip()), "")


def _found(tool: str, job: SearchJob, one: dict[str, Any]) -> Found | None:
    address, title = _first(one, job.address), _first(one, job.title)
    if not title or len(address) > _LONGEST_ADDRESS or not re.match(r"https?://[^/\s]", address, re.IGNORECASE):
        return None
    return Found(tool, address, title[:_LONGEST_TITLE], _first(one, job.text)[:_LONGEST_SUMMARY], _date(_first(one, job.date)))


def _date(date: str) -> datetime | None:
    now = datetime.now(UTC)
    if (found := believable_date(date, now)) is not None:
        return found
    try:
        return believable_date(parsedate_to_datetime(date).isoformat(), now)
    except (TypeError, ValueError):
        return None


def _page_text(data: object, job: FetchJob) -> str:
    """The text of a page in an answer; empty when it holds none."""
    if isinstance(data, str):
        return data.strip()
    if isinstance(data, dict) and data.get("success") is not False and (text := _first(data, job.text)):
        return text
    pages = _results(data, job.text) or []
    return _first(pages[0], job.text) if pages else ""


def _source(request: SourceFetchRequest, found: Found, fetched_at: datetime) -> FetchedSource:
    content = {"title": found.title, "summary": found.text or None}
    raw = json.dumps(content | {"url": found.address}, ensure_ascii=False).encode("utf-8", "replace")
    return FetchedSource(
        source_id=request.source_id,
        source_version=request.source_version,
        source_type="research_tool",
        resource_identity=found.address,
        canonical_url=found.address,
        raw_identity=found.address,
        raw_hash=sha256(raw).hexdigest(),
        fetched_at=fetched_at,
        published_at=found.published_at,
        title=found.title,
        content=content,
        raw_payload=raw,
        features={},
        rate_limit={},
        trust_level="untrusted_external",
        provenance={"connector": "research_tool", "request_url": request.url},
    )


# Tools give a page as Markdown. A claim is quoted from the text, so its marks must not stand in it. No pattern here
# looks further than the next bracket or star, so no text can make it slow.
_MARKS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"!\[[^\[\]]*\]\((?:[^()]|\([^()]*\))*\)"), ""),
    (re.compile(r"\[([^\[\]]*)\]\((?:[^()]|\([^()]*\))*\)"), r"\1"),
    # A heading, a point of a list and a quoted line are each a paragraph of their own.
    (re.compile(r"^[ \t]{0,8}#{1,6}[ \t]+(.*)$", re.MULTILINE), r"\n\1\n"),
    (re.compile(r"^[ \t]{0,8}[-*+][ \t]+", re.MULTILINE), "\n"),
    (re.compile(r"^[ \t]{0,8}>[ \t]?", re.MULTILINE), ""),
    (re.compile(r"\*\*|__(?=\w)|(?<=\w)__(?!\w)|(?<=[.!?])__"), ""),
    (re.compile(r"(?<![\w*])\*(?=[^\s*])([^*\n]*)\*(?![\w*])"), r"\1"),
    (re.compile(r"\\([\\`*_{}\[\]()#+.!-])"), r"\1"),
)


def plain_words(marked: str) -> str:
    """The words of a text in Markdown, without its marks."""
    for pattern, instead in _MARKS:
        marked = pattern.sub(instead, marked)
    return marked
