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
    IntelligenceLoopWorkflow,
    IntelligenceWorkflowState,
    _execute_stage,
    build_intelligence_worker,
)
from salience.workflows.intelligence_outcome import IntelligenceLoopRequest, IntelligenceLoopResult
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
