"""Whether what research needs is set up now. Asking is free and starts nothing.

Research runs in the worker, so this only knows what this program was started with as well. What is not here cannot be
asked, and then only a new run of the research shows whether it works.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx

from salience.base.contracts import Goal
from salience.config import Settings
from salience.programs import ProgramFailed, run_program
from salience.research.contracts import FeedsEmpty, SourceFetchError, VideoResearchRequest
from salience.research.rss import ConfiguredRssResearchConnector

SetupCheck = Callable[[Goal], Awaitable[bool]]
_JUDGE_SECONDS = 20.0


def research_checks(
    settings: Settings, *, client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient
) -> dict[str, SetupCheck]:
    checks: dict[str, SetupCheck] = {}
    if settings.research_rss_feed_urls or settings.research_rss_search_urls:
        connector = ConfiguredRssResearchConnector(
            feed_urls=settings.research_rss_feed_urls,
            search_urls=settings.research_rss_search_urls,
            allowed_domains=frozenset(settings.research_allowed_domains),
            timeout_seconds=settings.research_request_timeout_seconds,
            max_response_bytes=settings.research_max_response_bytes,
            client_factory=client_factory,
        )
        checks["feeds"] = lambda goal: _feeds_can_be_read(connector, goal)
    if settings.relevance_judge_command is not None:
        judge = settings.relevance_judge_command
        checks["relevance_judge"] = lambda _: _judge_works(judge)
    return checks


async def _feeds_can_be_read(connector: ConfiguredRssResearchConnector, goal: Goal) -> bool:
    intent = goal.spec.video_intent
    try:
        if intent is None:
            await connector.research(goal.spec.niche)
        else:
            topic = goal.spec.niche
            await connector.research_video(VideoResearchRequest(topic, "", intent.language, intent.region, ()))
    except FeedsEmpty:
        return True
    except SourceFetchError:
        return False
    return True


async def _judge_works(judge: Path) -> bool:
    try:
        await run_program(judge, ["--check"], b"", seconds=_JUDGE_SECONDS)
    except ProgramFailed:
        return False
    return True
