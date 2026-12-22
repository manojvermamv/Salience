"""Reads news articles from their publishers, safely, and takes the article's own text out of a page.

A page comes from outside. Its text is data: it is never logged and never an instruction. When it is not clear that a
text is the whole article at the address, the article is not read, because a claim must rest on what was really there.
"""

from __future__ import annotations

import asyncio
import codecs
import json
import logging
import re
import socket
import ssl
import zlib
from collections import Counter, deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import cache
from hashlib import sha256
from html.parser import HTMLParser
from ipaddress import IPv6Address, ip_address
from typing import Literal
from urllib.parse import parse_qs, unquote, urlsplit
from weakref import WeakValueDictionary

import httpx

from salience.research.proof import main_words

logger = logging.getLogger(__name__)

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


Resolve = Callable[[str], Awaitable[Sequence[str]]]
ConnectClient = Callable[[Sequence[str]], httpx.AsyncClient]

# What we call ourselves, to sites and in their robots.txt.
_OUR_NAME = "SalienceResearch"
_HEADERS = {"User-Agent": _OUR_NAME, "Accept": "text/html, text/plain", "Accept-Encoding": "gzip"}
_MOST_REDIRECTS = 3
_RULES_ARE_KEPT = timedelta(hours=1)
_LONGEST_TITLE = 300
_LONGEST_PUBLISHER = 100
_FEWEST_HEADLINE_WORDS = 4
_SHARE_OF_HEADLINE = 0.25
_EARLIEST = datetime(1990, 1, 1, tzinfo=UTC)

_NOT_PLAIN = "The address is not a plain, secure web address."
_PRIVATE = "The address leads to a private network."
_UNREACHABLE = "The site could not be reached."
_SLOW = "The page did not answer in time."
_FORBIDDEN = "The page asks programs not to read it."
_NO_RULES = "The site did not say whether programs may read it."
_SENT_ON = "The address sends its readers on too many times."
_FRONT_PAGE = "The address now leads to the site's front page."
_GONE = "The page is no longer there."
_LOGIN = "The page needs a login or a payment."
_REFUSED = "The site refused to show the page to a program."
_FAULT = "The site had a fault and did not show the page."
_TOO_BIG = "The page is too big to read."
_PACKED = "The page was sent in a form that cannot be opened."
_OTHER_STORY = "The page that opened is not the article with this headline."
_HIDDEN = "The link does not say where the article is, so only its headline is known."
_SHORT_FEED = "The feed holds only the headline or a short summary."


def _utcnow() -> datetime:
    return datetime.now(UTC)


async def _ask_system(host: str) -> Sequence[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return tuple(dict.fromkeys(str(entry[4][0]) for entry in found))


def client_to(addresses: Sequence[str], *, verify: ssl.SSLContext | None = None) -> httpx.AsyncClient:
    """A client that connects to these network addresses whatever the name in the web address is.

    The certificate must still be for that name. No proxy from the environment is used: it would look the name up again.
    """
    transport = _GivenAddresses(addresses, verify or _trusted())
    return httpx.AsyncClient(transport=transport, trust_env=False, timeout=httpx.Timeout(15, connect=4))


class ArticleReader:
    """Reads the page at an address, if its site allows it, and never anything on a private network.

    `resolve` gives the network addresses of a name. `connect_client` gives a client that connects only to the addresses
    it is called with; they are the ones that were checked, so a name that changes its mind leads nowhere else.
    """

    def __init__(
        self,
        *,
        resolve: Resolve = _ask_system,
        connect_client: ConnectClient = client_to,
        page_seconds: float = 15,
        page_bytes: int = 2_000_000,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._resolve = resolve
        self._connect_client = connect_client
        self._page_seconds = page_seconds
        self._page_bytes = page_bytes
        self._clock = clock
        # One request at a time to a host. A lock is forgotten when nobody holds or waits for it.
        self._turns: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._rules: dict[str, tuple[datetime, _Rules]] = {}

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
                page = await asyncio.to_thread(_read_page_safely, answer.body, answer.content_type)
            if not page.text:
                raise _NotRead(page.reason)
            if not _has_headline(title, page):
                raise _NotRead(_OTHER_STORY)
        except _NotRead as stopped:
            return _article(target, title, _Page(reason=str(stopped)), "not_read")
        return _article(str(url), title, page, "read", published_at=_believable(page.published, self._clock()))

    async def _open(self, url: httpx.URL, visit: _Visit, *, ask_rules: bool) -> tuple[httpx.URL, _Answer]:
        """The answer at the end of the redirects, and its address."""
        for _ in range(_MOST_REDIRECTS + 1):
            if ask_rules and not _may_read(await self._rules_of(url, visit), url):
                raise _NotRead(_FORBIDDEN)
            answer = await self._ask(url, visit)
            if not answer.moved_to:
                return url, answer
            url = _plain_address(answer.moved_to, base=url)
        raise _NotRead(_SENT_ON)

    async def _rules_of(self, url: httpx.URL, visit: _Visit) -> _Rules:
        """The site's robots.txt. A site that cannot show it is not read; one that has none may be."""
        now = self._clock()
        kept = self._rules.get(url.host)
        if kept and now < kept[0]:
            return kept[1]
        try:
            _, answer = await self._open(url.copy_with(raw_path=b"/robots.txt"), visit, ask_rules=False)
        except _NotRead as stopped:
            if str(stopped) in (_SENT_ON, _NOT_PLAIN, _PACKED, _TOO_BIG):
                raise _NotRead(_NO_RULES) from None
            raise
        # "Not found" means no rules. A refusal is not that, and says that programs are not welcome.
        if answer.status != 200 and (not 400 <= answer.status < 500 or answer.status in (401, 403, 429)):
            raise _NotRead(_NO_RULES)
        rules = _rules_for_us(answer.body.decode("utf-8", "replace")) if answer.status == 200 else ()
        self._rules = {host: known for host, known in self._rules.items() if now < known[0]}
        self._rules[url.host] = (now + _RULES_ARE_KEPT, rules)
        return rules

    async def _ask(self, url: httpx.URL, visit: _Visit) -> _Answer:
        """One request. Its host is looked up once in a visit, and only checked addresses are connected to."""
        async with self._turns.setdefault(url.host, asyncio.Lock()):
            try:
                async with visit.time():
                    if url.host not in visit.addresses:
                        visit.addresses[url.host] = _checked(await self._resolve(url.host))
                    async with self._connect_client(visit.addresses[url.host]) as client:
                        async with client.stream("GET", url, headers=_HEADERS, follow_redirects=False) as response:
                            return await self._answer(response)
            except httpx.TimeoutException:
                raise _NotRead(_SLOW) from None
            except (httpx.HTTPError, httpx.StreamError, OSError, UnicodeError):
                raise _NotRead(_UNREACHABLE) from None

    async def _answer(self, response: httpx.Response) -> _Answer:
        if response.is_redirect:
            return _Answer(response.status_code, moved_to=response.headers.get("location", ""))
        if response.status_code != 200:
            return _Answer(response.status_code)
        body = bytearray()
        async for piece in _unpacked(response, self._page_bytes + 1):
            body += piece
            if len(body) > self._page_bytes:
                raise _NotRead(_TOO_BIG)
        return _Answer(200, content_type=response.headers.get("content-type", ""), body=bytes(body))


def feed_article(address: str, *, title: str, feed_text: str) -> Article:
    """What a feed itself says of an article, when its page is not asked for: its text, or only its headline."""
    target = publisher_address(address)
    # Where the publisher is hidden, its name is not known either.
    publisher = "" if target is None else None
    kind = "text/html" if re.search(r"<[a-zA-Z/!]|&#?\w{1,30};", feed_text) else "text/plain"
    page = _read_page_safely(feed_text.encode("utf-8", "replace"), f"{kind}; charset=utf-8")
    if page.text:
        return _article(target or address, title, page, "read", publisher=publisher)
    reason = _HIDDEN if target is None else _SHORT_FEED
    return _article(target or address, title, _Page(reason=reason), "headline_only", publisher=publisher)


def publisher_address(address: str) -> str | None:
    """The article's own address, taken out of a news search's link; None when the link hides it."""
    try:
        parts = urlsplit(address.strip())
        host = parts.hostname or ""
    except ValueError:
        # Not an address at all, which the reader says when it is asked to read it.
        return address
    for name, path, fields in _SEARCHES:
        if name.fullmatch(host):
            break
    else:
        return address
    found = path.fullmatch(parts.path)
    if found is None:
        return None
    given = parse_qs(parts.query)
    inner = unquote(found.group(1)) if found.groups() else next((given[one][0] for one in fields if one in given), "")
    return publisher_address(inner) if re.match(r"https?://[^/]", inner, re.IGNORECASE) else None


def main_text(html: bytes, content_type: str) -> tuple[str, str]:
    """The article's paragraphs and whom it credits. Both are empty when the page holds no whole article."""
    page = _read_page_safely(html, content_type)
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


class _GivenAddresses(httpx.AsyncBaseTransport):
    """Connects to the given addresses, tried in turn, instead of looking the name up."""

    def __init__(self, addresses: Sequence[str], verify: ssl.SSLContext) -> None:
        self._addresses = addresses
        # No connection is used twice. The transport knows them by network address only, so another name at the same
        # address would get one whose certificate was checked for the first name.
        limits = httpx.Limits(max_keepalive_connections=0)
        self._transport = httpx.AsyncHTTPTransport(verify=verify, trust_env=False, limits=limits)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        name = request.url.raw_host.decode("ascii")
        failed: httpx.TransportError = httpx.ConnectError("there is no address to connect to")
        for address in self._addresses:
            to_address = httpx.Request(
                request.method,
                request.url.copy_with(host=address),
                # The Host header in here is the real name's.
                headers=request.headers,
                stream=request.stream,
                # For the server to choose its certificate by, and for us to check it by.
                extensions={**request.extensions, "sni_hostname": name},
            )
            try:
                return await self._transport.handle_async_request(to_address)
            except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                failed = error
        raise failed

    async def aclose(self) -> None:
        await self._transport.aclose()


@cache
def _trusted() -> ssl.SSLContext:
    return httpx.create_ssl_context(trust_env=False)


def _plain_address(address: str, *, base: httpx.URL | None = None) -> httpx.URL:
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
    if not all(map(_is_public, addresses)):
        raise _NotRead(_PRIVATE)
    return tuple(addresses)


def _is_public(address: str) -> bool:
    try:
        ip = ip_address(address)
    except ValueError:
        return False
    # Python also calls some addresses global that no web site has: groups of receivers, old local ones, and those of
    # IPv6 that carry an IPv4 address, which can be a private one.
    if isinstance(ip, IPv6Address) and (ip.ipv4_mapped is not None or ip.is_site_local):
        return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def _refusal(status: int) -> str:
    if status in (404, 410):
        return _GONE
    if status in (401, 402):
        return _LOGIN
    return _REFUSED if 400 <= status < 500 else _FAULT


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
    if not unpacker.eof:
        raise _NotRead(_PACKED)


# --- A site's rules for programs (robots.txt, RFC 9309) --------------------------------------------------------------

# Each rule as whether it allows, and its pattern. The library's own reader of these files knows no stars and takes the
# first rule that fits, not the longest, so it would read pages that a site has closed.
_Rules = tuple[tuple[bool, str], ...]


def _rules_for_us(text: str) -> _Rules:
    # Rules for others are not kept: a file of many names and many rules would grow without end.
    rules: dict[str, list[tuple[bool, str]]] = {}
    names: set[str] = set()
    names_are_complete = False
    for line in text.removeprefix("\ufeff").splitlines():
        key, _, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if names_are_complete:
                names, names_are_complete = set(), False
            name = value.split("/", 1)[0].strip().lower()
            if name in (_OUR_NAME.lower(), "*"):
                names.add(name)
                rules.setdefault(name, [])
        elif key in ("allow", "disallow"):
            names_are_complete = True
            for name in names if value else ():
                rules[name].append((key == "allow", value))
    return tuple(rules.get(_OUR_NAME.lower(), rules.get("*", [])))


def _may_read(rules: _Rules, url: httpx.URL) -> bool:
    path = unquote(url.raw_path.decode("ascii"))
    # The longest pattern counts, and "allow" when two are as long.
    fitting = [(len(pattern), allows) for allows, pattern in rules if _fits(pattern, path)]
    return max(fitting)[1] if fitting else True


def _fits(pattern: str, path: str) -> bool:
    """Whether the path begins as the pattern says. A star stands for anything, a dollar sign for the end."""
    to_the_end = pattern.endswith("$")
    first, *others = (unquote(part) for part in pattern.removesuffix("$").split("*"))
    if not path.startswith(first):
        return False
    at = len(first)
    if not others:
        return at == len(path) or not to_the_end
    last = others.pop() if to_the_end else ""
    for part in others:
        found = path.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return path.endswith(last) and len(path) - len(last) >= at


# --- What is said of an article --------------------------------------------------------------------------------------


def _article(
    address: str,
    title: str,
    page: _Page,
    state: State,
    *,
    publisher: str | None = None,
    published_at: datetime | None = None,
) -> Article:
    if publisher is None:
        # Some pages give an address as their name.
        named = "" if "://" in page.publisher else page.publisher
        publisher = named or _host(address).removeprefix("www.")
    return Article(
        address=address,
        title=(_tidy(title) or page.title)[:_LONGEST_TITLE],
        publisher=publisher[:_LONGEST_PUBLISHER],
        published_at=published_at,
        state=state,
        text=page.text,
        sha256=sha256(page.text.encode()).hexdigest() if page.text else "",
        reason=page.reason,
        credit=page.credit,
    )


def _host(address: str) -> str:
    try:
        return urlsplit(address).hostname or ""
    except ValueError:
        return ""


def _has_headline(title: str, page: _Page) -> bool:
    """Whether the page is about what its headline says. Pages that ask for something first come instead of the article,
    and in many languages; none of them speaks of the story."""
    wanted = main_words(title)
    found = wanted & main_words(f"{page.title} {page.text}")
    return len(wanted) < _FEWEST_HEADLINE_WORDS or len(found) >= len(wanted) * _SHARE_OF_HEADLINE


def _believable(date: str, now: datetime) -> datetime | None:
    try:
        found = datetime.fromisoformat(date.strip())
        found = found.replace(tzinfo=found.tzinfo or UTC).astimezone(UTC)
    except (ValueError, OverflowError):
        return None
    return found if _EARLIEST <= found <= now + timedelta(days=1) else None


# --- The article in a page -------------------------------------------------------------------------------------------

_FEWEST_CHARACTERS = 400
_MOST_CHARACTERS = 200_000
# A notice such as "subscribe to continue" is on many pages that show the whole article. Below this length the text
# beside it is taken for the first lines only.
_SURELY_WHOLE = 1500
# A list of other stories has a heading for every few lines.
_FEWEST_CHARACTERS_A_HEADING = 250
_FEW_HEADINGS = 3
# Stands for a letter that could not be read.
_BROKEN = "\ufffd"

_NO_ARTICLE = "No article text was found on the page."
_TOO_LONG = "The page is too long to be one article."
_PAID = "The page shows the whole article only to subscribers."
_BLOCKED = "The page asked for a check that only a person can pass."
_NOTICE_ONLY = "The page showed a notice about cookies or privacy instead of the article."
_UNKNOWN_LETTERS = "The page's text could not be read, because its character set is not clear."
_WRONG_KIND = "The address does not lead to a page of text."


@dataclass(frozen=True)
class _Page:
    # The article's text, or empty with the reason why there is none.
    text: str = ""
    reason: str = ""
    credit: str = ""
    # What the page says about itself; empty when it says nothing.
    title: str = ""
    publisher: str = ""
    published: str = ""


def _read_page_safely(body: bytes, content_type: str) -> _Page:
    """As `_read_page`, but a page that is built to break it is one page not read, not the end of the run."""
    try:
        return _read_page(body, content_type)
    except Exception as fault:
        # The kind only: a fault's own words can hold the page's text.
        logger.warning("a page could not be taken apart: %s", type(fault).__name__)
        return _Page(reason=_NO_ARTICLE)


def _read_page(body: bytes, content_type: str) -> _Page:
    kind = content_type.split(";", 1)[0].strip().lower()
    if kind not in ("text/html", "application/xhtml+xml", "text/plain"):
        return _Page(reason=_WRONG_KIND)
    source = _decoded(body, content_type, is_html=kind != "text/plain")
    if source is None:
        return _Page(reason=_UNKNOWN_LETTERS)
    if kind == "text/plain":
        blocks = [_Block(_tidy(part), 0, 0) for part in re.split(r"\n[^\S\n]*\n", source.replace("\r\n", "\n"))]
        shown = [block for block in blocks if block.text]
        paragraphs = [block for block in shown if not _is_notice(block) and _BROKEN not in block.text]
        text, reason = _whole_text(paragraphs, [block for block in shown if _is_notice(block)], shown)
        return _Page(text=text, reason=reason, credit=_credit(paragraphs, shown, ()) if text else "")
    parser = _PageParser()
    try:
        parser.feed(source)
        parser.close()
    except AssertionError:
        # How the parser of the standard library says that it does not understand a declaration.
        return _Page(reason=_NO_ARTICLE)
    return _article_of(parser)


@dataclass(slots=True)
class _Element:
    tag: str
    parent: int
    # The nearest element, itself included, that starts a new line on the page.
    block: int
    # Not shown to a person at all.
    unseen: bool
    # Inside a link.
    link: bool
    # Its class or id says that it is something else than the article: "surely", "maybe" or "no".
    aside: Literal["no", "maybe", "surely"] = "no"
    is_body: bool = False


@dataclass(slots=True)
class _Block:
    """One run of text on the page, up to the next line."""

    text: str
    element: int
    link_characters: int


_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_INLINE = frozenset(
    "a abbr acronym b bdi bdo big button cite code data del dfn em font i ins kbd label mark output q s samp small span "
    "strike strong sub sup time tt u var".split()
)
_UNSEEN = frozenset(
    "audio canvas del iframe math noembed noframes noscript object option s script select strike style svg template "
    "textarea video".split()
)
_BESIDE = frozenset("aside dialog figcaption footer header menu nav".split())
# A <figure> with one of these is a picture with its caption. Without, it can be a part of the text.
_PICTURES = frozenset("canvas iframe img picture svg table video".split())
_HEADINGS = frozenset("h1 h2 h3 h4 h5 h6".split())
# An unclosed one of these ends where the next one begins, unless a new list or table has begun.
_ENDS_AT_NEXT = {
    "li": ({"li"}, {"ul", "ol", "menu"}),
    "dt": ({"dt", "dd"}, {"dl"}),
    "dd": ({"dt", "dd"}, {"dl"}),
    "td": ({"td", "th"}, {"tr", "table"}),
    "th": ({"td", "th"}, {"tr", "table"}),
    "tr": ({"tr"}, {"table"}),
}
_FURTHEST_SEARCH = 50

_HIDDEN_NAMES = re.compile(r"\b(?:sr-only|visually-?hidden|screen-reader(?:-text|-only)?)\b", re.IGNORECASE)
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)
_SURELY_ASIDE = frozenset("comment comments disqus cookie cookies consent gdpr newsletter newsletters".split())
_MAYBE_ASIDE = frozenset(
    "ad ads advert advertisement advertising adslot sponsor sponsored promo promos promotion related recommended "
    "recommendations recirc recirculation outbrain taboola trending popular share sharing social sidebar breadcrumb "
    "breadcrumbs menu nav navigation navbar footer caption credit credits byline modal popup overlay banner toolbar "
    "subscribe subscription subscriptions signup tweet twitter instagram copyright".split()
)

_LINE_BREAK = "\x1f"
_RAISED = str.maketrans("0123456789+-−–", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁻")
# Never shown: control characters, soft hyphen, zero-width space, word joiner, byte order mark, half characters, those
# that turn the direction of what follows, and tags, which can hide a whole message.
_NOT_SHOWN = re.compile(
    "[\x00-\x08\x0e-\x1f\x7f\x80-\x84\x86-\x9f\u00ad\u200b\u2060\ufeff\ud800-\udfff"
    "\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]"
)


class _PageParser(HTMLParser):
    """Collects a page's runs of text and where each stands. It forgives what browsers forgive."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements = [_Element("html", 0, 0, False, False)]
        self.blocks: list[_Block] = []
        self.named: list[tuple[str, str]] = []
        self.data: list[str] = []
        self.title = ""
        self._open = [0]
        self._open_tags: Counter[str] = Counter()
        self._text: list[str] = []
        self._link_characters = 0
        self._data_script: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in reversed(attrs)}
        if tag == "br":
            self._text.append(_LINE_BREAK)
        elif tag == "meta":
            name = attributes.get("property") or attributes.get("name") or attributes.get("itemprop") or ""
            self.named.append((name.lower(), attributes.get("content", "")))
        if tag == "hr":
            self._end_block()
        if tag in _PICTURES and self._open_tags["figure"]:
            self._mark_picture()
        if tag in _VOID:
            return
        # Elements of a page's own making are inline unless its style says otherwise.
        inline = tag in _INLINE or "-" in tag
        if not inline:
            self._end_block()
            if self._open_tags["p"]:
                self._close("p")
        if tag == "a" and self._open_tags["a"]:
            self._close_inline("a")
        if tag in _ENDS_AT_NEXT:
            self._close_previous(*_ENDS_AT_NEXT[tag])
        self._add(tag, attributes, inline=inline)
        if tag == "script" and "ld+json" in attributes.get("type", "").lower():
            self._data_script = []
        elif tag == "q":
            self.handle_data("“")
        elif tag == "time" and "datepublished" in attributes.get("itemprop", "").lower():
            # Any other time can be today's, or another story's.
            self.named.append(("datepublished", attributes.get("datetime", "")))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # In HTML "<div/>" is an opening tag.
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        inline = tag in _INLINE or "-" in tag
        if not inline:
            self._end_block()
        if tag == "script" and self._data_script is not None:
            self.data.append("".join(self._data_script))
            self._data_script = None
        if not self._open_tags[tag]:
            return
        if tag == "q":
            self.handle_data("”")
        if inline:
            self._close_inline(tag)
        else:
            self._close(tag)

    def handle_data(self, data: str) -> None:
        if self._data_script is not None:
            self._data_script.append(data)
            return
        element = self.elements[self._open[-1]]
        if element.unseen:
            return
        if element.tag == "title":
            self.title += data
            return
        text = _NOT_SHOWN.sub("", data)
        if self._open_tags["sup"]:
            if element.link:
                # The number of a footnote.
                return
            # "5 m2" and "10 to the 6th" must not become other numbers.
            is_number = any(map(str.isdigit, text)) and all(ord(sign) in _RAISED for sign in text.strip())
            text = text.translate(_RAISED) if is_number else "™" if text.strip() == "TM" else text
        self._text.append(text)
        if element.link:
            self._link_characters += len(text.strip())

    def close(self) -> None:
        super().close()
        self._end_block()

    def _add(self, tag: str, attributes: dict[str, str], *, inline: bool) -> None:
        number = len(self.elements)
        parent = self.elements[self._open[-1]]
        element = _Element(
            tag=tag,
            parent=self._open[-1],
            block=parent.block if inline else number,
            unseen=parent.unseen or (tag in _UNSEEN) or _is_hidden(attributes),
            link=parent.link or (tag == "a" and "href" in attributes),
            is_body="articlebody" in attributes.get("itemprop", "").lower(),
        )
        in_a_sentence = inline and (tag in _INLINE or self._open_tags["p"] > 0)
        # A word of a sentence is never left out for its class: the sentence would say something else.
        if not in_a_sentence and tag not in ("html", "body", "main"):
            element.aside = _is_aside(tag, attributes)
        if (tag == "button" and not self._open_tags["p"]) or (tag == "dialog" and "open" not in attributes):
            element.unseen = True
        self.elements.append(element)
        self._open.append(number)
        self._open_tags[tag] += 1

    def _pop(self) -> str:
        tag = self.elements[self._open.pop()].tag
        self._open_tags[tag] -= 1
        return tag

    def _close(self, tag: str) -> None:
        while self._pop() != tag:
            pass

    def _close_inline(self, tag: str) -> None:
        """Closes the element unless a line of the page has begun inside it."""
        for depth, number in enumerate(reversed(self._open[-_FURTHEST_SEARCH:])):
            element = self.elements[number]
            if element.tag == tag:
                for _ in range(depth + 1):
                    self._pop()
                return
            if element.block == number:
                return

    def _close_previous(self, same: set[str], limits: set[str]) -> None:
        for depth, number in enumerate(reversed(self._open[-_FURTHEST_SEARCH:])):
            tag = self.elements[number].tag
            if tag in limits:
                return
            if tag in same:
                for _ in range(depth + 1):
                    self._pop()
                return

    def _mark_picture(self) -> None:
        for number in reversed(self._open[-_FURTHEST_SEARCH:]):
            if self.elements[number].tag == "figure":
                self.elements[number].aside = "surely"
                return

    def _end_block(self) -> None:
        if not self._text:
            return
        whole = "".join(self._text)
        parts = [_tidy(part) for part in re.split(rf"{_LINE_BREAK}\s*{_LINE_BREAK}", whole)]
        element = self.elements[self._open[-1]].block
        # Links are counted for the whole run. Its parts share them by their length.
        length = max(1, sum(map(len, parts)))
        for part in parts:
            if part:
                self.blocks.append(_Block(part, element, round(self._link_characters * len(part) / length)))
        self._text = []
        self._link_characters = 0


def _tidy(text: str) -> str:
    """The text with one plain space for every kind and number of spaces, and without what a page does not show."""
    return " ".join(_NOT_SHOWN.sub("", text.replace(_LINE_BREAK, " ")).split())


def _is_hidden(attributes: dict[str, str]) -> bool:
    return (
        "hidden" in attributes
        or attributes.get("aria-hidden", "").lower() == "true"
        or _HIDDEN_STYLE.search(attributes.get("style", "")) is not None
        or _HIDDEN_NAMES.search(attributes.get("class", "")) is not None
    )


def _is_aside(tag: str, attributes: dict[str, str]) -> Literal["no", "maybe", "surely"]:
    names = f"{attributes.get('class', '')} {attributes.get('id', '')}"[:1000]
    words = {word.lower() for word in re.findall(r"[A-Z]?[a-z]+|[A-Z]+", names)}
    if tag == "article":
        # Its class often lists the story's own subjects.
        return "surely" if words & {"comment", "comments"} else "no"
    if words & _SURELY_ASIDE:
        return "surely"
    return "maybe" if words & _MAYBE_ASIDE or tag == "form" else "no"


_STOP = r"[.!?…。！？؟।۔]"
_ENDS_WITH_STOP = re.compile(_STOP + r"[\"'”’»“)\]]*$")
_ENDS_OPEN = re.compile(r"(?::|…|\.\.)$")
_LONG_ENOUGH = 100
_MOST_WORDS_IN_A_LABEL = 4


def _reads_as_text(text: str) -> bool:
    """Whether a line is made of sentences. A label, a menu, a name or a headline is not."""
    if _ENDS_OPEN.search(text):
        # "He said on Monday:", but not "Read also:" or "Loading comments...".
        return len(text.split()) > _MOST_WORDS_IN_A_LABEL
    if _ENDS_WITH_STOP.search(text):
        return True
    # Something may follow the last full stop. Some languages have none; they have no small letters either.
    has_sentence = re.search(_STOP + r"\s", text) or not any(map(str.islower, text))
    return len(text) >= _LONG_ENOUGH and bool(has_sentence)


class _Layout:
    """Which parts of a page hold how much text, and which of them are not the article."""

    def __init__(self, parser: _PageParser) -> None:
        self.elements = parser.elements
        self.blocks = parser.blocks
        articles = sum(element.tag == "article" for element in self.elements)
        # The innermost <article> of each element, or 0. A single one may hold only the beginning of the story.
        self.home = [0] * len(self.elements)
        beside = [False] * len(self.elements)
        for number, element in enumerate(self.elements[1:], start=1):
            beside[number] = beside[element.parent] or element.tag in _BESIDE
            is_home = element.tag == "article" and articles > 1
            self.home[number] = number if is_home else self.home[element.parent]
        paragraphs = [block for block in self.blocks if not beside[block.element] and self._is_paragraph(block)]
        self.notices = [block for block in paragraphs if _is_notice(block)]
        self.paragraphs = [block for block in paragraphs if not _is_notice(block)]
        self.length = self._lengths()
        self.dropped = self._dropped(beside)
        self.notices = [block for block in self.notices if not self.dropped[block.element]]
        self.paragraphs = [block for block in self.paragraphs if not self.dropped[block.element]]
        self.length = self._lengths()

    def _is_paragraph(self, block: _Block) -> bool:
        if self.elements[block.element].tag in _HEADINGS or block.link_characters * 2 > len(block.text):
            return False
        return _reads_as_text(block.text)

    def _lengths(self) -> list[int]:
        """The characters of paragraphs inside each element."""
        length = [0] * len(self.elements)
        for block in self.paragraphs:
            length[block.element] += len(block.text)
        # An element always comes after the one it is in.
        for number in range(len(self.elements) - 1, 0, -1):
            length[self.elements[number].parent] += length[number]
        return length

    def _dropped(self, beside: list[bool]) -> list[bool]:
        """Elements that are not the article by their name, unless what they hold says otherwise."""
        own = self._own_length()
        holds_story = [False] * len(self.elements)
        for number in range(len(self.elements) - 1, 0, -1):
            element = self.elements[number]
            holds_story[number] |= element.aside == "no" and (
                element.tag in ("h1", "main")
                or element.is_body
                or (element.tag == "article" and (own[number] or self.length[number]) >= _FEWEST_CHARACTERS)
            )
            holds_story[element.parent] |= holds_story[number]
        dropped = list(beside)
        for number, element in enumerate(self.elements[1:], start=1):
            is_aside = element.aside == "surely" or (
                # "Share" or "banner" around most of a story's text is around the story.
                element.aside == "maybe" and self.length[number] * 2 <= own[self.home[number]]
            )
            is_story = holds_story[number] and self.length[number] >= _FEWEST_CHARACTERS
            dropped[number] |= dropped[element.parent] or (is_aside and not is_story)
        return dropped

    def _own_length(self) -> Counter[int]:
        """The characters of each <article> without the ones inside it."""
        own: Counter[int] = Counter()
        for block in self.paragraphs:
            own[self.home[block.element]] += len(block.text)
        return own

    def story(self) -> int | None:
        """The element that holds the article, or None."""
        for number, element in enumerate(self.elements):
            if element.is_body and self.length[number] >= _FEWEST_CHARACTERS:
                return number
        own = self._own_length()
        for number in sorted(own):
            # The first: some pages go on with other stories.
            if number and own[number] >= _FEWEST_CHARACTERS:
                return number
        start = 0
        for number, element in enumerate(self.elements):
            is_story = element.tag == "article" and not self.home[number] and self.length[number] * 2 > self.length[0]
            if is_story and self.length[number] >= _FEWEST_CHARACTERS:
                return number
            if element.tag == "main" and not start and self.length[number] >= _FEWEST_CHARACTERS:
                start = number
        return self._smallest_with_most(start)

    def _smallest_with_most(self, start: int) -> int | None:
        """The smallest element that has most of the text, going down from `start`.

        It stops at one that has paragraphs of its own beside its parts: they are often how the story begins.
        """
        if self.length[start] < _FEWEST_CHARACTERS:
            return None
        beside_parts = [0] * len(self.elements)
        for block in self.paragraphs:
            beside_parts[block.element] += len(block.text)
            beside_parts[self._around(block.element)] += len(block.text)
        found = start
        # An element always comes after the one it is in, so one pass goes all the way down.
        for number in range(start + 1, len(self.elements)):
            if beside_parts[found] >= _LONG_ENOUGH:
                break
            is_part = self.elements[number].block == number and self._around(number) == found
            if is_part and self.length[number] * 3 > self.length[found] * 2:
                found = number
        return found

    def _around(self, number: int) -> int:
        """The nearest element around this one that starts a new line."""
        return self.elements[self.elements[number].parent].block

    def of_story(self, story: int, blocks: Sequence[_Block]) -> list[_Block]:
        """The blocks that belong to the story. One that is there twice, for small and large screens, is taken once."""
        inside = self._inside(story)
        found: dict[str, _Block] = {}
        for block in blocks:
            if inside[block.element] and _BROKEN not in block.text and not _source_line(block.text):
                found.setdefault(block.text, block)
        return list(found.values())

    def headings_in(self, story: int) -> int:
        """How many headings the story has; a few are never counted, as they say nothing."""
        inside = self._inside(story)
        headings = sum(
            inside[block.element] and not self.dropped[block.element] and self.elements[block.element].tag in _HEADINGS
            for block in self.blocks
        )
        return headings if headings > _FEW_HEADINGS else 0

    def _inside(self, story: int) -> list[bool]:
        """Which elements belong to the story, without other stories inside it."""
        inside = [False] * len(self.elements)
        inside[story] = True
        for number in range(story + 1, len(self.elements)):
            inside[number] = inside[self.elements[number].parent]
        return [is_in and self.home[number] == self.home[story] for number, is_in in enumerate(inside)]


def _article_of(parser: _PageParser) -> _Page:
    named = dict(reversed(parser.named))
    facts = _Facts(parser.data)
    about = _Page(
        title=_tidy(named.get("og:title", "") or parser.title),
        publisher=_tidy(named.get("og:site_name", "") or facts.publisher),
        published=named.get("article:published_time", "")
        or facts.published
        or named.get("datepublished", ""),
    )
    layout = _Layout(parser)
    # Menus often offer a login on pages that are free.
    in_menu = _within(parser.elements, {"nav", "header", "footer"})
    shown = [block for block in parser.blocks if not in_menu[block.element]]
    story = layout.story()
    if story is None:
        return replace(about, reason=_why_nothing(shown))
    paragraphs = layout.of_story(story, layout.paragraphs)
    text, reason = _whole_text(paragraphs, layout.of_story(story, layout.notices), shown)
    if text and facts.is_paid:
        text, reason = "", _PAID
    if text and len(text) < layout.headings_in(story) * _FEWEST_CHARACTERS_A_HEADING:
        text, reason = "", _NO_ARTICLE
    if not text:
        return replace(about, reason=reason)
    # The name under a picture is the photographer's agency, not the text's.
    in_picture = _within(parser.elements, {"figure", "figcaption"})
    own = {id(block) for block in paragraphs}
    lines = [block for block in parser.blocks if id(block) in own or not in_picture[block.element]]
    authors = (*facts.authors, _tidy(named.get("author", "")))
    return replace(about, text=text, credit=_credit(paragraphs, lines, authors))


def _within(elements: Sequence[_Element], tags: set[str]) -> list[bool]:
    """Which elements are one of the tags or inside one."""
    within: list[bool] = []
    for element in elements:
        within.append(element.tag in tags or (bool(within) and within[element.parent]))
    return within


# --- What is not the article -----------------------------------------------------------------------------------------

# English, like most of what follows: in other languages a notice is only known by its class or its length.
_NOTICE = re.compile(
    r"\b(?:cookies?|consent|legitimate interest|privacy (?:policy|settings|notice|cent(?:er|re)|choices)|personal data|"
    r"accept all|reject all|newsletters?|sign up for|(?:in|to) your inbox|subscri(?:be|ption|bers?)|"
    r"terms of (?:use|service)|ad ?blocker|javascript|all rights reserved)\b",
    re.IGNORECASE,
)
_SPEAKS_TO_THE_READER = re.compile(
    r"\b(?:you|your)\b|\bwe (?:and our|use|value|may)\b|\ball rights reserved\b", re.IGNORECASE
)
_QUOTED = re.compile(r"“[^“”]*”|\"[^\"]*\"")
_WALL = re.compile(
    r"\b(?:subscribe|sign[ -]?(?:in|up)|log[ -]?in|register|create (?:an?|your) (?:free )?account|"
    r"become an? (?:member|subscriber))\b.{0,40}\b(?:to|and) (?:continue|keep|read|finish|unlock|access|view)\b"
    r"|\bto (?:continue|keep) reading\b"
    r"|\b(?:for|to) (?:our |paid |premium )*(?:subscribers|members) only\b|\b(?:subscribers?|members?)[ -]only\b"
    r"|\b(?:only|exclusively?) (?:for|to|available to) (?:our |paid |premium )*(?:subscribers|members)\b"
    r"|\b(?:reached|used|hit) (?:your|the|all) .{0,30}\b(?:limit|free articles?)\b"
    r"|\bfree articles? (?:left|remaining)\b|\balready an? (?:subscriber|member)\b",
    re.IGNORECASE,
)
_BLOCK = re.compile(
    r"\b(?:verify|confirm|make sure|check)(?: that)? you(?: are|['’]re) (?:an? |not an? )?(?:human|robot|bot)\b"
    r"|\bnot a robot\b|\byou were a bot\b|\bunusual (?:traffic|activity) from\b|\bchecking your browser\b"
    r"|\baccess(?: to this page)?(?: has been| is)? denied\b"
    r"|\brequired part of this (?:site|page) could(?: not|n['’]t) load\b"
    r"|\benable (?:javascript|cookies)\b|\b(?:cookies|javascript)(?: and \w+)? (?:is|are|to be) (?:enabled|disabled)\b",
    re.IGNORECASE,
)
# These words can also be the story's own, so they count only outside it.
_OFFER = re.compile(r"\b(?:full|quick|unlimited|instant) access\b", re.IGNORECASE)
_LONGEST_NOTICE = 300


def _is_notice(block: _Block) -> bool:
    # Someone quoted in a story also says "you" and "we".
    said = _QUOTED.sub("", block.text)
    return _NOTICE.search(block.text) is not None and _SPEAKS_TO_THE_READER.search(said) is not None


def _whole_text(paragraphs: Sequence[_Block], notices: Sequence[_Block], shown: Sequence[_Block]) -> tuple[str, str]:
    """The paragraphs as one text, or nothing and the reason when they are not a whole article."""
    text = "\n\n".join(block.text for block in paragraphs)
    if len(text) > _MOST_CHARACTERS:
        return "", _TOO_LONG
    # Not every line of a notice looks like one.
    if len(text) < max(_FEWEST_CHARACTERS, sum(len(block.text) for block in notices)):
        return "", _why_nothing(shown)
    if len(text) < _SURELY_WHOLE:
        reason = _why_nothing(shown)
        if reason in (_BLOCKED, _PAID):
            return "", reason
        own = {id(block) for block in paragraphs}
        outside = [block.text for block in shown if id(block) not in own and len(block.text) <= _LONGEST_NOTICE]
        if any(map(_OFFER.search, outside)):
            return "", _PAID
    return text, ""


def _why_nothing(shown: Sequence[_Block]) -> str:
    notices = [block.text for block in shown if len(block.text) <= _LONGEST_NOTICE]
    if any(map(_BLOCK.search, notices)):
        return _BLOCKED
    if any(map(_WALL.search, notices)):
        return _PAID
    texts = [block for block in shown if _reads_as_text(block.text)]
    in_notices = sum(len(block.text) for block in texts if _is_notice(block))
    return _NOTICE_ONLY if in_notices * 2 > sum(len(block.text) for block in texts) else _NO_ARTICLE


# --- Who the words come from -----------------------------------------------------------------------------------------

_AGENCIES = {
    "reuters": "Reuters", "thomson reuters": "Reuters", "ap": "Associated Press", "ap news": "Associated Press",
    "associated press": "Associated Press", "afp": "AFP", "agence france-presse": "AFP", "dpa": "dpa",
    "pa media": "PA Media", "press association": "PA Media", "bloomberg": "Bloomberg", "bloomberg news": "Bloomberg",
    "xinhua": "Xinhua", "ians": "IANS", "ani": "ANI", "pti": "PTI", "press trust of india": "PTI", "upi": "UPI",
    "kyodo": "Kyodo News", "kyodo news": "Kyodo News", "yonhap": "Yonhap", "ansa": "ANSA", "efe": "EFE",
    "canadian press": "The Canadian Press", "prnewswire": "PR Newswire", "pr newswire": "PR Newswire",
    "business wire": "Business Wire", "businesswire": "Business Wire", "globe newswire": "GlobeNewswire",
    "globenewswire": "GlobeNewswire", "accesswire": "ACCESS Newswire", "access newswire": "ACCESS Newswire",
    "newsfile corp.": "Newsfile", "cnw": "CNW", "ein presswire": "EIN Presswire",
}  # fmt: skip
_AGENCY = "|".join(re.escape(name) for name in sorted(_AGENCIES, key=len, reverse=True))
# "TOKYO, Dec. 23, 2026 /PRNewswire/ -- Acme" and "TOKYO (Reuters) - Acme".
_DATELINE = re.compile(rf".{{0,120}}?[/(]\s?({_AGENCY})(?:[-/][^/)]{{1,30}})?\s?[/)]\s*[-–—]", re.IGNORECASE)
_BYLINE = re.compile(rf"(?:(?:by|from|via)\b\W*(?:.{{0,80}}[,/|&]\s*)?)?(?:the )?({_AGENCY})", re.IGNORECASE)
_SOURCE_LINE = re.compile(r"(?:SOURCE:?|[Ss]ource:) (?:[Tt]he )?(\S.{0,80})")
_MOST_WORDS_IN_A_NAME = 8
_LONGEST_BYLINE = 120
_LINES_BEFORE = 12
_LINES_AFTER = 4


def _source_line(text: str) -> str:
    """Who a line such as "SOURCE Acme Corp" names, or nothing."""
    found = _SOURCE_LINE.fullmatch(text)
    return found.group(1) if found and len(found.group(1).split()) <= _MOST_WORDS_IN_A_NAME else ""


def _credit(paragraphs: Sequence[_Block], lines: Sequence[_Block], authors: Sequence[str]) -> str:
    """The company at the end of a release, or else the agency that the page names at its beginning."""
    first, last = lines.index(paragraphs[0]), lines.index(paragraphs[-1])
    for line in reversed(lines[first : last + 1 + _LINES_AFTER]):
        if source := _source_line(line.text):
            return _AGENCIES.get(source.lower(), source)
    for block in paragraphs[:3]:
        if dateline := _DATELINE.match(block.text):
            return _AGENCIES[dateline.group(1).lower()]
    # "AP" alone is also the label of an Indian state.
    before = [line.text for line in lines[max(0, first - _LINES_BEFORE) : first] if line.text != "AP"]
    for text in (*before, *authors):
        if len(text) <= _LONGEST_BYLINE and (byline := _BYLINE.fullmatch(text)):
            return _AGENCIES[byline.group(1).lower()]
    return ""


class _Facts:
    """What the page's own data for programs (JSON-LD) says about its article."""

    def __init__(self, scripts: Sequence[str]) -> None:
        self.publisher = ""
        self.published = ""
        self.authors: tuple[str, ...] = ()
        self.is_paid = False
        for item in _items(scripts):
            kinds = item.get("@type")
            names = kinds if isinstance(kinds, list) else [kinds]
            if not any(isinstance(name, str) and name.endswith(("Article", "BlogPosting")) for name in names):
                continue
            self.publisher = self.publisher or next(iter(_names(item.get("publisher"))), "")
            published = item.get("datePublished")
            self.published = self.published or (published if isinstance(published, str) else "")
            self.authors = self.authors or tuple(_names(item.get("author")))
            self.is_paid |= str(item.get("isAccessibleForFree", True)).strip().lower() == "false"


def _items(scripts: Sequence[str]) -> Iterator[dict[str, object]]:
    for script in scripts:
        try:
            waiting: deque[object] = deque([json.loads(script)])
        except (ValueError, RecursionError):
            continue
        while waiting:
            value = waiting.popleft()
            if isinstance(value, dict):
                yield value
                waiting.append(value.get("@graph"))
                waiting.append(value.get("mainEntity"))
            elif isinstance(value, list):
                waiting.extend(value)


def _names(value: object) -> list[str]:
    values = value if isinstance(value, list) else [value]
    names = [one.get("name") if isinstance(one, dict) else one for one in values]
    return [_tidy(name) for name in names if isinstance(name, str)]


# --- The letters of a page -------------------------------------------------------------------------------------------

_MARKS = (
    (codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF32_LE, "utf-32-le"), (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be"),
)  # fmt: skip
_CHARSET = re.compile(rb"<meta[^>]{0,200}?charset\s*=\s*[\"']?\s*([\w.:-]{1,40})", re.IGNORECASE)
_CHARSET_WITHIN = 4096
# Browsers read these names as the larger set that pages really use.
_LARGER_SETS = {
    "ascii": "cp1252", "iso8859-1": "cp1252", "iso8859-9": "cp1254", "gb2312": "gb18030", "gbk": "gb18030",
    "shift_jis": "cp932", "euc_kr": "cp949", "big5": "big5hkscs",
}  # fmt: skip
# Python also calls things a character set that no page is written in, and some of them are slow.
_LETTER_SETS = tuple("utf-8 utf-16 utf-32 iso cp koi8 mac gb big5 shift_jis euc johab hz tis".split())
# Text of single bytes below 128 in these is also valid UTF-8, but means something else.
_NOT_LIKE_UTF_8 = ("utf-16", "utf-32", "iso2022", "hz")
_CHARACTERS_A_FAULT = 500


def _decoded(body: bytes, content_type: str, *, is_html: bool) -> str | None:
    """The page as text, or None when it is not clear how its letters are written."""
    for mark, name in _MARKS:
        if body.startswith(mark):
            return _nearly_all(body[len(mark) :], name)
    declared = _character_set(content_type, body[:_CHARSET_WITHIN] if is_html else b"")
    if declared.startswith(_NOT_LIKE_UTF_8):
        return _nearly_all(body, declared)
    try:
        # Other sets do not give valid UTF-8 by chance, and servers often name the wrong one.
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return _nearly_all(body, declared or "utf-8")


def _character_set(content_type: str, start: bytes) -> str:
    in_header = re.search(r"charset\s*=\s*[\"']?\s*([\w.:-]+)", content_type, re.IGNORECASE)
    in_page = _CHARSET.search(start)
    names = [in_header.group(1)] if in_header else []
    names += [in_page.group(1).decode("ascii", "ignore")] if in_page else []
    for name in names:
        try:
            known = codecs.lookup(name).name
        except (LookupError, ValueError):
            continue
        if known.startswith(_LETTER_SETS):
            return _LARGER_SETS.get(known, known)
    return ""


def _nearly_all(body: bytes, name: str) -> str | None:
    """The text, if at most a few letters are broken. A paragraph with one is left out later."""
    try:
        text = body.decode(name, "replace")
    except (LookupError, UnicodeError):
        return None
    faults = text.count(_BROKEN)
    return text if faults * _CHARACTERS_A_FAULT <= len(text) else None
