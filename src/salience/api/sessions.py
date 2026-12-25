"""How the page signs in without ever seeing the token.

`content base open` asks for a code with the token. The code works once and for a minute, and the page swaps it for a
cookie. Codes and cookies are random, only their hashes are kept, and only in this process: when the API is started
again, the page has to be opened again.

A cookie comes along with whatever a browser sends here, also when another website makes it do so, and a browser gives it
to every program that listens on this computer, whatever its port. So the page also gets a key, which it keeps where only
pages of its own port can read it, and sends with every request. The cookie alone gives only films, pictures and
captions, for which a page cannot send more. And a request counts only when it was made on the page itself, under the
address of this very computer.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import HTTPException, Request, status

from salience.shared.clock import utcnow

CODE_SECONDS = 60
SESSION_DAYS = 30
COOKIE_PATH = "/v1/base"
KEY_HEADER = "X-Salience-Page"
NOT_FROM_THE_PAGE = "This can only be done on the page itself, opened on this computer."

_HOST = re.compile(r"(?:127\.0\.0\.1|localhost)(?::(\d{1,5}))?", re.ASCII)
_READS = frozenset({"GET", "HEAD"})


@dataclass(frozen=True)
class _Kept:
    whose: str | None  # the hash of a reviewer's token, which can be ended any time; None is the owner
    until: datetime
    key_sha256: str = ""  # of a cookie: the hash of the key that goes with it


class Sessions:
    def __init__(self, clock: Callable[[], datetime] = utcnow) -> None:
        self.clock = clock
        self._codes: dict[str, _Kept] = {}
        self._cookies: dict[str, _Kept] = {}

    def new_code(self, whose: str | None) -> str:
        return self._keep(self._codes, whose, timedelta(seconds=CODE_SECONDS))

    def open_with(self, code: str) -> tuple[str, str] | None:
        """The cookie and the key for a code, which is used up with this; None for one that is not good (any more)."""
        kept = self._codes.pop(_hash(code), None)
        if kept is None or kept.until <= self.clock():
            return None
        key = secrets.token_urlsafe(32)
        return self._keep(self._cookies, kept.whose, timedelta(days=SESSION_DAYS), _hash(key)), key

    def holder(self, cookie: str) -> _Kept | None:
        kept = self._cookies.get(_hash(cookie))
        return kept if kept is not None and kept.until > self.clock() else None

    def end(self, cookie: str) -> None:
        self._cookies.pop(_hash(cookie), None)

    def _keep(self, among: dict[str, _Kept], whose: str | None, how_long: timedelta, key_sha256: str = "") -> str:
        now = self.clock()
        for old in [one for one, kept in among.items() if kept.until <= now]:
            del among[old]
        secret = secrets.token_urlsafe(32)
        among[_hash(secret)] = _Kept(whose, now + how_long, key_sha256)
        return secret


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def has_the_key(request: Request, kept: _Kept) -> bool:
    return secrets.compare_digest(_hash(request.headers.get(KEY_HEADER, "")), kept.key_sha256)


def is_here(request: Request) -> bool:
    """Whether the browser asked for this computer by its own name, and not for a website whose name leads here."""
    return _HOST.fullmatch(request.headers.get("host", "")) is not None


def cookie_name(request: Request) -> str:
    """One for each port, since a browser does not keep the cookies of a computer's ports apart."""
    found = _HOST.fullmatch(request.headers.get("host", ""))
    return f"salience_page_{(found[1] if found else None) or 80}"


def require_the_page(request: Request) -> None:
    """Refuse what was not asked for by the page itself."""
    origin, site = request.headers.get("origin"), request.headers.get("sec-fetch-site")
    is_own = origin == f"http://{request.headers.get('host', '')}"
    if origin is None:
        is_own = request.method in _READS  # a browser names no origin when a page only reads from its own
    if not (is_here(request) and is_own and site in (None, "same-origin", "none")):
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_FROM_THE_PAGE)
