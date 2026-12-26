"""What Instagram, Facebook Pages and Threads share: one Graph API, its errors, and words that could tag somebody.

Errors are told apart by their codes, never by their words:
https://developers.facebook.com/docs/graph-api/guides/error-handling and
https://developers.facebook.com/docs/graph-api/overview/rate-limiting
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

from salience.posting.contracts import Notes, PlaceBroken
from salience.posting.places.outside import Answer, Files, Trouble, Web, asked_wait, entries, found, word

VERSION = "v27.0"
GRAPH = "graph.facebook.com"

# 283: a right of a Page that is missing for comments.
_NO_RIGHT = frozenset({10, 283, *range(200, 300)})
_PAUSES = frozenset({4, 17, 32, 341, 613, *range(80_000, 80_100)})
_BLOCKED = 368  # for a while, because of its rules
_BLOCKED_SECONDS = 3_600.0


class NoRight(Trouble):
    """The token lacks a right that this one call needs."""


class Graph:
    """One place's way to Meta. The token goes in a header, never in an address. Threads has a host and a version of its
    own, and calls the token `Bearer`."""

    def __init__(
        self,
        service: str,
        token: str,
        hosts: tuple[str, ...],
        *,
        test_url: str | None,
        home: str = GRAPH,
        version: str = VERSION,
        scheme: str = "OAuth",
    ) -> None:
        self._service = service
        self._token = token
        self._home = home
        self._version = version
        self._scheme = scheme
        self.web = Web(service, hosts, test_url=test_url)

    async def ask(
        self,
        method: str,
        path: str,
        *,
        host: str | None = None,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        form: Mapping[str, str | list[str]] | None = None,
        files: Files | None = None,
        content: bytes | None = None,
        version: bool = True,
    ) -> Answer:
        """Raises for a refused token, a missing right, a pause and an outage. Other refusals are answers."""
        answer = await self.web.ask(
            method,
            self.web.address(host or self._home, f"/{self._version}{path}" if version else path),
            params=params,
            headers={**(headers or {}), "Authorization": f"{self._scheme} {self._token}"},
            form=form,
            files=files,
            content=content,
        )
        trouble = self._trouble(answer)
        if trouble is not None:
            raise trouble
        return answer

    async def read(self, path: str, **params: str) -> dict[str, Any]:
        return self.data(await self.ask("GET", path, params=params))

    async def page(self, path: str, **params: str) -> tuple[list[object], str | None]:
        """One page of a list, and where the next one begins."""
        data = await self.read(path, **params)
        if not isinstance(data.get("data"), list):
            raise self.web.unreadable()
        if found(data, "paging", "next") is None:
            return data["data"], None
        cursor = word(data, "paging", "cursors", "after")
        if cursor is None:
            raise self.web.unreadable()  # there is more, and no way to it: a part is not the whole
        return data["data"], cursor

    def data(self, answer: Answer) -> dict[str, Any]:
        data = answer.data
        if answer.status != 200 or not isinstance(data, dict):
            raise self.web.unreadable()
        return data

    def _trouble(self, answer: Answer) -> Trouble | None:
        code = error_code(answer)
        name = self._service
        if code in (102, 190):
            return Trouble(
                f"{name} no longer accepts the access token. Make a new one and put it in the settings.", "needs_setup"
            )
        if code in _NO_RIGHT:
            return NoRight(
                f"The access token for {name} lacks a right it needs. Give your app that right and make a new token.",
                "needs_setup",
            )
        if code in _PAUSES or code == _BLOCKED:
            wait = _BLOCKED_SECONDS if code == _BLOCKED else _regain(answer) or asked_wait(answer)
            return Trouble(f"{name} asked for a pause.", wait_seconds=wait)
        if code in (1, 2) or found(answer.data, "error", "is_transient") is True:
            return Trouble(f"{name} has a problem of its own at the moment.", sent=True)
        return self.web.busy(answer) if code is None else None


def error_code(answer: Answer) -> int | None:
    code = found(answer.data, "error", "code")
    return code if isinstance(code, int) else None


def _regain(answer: Answer) -> float | None:
    """The minutes in `X-Business-Use-Case-Usage` until calls are taken again, as seconds."""
    try:
        used = json.loads(answer.headers.get("X-Business-Use-Case-Usage", ""))
    except ValueError:
        return None
    if not isinstance(used, dict):
        return None
    minutes = [found(each, "estimated_time_to_regain_access") for values in used.values() for each in entries(values)]
    most = max((each for each in minutes if isinstance(each, int)), default=0)
    return min(most * 60.0, 86_400.0) or None


@asynccontextmanager
async def honest(notes: Notes, *sent: str) -> AsyncIterator[None]:
    """Whatever goes wrong inside says whether there can be a post all the same: whether one of `sent` is noted."""
    try:
        yield
    except PlaceBroken as broken:
        kept = await notes.read()
        broken.may_have_sent = any(kept.get(name) for name in sent)
        raise


def may_tag(text: str) -> bool:
    """Whether an @ could be read as naming somebody. One inside an email address or the address of a page does not."""
    text = re.sub(r"https?://\S+", " ", text)
    return any(
        not (at.start() and (text[at.start() - 1].isalnum() or text[at.start() - 1] == "_"))
        for at in re.finditer(r"[@＠][\w\[]", text)
    )
