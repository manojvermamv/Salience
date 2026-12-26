"""How the studio's tools talk to services: only to the hosts a tool names, within limits, and politely.

A request goes out over HTTPS, to a host on the tool's own card, at an address that is open to the public. A key is
sent only where the tool puts it, and a request that carries one never follows a redirect. A file appears under its
name only when all of it has arrived.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json as jsonlib
import os
import shutil
import socket
import time
from collections import deque
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from ipaddress import ip_address
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import httpx

from salience.studio.contracts import ToolBroken

# Says what kind of program is asking, and nothing about who runs it. An installation can give its own instead.
IDENTITY = "MediaFinder/1.0 (automated; free-licence media search)"
BUSY_SECONDS = 5.0  # how long to leave a busy service alone that does not say how long

Kind = Literal["not_allowed", "unreachable", "lost", "status", "busy", "too_big", "cut_short", "no_room"]

_REDIRECTS = 3
_TRIES = 3
_CONNECT_SECONDS = 10.0
_STALL_SECONDS = 30.0  # a file that brings nothing new for this long is given up
_PATIENCE_SECONDS = 10.0  # a longer wait than this is for the studio to plan, not for a tool to sit out
_SPARE_ROOM = 200_000_000
_ANSWER_LIMIT = 8_000_000


class WebProblem(ToolBroken):
    """A request that brought nothing usable. `str()` is a sentence for a person.

    `sent` is True when the service may have received the request. What that means for a job is for the tool to say,
    so `may_have_started` stays False here.
    """

    def __init__(
        self,
        sentence: str,
        kind: Kind,
        *,
        status: int | None = None,
        wait_seconds: float | None = None,
        sent: bool = False,
    ) -> None:
        super().__init__(sentence)
        self.kind = kind
        self.status = status
        self.wait_seconds = wait_seconds
        self.sent = sent


@dataclass(frozen=True)
class Answer:
    status: int
    headers: httpx.Headers
    body: bytes

    def json(self) -> Any:
        """The body as JSON, or None when it is not."""
        try:
            return jsonlib.loads(self.body)
        except ValueError:
            return None


class Manners:
    """How hard a source lets programs use it. Share one between hosts and tools that count together.

    It keeps count for this process only. A source that is asked by several processes says so with status 429.
    """

    def __init__(
        self,
        *,
        at_once: int,
        a_minute: int | None = None,
        bytes_a_second: float | None = None,
        slow: float = 1.0,
        rest_after_slow: float = 0.0,
        minute: float = 60.0,
    ) -> None:
        self.at_once = at_once
        self.a_minute = a_minute
        self.bytes_a_second = bytes_a_second
        self.rest_after_slow = rest_after_slow
        self._slow = slow
        self._minute = minute
        self._running = 0
        self._starts: deque[float] = deque()
        self._not_before = 0.0
        self._bytes_due = 0.0  # when all bytes so far would have come at the allowed speed

    @asynccontextmanager
    async def turn(self) -> AsyncIterator[None]:
        """Wait until one more request may be sent, and count it."""
        # Looked at again and again instead of woken by a lock, which would tie it to one event loop.
        while (wait := self._wait()) > 0:
            await asyncio.sleep(wait)
        began = time.monotonic()
        self._running += 1
        self._starts.append(began)
        try:
            yield
        finally:
            self._running -= 1
            now = time.monotonic()
            if now - began > self._slow:
                self._not_before = now + self.rest_after_slow

    def _wait(self) -> float:
        now = time.monotonic()
        while self._starts and self._starts[0] <= now - self._minute:
            self._starts.popleft()
        if self.a_minute is not None and len(self._starts) >= self.a_minute:
            return max(self._starts[0] + self._minute - now, 0.01)
        if self._not_before > now:
            return self._not_before - now
        return 0.02 if self._running >= self.at_once else 0.0

    async def received(self, size: int) -> None:
        """Wait as long as it takes for so many bytes not to have come too fast."""
        if self.bytes_a_second is None:
            return
        now = time.monotonic()
        self._bytes_due = max(self._bytes_due, now) + size / self.bytes_a_second
        await asyncio.sleep(self._bytes_due - now)


class Web:
    """One tool's way out. `service` is the name used in sentences, and `manners` what each host asks for, if anything.

    `test_url` points a tool at a stand-in on this machine. It then talks to nothing else.
    """

    def __init__(
        self,
        service: str,
        hosts: Sequence[str],
        *,
        test_url: str | None = None,
        identity: str = IDENTITY,
        manners: Mapping[str, Manners] | None = None,
    ) -> None:
        self.manners = dict(manners or {})
        self._identity = identity
        self._service = service
        self._hosts = frozenset(hosts)
        self._test_origin = None if test_url is None else _this_machine(test_url)
        self._certificates = httpx.create_ssl_context(trust_env=False)
        self._transports: dict[str, httpx.AsyncHTTPTransport] = {}
        self._rest_until: dict[str, float] = {}

    async def aclose(self) -> None:
        for transport in self._transports.values():
            await transport.aclose()
        self._transports.clear()

    def _transport(self, host: str) -> httpx.AsyncHTTPTransport:
        """The connections to one host. They are made to an address, so hosts that share one address would otherwise
        share a connection too, and only the first host's certificate would ever be checked."""
        if host not in self._transports:
            # Used without httpx's client, which would keep cookies and write addresses to the log.
            self._transports[host] = httpx.AsyncHTTPTransport(
                verify=self._certificates,
                limits=httpx.Limits(max_connections=8, keepalive_expiry=5.0),
                trust_env=False,
            )
        return self._transports[host]

    async def ask(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json: object | None = None,
        content: bytes | None = None,
        limit: int = _ANSWER_LIMIT,
        seconds: float = 30.0,
    ) -> Answer:
        """Send one request, once, and give back whatever answer comes, a refusal or a redirect included."""
        sending = dict(headers or {})
        if json is not None:
            content = jsonlib.dumps(json).encode()
            sending["Content-Type"] = "application/json"
        target = self._address(url, params)
        try:
            async with asyncio.timeout(seconds):
                async with self._open(method, target, sending, content, read_seconds=seconds) as response:
                    return Answer(response.status_code, response.headers, await self._body(response, limit))
        except TimeoutError:
            raise self._lost() from None

    async def read(
        self, url: str, *, params: Mapping[str, str] | None = None, limit: int = _ANSWER_LIMIT, seconds: float = 30.0
    ) -> Answer:
        """Ask a free question that needs no key. It is asked again after a hiccup, and any answer but 200 raises."""
        target = self._address(url, params)
        problem = self._lost()
        for attempt in range(_TRIES):
            try:
                async with self._turn(target), asyncio.timeout(seconds):
                    async with self._follow("GET", target, read_seconds=seconds) as response:
                        self._expect_ok(target, response)
                        return Answer(200, response.headers, await self._body(response, limit))
            except TimeoutError:
                problem = self._lost()
            except WebProblem as found:
                problem = found
            pause = _pause(problem, attempt)
            if pause is None or attempt == _TRIES - 1:
                break
            await asyncio.sleep(pause)
        raise problem

    async def size(self, url: str) -> int | None:
        """How many bytes a file has, without fetching it. None when the service does not say."""
        target = self._address(url)
        async with self._turn(target):
            async with self._follow("HEAD", target, read_seconds=_STALL_SECONDS, packed=False) as response:
                self._expect_ok(target, response)
                return _length(response)

    async def fetch(
        self, url: str, to: Path, *, limit: int, size: int | None = None, seconds: float = 540.0
    ) -> None:
        """Fetch a file of at most `limit` bytes. `to` exists only once all of it is there.

        A server that neither announces a length nor sends the file in marked pieces could stop anywhere, and it would
        look like the end. From such a one only a file of the known `size` is taken.
        """
        target = self._address(url)
        part = to.with_name(f".{to.name}.{uuid4().hex}.part")
        try:
            async with self._turn(target), asyncio.timeout(seconds):
                async with self._follow("GET", target, read_seconds=_STALL_SECONDS, packed=False) as response:
                    self._expect_ok(target, response)
                    length = _length(response)
                    if length is not None and length > limit:
                        raise self._too_big()
                    room_for(to.parent, length or limit)
                    got = await self._save(response, part, limit, self.manners.get(target.host))
                    marked = "chunked" in response.headers.get("Transfer-Encoding", "").lower()
                    if "Content-Length" not in response.headers and not marked and got != size:
                        raise self._cut_short()
            os.replace(part, to)
        except TimeoutError:
            raise self._cut_short() from None
        except OSError as error:
            raise _not_written(error) from None
        finally:
            part.unlink(missing_ok=True)

    @asynccontextmanager
    async def _turn(self, url: httpx.URL) -> AsyncIterator[None]:
        self._let_rest(url)
        manners = self.manners.get(url.host)
        if manners is None:
            yield
            return
        async with manners.turn():
            self._let_rest(url)  # the source may have asked for it while this waited
            yield

    async def _save(self, response: httpx.Response, part: Path, limit: int, manners: Manners | None) -> int:
        size = 0
        with part.open("xb") as file:
            try:
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise self._too_big()
                    file.write(chunk)
                    if manners is not None:
                        await manners.received(len(chunk))
            except (httpx.TransportError, httpx.DecodingError):
                raise self._cut_short() from None
            file.flush()
            # Otherwise a crash right after the rename could leave an empty file under the finished name.
            await asyncio.to_thread(os.fsync, file.fileno())
        return size

    async def _body(self, response: httpx.Response, limit: int) -> bytes:
        body = bytearray()
        try:
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > limit:
                    raise self._too_big()
        except (httpx.TransportError, httpx.DecodingError):
            raise self._lost() from None
        return bytes(body)

    @asynccontextmanager
    async def _follow(
        self, method: str, url: httpx.URL, *, read_seconds: float, packed: bool = True
    ) -> AsyncIterator[httpx.Response]:
        # A file is asked for unpacked, so that its announced length is the length that arrives.
        headers = {"Accept-Encoding": "gzip" if packed else "identity"}
        for _ in range(_REDIRECTS + 1):
            async with self._open(method, url, headers, None, read_seconds=read_seconds) as response:
                if not response.has_redirect_location:
                    yield response
                    return
                url = self._address(response.headers["Location"], base=url)
        raise self._not_allowed()

    @asynccontextmanager
    async def _open(
        self, method: str, url: httpx.URL, headers: Mapping[str, str], content: bytes | None, *, read_seconds: float
    ) -> AsyncIterator[httpx.Response]:
        """Every request of every tool passes here, each step of a redirect too."""
        self._check(url)
        if self._test_origin is None:
            places = await self._public_addresses(url)
        else:
            places = [url.host]
        timeout = {"connect": _CONNECT_SECONDS, "read": read_seconds, "write": _STALL_SECONDS, "pool": read_seconds}
        response: httpx.Response | None = None
        for place in places:
            # The address that was checked is the one that is used. A second look-up could lead elsewhere.
            request = httpx.Request(
                method,
                url.copy_with(host=place),
                headers={
                    "Host": url.netloc.decode("ascii"),
                    "User-Agent": self._identity,
                    "Accept": "*/*",
                    "Accept-Encoding": "gzip",
                    **headers,
                },
                content=content,
                extensions={"timeout": timeout, "sni_hostname": url.host},
            )
            try:
                response = await self._transport(url.host).handle_async_request(request)
                break
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
                continue
            except httpx.TransportError:
                raise self._lost() from None
        if response is None:
            raise WebProblem(f"{self._service} could not be reached.", "unreachable")
        response.request = request
        try:
            yield response
        finally:
            await response.aclose()

    def _address(self, url: str, params: Mapping[str, str] | None = None, base: httpx.URL | None = None) -> httpx.URL:
        try:
            address = httpx.URL(url) if base is None else base.join(url)
            return address.copy_with(params=dict(params)) if params else address
        except (httpx.InvalidURL, ValueError):
            raise self._not_allowed() from None

    def _check(self, url: httpx.URL) -> None:
        if self._test_origin is not None:
            allowed = (url.scheme, url.host, url.port) == self._test_origin
        else:
            allowed = url.scheme == "https" and url.port is None and self._knows(url.host)
        if not allowed or url.userinfo:
            raise self._not_allowed()

    def _knows(self, host: str) -> bool:
        """Whether it is on the card, by its name or as one of those that a name with a star stands for."""
        return host in self._hosts or any(one[:2] == "*." and host.endswith(one[1:]) for one in self._hosts)

    async def _public_addresses(self, url: httpx.URL) -> list[str]:
        try:
            found = await asyncio.get_running_loop().getaddrinfo(url.host, 443, type=socket.SOCK_STREAM)
        except OSError:
            raise WebProblem(f"{self._service} could not be reached.", "unreachable") from None
        places = list(dict.fromkeys(str(entry[4][0]) for entry in found))
        for place in places:
            address = ip_address(place)
            if not address.is_global or address.is_multicast:
                raise self._not_allowed()
        return places

    def _let_rest(self, url: httpx.URL) -> None:
        left = self._rest_until.get(url.host, 0.0) - time.monotonic()
        if left > 0:
            raise self._busy(left)

    def _expect_ok(self, url: httpx.URL, response: httpx.Response) -> None:
        status = response.status_code
        if status == 200:
            return
        wait = retry_after(response.headers)
        if status in (429, 503):
            if wait is not None:
                self._rest_until[url.host] = time.monotonic() + wait
            raise self._busy(wait, status)
        sentence = f"{self._service} did not give a usable answer."
        raise WebProblem(sentence, "status", status=status, sent=True)

    def _busy(self, wait: float | None, status: int = 429) -> WebProblem:
        return busy(self._service, wait, status)

    def _lost(self) -> WebProblem:
        return WebProblem(f"The answer from {self._service} did not arrive.", "lost", sent=True)

    def _cut_short(self) -> WebProblem:
        return WebProblem(f"{self._service} stopped in the middle of the file.", "cut_short", sent=True)

    def _too_big(self) -> WebProblem:
        return WebProblem(f"{self._service} sent more than this tool takes.", "too_big", sent=True)

    def _not_allowed(self) -> WebProblem:
        return WebProblem(f"{self._service} pointed to an address this tool may not use.", "not_allowed")


def busy(service: str, wait: float | None, status: int = 429) -> WebProblem:
    said = "is busy." if wait is None else f"is busy and asks to be left alone for {_duration(wait)}."
    return WebProblem(f"{service} {said}", "busy", status=status, wait_seconds=wait, sent=True)


def retry_after(headers: Mapping[str, str]) -> float | None:
    """What `Retry-After` asks for, in seconds from now. It may be a number or a date."""
    value = headers.get("Retry-After", "").strip()
    if value.isascii() and value.isdigit():
        return min(float(value), 86_400.0)
    try:
        when = parsedate_to_datetime(value)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return min(max(0.0, (when - datetime.now(UTC)).total_seconds()), 86_400.0)


def _pause(problem: WebProblem, attempt: int) -> float | None:
    """How long to wait before asking a free question again, or None when that would not help."""
    if problem.kind == "busy" and problem.wait_seconds is not None:
        return problem.wait_seconds if problem.wait_seconds <= _PATIENCE_SECONDS else None
    if problem.kind == "busy":
        return BUSY_SECONDS
    passing = problem.kind in ("lost", "unreachable") or (problem.status or 0) >= 500
    return 0.5 * 2**attempt if passing else None


def _duration(seconds: float) -> str:
    amount, unit = (round(seconds), "second") if seconds < 100 else (round(seconds / 60), "minute")
    amount = max(1, amount)
    return f"{amount} {unit}{'' if amount == 1 else 's'}"


def _length(response: httpx.Response) -> int | None:
    value = response.headers.get("Content-Length", "")
    encoded = response.headers.get("Content-Encoding", "identity") != "identity"
    return int(value) if value.isascii() and value.isdigit() and not encoded else None


def _this_machine(url: str) -> tuple[str, str, int | None]:
    parts = httpx.URL(url)
    if parts.host not in ("127.0.0.1", "localhost", "::1") or parts.scheme not in ("http", "https"):
        raise ValueError("a test address must be on this machine")
    return parts.scheme, parts.host, parts.port


def secret(secrets: Mapping[str, str], name: str) -> str:
    """One of the installation's secrets, or nothing when it is missing or could not be sent."""
    value = secrets.get(name, "").strip()
    return value if value.isascii() and value.isprintable() else ""


# --- Files


def file_tag(name: str) -> str:
    """A short part of a file name that is always the same for one key, number or title."""
    return hashlib.sha256(name.encode()).hexdigest()[:12]


def no_room() -> WebProblem:
    return WebProblem("There is not enough room left on the disk.", "no_room")


def _not_written(error: OSError) -> WebProblem:
    if error.errno in (errno.ENOSPC, errno.EDQUOT):
        return no_room()
    return WebProblem("The file could not be written to the disk.", "no_room")


def room_for(folder: Path, size: int) -> None:
    """Raise unless `size` more bytes fit on the disk with some to spare."""
    if shutil.disk_usage(folder)[2] < size + _SPARE_ROOM:
        raise no_room()


def save(path: Path, content: bytes) -> None:
    """Write a file so that it is there whole or not at all. Replaces an older one."""
    part = _write_part(path, content)
    try:
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def save_first(path: Path, content: bytes) -> bool:
    """Write a file unless there is one already. Of two writers at once, only one is told that it did."""
    part = _write_part(path, content)
    try:
        os.link(part, path)
    except FileExistsError:
        return False
    except OSError as error:
        raise _not_written(error) from None
    finally:
        part.unlink(missing_ok=True)
    return True


def _write_part(path: Path, content: bytes) -> Path:
    part = path.with_name(f".{path.name}.{uuid4().hex}.part")
    try:
        with part.open("xb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
    except OSError as error:
        part.unlink(missing_ok=True)
        raise _not_written(error) from None
    return part


def kind_of(path: Path) -> str | None:
    """What a media file really is, told from its first bytes and not from its name. None when it is no media file."""
    with path.open("rb") as file:
        start = file.read(512)
    if start[4:8] == b"ftyp":
        return "video/mp4"
    if start.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    if start.startswith(b"OggS"):
        return "video/ogg" if b"\x80theora" in start else "audio/ogg"
    if start.startswith((b"\0\0\x01\xba", b"\0\0\x01\xb3")):
        return "video/mpeg"
    if start.startswith(b"RIFF") and start[8:12] == b"WAVE":
        return "audio/wav"
    if start.startswith(b"fLaC"):
        return "audio/flac"
    if start.startswith(b"ID3") or (len(start) > 1 and start[0] == 0xFF and start[1] & 0xE6 == 0xE2):
        return "audio/mpeg"
    if start.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if start.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if start.startswith(b"RIFF") and start[8:12] == b"WEBP":
        return "image/webp"
    return None
