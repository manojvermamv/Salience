"""The owner connects research tools, says which are on and how often each may be asked in a day."""

from __future__ import annotations

import argparse
import json
import stat
from pathlib import Path
from typing import Any

import pytest

from salience import cli
from salience.base.setup import research_checks
from salience.config import Settings
from salience.minds.connections import Connections
from salience.minds.keeping import NotConnected
from salience.minds.research_tools import KeptTools
from salience.minds.research_tools_cli import add_research_parser, run_research_command
from salience.research.articles import ArticleReader
from salience.research.tool_profiles import PROFILES
from salience.research.tools import ReaderWithTools
from salience.workflows import worker
from support.research_tool_server import KEY, PAID_TOOL, research_tool_server


def run(folder: Path, *words: str) -> Any:
    parser = argparse.ArgumentParser()
    add_research_parser(parser)
    return run_research_command(parser.parse_args(words), KeptTools(folder, {}))


@pytest.fixture
def typed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the owner types when a key is asked for; and the questions, once they were asked."""
    questions: list[str] = []

    def ask(question: str) -> str:
        questions.append(question)
        return KEY

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("getpass.getpass", ask)
    return questions


# --- The commands


def test_the_list_says_what_each_known_tool_can_do_and_where_its_key_is_from(tmp_path: Path) -> None:
    listed = run(tmp_path, "list")
    assert set(listed) == set(PROFILES) == {"tinyfish", "crawl4ai"}
    assert listed["tinyfish"].startswith("search and fetch: ") and "https://agent.tinyfish.ai" in listed["tinyfish"]
    assert listed["crawl4ai"].startswith("fetch: ") and "content research connect crawl4ai" in listed["crawl4ai"]


def test_a_known_tool_is_connected_tried_and_switched_on(
    tmp_path: Path, typed: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with research_tool_server() as server:
        connected = run(tmp_path, "connect", "tinyfish", "--url", server.url)
        tried = run(tmp_path, "test")
    assert connected["connected"] == "tinyfish" and connected["on"] == ["tinyfish"]
    works = {"search": "works with its tool search", "fetch": "works with its tool fetch_content"}
    assert connected["found there"] == works and tried == {"tinyfish": works, "searches made": "none"}
    assert server.calls == []
    status = run(tmp_path, "status")
    assert status["on"] == ["tinyfish"]
    assert status["tools"]["tinyfish"] == {
        "does": ["search", "fetch"], "address": server.url, "key": "has a key", "used_today": 0, "most_a_day": 200,
    }  # fmt: skip
    shown = capsys.readouterr()
    assert KEY not in shown.out + shown.err + json.dumps([connected, tried, status]) + "".join(typed)
    assert stat.S_IMODE((tmp_path / "keys.json").stat().st_mode) == 0o600
    assert KEY not in (tmp_path / "research-tools.json").read_text()


def test_a_tool_that_the_table_names_and_the_server_does_not_have_is_said_plainly(tmp_path: Path, typed: list[str]) -> None:
    with research_tool_server(fetch_tool="fetch_page") as server:
        connected = run(tmp_path, "connect", "tinyfish", "--url", server.url)
        said = f"it has no tool fetch_content. It has: fetch_page, {PAID_TOOL}, search"
        assert connected["found there"] == {"search": "works with its tool search", "fetch": said}
        # The owner names the right one, and the rest stays as the table has it.
        again = run(tmp_path, "connect", "tinyfish", "--url", server.url, "--fetch-tool", "fetch_page")
        assert again["found there"]["fetch"] == "works with its tool fetch_page"
        assert again["found there"]["search"] == "works with its tool search"
    (tool,) = KeptTools(tmp_path, {}).on()
    assert tool.search is not None and tool.search.tool == "search" and tool.fetch is not None and tool.fetch.address == "urls"


def test_a_tool_that_is_not_in_the_table_is_connected_by_naming_its_tools(tmp_path: Path) -> None:
    with research_tool_server(transport="sse", key=None, fetch_tool="md") as server:
        connected = run(
            tmp_path, "connect", "mine", "--url", server.url, "--no-key",
            "--search-tool", "search", "--question-argument", "query", "--fetch-tool", "md", "--address-argument", "url",
        )  # fmt: skip
    assert connected["found there"] == {"search": "works with its tool search", "fetch": "works with its tool md"}
    (tool,) = KeptTools(tmp_path, {}).on()
    assert tool.transport == "sse"  # by the end of its address
    assert run(tmp_path, "status")["tools"]["mine"]["key"] == "needs no key"


def test_an_unknown_name_is_refused_with_those_that_are_known(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for words in (("connect", "firefish"), ("use", "firefish"), ("limit", "firefish", "5"), ("disconnect", "firefish")):
        with pytest.raises(SystemExit):
            run(tmp_path, *words)
        said = capsys.readouterr().err
        assert "firefish" in said and ("tinyfish" in said or "content research list" in said)
    assert not (tmp_path / "research-tools.json").exists()


@pytest.mark.parametrize("url", ["http://tools.example/mcp", "https://10.0.0.4/mcp", f"https://tools.example/mcp?key={KEY}"])
def test_an_address_that_is_not_safe_is_refused_before_a_key_is_asked_for(
    tmp_path: Path, typed: list[str], capsys: pytest.CaptureFixture[str], url: str
) -> None:
    with pytest.raises(SystemExit):
        run(tmp_path, "connect", "tinyfish", "--url", url)
    assert typed == [] and KEY not in capsys.readouterr().err
    assert not (tmp_path / "keys.json").exists()


def test_a_key_is_only_typed_in_a_terminal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit):
        run(tmp_path, "connect", "tinyfish")
    assert "typed in by you in a terminal" in capsys.readouterr().err


def test_a_tool_that_does_not_answer_is_kept_and_said(tmp_path: Path, typed: list[str]) -> None:
    connected = run(tmp_path, "connect", "crawl4ai", "--url", "http://127.0.0.1:1/mcp/sse")
    assert connected["found there"] == "it could not be reached, or is no MCP server"
    assert run(tmp_path, "test")["crawl4ai"] == "it could not be reached, or is no MCP server"


def test_the_owner_says_which_are_on_in_which_order_and_how_often(tmp_path: Path, typed: list[str]) -> None:
    for name in ("tinyfish", "crawl4ai"):
        run(tmp_path, "connect", name, "--url", "http://127.0.0.1:1/mcp")
    assert run(tmp_path, "status")["on"] == ["tinyfish", "crawl4ai"]
    assert run(tmp_path, "use", "crawl4ai", "tinyfish")["on"] == ["crawl4ai", "tinyfish"]
    assert run(tmp_path, "use", "crawl4ai")["on"] == ["crawl4ai"]
    assert run(tmp_path, "use", "none")["on"] == []
    assert run(tmp_path, "limit", "tinyfish", "7")["tools"]["tinyfish"]["most_a_day"] == 7
    # Connected anew, for example with another key, it keeps its limit.
    run(tmp_path, "connect", "tinyfish", "--url", "http://127.0.0.1:1/mcp")
    assert run(tmp_path, "status")["tools"]["tinyfish"]["most_a_day"] == 7
    gone = run(tmp_path, "disconnect", "tinyfish")
    assert list(gone["tools"]) == ["crawl4ai"] and gone["on"] == []
    assert list(json.loads((tmp_path / "keys.json").read_text())) == ["research-tool/crawl4ai"]


def test_a_limit_below_nothing_is_refused(tmp_path: Path, typed: list[str]) -> None:
    run(tmp_path, "connect", "tinyfish", "--url", "http://127.0.0.1:1/mcp")
    with pytest.raises(SystemExit):
        run(tmp_path, "limit", "tinyfish", "-1")


def test_the_content_command_has_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("MODEL_CONNECTIONS_DIR", str(tmp_path))
    cli.main(["research", "status"])
    assert json.loads(capsys.readouterr().out)["on"] == []


# --- What is kept


def test_the_calls_of_a_day_are_counted_up_to_the_limit_and_start_anew_tomorrow(
    tmp_path: Path, typed: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from salience.minds import research_tools

    class Day(research_tools.date):
        now = "2026-05-01"

        @classmethod
        def today(cls) -> Any:
            return cls.fromisoformat(cls.now)

    monkeypatch.setattr(research_tools, "date", Day)
    run(tmp_path, "connect", "tinyfish", "--url", "http://127.0.0.1:1/mcp")
    run(tmp_path, "limit", "tinyfish", "2")
    kept = KeptTools(tmp_path, {})
    assert [kept.take("tinyfish") for _ in range(3)] == [True, True, False]
    assert kept.used_today("tinyfish") == 2
    Day.now = "2026-05-02"
    assert kept.used_today("tinyfish") == 0 and kept.take("tinyfish")


def test_calls_that_cannot_be_read_are_not_taken_for_none(tmp_path: Path, typed: list[str]) -> None:
    run(tmp_path, "connect", "tinyfish", "--url", "http://127.0.0.1:1/mcp")
    (tmp_path / "research-tools-used.json").write_text("[]")
    with pytest.raises(NotConnected, match="no research tool is asked"):
        KeptTools(tmp_path, {}).take("tinyfish")


def test_its_key_does_not_touch_that_of_a_model_with_the_same_name(tmp_path: Path, typed: list[str]) -> None:
    connections = Connections(tmp_path, {})
    connections.keep_key("google", "of-the-model")
    run(tmp_path, "connect", "google", "--url", "http://127.0.0.1:1/mcp", "--search-tool", "search")
    assert (connections.key("google"), KeptTools(tmp_path, {}).key_of("google")) == ("of-the-model", KEY)
    run(tmp_path, "disconnect", "google")
    assert connections.key("google") == "of-the-model"


# --- In the worker


def live(folder: Path, **settings: str) -> Settings:
    return Settings.from_mapping({
        "CONTROL_PLANE_TOKEN": "development-token", "RESEARCH_RSS_FEED_URLS": "https://feeds.example/rss.xml",
        "RESEARCH_ALLOWED_DOMAINS": "feeds.example", "CLAIM_JUDGE_COMMAND": "/opt/judge", "MODEL_CONNECTIONS_DIR": str(folder),
        **settings,
    })  # fmt: skip


def test_the_worker_searches_and_reads_with_the_connected_tools(
    tmp_path: Path, typed: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[dict[str, Any]] = []
    monkeypatch.setattr(worker, "ConfiguredRssResearchConnector", lambda **settings: given.append(settings))
    worker._intelligence_agent_service(live(tmp_path))
    # Connected while the worker runs, it counts at once.
    assert given[0]["tools"].status() == ()
    run(tmp_path, "connect", "tinyfish", "--url", "http://127.0.0.1:1/mcp")
    assert [tool.name for tool in given[0]["tools"].status()] == ["tinyfish"]
    assert isinstance(worker._claim_tools(live(tmp_path, RESEARCH_READ_ARTICLES="1"))["article_reader"], ReaderWithTools)


def test_pages_are_read_by_nobody_when_reading_is_off_and_plainly_without_the_owners_folder(tmp_path: Path) -> None:
    assert worker._claim_tools(live(tmp_path))["article_reader"] is None
    plain = worker._claim_tools(live(tmp_path, RESEARCH_READ_ARTICLES="1", MODEL_CONNECTIONS_DIR=""))
    assert isinstance(plain["article_reader"], ArticleReader)


def test_without_live_research_no_tool_is_asked(tmp_path: Path, typed: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    run(tmp_path, "connect", "tinyfish", "--url", "http://127.0.0.1:1/mcp")
    monkeypatch.setattr(worker, "ConfiguredRssResearchConnector", lambda **_: pytest.fail("research is not live"))
    settings = live(tmp_path, RESEARCH_RSS_FEED_URLS="", RESEARCH_READ_ARTICLES="1")
    worker._intelligence_agent_service(settings)
    assert worker._claim_tools(settings) == {}


def test_asking_whether_research_is_set_up_uses_up_no_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    given: list[dict[str, Any]] = []
    monkeypatch.setattr("salience.base.setup.ConfiguredRssResearchConnector", lambda **settings: given.append(settings))
    research_checks(live(tmp_path))
    assert len(given) == 1 and given[0].get("tools") is None
