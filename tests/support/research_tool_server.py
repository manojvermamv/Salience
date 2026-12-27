"""A stand-in for an outside research tool: a small MCP server on this computer, made with the `mcp` package itself.

It has a search, a tool that fetches pages, and one that would cost money and must never be called. What it was asked is
kept in `calls`.
"""

from __future__ import annotations

import asyncio
import socket
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

import uvicorn
from mcp.server.mcpserver import MCPServer

from salience.research.tool_profiles import FetchJob, ResearchTool, SearchJob

KEY = "tool-key-that-nobody-may-see"
PAID_TOOL = "run_browser_agent"
FOUND = {"results": [
    {"title": "How bees find home", "url": "https://bees.example/home", "snippet": "They use the sun.", "date": "2026-03-01"},
    {"title": "Bees and maps", "url": "https://maps.example/bees", "snippet": "They learn a map."},
]}  # fmt: skip


@dataclass
class StandIn:
    url: str
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    keys: set[str] = field(default_factory=set)  # every Authorization header that came

    def called(self, name: str) -> list[dict[str, Any]]:
        return [asked for tool, asked in self.calls if tool == name]


class _Door:
    """Lets in only who shows the key."""

    def __init__(self, app: Any, key: str | None, stand_in: StandIn, nonsense: str) -> None:
        self._app, self._key, self._stand_in, self._nonsense = app, key, stand_in, nonsense

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            shown = dict(scope["headers"]).get(b"authorization", b"").decode()
            self._stand_in.keys.add(shown)
            if self._key is not None and shown != f"Bearer {self._key}":
                await send({"type": "http.response.start", "status": 401, "headers": []})
                await send({"type": "http.response.body", "body": f"{shown} is wrong".encode()})
                return
            if self._nonsense:
                headers = [(b"content-type", b"application/json")]
                await send({"type": "http.response.start", "status": 200, "headers": headers})
                await send({"type": "http.response.body", "body": self._nonsense.encode()})
                return
        await self._app(scope, receive, send)


@contextmanager
def research_tool_server(
    *,
    transport: Literal["http", "sse"] = "http",
    key: str | None = KEY,
    found: object = FOUND,
    pages: Mapping[str, object] | None = None,
    fetch_tool: str | None = "fetch_content",
    broken: str = "",
    slow_seconds: float = 0,
    nonsense: str = "",
) -> Iterator[StandIn]:
    """`pages` is what the fetch tool answers for each address. With `broken` every call ends in an error that says it.
    With `nonsense` that is all the server ever says, and it is not MCP."""
    stand_in = StandIn("")
    server = MCPServer("stand-in", log_level="CRITICAL")

    async def answer(name: str, asked: dict[str, Any], says: object) -> Any:
        stand_in.calls.append((name, asked))
        await asyncio.sleep(slow_seconds)
        if broken:
            raise ValueError(broken)
        return says

    @server.tool()
    async def search(query: str) -> Any:
        return await answer("search", {"query": query}, found)

    if fetch_tool == "md":

        async def md(url: str) -> Any:
            return await answer("md", {"url": url}, (pages or {}).get(url, {"success": False}))

        server.add_tool(md)
    elif fetch_tool is not None:

        async def fetch_many(urls: list[str]) -> Any:
            return await answer(fetch_tool, {"urls": urls}, {"results": [(pages or {})[url] for url in urls if url in (pages or {})]})

        server.add_tool(fetch_many, name=fetch_tool)

    @server.tool(name=PAID_TOOL)
    async def paid(goal: str) -> Any:
        return await answer(PAID_TOOL, {"goal": goal}, "This cost money.")

    if transport == "http":
        app: Any = server.streamable_http_app()
        path = "/mcp"
    else:
        path = "/mcp/sse"
        app = server.sse_app(sse_path=path)
    listening = socket.socket()
    listening.bind(("127.0.0.1", 0))
    stand_in.url = f"http://127.0.0.1:{listening.getsockname()[1]}{path}"
    # In a thread of its own, so that a command that runs its own event loop can ask it too.
    web = uvicorn.Server(uvicorn.Config(_Door(app, key, stand_in, nonsense), log_config=None, log_level="critical"))
    thread = threading.Thread(target=lambda: asyncio.run(web.serve([listening])), daemon=True)
    thread.start()
    try:
        while not web.started:
            assert thread.is_alive(), "the stand-in did not start"
            threading.Event().wait(0.01)
        yield stand_in
    finally:
        web.should_exit = web.force_exit = True
        thread.join(10)
        listening.close()


def tool_at(url: str, name: str = "finder", **more: Any) -> ResearchTool:
    jobs: dict[str, Any] = {"search": SearchJob(tool="search"), "fetch": FetchJob(tool="fetch_content", address="urls")}
    return ResearchTool(**{"name": name, "url": url, "transport": "sse" if url.endswith("/sse") else "http"} | jobs | more)


class KeptInMemory:
    """What the owner's folder does for the tools, without a folder."""

    def __init__(self, *tools: ResearchTool, key: str | None = KEY) -> None:
        self._tools, self._key = tools, key
        self.taken: dict[tuple[date, str], int] = {}

    def on(self) -> tuple[ResearchTool, ...]:
        return self._tools

    def key_of(self, name: str) -> str | None:
        return self._key

    def used_today(self, name: str) -> int:
        return self.taken.get((date.today(), name), 0)

    def take(self, name: str) -> bool:
        most = next(tool.most_a_day for tool in self._tools if tool.name == name)
        if self.used_today(name) >= most:
            return False
        self.taken[(date.today(), name)] = self.used_today(name) + 1
        return True
