"""What the places outside this machine share: careful requests, and a last look at the file before it leaves.

A request goes out over HTTPS, to a host on the place's own card. It carries no cookies, follows no redirect, and says
what kind of program is asking but not who runs it. An answer is read here, never trusted.
"""

from __future__ import annotations

import hashlib
import json as jsonlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Literal

import httpx

from salience.posting.contracts import PlaceBroken, Post, Standing, Usable

IDENTITY = "MediaPoster/1.0"

_TIMEOUT = {"connect": 10.0, "read": 120.0, "write": 60.0, "pool": 10.0}
_ANSWER_LIMIT = 4_000_000  # bytes
_LONGEST_WAIT_SECONDS = 86_400.0

Files = Mapping[str, tuple[str, IO[bytes], str]]


class Trouble(PlaceBroken):
    """A place that could not be asked, and whether that passes by itself. `sent`: it may have got the request."""

    def __init__(
        self,
        sentence: str,
        cause: Literal["passing", "needs_setup"] = "passing",
        *,
        wait_seconds: float | None = None,
        sent: bool = False,
    ) -> None:
        super().__init__(sentence)
        self.cause: Literal["passing", "needs_setup"] = cause
        self.wait_seconds = wait_seconds
        self.sent = sent

    def usable(self) -> Usable:
        return Usable(problem=str(self), cause=self.cause, wait_seconds=self.wait_seconds)


@dataclass(frozen=True)
class Answer:
    status: int
    headers: httpx.Headers
    body: bytes

    @property
    def data(self) -> object:
        """The body as JSON, or None when it is not."""
        try:
            value: object = jsonlib.loads(self.body)
        except (ValueError, RecursionError):
            return None
        return value


class Web:
    """One place's way out. `test_url` points it at a stand-in on this machine, and then it talks to nothing else."""

    def __init__(self, service: str, hosts: tuple[str, ...], *, test_url: str | None = None) -> None:
        self._service = service
        self._hosts = hosts
        self._test_url = None if test_url is None else httpx.URL(test_url)
        if self._test_url is not None and self._test_url.host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("a test address must be on this machine")
        # Used without httpx's client, which would keep cookies and write whole addresses to the log.
        self._transport = httpx.AsyncHTTPTransport(
            verify=httpx.create_ssl_context(trust_env=False), trust_env=False
        )

    async def aclose(self) -> None:
        await self._transport.aclose()

    def address(self, host: str, path: str) -> str:
        return f"https://{host}{path}" if self._test_url is None else str(self._test_url.join(path))

    def is_own(self, address: str) -> bool:
        """Whether an address the service gave is one of its own, so that a file or a key may go there."""
        try:
            url = httpx.URL(address)
        except httpx.InvalidURL:
            return False
        if self._test_url is not None:
            mine = (self._test_url.scheme, self._test_url.host, self._test_url.port)
            return (url.scheme, url.host, url.port) == mine and not url.userinfo
        return url.scheme == "https" and url.port is None and url.host in self._hosts and not url.userinfo

    async def ask(
        self,
        method: str,
        address: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json: object | None = None,
        form: Mapping[str, str | list[str]] | None = None,
        files: Files | None = None,
        content: bytes | None = None,
    ) -> Answer:
        """Send one request, once, and give back whatever answer comes, a refusal or a redirect included."""
        if not self.is_own(address):
            raise Trouble(f"{self._service} pointed to an address that is not its own.")
        request = httpx.Request(
            method,
            address,
            params=params,
            headers={"User-Agent": IDENTITY, "Accept": "application/json", **(headers or {})},
            json=json,
            data=form,
            files=files,
            content=content,
            extensions={"timeout": _TIMEOUT},
        )
        try:
            response = await self._transport.handle_async_request(request)
            try:
                body = bytearray()
                async for part in response.aiter_bytes():
                    body += part
                    if len(body) > _ANSWER_LIMIT:
                        raise self.unreadable()
                return Answer(response.status_code, response.headers, bytes(body))
            finally:
                await response.aclose()
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            raise Trouble(f"{self._service} could not be reached.") from None
        except (httpx.TransportError, httpx.DecodingError):
            raise Trouble(f"The answer from {self._service} did not arrive.", sent=True) from None

    def busy(self, answer: Answer) -> Trouble | None:
        """The outage or the full queue an answer tells of, if it does."""
        if answer.status == 429:
            return Trouble(f"{self._service} asked for a pause.", wait_seconds=_wait(answer.headers), sent=True)
        if answer.status >= 500:
            sentence = f"{self._service} has a problem of its own at the moment."
            return Trouble(sentence, wait_seconds=_wait(answer.headers), sent=True)
        return None

    def unreadable(self) -> Trouble:
        return Trouble(f"{self._service} did not give a usable answer.", sent=True)


def _wait(headers: httpx.Headers) -> float | None:
    """How long to wait, from `Retry-After` in seconds or from the time in `X-RateLimit-Reset`."""
    seconds = headers.get("Retry-After", "").strip()
    if seconds.isascii() and seconds.isdigit():
        return min(float(seconds), _LONGEST_WAIT_SECONDS)
    try:
        until = datetime.fromisoformat(headers.get("X-RateLimit-Reset", ""))
    except ValueError:
        return None
    left = (until.replace(tzinfo=until.tzinfo or UTC) - datetime.now(UTC)).total_seconds()
    return min(max(0.0, left), _LONGEST_WAIT_SECONDS)


def found(value: object, *path: str) -> Any:
    """What lies at a path of names in a JSON answer, or None as soon as something else is there."""
    for name in path:
        if not isinstance(value, dict):
            return None
        value = value.get(name)
    return value


def word(value: object, *path: str) -> str | None:
    text = found(value, *path)
    return text if isinstance(text, str) and text else None


def whole(value: object, *path: str) -> int | None:
    """A count, which some services write as text. None when there is none, never zero."""
    number = found(value, *path)
    if isinstance(number, str) and number.isascii() and number.isdigit():
        return int(number)
    return number if isinstance(number, int) and not isinstance(number, bool) and number >= 0 else None


def entries(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def secret(settings: Mapping[str, str], name: str) -> str:
    """One of the installation's secrets, or nothing when it is missing or could not be sent in a request."""
    value = settings.get(name, "").strip()
    return value if value.isascii() and value.isprintable() else ""


def not_the_approved_video(post: Post) -> Standing | None:
    """A refusal when the file is not the one the yes was for. Raises when it cannot be read."""
    try:
        with post.video.open("rb") as video:
            same = hashlib.file_digest(video, "sha256").hexdigest() == post.video_sha256
    except OSError:
        raise file_unreadable("video") from None
    if same:
        return None
    return Standing(state="refused", reason="The video file is not the one that was approved.", again="never")


def file_unreadable(kind: str) -> PlaceBroken:
    return PlaceBroken(f"The {kind} file could not be read.")


def read_part(path: Path, start: int, size: int) -> bytes:
    with path.open("rb") as file:
        file.seek(start)
        return file.read(size)


def paragraphs(*parts: str) -> str:
    return "\n\n".join(part.strip() for part in parts if part.strip())
