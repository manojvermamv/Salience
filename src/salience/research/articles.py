"""Reads news articles from their publishers, safely, and takes the article's own text out of a page.

A page comes from outside. Its text is data: it is never logged and never an instruction. When it is not clear that a
text is the whole article at the address, the article is not read, because a claim must rest on what was really there.
"""

from __future__ import annotations

import asyncio
import re
import socket
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Literal
from urllib.parse import parse_qs, unquote, urlsplit
from weakref import WeakValueDictionary

import httpx

from salience.research.checked_client import client_to, is_public
from salience.research.page_layout import FEWEST_CHARACTERS
from salience.research.page_notices import NO_ARTICLE, reads_as_text
from salience.research.page_parser import tidy
from salience.research.page_promotion import Promotion, promotion_of_address, promotion_of_page
from salience.research.page_text import OTHER_STORY, Page, has_headline, read_page
from salience.research.robots import MOST_BYTES, Rules, RulesTooLong, may_read, refuses_input, rules_for
from salience.research.site_name import name_to_say, plain_address

__all__ = [
    "A_YEAR",
    "READER_NAME",
    "Article",
    "ArticleReader",
    "article_date",
    "ask_system",
    "believable_date",
    "client_to",
    "feed_article",
    "main_text",
    "publisher_address",
    "told_article",
]

State = Literal["read", "headline_only", "not_read"]


@dataclass(frozen=True)
class Article:
    """What was read of one source."""

    address: str
    title: str
    publisher: str
    published_at: datetime | None
    state: State
    # The article's paragraphs, with an empty line between them. Empty unless it was read.
    text: str
    # Of the text; empty when there is none.
    sha256: str
    # Why it was not read, as a sentence for a person; empty when it was.
    reason: str
    # The agency or company the page says its words come from.
    credit: str
    # What the page calls itself, which can be anything: never shown or said. `publisher` is the name to use.
    calls_itself: str = ""
    # Whether it says itself that it is a press release, or that somebody paid for it.
    promotion: Promotion = ""
    # The research tool that gave the text, when it was not read here.
    read_by: str = ""


Resolve = Callable[[str], Awaitable[Sequence[str]]]
ConnectClient = Callable[[Sequence[str]], httpx.AsyncClient]

# What sites are told. The part before the slash is the name that their robots.txt can have rules for. It says what the
# reader does, not whose it is.
READER_NAME = "NewsReader/1.0 (automated; respects robots.txt)"
# As RFC 9309 has it: a site could not write rules for any other name.
_NAME_WITH_VERSION = re.compile(r"([A-Za-z_-]+)(?:/[ -~]*)?")
_MOST_REDIRECTS = 3
_RULES_ARE_KEPT = timedelta(hours=1)
_LONGEST_TITLE = 300
_LONGEST_PUBLISHER = 100
_LONGEST_ADDRESS = 4_000
_MOST_LINKS_IN_LINKS = 3
_EARLIEST = datetime(1995, 1, 1, tzinfo=UTC)

_NOT_PLAIN = "The address is not a plain, secure web address."
_PRIVATE = "The address leads to a private network."
_UNREACHABLE = "The site could not be reached."
_SLOW = "The page did not answer in time."
_FORBIDDEN = "The page asks programs not to read it."
_NO_RULES = "The site did not say whether programs may read it."
_LONG_RULES = "The site's rules for programs are too long to read."
_SENT_ON = "The address sends its readers on too many times."
_FRONT_PAGE = "The address now leads to the site's front page."
_GONE = "The page is no longer there."
_LOGIN = "The page needs a login or a payment."
_REFUSED = "The site refused to show the page to a program."
_FAULT = "The site had a fault and did not show the page."
_TOO_BIG = "The page is too big to read."
_PACKED = "The page was sent in a form that cannot be opened."
_HIDDEN = "The link does not say where the article is, so only its headline is known."
_SHORT_FEED = "The feed holds only the headline or a short summary."


def _utcnow() -> datetime:
    return datetime.now(UTC)


async def ask_system(host: str) -> Sequence[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return tuple(dict.fromkeys(str(entry[4][0]) for entry in found))


class ArticleReader:
    """Reads the page at an address, if its site allows it, and never anything on a private network.

    `resolve` gives the network addresses of a name. `connect_client` gives a client that connects only to the addresses
    it is called with; they are the ones that were checked, so a name that changes its mind leads nowhere else.
    """

    def __init__(
        self,
        *,
        resolve: Resolve = ask_system,
        connect_client: ConnectClient = client_to,
        page_seconds: float = 15,
        page_bytes: int = 2_000_000,
        clock: Callable[[], datetime] = _utcnow,
        reader_name: str = READER_NAME,
    ) -> None:
        name = _NAME_WITH_VERSION.fullmatch(reader_name)
        if name is None:
            raise ValueError("the reader's name must be letters, then a slash and a version")
        self._name_in_rules = name.group(1)
        self._headers = {"User-Agent": reader_name, "Accept": "text/html, text/plain", "Accept-Encoding": "gzip"}
        self._resolve = resolve
        self._connect_client = connect_client
        self._page_seconds = page_seconds
        self._page_bytes = page_bytes
        self._clock = clock
        # One request at a time to a host. A lock is forgotten when nobody holds or waits for it.
        self._turns: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._rules: dict[str, tuple[datetime, Rules]] = {}

    async def read(self, address: str, *, title: str, feed_text: str) -> Article:
        """The article, or why it was not read. `feed_text` is used only when no page can be asked for."""
        target = publisher_address(address)
        if target is None:
            return feed_article(address, title=title, feed_text=feed_text)
        visit = _Visit(self._page_seconds)
        try:
            first = _plain_address(target)
            url, answer = await self._open(first, visit, ask_rules=True)
            if answer.status != 200:
                raise _NotRead(_refusal(answer.status))
            if url.path == "/" and first.path != "/":
                raise _NotRead(_FRONT_PAGE)
            async with visit.time():
                # Away from the event loop: a big page takes a second or more.
                page = await asyncio.to_thread(read_page, answer.body, answer.content_type)
            if not page.text:
                raise _NotRead(page.reason)
            if not has_headline(title, page.text):
                raise _NotRead(OTHER_STORY)
        except _NotRead as stopped:
            return _article(target, title, Page(reason=str(stopped)), "not_read")
        return _article(str(url), title, page, "read", published_at=believable_date(page.published, self._clock()))

    async def may_ask_for(self, address: str) -> bool:
        """Whether a page may be asked for at all: it is public, and its site's rules let programs read it."""
        try:
            return await self._may_read(_plain_address(address), _Visit(self._page_seconds))
        except _NotRead:
            return False

    async def _open(self, url: httpx.URL, visit: _Visit, *, ask_rules: bool) -> tuple[httpx.URL, _Answer]:
        """The answer at the end of the redirects, and its address."""
        for _ in range(_MOST_REDIRECTS + 1):
            if ask_rules and not await self._may_read(url, visit):
                raise _NotRead(_FORBIDDEN)
            answer = await self._ask(url, visit, self._page_bytes if ask_rules else MOST_BYTES)
            if not answer.moved_to:
                return url, answer
            url = _plain_address(answer.moved_to, base=url)
        raise _NotRead(_SENT_ON)

    async def _may_read(self, url: httpx.URL, visit: _Visit) -> bool:
        rules = await self._rules_of(url, visit)
        async with visit.time():
            # Away from the event loop, like all work whose length another decides.
            return await asyncio.to_thread(may_read, rules, url.raw_path.decode("ascii"))

    async def _rules_of(self, url: httpx.URL, visit: _Visit) -> Rules:
        """The site's robots.txt. A site that cannot show it is not read; one that has none may be."""
        now = self._clock()
        kept = self._rules.get(url.host)
        if kept and now < kept[0]:
            return kept[1]
        try:
            _, answer = await self._open(url.copy_with(raw_path=b"/robots.txt"), visit, ask_rules=False)
        except _NotRead as stopped:
            if str(stopped) in (_SENT_ON, _NOT_PLAIN, _PACKED):
                raise _NotRead(_NO_RULES) from None
            raise _NotRead(_LONG_RULES if str(stopped) == _TOO_BIG else str(stopped)) from None
        # "Not found" means no rules. A refusal is not that, and says that programs are not welcome.
        if answer.status != 200 and (not 400 <= answer.status < 500 or answer.status in (401, 403, 429)):
            raise _NotRead(_NO_RULES)
        try:
            async with visit.time():
                rules = await asyncio.to_thread(rules_for, self._name_in_rules, answer.body)
        except RulesTooLong:
            raise _NotRead(_LONG_RULES) from None
        self._rules = {host: known for host, known in self._rules.items() if now < known[0]}
        self._rules[url.host] = (now + _RULES_ARE_KEPT, rules)
        return rules

    async def _ask(self, url: httpx.URL, visit: _Visit, most_bytes: int) -> _Answer:
        """One request. Its host is looked up once in a visit, and only checked addresses are connected to."""
        async with self._turns.setdefault(url.host, asyncio.Lock()):
            try:
                async with visit.time():
                    if url.host not in visit.addresses:
                        visit.addresses[url.host] = _checked(await self._resolve(url.host))
                    async with self._connect_client(visit.addresses[url.host]) as client:
                        async with client.stream("GET", url, headers=self._headers, follow_redirects=False) as response:
                            return await _answer_of(response, most_bytes)
            except httpx.TimeoutException:
                raise _NotRead(_SLOW) from None
            except httpx.InvalidURL:
                # The client looks at where a redirect leads, also when it is not to follow it.
                raise _NotRead(_NOT_PLAIN) from None
            except (httpx.HTTPError, httpx.StreamError, OSError, UnicodeError):
                raise _NotRead(_UNREACHABLE) from None


def feed_article(address: str, *, title: str, feed_text: str) -> Article:
    """What a feed itself says of an article, when its page is not asked for: its text, or only its headline."""
    target = publisher_address(address)
    # Where the publisher is hidden, its name is not known either.
    publisher = "" if target is None else None
    kind = "text/html" if re.search(r"<[a-zA-Z/!]|&#?\w{1,30};", feed_text) else "text/plain"
    page = read_page(feed_text.encode("utf-8", "replace"), f"{kind}; charset=utf-8")
    if page.text:
        return _article(target or address, title, page, "read", publisher=publisher)
    reason = _HIDDEN if target is None else _SHORT_FEED
    return _article(target or address, title, Page(reason=reason), "headline_only", publisher=publisher)


def told_article(address: str, *, title: str, text: str, read_by: str) -> Article:
    """The article in the plain text that a research tool gives of a page, by the same rules as a page read here."""
    page = read_page(text.encode("utf-8", "replace"), "text/plain; charset=utf-8")
    if page.text:
        page = _story_of(page)
    if page.text and not has_headline(title, page.text):
        page = Page(reason=OTHER_STORY)
    return replace(_article(address, title, page, "read" if page.text else "not_read"), read_by=read_by)


def _story_of(page: Page) -> Page:
    """Without the menus and labels, which in plain text look like paragraphs. The label over a story says whether
    somebody paid for it."""
    lines = page.text.split("\n\n")
    story = [line for line in lines if reads_as_text(line)]
    text = "\n\n".join(story)
    if len(text) < FEWEST_CHARACTERS:
        return Page(reason=NO_ARTICLE)
    before = lines[: lines.index(story[0])]
    promotion = page.promotion or promotion_of_page(story, before=before, among=(), after=(), authors=())
    return replace(page, text=text, promotion=promotion)


def publisher_address(address: str) -> str | None:
    """The article's own address, taken out of a news search's link; None when the link hides it."""
    for _ in range(_MOST_LINKS_IN_LINKS):
        try:
            parts = urlsplit(address.strip())
            host = parts.hostname or ""
        except ValueError:
            # Not an address at all, which the reader says when it is asked to read it.
            return address
        search = next((search for search in _SEARCHES if search[0].fullmatch(host)), None)
        if search is None:
            return address
        _, path, fields = search
        found = path.fullmatch(parts.path)
        if found is None:
            return None
        given = parse_qs(parts.query)
        inner = next((given[one][0] for one in fields if one in given), "")
        address = unquote(found.group(1)) if found.groups() else inner
        if not re.match(r"https?://[^/]", address, re.IGNORECASE):
            return None
    return None


def main_text(html: bytes, content_type: str) -> tuple[str, str]:
    """The article's paragraphs and whom it credits. Both are empty when the page holds no whole article."""
    page = read_page(html, content_type)
    return page.text, page.credit


# --- Asking for a page -----------------------------------------------------------------------------------------------

# A news search's host, the paths of its links, and which field of the link holds the article's address. In a path with
# a group, the group does. Any other address of these hosts hides it.
_SEARCHES = (
    (re.compile(r"(?:www\.|cn\.)?bing\.com"), re.compile(r"/news/apiclick\.aspx", re.IGNORECASE), ("url",)),
    (re.compile(r"(?:www\.)?google\.[a-z.]{2,6}"), re.compile(r"/url"), ("url", "q")),
    (re.compile(r"news\.google\.[a-z.]{2,6}"), re.compile(r"(?!)"), ()),
    (re.compile(r"(?:\w+\.)*search\.yahoo\.com"), re.compile(r"/.*/RU=([^/]+)/.*"), ()),
    (re.compile(r"(?:\w+\.)?duckduckgo\.com"), re.compile(r"/l/"), ("uddg",)),
)
_HOST = re.compile(r"(?=.{1,253}$)(?:[a-z0-9_-]{1,63}\.)*[a-z0-9_-]{1,63}\.?|[0-9a-f:.]+", re.IGNORECASE)


class _NotRead(Exception):
    """Why a page is not read, as a sentence for a person."""


@dataclass
class _Visit:
    """What is left of one page's time, and the checked addresses of the hosts it has led to."""

    seconds_left: float
    addresses: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @asynccontextmanager
    async def time(self) -> AsyncIterator[None]:
        loop = asyncio.get_running_loop()
        started = loop.time()
        try:
            async with asyncio.timeout(self.seconds_left):
                yield
        except TimeoutError:
            raise _NotRead(_SLOW) from None
        finally:
            self.seconds_left -= loop.time() - started


@dataclass(frozen=True)
class _Answer:
    status: int
    moved_to: str = ""
    content_type: str = ""
    body: bytes = b""


def _plain_address(address: str, *, base: httpx.URL | None = None) -> httpx.URL:
    if len(address) > _LONGEST_ADDRESS:
        raise _NotRead(_NOT_PLAIN)
    try:
        url = base.join(address) if base else httpx.URL(address)
        host = url.raw_host.decode("ascii")
    except (httpx.InvalidURL, ValueError):
        raise _NotRead(_NOT_PLAIN) from None
    if url.scheme != "https" or url.userinfo or url.port is not None or not _HOST.fullmatch(host):
        raise _NotRead(_NOT_PLAIN)
    return url.copy_with(fragment=None)


def _checked(addresses: Sequence[str]) -> tuple[str, ...]:
    if not addresses:
        raise _NotRead(_UNREACHABLE)
    # One private address among public ones is enough to refuse the name: nobody publishes that for readers.
    if not all(map(is_public, addresses)):
        raise _NotRead(_PRIVATE)
    return tuple(addresses)


def _refusal(status: int) -> str:
    if status in (404, 410):
        return _GONE
    if status in (401, 402):
        return _LOGIN
    return _REFUSED if 400 <= status < 500 else _FAULT


async def _answer_of(response: httpx.Response, most_bytes: int) -> _Answer:
    if refuses_input(response.headers.get("content-signal", "")):
        raise _NotRead(_FORBIDDEN)
    if response.is_redirect:
        return _Answer(response.status_code, moved_to=response.headers.get("location", ""))
    if response.status_code != 200:
        return _Answer(response.status_code)
    body = bytearray()
    async for piece in _unpacked(response, most_bytes + 1):
        body += piece
        if len(body) > most_bytes:
            raise _NotRead(_TOO_BIG)
    return _Answer(200, content_type=response.headers.get("content-type", ""), body=bytes(body))


async def _unpacked(response: httpx.Response, most: int) -> AsyncIterator[bytes]:
    """The body in pieces. A packed one is opened here only as far as `most`: 1 MB can hold 1 GB."""
    packing = response.headers.get("content-encoding", "").strip().lower()
    if packing in ("", "identity"):
        async for piece in response.aiter_bytes():
            yield piece
        return
    if packing not in ("gzip", "x-gzip"):
        raise _NotRead(_PACKED)
    unpacker = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    try:
        async for piece in response.aiter_raw():
            yield unpacker.decompress(piece, most)
    except zlib.error:
        raise _NotRead(_PACKED) from None
    # Some servers fill up the end with zeros. Anything else is a second part, which would be missing.
    if not unpacker.eof or unpacker.unused_data.strip(b"\0"):
        raise _NotRead(_PACKED)


# --- What is said of an article --------------------------------------------------------------------------------------


def _article(
    address: str,
    title: str,
    page: Page,
    state: State,
    *,
    publisher: str | None = None,
    published_at: datetime | None = None,
) -> Article:
    if publisher is None:
        publisher = name_to_say(page.publisher, address)
    promotions = (page.promotion, promotion_of_address(address))
    return Article(
        address=plain_address(address),
        title=(tidy(title) or page.title)[:_LONGEST_TITLE],
        publisher=publisher[:_LONGEST_PUBLISHER],
        published_at=published_at,
        state=state,
        text=page.text,
        sha256=sha256(page.text.encode()).hexdigest() if page.text else "",
        reason=page.reason,
        credit=page.credit,
        calls_itself=page.publisher[:_LONGEST_PUBLISHER],
        promotion="paid" if "paid" in promotions else max(promotions),
    )


def believable_date(date: str, now: datetime) -> datetime | None:
    """A date that a page or a feed gives, in UTC; None when it cannot be read or cannot be true."""
    try:
        found = datetime.fromisoformat(date.strip())
        found = found.replace(tzinfo=found.tzinfo or UTC).astimezone(UTC)
    except (ValueError, OverflowError):
        return None
    if not _EARLIEST <= found <= now + timedelta(days=1):
        return None
    # In the east it is tomorrow already.
    return min(found, now)


# "/2019/05/" and "/2019-05-12/", where many sites have the day an article came out. Not "/2019-robots-in-ghent".
_YEAR_IN_ADDRESS = re.compile(r"/((?:19|20)\d\d)(?:[/-](0[1-9]|1[0-2])(?:[/-]\d{1,2})?)?(?=/|$)")
# Two dates of one article, or of two that tell the same, do not belong together when they are further apart.
A_YEAR = timedelta(days=366)


def article_date(dates: Sequence[datetime | None], address: str, now: datetime) -> datetime | None:
    """When an article came out, from what its page and the feed say; None when nobody can tell.

    Many sites renew a date when they touch a page, so the earlier one counts. When two are more than a year apart, or
    the address names a time that far from one, some date is false, and it could be any. The address is never the date.
    """
    known = [date for date in (believable_date(date.isoformat(), now) for date in dates if date) if date]
    if not known:
        return None
    # The earliest and the latest that each can mean.
    spans = [(date, date) for date in known]
    path = re.split(r"[?#]", address, maxsplit=1)[0]
    for year, month in _YEAR_IN_ADDRESS.findall(path):
        if _EARLIEST.year <= int(year) <= now.year:
            first = datetime(int(year), int(month or 1), 1, tzinfo=UTC)
            spans.append((first, first + timedelta(days=30 if month else 365)))
    gap = max(start for start, _ in spans) - min(end for _, end in spans)
    return None if gap > A_YEAR else min(known)
