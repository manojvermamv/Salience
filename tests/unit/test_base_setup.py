"""Whether what research needs is set up now, asked without starting anything."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from salience.base.contracts import Goal, GoalSpec
from salience.base.setup import research_checks
from salience.config import Settings
from support.steady import PROG, WS

FEED = b"<rss><channel><item><guid>1</guid><link>https://feeds.example/1</link></item></channel></rss>"
GOAL = Goal("g", GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n"), False, 1)


def settings(**given: str) -> Settings:
    return Settings.from_mapping({"CONTROL_PLANE_TOKEN": "x", "RESEARCH_ALLOWED_DOMAINS": "feeds.example", **given})


def test_nothing_is_asked_that_this_program_was_not_told_of() -> None:
    assert research_checks(settings()) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "content", "works"), [(200, FEED, True), (403, b"", False), (503, b"", False)])
async def test_the_feeds_are_set_up_once_they_can_be_read(status: int, content: bytes, works: bool) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=content, headers={"content-type": "application/rss+xml"})

    checks = research_checks(
        settings(RESEARCH_RSS_FEED_URLS="https://feeds.example/rss"),
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(answer)),
    )
    assert await checks["feeds"](GOAL) is works


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "works"), [(0, True), (3, False)])
async def test_the_topic_judge_says_itself_whether_it_works(tmp_path: Path, status: int, works: bool) -> None:
    judge = tmp_path / "judge"
    judge.write_text(f'#!/bin/sh\n[ "$1" = --check ] || exit 9\necho ready\nexit {status}\n')
    judge.chmod(0o755)
    checks = research_checks(settings(RELEVANCE_JUDGE_COMMAND=str(judge)))
    assert await checks["relevance_judge"](GOAL) is works
