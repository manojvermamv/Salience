"""The base on Temporal: a one-off video run carries its intent to the creative step (RSS fixture), an ordinary
cycle researches once, writing its brief from the research run's checked claims, and only sources about the goal's
topic become evidence."""

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
from temporalio.client import Client

from salience.agents.execution import AgentExecutionContext, AgentInvocation
from salience.agents.fixtures import fixture_agent_service
from salience.agents.intelligence import ResearchAgentRuntime
from salience.api.app import create_app
from salience.api.dependencies import TemporalControlPlane
from salience.base.runtime import BaseRuntime, postgres_runtime
from salience.creative.repository import CreativeRepository
from salience.intelligence.repository import IntelligenceRepository
from salience.research.contracts import ResearchConnector, ResearchFinding, VideoResearchRequest
from salience.research.relevance import CommandRelevanceJudge, RelevanceJudge, RelevanceTopic
from salience.research.rss import ConfiguredRssResearchConnector
from salience.workflows.creative import CreativeWorkflowState
from salience.workflows.intelligence import IntelligenceWorkflowState
from salience.workflows.jobs import WorkflowScenarioState
from salience.workflows.persistence import CanonicalJobStore
from salience.workflows.worker import build_deployable_worker
from support.video_fixtures import (
    VIDEO_INTENT,
    ScriptedJudge,
    desk_plant_judge,
    desk_plant_rss_connector,
    judge_program,
)

TOKEN = "base-video-test"
TOPIC_ONLY = "This cycle's research source cannot search for a video's topic, so there was no text to draft claims from."
NO_FINDINGS = "Research found nothing for this topic, so there were no claims to check."
FETCH_REFUSED = "The research step did not finish: source request failed with HTTP 403."
HEADERS = {"Authorization": f"Bearer {TOKEN}", "X-Salience-Scopes": "control:read,control:write"}


@dataclass
class BaseStack:
    http: httpx.AsyncClient
    runtime: BaseRuntime
    plane: TemporalControlPlane
    workspace_id: str
    program_id: str


@dataclass
class VideoRun:
    http: httpx.AsyncClient
    runtime: BaseRuntime
    plane: TemporalControlPlane
    cycle: dict[str, Any]


async def _drive(runtime: BaseRuntime, cycle_id: str, timeout: float = 120.0) -> None:
    """Advance one cycle the way the background runner does, until it stops moving on its own."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        cycle = await runtime.orchestrator.run_until_blocked(cycle_id)
        if cycle.state != "running":
            return
        assert asyncio.get_running_loop().time() < deadline, f"cycle still running at {cycle.stage}"
        await asyncio.sleep(0.5)


@asynccontextmanager
async def base_stack(
    niche: str,
    research_connector: ResearchConnector | None = None,
    relevance_judge: RelevanceJudge | None = None,
) -> AsyncIterator[BaseStack]:
    """The API with the base on Postgres and Temporal, a worker, and a fresh workspace with one program."""
    database_url = os.environ["TEST_DATABASE_URL"]
    target = os.environ["TEST_TEMPORAL_TARGET"]
    queue = f"base-e2e-{uuid4()}"
    temporal = await Client.connect(target)
    store = CanonicalJobStore(database_url)
    repository = IntelligenceRepository(database_url)
    plane = TemporalControlPlane(database_url=database_url, temporal_target=target, task_queue=queue)
    runtime = postgres_runtime(plane, database_url.replace("postgresql://", "postgresql+asyncpg://"))
    app = create_app(control_token=TOKEN, control_plane=plane, base_runtime=runtime)
    # One queue serves research and creative runs, as the deployable worker does.
    worker = build_deployable_worker(
        temporal,
        task_queue=queue,
        dummy_state=WorkflowScenarioState(),
        intelligence_state=IntelligenceWorkflowState(
            store=store,
            repository=repository,
            agents=fixture_agent_service(research_connector=research_connector, relevance_judge=relevance_judge),
        ),
        creative_state=CreativeWorkflowState(
            store=store,
            intelligence_repository=repository,
            creative_repository=CreativeRepository(database_url),
            agents=fixture_agent_service(),
        ),
    )
    async with worker, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", headers=HEADERS
    ) as http:
        workspace = (await http.post("/v1/workspaces", json={"slug": queue, "display_name": queue})).json()
        wid = workspace["workspace_id"]
        program = (
            await http.post(f"/v1/workspaces/{wid}/programs", json={"slug": "loop", "niche": niche, "name": niche})
        ).json()
        yield BaseStack(
            http=http, runtime=runtime, plane=plane, workspace_id=wid, program_id=program["content_program_id"]
        )


async def _start_run(stack: BaseStack, niche: str, **body: Any) -> str:
    """Start a one-off run through POST /v1/base/runs; returns its cycle id."""
    started = await stack.http.post(
        "/v1/base/runs",
        json={"workspace_id": stack.workspace_id, "content_program_id": stack.program_id, "niche": niche, **body},
    )
    assert started.status_code == 202, started.text
    return str(started.json()["cycle"]["cycle_id"])


@asynccontextmanager
async def video_run() -> AsyncIterator[VideoRun]:
    """A draft, zero-spend one-off run with a video intent, started through POST /v1/base/runs and driven."""
    async with base_stack("Desk Plant Care", desk_plant_rss_connector(), desk_plant_judge()) as stack:
        cycle_id = await _start_run(
            stack, "Desk Plant Care", mode="draft", max_cycle_spend_micros=0, video_intent=VIDEO_INTENT
        )
        await _drive(stack.runtime, cycle_id)
        cycle = (await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json()
        yield VideoRun(http=stack.http, runtime=stack.runtime, plane=stack.plane, cycle=cycle)


def _intelligence_jobs(program_id: str) -> int:
    """Count the program's intelligence jobs; synchronous, so async tests call it in a thread."""
    with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as connection:
        row = connection.execute(
            "SELECT count(*) FROM jobs WHERE content_program_id = %s AND job_type LIKE 'intelligence%%'",
            (program_id,),
        ).fetchone()
    assert row is not None
    return int(row[0])


@pytest.mark.asyncio
async def test_checked_brief_carries_the_video_intent() -> None:
    async with video_run() as run:
        outputs = run.cycle["outputs"]
        assert "brief_job_id" not in outputs
        research = (await run.http.get(f"/v1/intelligence/runs/{outputs['research_job_id']}")).json()
        assert research["state"] == "succeeded", research
        assert research["output"]["content_brief_id"] == outputs["research_brief_id"]
        for brief_id in (outputs["research_brief_id"], outputs["brief_id"]):
            brief = (await run.http.get(f"/v1/intelligence/briefs/{brief_id}")).json()
            assert brief["content"]["video_intent"] == VIDEO_INTENT
            assert brief["content"]["research_plan"]["status"] == "findings_unreviewed"
        checked = (await run.http.get(f"/v1/intelligence/briefs/{outputs['brief_id']}")).json()
        # The claims the evidence gate checked are the research run's own.
        assert checked["claim_ids"] and set(checked["claim_ids"]) <= set(research["output"]["claim_ids"])


@pytest.mark.asyncio
async def test_video_intent_run_reaches_creative_and_holds_with_a_production_plan() -> None:
    async with video_run() as run:
        cycle = run.cycle
        assert (cycle["state"], cycle["stage"]) == ("held", "creative"), cycle["timeline"][-1]["summary"]
        assert cycle["timeline"][-1]["summary"] == (
            "The production plan is ready; this stack cannot yet check rendered shots against the video's intent, "
            "so it made no video."
        )
        assert cycle["timeline"][-1]["detail"]["reason"] == "video_intent_production_unavailable"
        outputs = cycle["outputs"]
        creative = (await run.http.get(f"/v1/creative/runs/{outputs['creative_job_id']}")).json()
        assert creative["state"] == "denied"
        assert creative["output"]["denial_reason"] == "video_intent_production_unavailable"
        plan = creative["output"]["production_plan"]
        assert plan["video_intent"] == VIDEO_INTENT
        assert plan["render_status"] == plan["review_status"] == "not_run"
        planned = [action for shot in plan["shots"] for action in shot["required_actions"]]
        assert planned == VIDEO_INTENT["required_actions"]
        # The same plan is reachable through the control plane the base drives.
        creative_run = await run.plane.get_creative(outputs["creative_job_id"])
        assert creative_run is not None and creative_run.output["production_plan"] == plan


@pytest.mark.asyncio
async def test_offline_video_run_says_its_source_cannot_search_the_topic() -> None:
    # The offline fixture source has no structured video search, so research has no excerpt to draft claims from.
    async with base_stack("Desk Plant Care") as stack:
        cycle_id = await _start_run(
            stack, "Desk Plant Care", mode="draft", max_cycle_spend_micros=0, video_intent=VIDEO_INTENT
        )
        await _drive(stack.runtime, cycle_id)
        cycle = (await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json()
        summaries = [entry["summary"] for entry in cycle["timeline"]]
        # Held at the evidence gate with why; nothing is asked and no brief is written.
        assert (cycle["state"], cycle["stage"]) == ("held", "evidence_gate"), summaries[-1]
        assert summaries[-1] == TOPIC_ONLY
        assert "brief_id" not in cycle["outputs"]
        research = (await stack.http.get(f"/v1/intelligence/runs/{cycle['outputs']['research_job_id']}")).json()
        assert (research["output"]["claim_ids"], research["output"]["research_plan_status"]) == ([], "topic_only")


class _EmptyVideoConnector:
    """A video research source whose search finds nothing for the topic."""

    async def research(self, niche: str) -> list[ResearchFinding]:
        raise AssertionError("video research should search with its plan")

    async def research_video(self, request: VideoResearchRequest) -> list[ResearchFinding]:
        return []


@pytest.mark.asyncio
async def test_video_run_whose_research_finds_nothing_says_so() -> None:
    # The workflow refuses research that found nothing; the hold says so instead of the refusal code.
    async with base_stack("Desk Plant Care", _EmptyVideoConnector()) as stack:
        cycle_id = await _start_run(
            stack, "Desk Plant Care", mode="draft", max_cycle_spend_micros=0, video_intent=VIDEO_INTENT
        )
        await _drive(stack.runtime, cycle_id)
        cycle = (await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json()
        summaries = [entry["summary"] for entry in cycle["timeline"]]
        assert (cycle["state"], cycle["stage"]) == ("held", "research"), summaries[-1]
        assert summaries[-1] == NO_FINDINGS
        research = (await stack.http.get(f"/v1/intelligence/runs/{cycle['outputs']['research_job_id']}")).json()
        assert research["state"] == "denied"
        assert research["output"]["denial_reason"] == "video_research_no_findings"
        assert research["output"]["research_plan_status"] == "no_findings"


def _refused_search() -> ConfiguredRssResearchConnector:
    """A search that answers 403, next to a fixed feed that answers with nothing in it."""

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403) if request.url.path == "/search" else _rss("")

    return ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/rss.xml",),
        search_urls=("https://feeds.example/search?q={topic}",),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(answer)),
    )


@pytest.mark.asyncio
async def test_video_run_whose_research_fetch_fails_is_held_at_once_with_the_cause() -> None:
    async with base_stack("Desk Plant Care", _refused_search()) as stack:
        cycle_id = await _start_run(
            stack, "Desk Plant Care", mode="draft", max_cycle_spend_micros=0, video_intent=VIDEO_INTENT
        )
        # Held as soon as the run fails, not after the 15-minute deadline.
        await _drive(stack.runtime, cycle_id, timeout=30)
        cycle = (await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json()
        summaries = [entry["summary"] for entry in cycle["timeline"]]
        assert (cycle["state"], cycle["stage"]) == ("held", "research"), summaries[-1]
        assert summaries[-1] == FETCH_REFUSED
        first = cycle["outputs"]["research_job_id"]
        research = (await stack.http.get(f"/v1/intelligence/runs/{first}")).json()
        assert research["state"] == "failed"
        assert research["output"] == {"denial_reason": "source request failed with HTTP 403"}

        # The failed run has ended, so resume starts a new research attempt.
        resumed = await stack.http.post(f"/v1/base/cycles/{cycle_id}/resume")
        assert resumed.status_code == 200, resumed.text
        await _drive(stack.runtime, cycle_id, timeout=30)
        cycle = (await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json()
        assert (cycle["state"], cycle["stage"]) == ("held", "research")
        assert cycle["timeline"][-1]["summary"] == FETCH_REFUSED
        assert cycle["outputs"]["research_job_id"] != first
        assert await asyncio.to_thread(_intelligence_jobs, stack.program_id) == 2


NICHE = "Edge AI"
COMPUTING = "Edge AI spots faults on the factory floor"
ADVANTAGE = "AI skills are the new hiring edge"
KNIFE = "An AI coach for a sharper knife edge"
# Three senses of "edge". All share the topic's words, so only their meaning tells them apart.
ARTICLES = {
    COMPUTING: "Small models run on cameras and sensors, so nothing is sent to a data centre.",
    ADVANTAGE: "Recruiters say applicants who can use AI have an advantage over those who cannot.",
    KNIFE: "A phone app listens to the blade on the stone and suggests a better angle.",
}
PLAN_READY = (
    "The production plan is ready; this stack cannot yet check rendered shots against the video's intent, "
    "so it made no video."
)
USED_ONE_OF_TWO = "Research finished. It used 1 of the 2 sources it found: 1 was about something else."
NONE_ABOUT_TOPIC = "Research found 2 sources but could use none of them: 2 were about something else."
COULD_NOT_TELL = (
    "Research found 2 sources but could not tell whether any was about the topic, so it used none of them."
)
NO_JUDGE = (
    "Research found 2 sources, but no program is set to check that they are about the topic, so it used none of them."
)
CHECK_FAILED = "Research found 2 sources, but the check that they are about the topic failed, so it used none of them."
NO_TEXT = "Research found 2 sources, but none had text to check, so it used none of them."


def _address(title: str) -> str:
    return "https://feeds.example/" + title.lower().replace(" ", "-")


def _rss(items: str) -> httpx.Response:
    return httpx.Response(
        200, text=f"<rss><channel>{items}</channel></rss>", headers={"content-type": "application/rss+xml"}
    )


def _feed_of(items: str) -> ConfiguredRssResearchConnector:
    """A configured feed, which serves every goal, holding these items."""
    return ConfiguredRssResearchConnector(
        feed_urls=("https://feeds.example/rss.xml",),
        allowed_domains=frozenset({"feeds.example"}),
        timeout_seconds=2,
        max_response_bytes=10_000,
        client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda request: _rss(items))),
    )


def _fixed_feed(*titles: str, newest: str | None = None) -> ConfiguredRssResearchConnector:
    """A feed holding these articles. Only the newest has a date, which makes it the best opportunity."""
    now = format_datetime(datetime.now(UTC))
    return _feed_of("".join(
        f"<item><title>{title}</title><link>{_address(title)}</link><guid>{_address(title)}</guid>"
        f"<description>{ARTICLES[title]}</description>"
        f"{f'<pubDate>{now}</pubDate>' if title == newest else ''}</item>"
        for title in titles
    ))


def _scripted_judge(directory: Path) -> RelevanceJudge:
    return ScriptedJudge(lambda source: "sensors" in source.text)


def _program_judge(directory: Path) -> RelevanceJudge:
    """The same reading as the scripted judge's, by a real program."""
    return CommandRelevanceJudge(judge_program(directory, """
        result = {
            "contract_version": "RelevanceResult@v1",
            "judge_id": "test-program",
            "topic_meaning": "The program's meaning of " + request["topic"],
            "verdicts": [
                {
                    "verdict": "about" if "sensors" in source["text"] else "not_about",
                    "subject": "Subject of " + source["title"],
                }
                for source in request["sources"]
            ],
        }
    """))


def _unsure_judge(directory: Path) -> RelevanceJudge:
    return CommandRelevanceJudge(judge_program(directory, """
        result = {
            "contract_version": "RelevanceResult@v1",
            "judge_id": "test-program",
            "topic_meaning": "The program's meaning of " + request["topic"],
            "verdicts": [{"verdict": "unchecked"} for source in request["sources"]],
        }
    """))


def _crashing_judge(directory: Path) -> RelevanceJudge:
    """A program that has read the sources and dies before it answers."""
    return CommandRelevanceJudge(judge_program(directory, "os.kill(os.getpid(), signal.SIGSEGV)"))


def _no_judge(directory: Path) -> None:
    return None


def _left_out(title: str, verdict: str, subject: str) -> dict[str, str]:
    return {"title": title, "source_uri": _address(title), "verdict": verdict, "subject": subject}


def _stored(program_id: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """The addresses of all the program's evidence, and each of its claims with the addresses it rests on;
    synchronous, so async tests call it in a thread."""
    with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as connection:
        evidence = connection.execute(
            "SELECT source_uri FROM research_evidence WHERE content_program_id = %s ORDER BY source_uri", (program_id,)
        ).fetchall()
        claims = connection.execute(
            "SELECT c.claim_text, array_remove(array_agg(e.source_uri ORDER BY e.source_uri), NULL) FROM claims c"
            " LEFT JOIN claim_evidence link ON link.claim_id = c.id"
            " LEFT JOIN research_evidence e ON e.id = link.research_evidence_id"
            " WHERE c.content_program_id = %s GROUP BY c.id ORDER BY c.claim_text",
            (program_id,),
        ).fetchall()
    return [uri for (uri,) in evidence], [(text, uris) for text, uris in claims]


async def _edge_cycle(stack: BaseStack, *, video: bool = True, mode: str = "draft") -> dict[str, Any]:
    """Start a one-off run on the topic, drive it until it stops, and return its cycle."""
    cycle_id = await _start_run(
        stack, NICHE, mode=mode, max_cycle_spend_micros=0, **({"video_intent": VIDEO_INTENT} if video else {})
    )
    await _drive(stack.runtime, cycle_id)
    return dict((await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("judge", "judge_id", "meaning"),
    [
        (_scripted_judge, "scripted", "The scripted meaning of Edge AI"),
        (_program_judge, "test-program", "The program's meaning of Edge AI"),
    ],
    ids=["scripted", "program"],
)
async def test_only_a_source_about_the_topic_becomes_evidence_and_a_claim(
    judge: Callable[[Path], RelevanceJudge], judge_id: str, meaning: str, tmp_path: Path
) -> None:
    async with base_stack(NICHE, _fixed_feed(ADVANTAGE, COMPUTING), judge(tmp_path)) as stack:
        cycle = await _edge_cycle(stack)

        # The cycle went on past research, to where a video run stops on this stack.
        assert (cycle["state"], cycle["stage"]) == ("held", "creative"), cycle["timeline"][-1]["summary"]
        assert cycle["timeline"][-1]["summary"] == PLAN_READY
        finished = [entry for entry in cycle["timeline"] if entry["summary"].startswith("Research finished")]
        assert [entry["summary"] for entry in finished] == [USED_ONE_OF_TWO]
        assert finished[0]["detail"] == {
            "state": "running",
            "stage": "evidence_gate",
            "outcome": "kept",
            "judge_id": judge_id,
            "topic_meaning": meaning,
            "found": 2,
            "about": 1,
            "not_about": 1,
            "unchecked": 0,
            "not_considered": 0,
            "left_out": [_left_out(ADVANTAGE, "not_about", f"Subject of {ADVANTAGE}")],
        }
        assert await asyncio.to_thread(_stored, stack.program_id) == (
            [_address(COMPUTING)], [(ARTICLES[COMPUTING], [_address(COMPUTING)])],
        )


# One source about the topic and one not, for when nobody can say which is which.
UNCHECKED = [_left_out(COMPUTING, "unchecked", ""), _left_out(ADVANTAGE, "unchecked", "")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("feed", "judge", "sentence", "outcome", "judged_by", "left_out"),
    [
        (
            _fixed_feed(ADVANTAGE, KNIFE),
            _scripted_judge,
            NONE_ABOUT_TOPIC,
            "none_about_topic",
            ("scripted", "The scripted meaning of Edge AI"),
            [
                _left_out(ADVANTAGE, "not_about", f"Subject of {ADVANTAGE}"),
                _left_out(KNIFE, "not_about", f"Subject of {KNIFE}"),
            ],
        ),
        (
            _fixed_feed(COMPUTING, ADVANTAGE),
            _unsure_judge,
            COULD_NOT_TELL,
            "undecided",
            ("test-program", "The program's meaning of Edge AI"),
            UNCHECKED,
        ),
        (_fixed_feed(COMPUTING, ADVANTAGE), _no_judge, NO_JUDGE, "no_judge", ("", ""), UNCHECKED),
        (_fixed_feed(COMPUTING, ADVANTAGE), _crashing_judge, CHECK_FAILED, "check_unavailable", ("", ""), UNCHECKED),
        (
            _feed_of("".join(
                f"<item><link>https://feeds.example/bare-{n}</link><guid>bare-{n}</guid></item>" for n in (1, 2)
            )),
            _scripted_judge,
            NO_TEXT,
            "no_text",
            ("", ""),
            [
                {"title": "", "source_uri": f"https://feeds.example/bare-{n}", "verdict": "unchecked", "subject": ""}
                for n in (1, 2)
            ],
        ),
    ],
    ids=["all-off-topic", "undecided", "no-judge", "judge-crashes", "no-text"],
)
async def test_research_with_no_source_to_use_is_held_and_stores_nothing(
    feed: ConfiguredRssResearchConnector,
    judge: Callable[[Path], RelevanceJudge | None],
    sentence: str,
    outcome: str,
    judged_by: tuple[str, str],
    left_out: list[dict[str, str]],
    tmp_path: Path,
) -> None:
    off_topic = outcome == "none_about_topic"
    code = "research_none_about_topic" if off_topic else "research_relevance_not_checked"
    async with base_stack(NICHE, feed, judge(tmp_path)) as stack:
        cycle = await _edge_cycle(stack)

        assert (cycle["state"], cycle["stage"]) == ("held", "research"), cycle["timeline"][-1]["summary"]
        assert cycle["timeline"][-1]["summary"] == sentence
        assert cycle["timeline"][-1]["detail"] == {
            "state": "held",
            "stage": "research",
            "reason": code,
            "outcome": outcome,
            "judge_id": judged_by[0],
            "topic_meaning": judged_by[1],
            "found": 2,
            "about": 0,
            "not_about": 2 if off_topic else 0,
            "unchecked": 0 if off_topic else 2,
            "not_considered": 0,
            "left_out": left_out,
        }
        first = cycle["outputs"]["research_job_id"]
        research = (await stack.http.get(f"/v1/intelligence/runs/{first}")).json()
        assert (research["state"], research["output"]["denial_reason"]) == ("denied", code)

        # The refused run has ended, so a resume researches again; nothing has changed, so neither does the answer.
        resumed = await stack.http.post(f"/v1/base/cycles/{cycle['cycle_id']}/resume")
        assert resumed.status_code == 200, resumed.text
        await _drive(stack.runtime, cycle["cycle_id"])
        cycle = (await stack.http.get(f"/v1/base/cycles/{cycle['cycle_id']}")).json()
        assert (cycle["state"], cycle["stage"]) == ("held", "research")
        assert cycle["timeline"][-1]["summary"] == sentence
        assert cycle["outputs"]["research_job_id"] != first
        assert await asyncio.to_thread(_intelligence_jobs, stack.program_id) == 2
        assert await asyncio.to_thread(_stored, stack.program_id) == ([], [])


@pytest.mark.asyncio
async def test_a_goal_without_a_video_intent_uses_only_sources_about_its_topic() -> None:
    judge = ScriptedJudge(lambda source: "sensors" in source.text)
    async with base_stack(NICHE, _fixed_feed(ADVANTAGE, COMPUTING), judge) as stack:
        cycle = await _edge_cycle(stack, video=False)

        summaries = [entry["summary"] for entry in cycle["timeline"]]
        assert cycle["state"] == "completed", summaries[-1]
        finished = next(entry for entry in cycle["timeline"] if entry["summary"] == USED_ONE_OF_TWO)
        assert finished["detail"]["left_out"] == [_left_out(ADVANTAGE, "not_about", f"Subject of {ADVANTAGE}")]
        evidence, claims = await asyncio.to_thread(_stored, stack.program_id)
        assert evidence == [_address(COMPUTING)]
        assert [uris for _, uris in claims] == [[_address(COMPUTING)]]
        # Without an intent there is no objective to go by, only the niche.
        assert [topic for topic, _ in judge.asked] == [RelevanceTopic(NICHE, "", "en")]


@pytest.mark.asyncio
async def test_a_goal_without_a_video_intent_is_held_when_no_source_is_about_its_topic(tmp_path: Path) -> None:
    async with base_stack(NICHE, _fixed_feed(ADVANTAGE, KNIFE), _scripted_judge(tmp_path)) as stack:
        cycle = await _edge_cycle(stack, video=False)

        assert (cycle["state"], cycle["stage"]) == ("held", "research"), cycle["timeline"][-1]["summary"]
        assert cycle["timeline"][-1]["summary"] == NONE_ABOUT_TOPIC
        assert cycle["timeline"][-1]["detail"]["reason"] == "research_none_about_topic"
        assert await asyncio.to_thread(_stored, stack.program_id) == ([], [])


def _brief_rests_on(brief_id: str) -> tuple[list[str], list[str]]:
    """The addresses behind a brief's claims, and those of the evidence its script was given; synchronous, so
    async tests call it in a thread."""
    with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as connection:
        claims = connection.execute(
            "SELECT DISTINCT e.source_uri FROM content_brief_versions b"
            " JOIN claim_evidence link ON b.claim_ids ? link.claim_id::text"
            " JOIN research_evidence e ON e.id = link.research_evidence_id WHERE b.id = %s ORDER BY 1",
            (brief_id,),
        ).fetchall()
        script = connection.execute(
            "SELECT DISTINCT e.source_uri FROM script_versions s"
            " JOIN research_evidence e ON s.evidence_ids ? e.id::text WHERE s.content_brief_id = %s ORDER BY 1",
            (brief_id,),
        ).fetchall()
    return [uri for (uri,) in claims], [uri for (uri,) in script]


class _Upgrade:
    """Whether sources are judged yet. Before, research used every item and recorded no check of them."""

    done = False

    def judge(self) -> ScriptedJudge:
        return ScriptedJudge(lambda source: not self.done or "sensors" in source.text)


@pytest.fixture
def upgrade(monkeypatch: pytest.MonkeyPatch) -> _Upgrade:
    upgrade = _Upgrade()
    invoke = ResearchAgentRuntime.invoke

    async def as_of_then(
        self: ResearchAgentRuntime, invocation: AgentInvocation, context: AgentExecutionContext
    ) -> dict[str, Any]:
        output = await invoke(self, invocation, context)
        if not upgrade.done:
            del output["relevance"]
        return output

    monkeypatch.setattr(ResearchAgentRuntime, "invoke", as_of_then)
    return upgrade


@pytest.mark.asyncio
async def test_a_judged_claim_does_not_rest_on_evidence_from_before_sources_were_judged(upgrade: _Upgrade) -> None:
    feed = _fixed_feed(ADVANTAGE, COMPUTING, KNIFE, newest=COMPUTING)
    everything = sorted(map(_address, ARTICLES))
    async with base_stack(NICHE, feed, upgrade.judge()) as stack:
        old = await _edge_cycle(stack, video=False)
        assert old["state"] == "completed", old["timeline"][-1]["summary"]
        assert await asyncio.to_thread(_brief_rests_on, old["outputs"]["brief_id"]) == (everything, everything)

        # The same headline comes first again, which on an ordinary topic proposes the same claim again.
        upgrade.done = True
        new = await _edge_cycle(stack, video=False)
        summaries = [entry["summary"] for entry in new["timeline"]]
        assert new["state"] == "completed", summaries[-1]
        assert (
            "Research finished. It used 1 of the 3 sources it found: 2 were about something else." in summaries
        )
        assert await asyncio.to_thread(_brief_rests_on, new["outputs"]["brief_id"]) == (
            [_address(COMPUTING)], [_address(COMPUTING)],
        )
        # The earlier check of the claim rested on those articles, so the new claim is checked for itself.
        assert "The research claims were already checked by ai:fixture-approver." not in summaries
        _, claims = await asyncio.to_thread(_stored, stack.program_id)
        assert sorted(uris for _, uris in claims) == sorted([everything, [_address(COMPUTING)]])


async def _asked(stack: BaseStack, cycle: dict[str, Any]) -> dict[str, Any]:
    """The evidence request the cycle waits on."""
    assert (cycle["state"], cycle["stage"]) == ("waiting", "evidence_gate"), cycle["timeline"][-1]["summary"]
    approval = dict((await stack.http.get(f"/v1/base/approvals/{cycle['pending_approval_id']}")).json())
    assert approval["gate"] == "evidence"
    return approval


async def _answer(stack: BaseStack, approval: dict[str, Any], action: str, **body: Any) -> None:
    decided = await stack.http.post(
        f"/v1/base/approvals/{approval['approval_id']}/decision",
        json={"action": action, "reason": "Read it", "subject_sha256": approval["subject_sha256"], **body},
    )
    assert decided.status_code == 200, decided.text


def _claim_statuses(program_id: str) -> dict[str, str]:
    with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as connection:
        rows = connection.execute(
            "SELECT id::text, verification_status FROM claims WHERE content_program_id = %s", (program_id,)
        ).fetchall()
    return {claim_id: status for claim_id, status in rows}


@pytest.mark.asyncio
async def test_a_claim_turned_down_before_sources_were_judged_stays_turned_down(upgrade: _Upgrade) -> None:
    feed = _fixed_feed(ADVANTAGE, COMPUTING, KNIFE, newest=COMPUTING)
    async with base_stack(NICHE, feed, upgrade.judge()) as stack:
        asked = await _asked(stack, await _edge_cycle(stack, video=False, mode="approval"))
        claim, = asked["subject"]["claims"]
        await _answer(stack, asked, "reject", rejected_claim_ids=[claim["claim_id"]])

        upgrade.done = True
        # Neither a person nor the automated reviewer is asked about the same headline again.
        for mode in ("approval", "draft"):
            cycle = await _edge_cycle(stack, video=False, mode=mode)
            assert (cycle["state"], cycle["stage"]) == ("held", "evidence_gate"), cycle["timeline"][-1]["summary"]
            assert cycle["timeline"][-1]["summary"] == "Every claim this cycle's research found was turned down."
            assert await stack.runtime.store.list_approvals(cycle_id=cycle["cycle_id"]) == []
        assert await asyncio.to_thread(_claim_statuses, stack.program_id) == {claim["claim_id"]: "rejected"}


@pytest.mark.asyncio
async def test_a_claim_approved_before_sources_were_judged_is_asked_about_once_more(upgrade: _Upgrade) -> None:
    feed = _fixed_feed(ADVANTAGE, COMPUTING, KNIFE, newest=COMPUTING)
    async with base_stack(NICHE, feed, upgrade.judge()) as stack:
        asked = await _asked(stack, await _edge_cycle(stack, video=False, mode="approval"))
        old, = asked["subject"]["claims"]
        assert old["supporting"] == 3
        await _answer(stack, asked, "approve")

        # That approval may have rested on the other two articles, so it does not cover the judged claim.
        upgrade.done = True
        asked = await _asked(stack, await _edge_cycle(stack, video=False, mode="approval"))
        new, = asked["subject"]["claims"]
        assert (new["text"], new["supporting"]) == (old["text"], 1)
        assert new["claim_id"] != old["claim_id"]
        await _answer(stack, asked, "approve")

        # Once, and not again.
        cycle = await _edge_cycle(stack, video=False, mode="approval")
        assert (cycle["state"], cycle["stage"]) == ("waiting", "create_gate"), cycle["timeline"][-1]["summary"]
        assert "The research claims were already checked by owner." in [e["summary"] for e in cycle["timeline"]]


async def _approve_through(stack: BaseStack, cycle_id: str, gates: tuple[str, ...]) -> dict[str, Any]:
    """Drive the cycle, the owner approving each gate in turn as it waits there; returns the cycle at the end."""
    for gate in gates:
        await _drive(stack.runtime, cycle_id)
        cycle = (await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json()
        assert cycle["state"] == "waiting", cycle["timeline"][-1]["summary"]
        approval = (await stack.http.get(f"/v1/base/approvals/{cycle['pending_approval_id']}")).json()
        assert approval["gate"] == gate
        decided = await stack.http.post(
            f"/v1/base/approvals/{approval['approval_id']}/decision",
            json={"action": "approve", "reason": "Checked", "subject_sha256": approval["subject_sha256"]},
        )
        assert decided.status_code == 200, decided.text
    await _drive(stack.runtime, cycle_id)
    return dict((await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json())


@pytest.mark.asyncio
async def test_ordinary_cycle_runs_research_once() -> None:
    niche = "Urban gardening"
    async with base_stack(niche) as stack:
        cycle_id = await _start_run(stack, niche, mode="approval", max_cycle_spend_micros=0)
        cycle = await _approve_through(stack, cycle_id, ("evidence", "create"))
        summaries = [entry["summary"] for entry in cycle["timeline"]]
        assert cycle["state"] == "completed", summaries[-1]
        # One research run per cycle: the brief step fetched nothing again.
        assert await asyncio.to_thread(_intelligence_jobs, stack.program_id) == 1
        assert "The brief is written from the checked claims." in summaries
        assert "brief_job_id" not in cycle["outputs"]
        brief = (await stack.http.get(f"/v1/intelligence/briefs/{cycle['outputs']['brief_id']}")).json()
        research = (await stack.http.get(f"/v1/intelligence/runs/{cycle['outputs']['research_job_id']}")).json()
        assert brief["claim_ids"] and set(brief["claim_ids"]) <= set(research["output"]["claim_ids"])


@pytest.mark.asyncio
async def test_second_ordinary_cycle_finds_its_claim_already_checked_by_owner() -> None:
    niche = "Urban gardening"
    async with base_stack(niche) as stack:
        first_id = await _start_run(stack, niche, mode="approval", max_cycle_spend_micros=0)
        first = await _approve_through(stack, first_id, ("evidence", "create"))
        assert first["state"] == "completed", first["timeline"][-1]["summary"]
        # The next cycle's research proposes the same claim again (same topic, same claim row), which the
        # owner already checked: the evidence gate asks nothing and the brief requires that claim.
        second_id = await _start_run(stack, niche, mode="approval", max_cycle_spend_micros=0)
        second = await _approve_through(stack, second_id, ("create",))
        summaries = [entry["summary"] for entry in second["timeline"]]
        assert second["state"] == "completed", summaries[-1]
        assert "The research claims were already checked by owner." in summaries
        assert await asyncio.to_thread(_intelligence_jobs, stack.program_id) == 2
        outputs = second["outputs"]
        research = (await stack.http.get(f"/v1/intelligence/runs/{outputs['research_job_id']}")).json()
        brief = (await stack.http.get(f"/v1/intelligence/briefs/{outputs['brief_id']}")).json()
        assert brief["claim_ids"] and set(brief["claim_ids"]) <= set(research["output"]["claim_ids"])
