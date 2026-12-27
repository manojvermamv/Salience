import asyncio
import os
import signal
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest
from temporalio.api.enums.v1 import TimeoutType
from temporalio.client import Client

from salience.agents.fixtures import fixture_agent_service
from salience.intelligence.repository import IntelligenceRepository
from salience.workflows.intelligence import (
    FETCH_HEARTBEAT_TIMEOUT_SECONDS,
    IntelligenceLoopWorkflow,
    IntelligenceWorkflowState,
    build_intelligence_worker,
)
from salience.workflows.intelligence_outcome import IntelligenceLoopRequest
from salience.workflows.persistence import CanonicalJobStore

ROOT = Path(__file__).resolve().parents[2]
# A worker in a process of its own, so that it can really die. It says when a fetch has stored its sources and then
# holds that fetch open. On SIGTERM it shuts down, telling Temporal; on SIGKILL it is gone without a word.
FIRST_WORKER = """
import asyncio, os, signal, sys
from temporalio.client import Client
from salience.agents.fixtures import fixture_agent_service
from salience.intelligence.repository import IntelligenceRepository
from salience.workflows.intelligence import IntelligenceWorkflowState, build_intelligence_worker
from salience.workflows.persistence import CanonicalJobStore

async def main():
    database_url = os.environ["TEST_DATABASE_URL"]
    state = IntelligenceWorkflowState(
        store=CanonicalJobStore(database_url),
        repository=IntelligenceRepository(database_url),
        agents=fixture_agent_service(),
        crash_at="research.fetch.persisted",
    )
    client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    stopping = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stopping.set)
    async with build_intelligence_worker(client, task_queue=sys.argv[1], state=state):
        await state.crash_reached.wait()
        print("fetched", flush=True)
        await stopping.wait()

asyncio.run(main())
"""


@pytest.mark.asyncio
@pytest.mark.parametrize("death", [signal.SIGTERM, signal.SIGKILL], ids=["shut-down", "killed"])
async def test_intelligence_run_recovers_after_fetch_persistence_before_activity_return(death: signal.Signals) -> None:
    database_url = os.environ["TEST_DATABASE_URL"]
    temporal_client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    store = CanonicalJobStore(database_url)
    workspace = await store.create_workspace(
        slug=f"durable-intelligence-{uuid4().hex}", display_name="Durable intelligence"
    )
    program = await store.create_content_program(
        workspace_id=workspace.workspace_id,
        slug="loop",
        name="Loop",
        niche="Urban gardening",
    )
    task_queue = f"salience-intelligence-{uuid4()}"
    workflow_id = f"intelligence-restart-{uuid4()}"
    idempotency_key = f"research-{uuid4()}"
    run = await store.create_intelligence_run(
        workflow_run_id=workflow_id,
        task_queue=task_queue,
        workspace_id=workspace.workspace_id,
        content_program_id=program.content_program_id,
        niche="Urban gardening",
        idempotency_key=idempotency_key,
        dry_run=True,
    )
    first_worker = await asyncio.create_subprocess_exec(
        sys.executable, "-c", FIRST_WORKER, task_queue,
        stdout=asyncio.subprocess.PIPE,
        env=os.environ | {"PYTHONPATH": str(ROOT / "src")},
    )
    try:
        handle = await temporal_client.start_workflow(
            IntelligenceLoopWorkflow.run,
            IntelligenceLoopRequest(
                workspace_id=workspace.workspace_id,
                content_program_id=program.content_program_id,
                niche="Urban gardening",
                idempotency_key=idempotency_key,
                dry_run=True,
            ),
            id=workflow_id,
            task_queue=task_queue,
        )
        assert first_worker.stdout is not None
        assert await asyncio.wait_for(first_worker.stdout.readline(), timeout=20) == b"fetched\n"
        first_worker.send_signal(death)
        died = time.monotonic()
        await asyncio.wait_for(first_worker.wait(), timeout=10)
    finally:
        if first_worker.returncode is None:
            first_worker.kill()
            await first_worker.wait()

    second_worker = build_intelligence_worker(
        temporal_client,
        task_queue=task_queue,
        state=IntelligenceWorkflowState(
            store=store, repository=IntelligenceRepository(database_url), agents=fixture_agent_service()
        ),
    )
    async with second_worker:
        result = await asyncio.wait_for(handle.result(), timeout=30)
    took = time.monotonic() - died

    assert result.state == "completed"
    assert await IntelligenceRepository(database_url).count_fetches_for_job(str(run.job_id)) == 1
    assert result.opportunity_ids
    assert result.strategy_version_id
    history = await handle.fetch_history()
    # The fetch is the workflow's first activity; its start is written with the attempt that ended it.
    fetch = next(
        event.activity_task_started_event_attributes
        for event in history.events
        if event.HasField("activity_task_started_event_attributes")
    )
    assert fetch.attempt == 2
    if death == signal.SIGKILL:
        # Nobody reported this one. The missing heartbeats gave it away, long before the fetch's own time was up.
        assert fetch.last_failure.timeout_failure_info.timeout_type == TimeoutType.TIMEOUT_TYPE_HEARTBEAT
        assert took < FETCH_HEARTBEAT_TIMEOUT_SECONDS + 5
    else:
        assert not fetch.last_failure.HasField("timeout_failure_info")
        assert took < FETCH_HEARTBEAT_TIMEOUT_SECONDS
