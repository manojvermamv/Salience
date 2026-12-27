"""The worker: it does research and makes videos, texts and slides, as Temporal tells it to."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
import logging
import os
from typing import TYPE_CHECKING, Any

from temporalio.client import Client
from temporalio.worker import Worker

from salience.agents.execution import AgentService
from salience.agents.fixtures import fixture_agent_service
from salience.config import ConfigurationError, Settings
from salience.intelligence.repository import IntelligenceRepository
from salience.minds.checks import ChosenClaimJudge, ChosenRelevanceJudge
from salience.minds.connections import Connections
from salience.minds.research_tools import KeptTools
from salience.research.articles import ArticleReader
from salience.research.claim_judge import ClaimJudge, CommandClaimJudge
from salience.research.relevance import CommandRelevanceJudge, RelevanceJudge
from salience.research.rss import ConfiguredRssResearchConnector
from salience.research.tools import ReaderWithTools, ResearchTools
from salience.workflows.intelligence import (
    HEARTBEAT_THROTTLE,
    IntelligenceActivities,
    IntelligenceLoopWorkflow,
    IntelligenceWorkflowState,
    PlainFailures,
)
from salience.workflows.persistence import CanonicalJobStore

if TYPE_CHECKING:
    from salience.workflows.video_steps import VideoWorkflowState

logger = logging.getLogger(__name__)


async def run_worker() -> None:
    settings = Settings.for_worker()
    client = await Client.connect(settings.temporal_target)
    intelligence_state = IntelligenceWorkflowState(
        store=CanonicalJobStore(settings.database_url),
        repository=IntelligenceRepository(settings.database_url),
        agents=_intelligence_agent_service(settings),
        **_claim_tools(settings),
    )
    video_state = await open_studio(settings, os.environ)
    try:
        worker = build_deployable_worker(
            client,
            task_queue=settings.worker_task_queue,
            intelligence_state=intelligence_state,
            video_state=video_state,
        )
        async with telling_tools(settings, video_state, os.environ):
            await worker.run()
    finally:
        if video_state is not None:
            await video_state.maker.bench.toolbox.aclose()


@asynccontextmanager
async def telling_tools(
    settings: Settings, video_state: "VideoWorkflowState | None", environment: Mapping[str, str]
) -> AsyncIterator[None]:
    """While the worker runs, write down for the API what each of its tools says of itself."""
    if video_state is None or settings.studio_files_dir is None:
        yield
        return
    from salience.studio.board import BOARD, ToolsTold

    bench = video_state.maker.bench
    async with ToolsTold(bench.toolbox, bench.rests, settings.studio_files_dir / BOARD, environment):
        yield


async def open_studio(settings: Settings, environment: Mapping[str, str]) -> "VideoWorkflowState | None":
    """The studio with every tool in STUDIO_TOOLS, or None when there are none.

    A tool that cannot be loaded, or a missing FFmpeg, stops the worker's start with a sentence, so that it is seen at
    once and not when a video needs it. Tools find their keys in the environment, by the names on their cards.
    """
    if not settings.studio_tools or settings.studio_files_dir is None:
        return None
    # Only here, so that a worker without a studio loads nothing of it.
    from salience.shared.clock import utcnow
    from salience.studio.bench import Bench
    from salience.studio.claims import StoredClaims
    from salience.studio.contracts import ToolBroken
    from salience.studio.edit.ffmpeg import MediaMissing, find_media
    from salience.studio.files import StudioFiles
    from salience.studio.maker import Maker
    from salience.studio.postgres import PostgresStudioStore
    from salience.studio.postgres_rests import PostgresRests
    from salience.studio.router import Router
    from salience.studio.slide_pictures import BrowserSlides
    from salience.studio.toolbox import load_toolbox
    from salience.workflows.video_steps import VideoWorkflowState

    try:
        media = find_media(environment)
        toolbox = await load_toolbox(settings.studio_tools, environment)
    except (MediaMissing, ToolBroken, ValueError) as error:
        raise ConfigurationError(f"The studio could not be opened. {error}") from None
    store = PostgresStudioStore(settings.database_url)
    rests = PostgresRests(settings.database_url)
    bench = Bench(
        store=store,
        files=StudioFiles(settings.studio_files_dir / "files"),
        toolbox=toolbox,
        router=Router(toolbox, rests, utcnow),
        rests=rests,
        media=media,
        claims=StoredClaims(IntelligenceRepository(settings.database_url)),
        folder=settings.studio_files_dir / "work",
        slides=BrowserSlides(environment),
    )
    return VideoWorkflowState(store=CanonicalJobStore(settings.database_url), maker=Maker(bench))


def build_deployable_worker(
    client: Client,
    *,
    task_queue: str,
    intelligence_state: IntelligenceWorkflowState,
    video_state: "VideoWorkflowState | None" = None,
) -> Worker:
    """Register every workflow on one task queue."""

    intelligence = IntelligenceActivities(intelligence_state)
    workflows: list[Any] = [IntelligenceLoopWorkflow]
    activities: list[Any] = [
        intelligence.fetch,
        intelligence.normalize,
        intelligence.rank,
        intelligence.strategy,
        intelligence.queue,
        intelligence.complete,
        intelligence.cancel,
        intelligence.fail,
        intelligence.packages,
        intelligence.claims,
        intelligence.prove,
        intelligence.brief,
    ]
    if video_state is not None:
        from salience.workflows.video import VideoFollowUpWorkflow, VideoWorkflow
        from salience.workflows.video_steps import VideoActivities

        video = VideoActivities(video_state)
        workflows.extend([VideoWorkflow, VideoFollowUpWorkflow])
        activities.extend(
            [
                video.begin,
                video.ending,
                video.write,
                video.price,
                video.speak,
                video.shots,
                video.shoot,
                video.offer,
                video.music,
                video.edit,
                video.preview,
                video.inspect,
                video.stop,
                video.stop_late,
                video.follow_up,
                video.complete,
            ]
        )
    return Worker(
        client,
        task_queue=task_queue,
        max_heartbeat_throttle_interval=HEARTBEAT_THROTTLE,
        interceptors=[PlainFailures()],
        workflows=workflows,
        activities=activities,
    )


def _intelligence_agent_service(settings: Settings) -> AgentService:
    if not (settings.research_rss_feed_urls or settings.research_rss_search_urls):
        return fixture_agent_service()
    relevance_judge: RelevanceJudge | None = (
        CommandRelevanceJudge(settings.relevance_judge_command) if settings.relevance_judge_command is not None else None
    )
    if settings.model_connections_dir is not None:
        relevance_judge = ChosenRelevanceJudge(Connections(settings.model_connections_dir), relevance_judge)
    if relevance_judge is None:
        logger.warning(
            "RELEVANCE_JUDGE_COMMAND is not set, so research will use nothing from the RSS feeds: no program checks "
            "that their sources are about the topic"
        )
    return fixture_agent_service(
        relevance_judge=relevance_judge,
        research_connector=ConfiguredRssResearchConnector(
            feed_urls=settings.research_rss_feed_urls,
            search_urls=settings.research_rss_search_urls,
            encyclopedias=settings.research_encyclopedias,
            allowed_domains=frozenset(settings.research_allowed_domains),
            timeout_seconds=settings.research_request_timeout_seconds,
            max_response_bytes=settings.research_max_response_bytes,
            tools=_research_tools(settings, ArticleReader()),
        ),
        research_source_label="configured-rss",
    )


def _research_tools(settings: Settings, pages: ArticleReader) -> ResearchTools | None:
    """The tools that the owner connected. They are read anew each time, so one that is connected later counts too."""
    folder = settings.model_connections_dir
    return ResearchTools(KeptTools(folder), pages) if folder is not None else None


def _article_reader(settings: Settings) -> ArticleReader | ReaderWithTools | None:
    if not settings.research_read_articles:
        return None
    pages = ArticleReader()
    tools = _research_tools(settings, pages)
    return ReaderWithTools(pages, tools) if tools is not None else pages


def _claim_tools(settings: Settings) -> dict[str, Any]:
    """What takes claims out of articles and compares them; nothing when research is offline or no judge is set."""
    if not (settings.research_rss_feed_urls or settings.research_rss_search_urls):
        return {}
    claim_judge: ClaimJudge | None = (
        CommandClaimJudge(settings.claim_judge_command) if settings.claim_judge_command is not None else None
    )
    if settings.model_connections_dir is not None:
        claim_judge = ChosenClaimJudge(Connections(settings.model_connections_dir), claim_judge)
    if claim_judge is None:
        logger.warning(
            "CLAIM_JUDGE_COMMAND is not set, so no article is read and no claim is compared with other sources: a "
            "person has to check every claim"
        )
        return {}
    return {
        "claim_judge": claim_judge,
        "article_reader": _article_reader(settings),
    }


def main() -> None:
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
