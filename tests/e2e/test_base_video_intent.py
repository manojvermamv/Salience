"""A one-off video run through the base carries its intent past research (Temporal + RSS fixture)."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx
import pytest
from temporalio.client import Client

from salience.agents.fixtures import fixture_agent_service
from salience.api.app import create_app
from salience.api.dependencies import TemporalControlPlane
from salience.base.runtime import BaseRuntime, postgres_runtime
from salience.creative.repository import CreativeRepository
from salience.intelligence.repository import IntelligenceRepository
from salience.workflows.creative import CreativeWorkflowState
from salience.workflows.intelligence import IntelligenceWorkflowState
from salience.workflows.jobs import WorkflowScenarioState
from salience.workflows.persistence import CanonicalJobStore
from salience.workflows.worker import build_deployable_worker
from support.video_fixtures import VIDEO_INTENT, desk_plant_rss_connector

TOKEN = "base-video-test"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "X-Salience-Scopes": "control:read,control:write"}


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
async def video_run() -> AsyncIterator[VideoRun]:
    """A draft, zero-spend one-off run with a video intent, started through POST /v1/base/runs and driven."""
    database_url = os.environ["TEST_DATABASE_URL"]
    target = os.environ["TEST_TEMPORAL_TARGET"]
    queue = f"base-video-{uuid4()}"
    temporal = await Client.connect(target)
    store = CanonicalJobStore(database_url)
    repository = IntelligenceRepository(database_url)
    plane = TemporalControlPlane(database_url=database_url, temporal_target=target, task_queue=queue)
    runtime = postgres_runtime(plane, database_url.replace("postgresql://", "postgresql+asyncpg://"))
    app = create_app(control_token=TOKEN, control_plane=plane, base_runtime=runtime)
    # One queue serves research, brief and creative runs, as the deployable worker does.
    worker = build_deployable_worker(
        temporal,
        task_queue=queue,
        dummy_state=WorkflowScenarioState(),
        intelligence_state=IntelligenceWorkflowState(
            store=store, repository=repository, agents=fixture_agent_service(research_connector=desk_plant_rss_connector())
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
            await http.post(
                f"/v1/workspaces/{wid}/programs",
                json={"slug": "plants", "niche": "Desk Plant Care", "name": "Desk Plant Care"},
            )
        ).json()
        started = await http.post(
            "/v1/base/runs",
            json={
                "workspace_id": wid,
                "content_program_id": program["content_program_id"],
                "niche": "Desk Plant Care",
                "mode": "draft",
                "max_cycle_spend_micros": 0,
                "video_intent": VIDEO_INTENT,
            },
        )
        assert started.status_code == 202, started.text
        cycle_id = started.json()["cycle"]["cycle_id"]
        await _drive(runtime, cycle_id)
        cycle = (await http.get(f"/v1/base/cycles/{cycle_id}")).json()
        yield VideoRun(http=http, runtime=runtime, plane=plane, cycle=cycle)


@pytest.mark.asyncio
async def test_brief_stage_run_carries_the_video_intent() -> None:
    async with video_run() as run:
        outputs = run.cycle["outputs"]
        brief_job_id = (await run.runtime.store.get_cycle(run.cycle["cycle_id"])).data["brief_job_id"]
        for job_id in (outputs["research_job_id"], brief_job_id):
            # Without the intent the brief run asked the RSS source for unstructured research, which
            # it refuses, so the brief stage never finished.
            job = (await run.http.get(f"/v1/intelligence/runs/{job_id}")).json()
            assert job["state"] == "succeeded", job
            brief = (await run.http.get(f"/v1/intelligence/briefs/{job['output']['content_brief_id']}")).json()
            assert brief["content"]["video_intent"] == VIDEO_INTENT
            assert brief["content"]["research_plan"]["status"] == "findings_unreviewed"


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Pipeline gap: the brief run fetches again, its excerpt claim's fingerprint includes the new "
        "research_evidence ids, so it proposes a fresh unverified claim instead of the one the evidence "
        "gate verified; the brief has no verified claims and the cycle holds at the brief."
    ),
)
@pytest.mark.asyncio
async def test_video_intent_run_reaches_creative_and_holds_with_a_production_plan() -> None:
    async with video_run() as run:
        cycle = run.cycle
        assert (cycle["state"], cycle["stage"]) == ("held", "creative"), cycle["timeline"][-1]["summary"]
        assert cycle["timeline"][-1]["summary"] == (
            "The creative step was refused: video_intent_production_unavailable."
        )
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
