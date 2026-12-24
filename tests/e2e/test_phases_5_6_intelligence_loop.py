import asyncio
import os
from typing import Any
from uuid import uuid4

import pytest
from temporalio import activity, workflow
from temporalio.client import Client, WorkflowFailureError
from temporalio.exceptions import ActivityError
from temporalio.worker import Replayer, Worker

from salience.agents.fixtures import fixture_agent_service
from salience.intelligence.repository import IntelligenceRepository
from salience.research.contracts import ResearchFinding, FeedsNotUsable, VideoResearchRequest
from salience.workflows.intelligence import (
    INTELLIGENCE_WORKFLOW_TYPE,
    IntelligenceLoopRequest,
    IntelligenceLoopResult,
    IntelligenceLoopWorkflow,
    IntelligenceWorkflowState,
    _execute_stage,
    build_intelligence_worker,
)
from salience.workflows.persistence import CanonicalJobStore


@pytest.mark.asyncio
async def test_niche_to_selected_content_brief_has_complete_lineage() -> None:
    database_url = os.environ["TEST_DATABASE_URL"]
    temporal_client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    store = CanonicalJobStore(database_url)
    workspace = await store.create_workspace(
        slug=f"full-loop-{uuid4().hex}", display_name="Full intelligence loop"
    )
    program = await store.create_content_program(
        workspace_id=workspace.workspace_id,
        slug="loop",
        name="Loop",
        niche="Urban gardening",
    )
    task_queue = f"salience-full-loop-{uuid4()}"
    workflow_id = f"full-loop-{uuid4()}"
    run = await store.create_intelligence_run(
        workflow_run_id=workflow_id,
        task_queue=task_queue,
        workspace_id=workspace.workspace_id,
        content_program_id=program.content_program_id,
        niche="Urban gardening",
        idempotency_key=f"full-loop-{uuid4()}",
        dry_run=True,
    )
    worker = build_intelligence_worker(
        temporal_client,
        task_queue=task_queue,
        state=IntelligenceWorkflowState(
            store=store,
            repository=IntelligenceRepository(database_url),
            agents=fixture_agent_service(),
        ),
    )
    task = asyncio.create_task(worker.run())
    try:
        result = await (
            await temporal_client.start_workflow(
                IntelligenceLoopWorkflow.run,
                IntelligenceLoopRequest(
                    workspace_id=workspace.workspace_id,
                    content_program_id=program.content_program_id,
                    niche="Urban gardening",
                    idempotency_key=f"ignored-by-existing-job-{uuid4()}",
                    dry_run=True,
                ),
                id=workflow_id,
                task_queue=task_queue,
            )
        ).result()
    finally:
        await asyncio.wait_for(worker.shutdown(), timeout=10)
        await asyncio.wait_for(task, timeout=10)

    assert result.content_brief_id
    lineage = await IntelligenceRepository(database_url).lineage_for_brief(result.content_brief_id)
    assert lineage["source_ids"] and lineage["fetch_ids"] and lineage["signal_ids"]
    assert lineage["opportunity_id"] in result.opportunity_ids
    assert lineage["package_id"] == result.selected_package_id
    assert result.lead_agent_run_id
    # Only a video run records its research plan's status.
    assert result.research_plan_status is None


REFUSED = "The news source feeds.example answered with an error (HTTP 403)."


class _RefusingSource:
    """A research source whose every request is refused, as a feed that answers 403 is."""

    async def research(self, niche: str) -> list[ResearchFinding]:
        raise FeedsNotUsable(REFUSED)

    async def research_video(self, request: VideoResearchRequest) -> list[ResearchFinding]:
        raise FeedsNotUsable(REFUSED)


@pytest.mark.asyncio
async def test_research_run_whose_fetch_fails_is_recorded_failed_with_its_cause() -> None:
    database_url = os.environ["TEST_DATABASE_URL"]
    temporal_client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    store = CanonicalJobStore(database_url)
    workspace = await store.create_workspace(slug=f"failed-fetch-{uuid4().hex}", display_name="Failed fetch")
    program = await store.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="Urban gardening"
    )
    task_queue = f"salience-failed-fetch-{uuid4()}"
    workflow_id = f"failed-fetch-{uuid4()}"
    run = await store.create_intelligence_run(
        workflow_run_id=workflow_id,
        task_queue=task_queue,
        workspace_id=workspace.workspace_id,
        content_program_id=program.content_program_id,
        niche="Urban gardening",
        idempotency_key=f"failed-fetch-{uuid4()}",
        dry_run=True,
    )
    worker = build_intelligence_worker(
        temporal_client,
        task_queue=task_queue,
        state=IntelligenceWorkflowState(
            store=store,
            repository=IntelligenceRepository(database_url),
            agents=fixture_agent_service(research_connector=_RefusingSource()),
        ),
    )
    async with worker:
        handle = await temporal_client.start_workflow(
            IntelligenceLoopWorkflow.run,
            IntelligenceLoopRequest(
                workspace_id=workspace.workspace_id,
                content_program_id=program.content_program_id,
                niche="Urban gardening",
                idempotency_key=f"ignored-by-existing-job-{uuid4()}",
            ),
            id=workflow_id,
            task_queue=task_queue,
        )
        result = await asyncio.wait_for(handle.result(), timeout=30)

    # The run ends, and says why, instead of staying "running" with an empty output.
    assert (result.state, result.denial_reason) == ("failed", REFUSED)
    snapshot = await store.job_snapshot(str(run.job_id))
    assert snapshot is not None
    assert (snapshot.state, snapshot.output_payload) == ("failed", {"denial_reason": REFUSED, "failure_code": "feeds_not_usable"})
    await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(await handle.fetch_history())


@pytest.mark.asyncio
async def test_research_run_that_cannot_be_recorded_failed_still_ends() -> None:
    database_url = os.environ["TEST_DATABASE_URL"]
    client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    queue = f"salience-no-job-{uuid4()}"
    worker = build_intelligence_worker(
        client,
        task_queue=queue,
        state=IntelligenceWorkflowState(
            store=CanonicalJobStore(database_url),
            repository=IntelligenceRepository(database_url),
            agents=fixture_agent_service(),
        ),
    )
    async with worker:
        # No job row: the stage fails for want of one, and so would every attempt to record the failure.
        handle = await client.start_workflow(
            IntelligenceLoopWorkflow.run,
            IntelligenceLoopRequest(workspace_id="w", content_program_id="p", niche="n", idempotency_key="k"),
            id=f"no-job-{uuid4()}",
            task_queue=queue,
        )
        try:
            with pytest.raises(WorkflowFailureError) as failed:
                await asyncio.wait_for(handle.result(), timeout=20)
        except TimeoutError:
            await handle.terminate("the test run did not end")
            raise

    # It ends with the stage's own failure.
    cause = failed.value.cause
    assert isinstance(cause, ActivityError)
    assert cause.activity_type == "salience.intelligence.fetch"
    await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(await handle.fetch_history())


@workflow.defn(name=INTELLIGENCE_WORKFLOW_TYPE, sandboxed=False)
class _ResearchBeforeFailuresWereRecorded:
    """The research workflow as it ran before a failed stage was recorded: the failure ended the workflow."""

    @workflow.run
    async def run(self, request: IntelligenceLoopRequest) -> IntelligenceLoopResult:
        await _execute_stage("salience.intelligence.fetch", request)
        raise AssertionError("the fetch stage always fails here")


@activity.defn(name="salience.intelligence.fetch")
async def _refused_fetch(request: IntelligenceLoopRequest) -> dict[str, Any]:
    raise FeedsNotUsable(REFUSED)


@pytest.mark.asyncio
async def test_research_history_from_before_failures_were_recorded_still_replays() -> None:
    client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    queue = f"salience-research-history-{uuid4()}"
    request = IntelligenceLoopRequest(workspace_id="w", content_program_id="p", niche="n", idempotency_key="k")
    async with Worker(
        client, task_queue=queue, workflows=[_ResearchBeforeFailuresWereRecorded], activities=[_refused_fetch]
    ):
        handle = await client.start_workflow(
            _ResearchBeforeFailuresWereRecorded.run, request, id=f"research-history-{uuid4()}", task_queue=queue
        )
        with pytest.raises(WorkflowFailureError):
            await asyncio.wait_for(handle.result(), timeout=30)

    # A run that failed before the update fails the same way on replay: it records nothing new.
    await Replayer(workflows=[IntelligenceLoopWorkflow]).replay_workflow(await handle.fetch_history())


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["fixture", "empty", "rss"])
async def test_video_intake_api_persists_intent_and_creative_holds_without_renderer(source):
    import httpx
    import psycopg
    from pydantic import ValidationError

    from salience.api.app import create_app
    from salience.api.dependencies import TemporalControlPlane
    from salience.creative.repository import CreativeRepository
    from salience.intelligence.video_intent import VideoIntent
    from salience.workflows.creative import CreativeWorkflowState, build_creative_worker
    from support.video_fixtures import VIDEO_INTENT, desk_plant_judge, desk_plant_rss_connector

    database_url = os.environ["TEST_DATABASE_URL"]
    target = os.environ["TEST_TEMPORAL_TARGET"]
    queue = f"video-intent-{uuid4()}"
    temporal = await Client.connect(target)
    store = CanonicalJobStore(database_url)
    repository = IntelligenceRepository(database_url)
    # Research and creative runs start through the base, which calls the control plane in-process;
    # the HTTP app is used only for setup and the kept read routes.
    plane = TemporalControlPlane(database_url=database_url, temporal_target=target, task_queue=queue)
    app = create_app(control_token="video-test", control_plane=plane)
    intent = dict(VIDEO_INTENT)
    class EmptyVideoConnector:
        async def research(self, niche):
            raise AssertionError("structured research should receive a plan")

        async def research_video(self, request):
            assert request.region == "GB"
            return []

    connector = judge = None
    if source == "empty":
        connector = EmptyVideoConnector()
    elif source == "rss":
        connector, judge = desk_plant_rss_connector(), desk_plant_judge()

    intel_worker = build_intelligence_worker(
        temporal, task_queue=queue,
        state=IntelligenceWorkflowState(
            store=store,
            repository=repository,
            agents=fixture_agent_service(research_connector=connector, relevance_judge=judge),
        ),
    )
    creative_queue = f"{queue}-creative"
    creative_worker = build_creative_worker(
        temporal, task_queue=creative_queue,
        state=CreativeWorkflowState(
            store=store, intelligence_repository=repository,
            creative_repository=CreativeRepository(database_url), agents=fixture_agent_service(),
        ),
    )
    headers = {"Authorization": "Bearer video-test", "X-Salience-Scopes": "control:read,control:write"}
    async with intel_worker, creative_worker, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers,
    ) as http:
        workspace = (await http.post("/v1/workspaces", json={"slug": queue, "display_name": queue})).json()
        wid = workspace["workspace_id"]
        program = (await http.post(
            f"/v1/workspaces/{wid}/programs",
            json={"slug": "plants", "niche": "Desk Plant Care", "name": "Desk Plant Care"},
        )).json()
        pid = program["content_program_id"]
        request = {
            "workspace_id": wid, "content_program_id": pid, "niche": "Desk Plant Care",
            "idempotency_key": queue, "dry_run": True,
        }

        def video(value):
            # The base passes a validated intent to the control plane the same way.
            return VideoIntent.model_validate(value).model_dump(mode="json")

        started = await plane.start_intelligence(**request, video_intent=video(intent))
        job_id = started.job_id
        workflow_id = await store.workflow_run_id_for_job(job_id)
        await asyncio.wait_for(temporal.get_workflow_handle(workflow_id).result(), timeout=30)
        retrieved = (await http.get(f"/v1/intelligence/runs/{job_id}")).json()
        if source == "empty":
            assert retrieved["state"] == "denied"
            assert retrieved["output"]["denial_reason"] == "video_research_no_findings"
            assert retrieved["output"]["research_plan_status"] == "no_findings"
            assert not retrieved["output"].get("content_brief_id")
            return
        assert retrieved["state"] == "succeeded"
        brief_id = retrieved["output"]["content_brief_id"]
        brief = (await http.get(f"/v1/intelligence/briefs/{brief_id}")).json()["content"]
        assert brief["video_intent"] == intent
        assert brief["research_plan"]["status"] == (
            "findings_unreviewed" if source == "rss" else "topic_only"
        )
        assert retrieved["output"]["research_plan_status"] == brief["research_plan"]["status"]
        if source == "rss":
            package = brief["strategic_package"]
            # The goal's own topic: no source's headline is in the brief.
            assert package["research_focus"] == brief["topic"] == "Desk Plant Care"
            assert package["research_review_status"] == "unverified"
            lineage = await repository.lineage_for_brief(brief_id)
            assert len(retrieved["output"]["opportunity_ids"]) == 2
            with psycopg.connect(database_url) as db:
                matches = db.execute(
                    "SELECT research_evidence_id::text FROM signal_support "
                    "WHERE signal_id = ANY(%s::uuid[])",
                    (lineage["signal_ids"],),
                ).fetchall()
            assert len(matches) == 1
            assert package["research_evidence_ids"] == [matches[0][0]]
            assert brief["required_claims"] == []
            proposal, = brief["claim_review_queue"]
            assert proposal["status"] == "unverified"
            assert proposal["claim_text"] in brief["prohibited_claims"]
            assert proposal["source_excerpts"] == [{
                "evidence_id": matches[0][0], "field": "summary", "text": proposal["claim_text"],
            }]
            with psycopg.connect(database_url) as db:
                assert db.execute(
                    "SELECT c.verification_status, link.research_evidence_id::text "
                    "FROM claims c JOIN claim_evidence link ON link.claim_id = c.id "
                    "WHERE c.id = %s", (proposal["claim_id"],),
                ).fetchall() == [("unverified", matches[0][0])]
        assert "Water drains from the pot" in brief["creative_direction"]
        assert brief["format"] == "live_action_style"
        with psycopg.connect(database_url) as db:
            assert db.execute("SELECT input_payload FROM jobs WHERE id = %s", (job_id,)).fetchone()[0]["video_intent"] == intent

        replay = await plane.start_intelligence(**request, video_intent=video(intent))
        assert replay.job_id == job_id
        conflict = {**intent, "duration_seconds": 40}
        with pytest.raises(ValueError, match="idempotency key already binds a different"):
            await plane.start_intelligence(**request, video_intent=video(conflict))
        with pytest.raises(ValueError, match="idempotency key already binds a different"):
            await plane.start_intelligence(**request)
        with pytest.raises(ValidationError):
            video({**intent, "allow_still_fallback": True})

        creative_plane = TemporalControlPlane(
            database_url=database_url, temporal_target=target, task_queue=creative_queue,
        )
        creative_app = create_app(control_token="video-test", control_plane=creative_plane)
        creative_request = {
            "workspace_id": wid, "content_program_id": pid, "brief_id": brief_id,
            "target_profile_key": "fixture-short-video", "target_profile_version": 1,
            "idempotency_key": creative_queue, "dry_run": True, "budget_id": None,
        }
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=creative_app), base_url="http://test", headers=headers,
        ) as creative_http:
            started = await creative_plane.start_creative(**creative_request)
            creative_id = started.job_id
            workflow_id = await store.workflow_run_id_for_job(creative_id)
            await asyncio.wait_for(temporal.get_workflow_handle(workflow_id).result(), timeout=30)
            job = (await creative_http.get(f"/v1/creative/runs/{creative_id}")).json()
            assert job["state"] == "denied"
            assert job["output"]["denial_reason"] == "video_intent_production_unavailable"
            plan = job["output"]["production_plan"]
            assert plan["video_intent"] == intent
            assert plan["render_status"] == plan["review_status"] == "not_run"
            assert [action for shot in plan["shots"] for action in shot["required_actions"]] == intent["required_actions"]
            replay = await creative_plane.start_creative(**creative_request)
            assert replay.job_id == creative_id
            assert replay.state == "denied"
