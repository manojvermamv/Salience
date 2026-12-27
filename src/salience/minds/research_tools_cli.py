"""`content research ...`: connect outside research tools, say which are on, and how often each may be asked in a day."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from typing import Any, NoReturn

from pydantic import ValidationError

from salience.minds.keeping import NotConnected
from salience.minds.research_tools import KeptTools
from salience.research.contracts import SourceFetchError
from salience.research.tool_profiles import CALLS_A_DAY, PROFILES, FetchJob, Profile, ResearchTool, SearchJob
from salience.research.tools import ResearchTools, address_problem
from salience.shared.wording import listed

FIRST = f"""\
What to do first:
  content research list                     the known tools, what each can do, and where its key is from
  content research connect tinyfish         give its key; it is typed in and never shown. Then it is on
  content research test                     whether each tool can do its jobs; it searches nothing
  content research use crawl4ai tinyfish    which are on, and which is asked first; `none` turns all off
  content research limit tinyfish 50        calls a day at most, {CALLS_A_DAY} when you say nothing

A tool that is not in the list, by the address of its MCP server and the names of its tools:
  content research connect NAME --url https://example.com/mcp --search-tool web_search --question-argument query

They are asked only while research is live. Topics and addresses of pages are sent to the tool's own service.
"""


def add_research_parser(parser: argparse.ArgumentParser) -> None:
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    parser.epilog = FIRST
    commands = parser.add_subparsers(dest="research_command", required=True)
    commands.add_parser("list", help="the known tools, what each can do, and where its key is from")
    commands.add_parser("status", help="which are connected and on, and how often each was asked today")
    connect = commands.add_parser("connect", help="give the key of a tool, or its address when it is not known here")
    connect.add_argument("name")
    connect.add_argument("--url", help="of its MCP server: https, or http on this computer")
    connect.add_argument("--transport", choices=("http", "sse"), help="how its server is spoken to; left out, an address that ends with /sse is sse")
    connect.add_argument("--no-key", action="store_true", help="it needs none")
    connect.add_argument("--search-tool", metavar="TOOL", help="its server's tool that searches")
    connect.add_argument("--question-argument", metavar="NAME", help="what that tool calls the question")
    connect.add_argument("--fetch-tool", metavar="TOOL", help="its server's tool that gives the text of a page")
    connect.add_argument("--address-argument", metavar="NAME", help="what that tool calls the address of the page")
    forget = commands.add_parser("disconnect", help="forget a tool and its key")
    forget.add_argument("name")
    use = commands.add_parser("use", help="which are on, in the order they are asked, or none")
    use.add_argument("names", nargs="+", metavar="NAME")
    limit = commands.add_parser("limit", help="the most calls of a tool in a day")
    limit.add_argument("name")
    limit.add_argument("calls", type=int)
    commands.add_parser("test", help="whether each connected tool can do its jobs; it searches nothing")


def run_research_command(parsed: argparse.Namespace, kept: KeptTools | None = None) -> object:
    kept = kept or KeptTools.usual()
    try:
        return _dispatch(parsed, kept)
    except NotConnected as why:
        _fail(str(why))
    except ValidationError as error:
        _fail(f"That cannot be kept: {error.errors()[0]['msg']}")


def _dispatch(parsed: argparse.Namespace, kept: KeptTools) -> object:
    match parsed.research_command:
        case "list":
            return {name: _in_a_line(name, profile, name in kept.choices().tools) for name, profile in PROFILES.items()}
        case "connect":
            return _connect(parsed, kept)
        case "disconnect":
            kept.disconnect(parsed.name)
        case "use":
            kept.use(() if parsed.names == ["none"] else tuple(parsed.names))
        case "limit":
            kept.limit(parsed.name, parsed.calls)
        case "test":
            tools = kept.tools()
            if not tools:
                _fail("No research tool is connected yet. Look with `content research list`.")
            return {name: _tried(tool, kept) for name, tool in tools.items()} | {"searches made": "none"}
    return _status(kept)


def _in_a_line(name: str, profile: Profile, is_connected: bool) -> str:
    does = " and ".join(job for job, it_does in (("search", profile.search), ("fetch", profile.fetch)) if it_does is not None)
    how = "connected" if is_connected else f"{profile.key}, then: content research connect {name}"
    return f"{does}: {profile.says}; {how}"


def _status(kept: KeptTools) -> dict[str, Any]:
    return {
        "on": [tool.name for tool in kept.on()],
        "tools": {
            name: {
                "does": list(tool.does), "address": tool.url, "key": _key_state(tool, kept),
                "used_today": kept.used_today(name), "most_a_day": tool.most_a_day,
            }
            for name, tool in kept.tools().items()
        },
        "folder": str(kept.folder),
    }  # fmt: skip


def _key_state(tool: ResearchTool, kept: KeptTools) -> str:
    if kept.key_of(tool.name):
        return "has a key"
    return "no key yet" if tool.needs_key else "needs no key"


def _connect(parsed: argparse.Namespace, kept: KeptTools) -> object:
    tool = _described(parsed)
    if (problem := address_problem(tool.url)) is not None:
        _fail(problem)
    key = None
    if tool.needs_key:
        if not sys.stdin.isatty():
            _fail("A key is typed in by you in a terminal, so that it stands in no command and no history.")
        key = getpass.getpass(f"Key for {tool.name} (it is not shown): ").strip()
        if not key:
            _fail("Nothing was typed, so nothing was changed.")
    connected = kept.connect(tool, key)
    return {
        "connected": tool.name,
        "found there": _tried(connected, kept),
        "on": [one.name for one in kept.on()],
        "next": "content research status shows which are on; they are asked only while research is live",
    }


def _described(parsed: argparse.Namespace) -> ResearchTool:
    """The tool as the owner names it. What is in the table is taken from there."""
    profile = PROFILES.get(parsed.name)
    named = parsed.search_tool or parsed.fetch_tool
    if (parsed.question_argument and not parsed.search_tool) or (parsed.address_argument and not parsed.fetch_tool):
        _fail("An argument is named together with its tool: --search-tool and --question-argument, --fetch-tool and --address-argument.")
    if profile is None and not (parsed.url and named):
        _fail(
            f"No research tool called {parsed.name} is known here. Known are {listed(list(PROFILES))}. Connect another one with "
            "--url and --search-tool or --fetch-tool."
        )
    url = parsed.url or (profile.url if profile else "")
    by_address = "sse" if url.rstrip("/").endswith("/sse") else "http"
    tool: dict[str, Any] = {
        "name": parsed.name, "url": url, "transport": parsed.transport or by_address, "needs_key": not parsed.no_key,
    }  # fmt: skip
    if named:
        search, fetch = (profile.search, profile.fetch) if profile else (None, None)
        if parsed.search_tool:
            asks = {"question": parsed.question_argument} if parsed.question_argument else {}
            search = SearchJob.model_validate((search.model_dump() if search else {}) | {"tool": parsed.search_tool} | asks)
        if parsed.fetch_tool:
            asks = {"address": parsed.address_argument} if parsed.address_argument else {}
            fetch = FetchJob.model_validate((fetch.model_dump() if fetch else {}) | {"tool": parsed.fetch_tool} | asks)
        tool |= {"search": search, "fetch": fetch}
    return ResearchTool.model_validate(tool)


def _tried(tool: ResearchTool, kept: KeptTools) -> object:
    try:
        return asyncio.run(ResearchTools(kept).check(tool))
    except SourceFetchError as failed:
        return f"it {failed.says}"


def _fail(says: str) -> NoReturn:
    print(says, file=sys.stderr)
    raise SystemExit(1)
