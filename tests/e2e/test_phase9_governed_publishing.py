"""Poll and duplicate-webhook convergence for governed publication."""

import asyncio
import os
import sys
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from temporalio.client import Client
from temporalio.worker import Replayer

from salience.api.app import create_app
from salience.api.dependencies import TemporalControlPlane
from salience.governance.cost_repository import CostReservationRepository
from salience.publication.delivery import PublicationDelivery
from salience.publication.governance import PublicationAuthorization, PublicationAuthorizer
from salience.publication.providers import FixturePublisherAdapter
from salience.publication.repository import PublicationRepository
from salience.workflows.persistence import CanonicalJobStore
from salience.workflows.publication import (
    GovernedPublicationWorkflow,
    PublicationScheduleRequest as DurablePublicationScheduleRequest,
    PublicationScheduleService,
    PublicationWorkflowRequest,
    PublicationWorkflowState,
    build_publication_worker,
)


sys.path.append(str(Path(__file__).parents[1] / "integration"))


async def _budget(
    database_url: str, workspace_id: str, program_id: str, *, limit_amount: int = 1
) -> str:
    def insert() -> str:
        with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO budgets (workspace_id, content_program_id, name, scope, limit_amount, status)
                VALUES (%s, %s, %s, 'publication', %s, 'active')
                RETURNING id::text
                """,
                (workspace_id, program_id, f"publication-budget-{uuid4()}", limit_amount),
            )
            return cursor.fetchone()[0]

    return await asyncio.to_thread(insert)


async def _publication_evidence(database_url: str, request_key: str) -> tuple[list[str], int]:
    def inspect() -> tuple[list[str], int]:
        with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT event.state
                FROM publication_status_events event
                JOIN publication_attempts attempt ON attempt.id = event.publication_attempt_id
                JOIN publication_plans plan ON plan.id = attempt.publication_plan_id
                JOIN publication_requests request ON request.id = plan.publication_request_id
                WHERE request.request_key = %s
                ORDER BY event.sequence_no
                """,
                (request_key,),
            )
            states = [str(state) for (state,) in cursor.fetchall()]
            cursor.execute(
                """
                SELECT count(*)
                FROM publisher_webhook_receipts receipt
                JOIN publication_attempts attempt ON attempt.id = receipt.publication_attempt_id
                JOIN publication_plans plan ON plan.id = attempt.publication_plan_id
                JOIN publication_requests request ON request.id = plan.publication_request_id
                WHERE request.request_key = %s
                """,
                (request_key,),
            )
            return states, int(cursor.fetchone()[0])

    return await asyncio.to_thread(inspect)


async def _publication_destination(database_url: str, request_key: str) -> str:
    def inspect() -> str:
        with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
            cursor.execute(
                "SELECT destination FROM publication_requests WHERE request_key = %s",
                (request_key,),
            )
            row = cursor.fetchone()
            assert row is not None
            return str(row[0])

    return await asyncio.to_thread(inspect)


async def _scheduled_job_snapshot(database_url: str, publication_schedule_id: str):
    def find_job_id() -> str | None:
        with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id::text
                FROM jobs
                WHERE idempotency_key LIKE %s
                ORDER BY started_at DESC
                LIMIT 1
                """,
                (f"publication-schedule:{publication_schedule_id}:%",),
            )
            row = cursor.fetchone()
            return str(row[0]) if row is not None else None

    store = CanonicalJobStore(database_url)
    latest = None
    for _ in range(30):
        job_id = await asyncio.to_thread(find_job_id)
        if job_id is not None:
            snapshot = await store.job_snapshot(job_id)
            if snapshot is not None:
                latest = snapshot
                if snapshot.state in {"succeeded", "denied", "cancelled", "dead_lettered"}:
                    return snapshot
        await asyncio.sleep(1)
    return latest


async def _set_connection_status(database_url: str, account_id: str, status: str) -> None:
    def update() -> None:
        with psycopg.connect(database_url) as connection:
            connection.execute(
                "UPDATE publisher_connections SET status = %s WHERE publisher_account_id = %s",
                (status, account_id),
            )

    await asyncio.to_thread(update)


class _RevokingFixturePublisher(FixturePublisherAdapter):
    def __init__(self, database_url: str, publisher_account_id: str) -> None:
        super().__init__(scenario="published")
        self._database_url = database_url
        self._publisher_account_id = publisher_account_id

    async def prepare_delivery(self, request, delivery_url: str) -> str:
        prepared = await super().prepare_delivery(request, delivery_url)
        await _set_connection_status(self._database_url, self._publisher_account_id, "revoked")
        return prepared


class _PublisherDenialWithPrivateDetail(PublicationAuthorizer):
    async def reauthorize(self, context) -> PublicationAuthorization:
        decision = await super().reauthorize(context)
        return PublicationAuthorization(
            allowed=False, reasons=(*decision.reasons, "private_test_provider_diagnostic")
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "authorizer, workflow_reason",
    [
        pytest.param(PublicationAuthorizer(), "policy,rights", id="policy-and-rights"),
        pytest.param(
            _PublisherDenialWithPrivateDetail(),
            "policy,rights,private_test_provider_diagnostic",
            id="private-diagnostic",
        ),
    ],
)
async def test_publication_readback_shows_only_public_denial_reasons(
    authorizer: PublicationAuthorizer, workflow_reason: str
) -> None:
    from test_creative_release_gate_migration import _approved_publication_approval, _approved_ready_package

    database_url = os.environ["TEST_DATABASE_URL"]
    temporal_target = os.environ["TEST_TEMPORAL_TARGET"]
    temporal_client = await Client.connect(temporal_target)
    task_queue = f"salience-publication-denied-{uuid4()}"
    ready = await _approved_ready_package(publication_proofs=False)
    repository = PublicationRepository(database_url)
    account = await repository.create_account(
        workspace_id=ready["workspace_id"],
        platform="fixture",
        account_key=f"denied-account-{uuid4()}",
        account_type="creator",
        external_account_reference=f"fixture:denied:{uuid4()}",
    )
    store = CanonicalJobStore(database_url)
    provider = FixturePublisherAdapter(scenario="published")
    state = PublicationWorkflowState(
        store=store,
        repository=repository,
        provider=provider,
        delivery=PublicationDelivery("publication-delivery-key"),
        authorizer=authorizer,
        cost_repository=CostReservationRepository(database_url),
    )
    request = {
        "workspace_id": ready["workspace_id"],
        "content_program_id": ready["program_id"],
        "ready_package_id": ready["ready_package_id"],
        "publisher_account_id": account.id,
        "publication_approval_request_id": await _approved_publication_approval(ready, account.id),
        "budget_id": await _budget(
            database_url, ready["workspace_id"], ready["program_id"], limit_amount=0
        ),
        "idempotency_key": f"publication-denied-{uuid4()}",
    }
    # Publications start through the base, which calls the control plane in-process;
    # the HTTP app is used only for the kept read routes.
    control_plane = TemporalControlPlane(
        database_url=database_url,
        temporal_target=temporal_target,
        task_queue=task_queue,
    )
    app = create_app(control_token="publication-fixture-token", control_plane=control_plane)
    headers = {
        "Authorization": "Bearer publication-fixture-token",
        "X-Salience-Scopes": "control:read,control:write",
    }
    worker = build_publication_worker(temporal_client, task_queue=task_queue, state=state)
    async with worker, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers=headers,
    ) as api:
        started = await control_plane.start_publication(**request)
        job_id = started.job_id
        workflow_id = await store.workflow_run_id_for_job(job_id)
        assert workflow_id
        handle = temporal_client.get_workflow_handle_for(GovernedPublicationWorkflow.run, workflow_id)
        result = await asyncio.wait_for(handle.result(), timeout=30)
        assert result.denial_reason == workflow_reason
        assert result.publication_state == "denied"
        assert provider.submit_count == 0

        inspected = await api.get(f"/v1/publications/runs/{job_id}")
        assert inspected.status_code == 200, inspected.text
        assert inspected.json()["state"] == "denied"
        assert inspected.json()["output"] == {
            "publication_state": "denied",
            "fixture_submit_count": 0,
            "denial_reason": "policy,rights",
        }
        audit = await api.get(f"/v1/jobs/{job_id}/audit")
        assert audit.status_code == 200, audit.text
        assert audit.json()[-1] == {
            "action": "job.denied",
            "outcome": "denied",
            "details": {"status": "denied"},
        }
        duplicate = await control_plane.start_publication(**request)
        assert asdict(duplicate) == inspected.json()

    await Replayer(workflows=[GovernedPublicationWorkflow]).replay_workflow(await handle.fetch_history())


@pytest.mark.asyncio
async def test_poll_and_duplicate_webhook_converge_to_one_receipt() -> None:
    from test_creative_release_gate_migration import _approved_publication_approval, _approved_ready_package

    database_url = os.environ["TEST_DATABASE_URL"]
    temporal_client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    ready = await _approved_ready_package(
        publication_policy_document={
            "publication_scope": {
                "platform": "fixture",
                "destination": "fixture://canonical-effect-input",
                "locale": "en",
                "territory": "global",
                "visibility": "private",
            }
        },
    )
    repository = PublicationRepository(database_url)
    account = await repository.create_account(
        workspace_id=ready["workspace_id"],
        platform="fixture",
        account_key=f"webhook-account-{uuid4()}",
        account_type="creator",
        external_account_reference=f"fixture:webhook:{uuid4()}",
    )
    publication_approval_request_id = await _approved_publication_approval(
        ready, account.id, destination="fixture://canonical-effect-input"
    )
    idempotency_key = f"publication-webhook-{uuid4()}"
    task_queue = f"salience-publication-webhook-{uuid4()}"
    workflow_id = f"publication-webhook-{uuid4()}"
    store = CanonicalJobStore(database_url)
    await store.create_publication_run(
        workflow_run_id=workflow_id,
        task_queue=task_queue,
        workspace_id=ready["workspace_id"],
        content_program_id=ready["program_id"],
        ready_package_id=ready["ready_package_id"],
        publisher_account_id=account.id,
        idempotency_key=idempotency_key,
    )
    provider = FixturePublisherAdapter(scenario="published")
    state = PublicationWorkflowState(
        store=store,
        repository=repository,
        provider=provider,
        delivery=PublicationDelivery("publication-delivery-key"),
        cost_repository=CostReservationRepository(database_url),
    )
    worker = build_publication_worker(temporal_client, task_queue=task_queue, state=state)
    worker_task = asyncio.create_task(worker.run())
    try:
        handle = await temporal_client.start_workflow(
            GovernedPublicationWorkflow.run,
            PublicationWorkflowRequest(
                workspace_id=ready["workspace_id"],
                content_program_id=ready["program_id"],
                ready_package_id=ready["ready_package_id"],
                publisher_account_id=account.id,
                publication_approval_request_id=publication_approval_request_id,
                budget_id=await _budget(
                    database_url, ready["workspace_id"], ready["program_id"]
                ),
                idempotency_key=idempotency_key,
                destination="fixture://canonical-effect-input",
            ),
            id=workflow_id,
            task_queue=task_queue,
        )
        await asyncio.wait_for(handle.result(), timeout=30)
    finally:
        await asyncio.wait_for(worker.shutdown(), timeout=10)
        await asyncio.wait_for(worker_task, timeout=10)

    states, webhook_receipt_count = await _publication_evidence(database_url, idempotency_key)
    assert states == ["accepted", "processing", "published"]
    assert webhook_receipt_count == 1
    assert await _publication_destination(database_url, idempotency_key) == (
        "fixture://canonical-effect-input"
    )


@pytest.mark.asyncio
async def test_revoked_canonical_connection_denies_before_fixture_submission() -> None:
    from test_creative_release_gate_migration import _approved_publication_approval, _approved_ready_package

    database_url = os.environ["TEST_DATABASE_URL"]
    temporal_client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    ready = await _approved_ready_package()
    repository = PublicationRepository(database_url)
    account = await repository.create_account(
        workspace_id=ready["workspace_id"],
        platform="fixture",
        account_key=f"revoked-account-{uuid4()}",
        account_type="creator",
        external_account_reference=f"fixture:revoked:{uuid4()}",
    )
    publication_approval_request_id = await _approved_publication_approval(ready, account.id)
    await _set_connection_status(database_url, account.id, "revoked")
    idempotency_key = f"publication-revoked-{uuid4()}"
    task_queue = f"salience-publication-revoked-{uuid4()}"
    workflow_id = f"publication-revoked-{uuid4()}"
    store = CanonicalJobStore(database_url)
    await store.create_publication_run(
        workflow_run_id=workflow_id,
        task_queue=task_queue,
        workspace_id=ready["workspace_id"],
        content_program_id=ready["program_id"],
        ready_package_id=ready["ready_package_id"],
        publisher_account_id=account.id,
        idempotency_key=idempotency_key,
    )
    provider = FixturePublisherAdapter(scenario="published")
    state = PublicationWorkflowState(
        store=store,
        repository=repository,
        provider=provider,
        delivery=PublicationDelivery("publication-delivery-key"),
        cost_repository=CostReservationRepository(database_url),
    )
    worker = build_publication_worker(temporal_client, task_queue=task_queue, state=state)
    worker_task = asyncio.create_task(worker.run())
    try:
        handle = await temporal_client.start_workflow(
            GovernedPublicationWorkflow.run,
            PublicationWorkflowRequest(
                workspace_id=ready["workspace_id"],
                content_program_id=ready["program_id"],
                ready_package_id=ready["ready_package_id"],
                publisher_account_id=account.id,
                publication_approval_request_id=publication_approval_request_id,
                budget_id=await _budget(database_url, ready["workspace_id"], ready["program_id"]),
                idempotency_key=idempotency_key,
            ),
            id=workflow_id,
            task_queue=task_queue,
        )
        result = await asyncio.wait_for(handle.result(), timeout=30)
    finally:
        await asyncio.wait_for(worker.shutdown(), timeout=10)
        await asyncio.wait_for(worker_task, timeout=10)

    assert result.publication_state == "denied"
    assert result.denial_reason is not None
    assert "connection_status" in result.denial_reason
    assert provider.submit_count == 0


@pytest.mark.asyncio
async def test_authority_revoked_after_delivery_denies_before_fixture_submission() -> None:
    from test_creative_release_gate_migration import _approved_publication_approval, _approved_ready_package

    database_url = os.environ["TEST_DATABASE_URL"]
    temporal_client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    ready = await _approved_ready_package()
    repository = PublicationRepository(database_url)
    account = await repository.create_account(
        workspace_id=ready["workspace_id"],
        platform="fixture",
        account_key=f"revoked-after-delivery-{uuid4()}",
        account_type="creator",
        external_account_reference=f"fixture:revoked-after-delivery:{uuid4()}",
    )
    publication_approval_request_id = await _approved_publication_approval(ready, account.id)
    idempotency_key = f"publication-revoked-after-delivery-{uuid4()}"
    task_queue = f"salience-publication-revoked-after-delivery-{uuid4()}"
    workflow_id = f"publication-revoked-after-delivery-{uuid4()}"
    store = CanonicalJobStore(database_url)
    await store.create_publication_run(
        workflow_run_id=workflow_id,
        task_queue=task_queue,
        workspace_id=ready["workspace_id"],
        content_program_id=ready["program_id"],
        ready_package_id=ready["ready_package_id"],
        publisher_account_id=account.id,
        idempotency_key=idempotency_key,
    )
    provider = _RevokingFixturePublisher(database_url, account.id)
    state = PublicationWorkflowState(
        store=store,
        repository=repository,
        provider=provider,
        delivery=PublicationDelivery("publication-delivery-key"),
        cost_repository=CostReservationRepository(database_url),
    )
    worker = build_publication_worker(temporal_client, task_queue=task_queue, state=state)
    worker_task = asyncio.create_task(worker.run())
    try:
        handle = await temporal_client.start_workflow(
            GovernedPublicationWorkflow.run,
            PublicationWorkflowRequest(
                workspace_id=ready["workspace_id"],
                content_program_id=ready["program_id"],
                ready_package_id=ready["ready_package_id"],
                publisher_account_id=account.id,
                publication_approval_request_id=publication_approval_request_id,
                budget_id=await _budget(database_url, ready["workspace_id"], ready["program_id"]),
                idempotency_key=idempotency_key,
            ),
            id=workflow_id,
            task_queue=task_queue,
        )
        result = await asyncio.wait_for(handle.result(), timeout=30)
    finally:
        await asyncio.wait_for(worker.shutdown(), timeout=10)
        await asyncio.wait_for(worker_task, timeout=10)

    assert result.publication_state == "denied"
    assert result.denial_reason is not None
    assert "connection_status" in result.denial_reason
    assert provider.submit_count == 0


@pytest.mark.asyncio
async def test_scheduled_execution_uses_its_exact_persisted_request_and_plan() -> None:
    from test_creative_release_gate_migration import _approved_publication_approval, _approved_ready_package

    database_url = os.environ["TEST_DATABASE_URL"]
    temporal_client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
    ready = await _approved_ready_package(
        publication_policy_document={
            "publication_scope": {
                "platform": "fixture",
                "destination": "fixture://scheduled-canonical",
                "locale": "en",
                "territory": "global",
                "visibility": "private",
            }
        },
    )
    repository = PublicationRepository(database_url)
    account = await repository.create_account(
        workspace_id=ready["workspace_id"],
        platform="fixture",
        account_key=f"scheduled-account-{uuid4()}",
        account_type="creator",
        external_account_reference=f"fixture:scheduled:{uuid4()}",
    )
    publication_approval_request_id = await _approved_publication_approval(
        ready, account.id, destination="fixture://scheduled-canonical"
    )
    idempotency_key = f"publication-scheduled-{uuid4()}"
    request = await repository.create_request(
        ready_package_id=ready["ready_package_id"],
        workspace_id=ready["workspace_id"],
        content_program_id=ready["program_id"],
        publisher_account_id=account.id,
        publication_approval_request_id=publication_approval_request_id,
        idempotency_key=idempotency_key,
        destination="fixture://scheduled-canonical",
    )
    plan = await repository.create_plan(
        publication_request_id=request.id,
        version=1,
        publisher_id="fixture-publisher",
        publisher_version="1",
    )
    task_queue = f"salience-publication-scheduled-{uuid4()}"
    store = CanonicalJobStore(database_url)
    budget_id = await _budget(database_url, ready["workspace_id"], ready["program_id"])
    job_schedule = await store.create_schedule(
        workspace_id=ready["workspace_id"],
        content_program_id=ready["program_id"],
        name=f"scheduled-{uuid4()}",
        schedule_expression="every 86400s",
        job_type="governed_publication",
        payload={
            "publication_request_id": request.id,
            "publication_plan_id": plan.id,
            "budget_id": budget_id,
            "schedule_version": 1,
            "contract_version": "PublicationSchedule@v1",
        },
    )
    publication_schedule = await repository.create_schedule(
        publication_request_id=request.id,
        publication_plan_id=plan.id,
        job_schedule_id=job_schedule.schedule_id,
        budget_id=budget_id,
        version=1,
        schedule_fingerprint="b" * 64,
    )
    provider = FixturePublisherAdapter(scenario="published")
    state = PublicationWorkflowState(
        store=store,
        repository=repository,
        provider=provider,
        delivery=PublicationDelivery("publication-delivery-key"),
        cost_repository=CostReservationRepository(database_url),
    )
    worker = build_publication_worker(temporal_client, task_queue=task_queue, state=state)
    worker_task = asyncio.create_task(worker.run())
    schedule_service = PublicationScheduleService(temporal_client, task_queue=task_queue)
    temporal_schedule_id = await schedule_service.create_every(
        DurablePublicationScheduleRequest(
            publication_schedule_id=publication_schedule.id,
            name=f"scheduled-{publication_schedule.id}",
            every=timedelta(hours=1),
        )
    )
    try:
        await temporal_client.get_schedule_handle(temporal_schedule_id).trigger()
        snapshot = await _scheduled_job_snapshot(database_url, publication_schedule.id)
    finally:
        await temporal_client.get_schedule_handle(temporal_schedule_id).delete()
        await asyncio.wait_for(worker.shutdown(), timeout=10)
        await asyncio.wait_for(worker_task, timeout=10)

    assert snapshot is not None
    assert snapshot.state == "succeeded"
    assert snapshot.output_payload["publication_state"] == "published"
    assert snapshot.output_payload["publication_request_id"] == request.id
    assert snapshot.output_payload["publication_plan_id"] == plan.id
    assert provider.submit_count == 1
    assert await _publication_destination(database_url, idempotency_key) == "fixture://scheduled-canonical"
