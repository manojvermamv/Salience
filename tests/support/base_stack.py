"""The API with the base on PostgreSQL and Temporal, and a worker beside it, for tests of whole cycles."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx
from temporalio.client import Client

from salience.agents.fixtures import fixture_agent_service
from salience.api.app import create_app
from salience.api.dependencies import TemporalControlPlane
from salience.base.runtime import BaseRuntime, postgres_runtime
from salience.creative.repository import CreativeRepository
from salience.intelligence.repository import IntelligenceRepository
from salience.posting.contracts import Place
from salience.research.claim_judge import ClaimJudge
from salience.research.contracts import ResearchConnector
from salience.research.proving import ReadsArticles
from salience.research.relevance import RelevanceJudge
from salience.studio.board import Studio, ToolBoard
from salience.studio.postgres import PostgresStudioStore
from salience.workflows.creative import CreativeWorkflowState
from salience.workflows.intelligence import IntelligenceWorkflowState
from salience.workflows.jobs import WorkflowScenarioState
from salience.workflows.persistence import CanonicalJobStore
from salience.workflows.video_steps import VideoWorkflowState
from salience.workflows.worker import build_deployable_worker

TOKEN = "base-video-test"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "X-Salience-Scopes": "control:read,control:write"}


@dataclass
class BaseStack:
    http: httpx.AsyncClient
    runtime: BaseRuntime
    plane: TemporalControlPlane
    workspace_id: str
    program_id: str


async def drive(runtime: BaseRuntime, cycle_id: str, timeout: float = 120.0) -> None:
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
    claim_judge: ClaimJudge | None = None,
    article_reader: ReadsArticles | None = None,
    video_state: VideoWorkflowState | None = None,
    places: Mapping[str, Place] | None = None,
) -> AsyncIterator[BaseStack]:
    """The API with the base on Postgres and Temporal, a worker, and a fresh workspace with one program. With
    `video_state` it also makes videos, and with `places` it posts them."""
    database_url = os.environ["TEST_DATABASE_URL"]
    target = os.environ["TEST_TEMPORAL_TARGET"]
    queue = f"base-e2e-{uuid4()}"
    temporal = await Client.connect(target)
    store = CanonicalJobStore(database_url)
    repository = IntelligenceRepository(database_url)
    plane = TemporalControlPlane(database_url=database_url, temporal_target=target, task_queue=queue)
    studio = None
    if video_state is not None:
        bench = video_state.maker.bench

        studio = Studio(PostgresStudioStore(database_url), bench.files, ToolBoard(bench.folder.parent / "tools.json"))
    runtime = postgres_runtime(
        plane, database_url.replace("postgresql://", "postgresql+asyncpg://"), studio=studio, places=places
    )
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
            claim_judge=claim_judge,
            article_reader=article_reader,
        ),
        creative_state=CreativeWorkflowState(
            store=store,
            intelligence_repository=repository,
            creative_repository=CreativeRepository(database_url),
            agents=fixture_agent_service(),
        ),
        video_state=video_state,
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


async def start_run(stack: BaseStack, niche: str, **body: Any) -> str:
    """Start a one-off run through POST /v1/base/runs; returns its cycle id."""
    started = await stack.http.post(
        "/v1/base/runs",
        json={"workspace_id": stack.workspace_id, "content_program_id": stack.program_id, "niche": niche, **body},
    )
    assert started.status_code == 202, started.text
    return str(started.json()["cycle"]["cycle_id"])


async def approve(stack: BaseStack, cycle_id: str, gate: str) -> dict[str, Any]:
    """The owner approves the request that the cycle waits on at this gate; returns the request."""
    cycle = (await stack.http.get(f"/v1/base/cycles/{cycle_id}")).json()
    assert cycle["state"] == "waiting", cycle["timeline"][-1]["summary"]
    approval = dict((await stack.http.get(f"/v1/base/approvals/{cycle['pending_approval_id']}")).json())
    assert approval["gate"] == gate
    decided = await stack.http.post(
        f"/v1/base/approvals/{approval['approval_id']}/decision",
        json={"action": "approve", "reason": "Checked", "subject_sha256": approval["subject_sha256"]},
    )
    assert decided.status_code == 200, decided.text
    return approval
