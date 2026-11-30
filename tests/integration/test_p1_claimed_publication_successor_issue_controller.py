"""Exercise fixture-only issuance through the recovery controller."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
import os
from uuid import uuid4

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from temporalio.client import Client, WorkflowExecutionStatus

from salience.cycles import production_recovery as recovery
import test_p1_production_recovery_case_opening as opening
from test_p1_claimed_publication_successor_stage_controller import held_source
from test_p1_production_policy_revocation import accounting, cycles, policy
from test_p1_production_recovery_case_opening import _opening_database, _publication_liabilities, _restricted_role


_EXECUTE_ISSUE = (
    "EXECUTE ON FUNCTION public.v4_read_claimed_publication_successor_issue_source_v1(uuid)",
    "EXECUTE ON FUNCTION public.v4_issue_claimed_publication_successor_v1(uuid,jsonb)",
)


@pytest.fixture(scope="module")
def controller_database():
    with _opening_database("0063_p1_claimed_successor_issue") as database:
        yield database


@pytest.fixture
def staged_source(controller_database, held_source):
    authority, trust, command, send, _, _ = held_source
    authority.authorize_claimed_publication_successor_stage = lambda candidate: (
        recovery.ProductionClaimedPublicationSuccessorStageAuthorization(
            candidate, uuid4(), uuid4(), datetime.now(timezone.utc) + timedelta(seconds=20),
        )
    )
    stage = recovery.ProductionRecoveryCaseController(
        recovery.ProductionRecoveryWorkRepository(controller_database),
        authority=authority, commands=None, closure_trust=trust,
    ).stage_claimed_publication_successor(command)
    return authority, trust, stage, send


@pytest.fixture
def running_execution(monkeypatch):
    namespace = "default"
    workflow_id = f"successor-issue-fixture-{uuid4()}"
    target = os.environ["TEST_TEMPORAL_TARGET"]

    async def start():
        client = await Client.connect(target, namespace=namespace)
        return (await client.start_workflow(
            "successor-issue-fixture", id=workflow_id, task_queue=workflow_id,
            execution_timeout=timedelta(minutes=3),
        )).result_run_id

    run_id = asyncio.run(start())
    assert run_id is not None
    monkeypatch.setattr(opening, "seed_opening_source", partial(
        opening.seed_opening_source, workflow_id=workflow_id, workflow_run_id=run_id,
    ))

    async def describe(command):
        execution = command.stage.command
        if (execution.workflow_namespace, execution.workflow_id, execution.run_id) != (namespace, workflow_id, run_id):
            return False
        client = await Client.connect(target, namespace=namespace)
        description = await client.get_workflow_handle(workflow_id, run_id=run_id).describe()
        return description.status == WorkflowExecutionStatus.RUNNING and description.run_id == run_id

    async def terminate():
        client = await Client.connect(target, namespace=namespace)
        await client.get_workflow_handle(workflow_id, run_id=run_id).terminate()

    try:
        yield describe
    finally:
        asyncio.run(terminate())


def _controller(database, authority, trust, fixture):
    return recovery.ProductionRecoveryCaseController(
        recovery.ProductionRecoveryWorkRepository(database),
        authority=authority, commands=None, closure_trust=trust, successor_issue_fixture=fixture,
    )


def _authorization(command):
    return recovery.ProductionClaimedPublicationSuccessorIssueAuthorization(
        command, uuid4(), uuid4(), datetime.now(timezone.utc) + timedelta(seconds=10),
    )


@pytest.mark.parametrize("held_source", ["signed"], indirect=True)
def test_fixture_controller_issues_and_replays_an_unclaimed_successor(
    controller_database, running_execution, staged_source,
):
    authority, trust, stage, send = staged_source
    command = recovery.ProductionClaimedPublicationSuccessorIssueCommand(uuid4(), stage)
    decision = _authorization(command)
    fixture_checks = []
    authority_checks = []

    def authenticate(received):
        fixture_checks.append(received)
        return asyncio.run(running_execution(received))

    def authorize(received):
        authority_checks.append(received)
        return decision

    authority.authorize_claimed_publication_successor_issue = authorize
    fixture = recovery.ProductionClaimedPublicationSuccessorIssueFixture(authenticate)
    with _restricted_role(controller_database, _EXECUTE_ISSUE) as database:
        controller = _controller(database, authority, trust, fixture)
        issued = controller.issue_claimed_publication_successor(command)
        assert controller.issue_claimed_publication_successor(command) == issued
    assert fixture_checks == authority_checks == [command, command]
    assert issued.command == command
    assert issued.successor_permit_id != send.permit_id
    assert issued.generation == 2
    assert stage.recorded_at <= issued.recorded_at < issued.permit_expires_at <= decision.expires_at
    with psycopg.connect(controller_database) as connection:
        original, successor = connection.execute(
            """SELECT permit.permit_id, claim.claim_id, permit.generation
               FROM v4_production_effect_permits permit
               LEFT JOIN v4_production_effect_permit_claims claim USING (permit_id)
               WHERE permit.operation_id=%s ORDER BY permit.generation""",
            (send.operation_id,),
        ).fetchall()
    assert original == (send.permit_id, send.claim_id, 1)
    assert successor == (issued.successor_permit_id, None, 2)


@pytest.mark.parametrize("held_source", ["signed"], indirect=True)
@pytest.mark.parametrize("denial", [
    "no_fixture", "different_run", "no_authority", "different_authorization", "old_decision", "expired",
    "wrong_key", "altered_stage",
])
def test_fixture_controller_rejects_untrusted_issue(controller_database, staged_source, denial):
    authority, trust, stage, send = staged_source
    command = recovery.ProductionClaimedPublicationSuccessorIssueCommand(uuid4(), stage)
    fixture = recovery.ProductionClaimedPublicationSuccessorIssueFixture(lambda received: denial != "different_run")
    decision = _authorization(command)
    authority.authorize_claimed_publication_successor_issue = lambda received: decision
    if denial == "no_fixture":
        fixture = None
    if denial == "no_authority":
        authority.authorize_claimed_publication_successor_issue = None
    if denial == "different_authorization":
        decision = replace(decision, command=replace(command, command_id=uuid4()))
    if denial == "old_decision":
        decision = replace(decision, decision_id=stage.decision_id)
    if denial == "expired":
        decision = replace(decision, expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    if denial == "wrong_key":
        trust = replace(trust, public_key=Ed25519PrivateKey.generate().public_key())
    if denial == "altered_stage":
        command = replace(command, stage=replace(stage, claim_id=uuid4()))
        decision = _authorization(command)
    before = _publication_liabilities(controller_database, send.operation_id)
    with _restricted_role(controller_database, _EXECUTE_ISSUE) as database:
        controller = _controller(database, authority, trust, fixture)
        with pytest.raises(PermissionError):
            controller.issue_claimed_publication_successor(command)
    assert _publication_liabilities(controller_database, send.operation_id) == before
