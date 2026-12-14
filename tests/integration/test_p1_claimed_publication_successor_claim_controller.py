"""Exercise the dedicated fixture successor claim through the typed controller."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest

from salience.cycles import production_recovery as recovery
from salience.cycles.production_dispatch import ProductionAuthorizationDenied, ProductionEffectDispatch
from test_p1_claimed_publication_successor_issue_controller import running_execution, staged_source
from test_p1_claimed_publication_successor_stage_controller import held_source
from test_p1_production_policy_revocation import LocalRouteFence, accounting, cycles, policy
from test_p1_production_recovery import _task9_set_stop_scope
from test_p1_production_recovery_case_opening import _opening_database, _publication_liabilities, _restricted_role


_EXECUTE_CLAIM = (
    "EXECUTE ON FUNCTION public.v4_read_claimed_publication_successor_claim_source_v1(uuid)",
    "EXECUTE ON FUNCTION public.v4_claim_claimed_publication_successor_v1(uuid,jsonb)",
)


@pytest.fixture(scope="module")
def controller_database():
    with _opening_database("0064_p1_claimed_successor_claim") as database:
        yield database


@pytest.fixture
def issued_source(controller_database, staged_source):
    authority, trust, stage, send = staged_source
    issue_command = recovery.ProductionClaimedPublicationSuccessorIssueCommand(uuid4(), stage)
    authority.authorize_claimed_publication_successor_issue = lambda command: (
        recovery.ProductionClaimedPublicationSuccessorIssueAuthorization(
            command, uuid4(), uuid4(), datetime.now(timezone.utc) + timedelta(seconds=15),
        )
    )
    fixture = recovery.ProductionClaimedPublicationSuccessorIssueFixture(lambda command: command == issue_command)
    issue = recovery.ProductionRecoveryCaseController(
        recovery.ProductionRecoveryWorkRepository(controller_database),
        authority=authority, commands=None, closure_trust=trust, successor_issue_fixture=fixture,
    ).issue_claimed_publication_successor(issue_command)
    return authority, trust, issue, send


def _controller(database, authority, trust, fixture):
    return recovery.ProductionRecoveryCaseController(
        recovery.ProductionRecoveryWorkRepository(database),
        authority=authority, commands=None, closure_trust=trust, successor_claim_fixture=fixture,
    )


@pytest.mark.parametrize("held_source", ["signed"], indirect=True)
def test_fixture_controller_claims_successor_and_returns_historical_receipt(
    controller_database, running_execution, issued_source,
):
    authority, trust, issue, send = issued_source
    command = recovery.ProductionClaimedPublicationSuccessorClaimCommand(uuid4(), issue)
    decision = recovery.ProductionClaimedPublicationSuccessorClaimAuthorization(
        command, uuid4(), uuid4(), datetime.now(timezone.utc) + timedelta(seconds=10),
    )

    def attest(received):
        if asyncio.run(running_execution(received.issue.command)):
            stage = received.issue.command.stage.command
            return recovery.ProductionClaimedPublicationSuccessorClaimRunAttestation(
                received, uuid4(), stage.workflow_namespace, stage.workflow_id, stage.run_id,
                datetime.now(timezone.utc),
            )
        return None

    authority.authorize_claimed_publication_successor_claim = lambda received: decision
    fixture = recovery.ProductionClaimedPublicationSuccessorClaimFixture(attest)
    before_claim = _publication_liabilities(controller_database, send.operation_id)
    with _restricted_role(controller_database, _EXECUTE_CLAIM) as database:
        claimed = _controller(database, authority, trust, fixture).claim_claimed_publication_successor(command)
        after_claim = _publication_liabilities(controller_database, send.operation_id)
        assert {key for key in before_claim if before_claim[key] != after_claim[key]} == {
            "production_current_dispatch", "production_permit_claims",
        }
        route = LocalRouteFence()
        dispatch = ProductionEffectDispatch(controller_database, route)
        for action in ("delivery", "submit", "reconcile", "cancel"):
            blocked = dispatch.authorize_action(send.operation_id, issue.successor_permit_id, action)
            assert not blocked.authorized
            assert blocked.reason_code == "fixture_successor_requires_dedicated_command"
        assert not route.calls
        stage = issue.command.stage
        with psycopg.connect(controller_database) as connection:
            actor, = connection.execute(
                "SELECT owner_id FROM v4_production_recovery_work WHERE work_id=%s", (stage.command.work_id,),
            ).fetchone()
            _task9_set_stop_scope(connection, stage.workspace_id, "workspace", 2, True, actor, "fixture-replay-stop")

        def unavailable(received):
            pytest.fail("historical receipt replay consulted a live fixture dependency")

        authority.authorize_claimed_publication_successor_claim = unavailable
        fixture = recovery.ProductionClaimedPublicationSuccessorClaimFixture(unavailable)
        controller = _controller(database, authority, trust, fixture)
        assert controller.claim_claimed_publication_successor(command) == claimed
        with pytest.raises(recovery.RecoveryEventConflict):
            controller.claim_claimed_publication_successor(replace(command, command_id=uuid4()))

    assert claimed.command == command
    assert claimed.successor_claim_id != send.claim_id
    assert issue.recorded_at <= claimed.recorded_at < issue.permit_expires_at
    with psycopg.connect(controller_database) as connection:
        pointer = connection.execute(
            """SELECT current_permit_id,current_claim_id,generation FROM v4_production_current_dispatch
               WHERE operation_id=%s""",
            (send.operation_id,),
        ).fetchone()
        claims = connection.execute(
            """SELECT permit_id,claim_id FROM v4_production_effect_permit_claims
               WHERE operation_id=%s ORDER BY generation""",
            (send.operation_id,),
        ).fetchall()
    assert pointer == (issue.successor_permit_id, claimed.successor_claim_id, 2)
    assert claims == [(send.permit_id, send.claim_id), pointer[:2]]


@pytest.mark.parametrize("held_source", ["signed"], indirect=True)
def test_generic_dispatch_rejects_claim_for_issued_fixture_successor(controller_database, issued_source):
    _, _, issue, send = issued_source
    route = LocalRouteFence()
    dispatch = ProductionEffectDispatch(controller_database, route)
    with pytest.raises(ProductionAuthorizationDenied, match="fixture_successor_requires_dedicated_command"):
        dispatch.claim_permit(send.operation_id, issue.successor_permit_id)
    assert not route.calls


@pytest.mark.parametrize("held_source", ["signed"], indirect=True)
def test_concurrent_exact_fixture_claims_return_one_receipt(controller_database, issued_source):
    authority, trust, issue, send = issued_source
    original = issue.command.stage.command
    command = recovery.ProductionClaimedPublicationSuccessorClaimCommand(uuid4(), issue)
    ready_to_write = Barrier(2)

    def authorize(received):
        return recovery.ProductionClaimedPublicationSuccessorClaimAuthorization(
            received, uuid4(), uuid4(), datetime.now(timezone.utc) + timedelta(seconds=10),
        )

    def attest(received):
        ready_to_write.wait(timeout=5)
        return recovery.ProductionClaimedPublicationSuccessorClaimRunAttestation(
            received, uuid4(), original.workflow_namespace, original.workflow_id, original.run_id,
            datetime.now(timezone.utc),
        )

    authority.authorize_claimed_publication_successor_claim = authorize
    fixture = recovery.ProductionClaimedPublicationSuccessorClaimFixture(attest)
    with _restricted_role(controller_database, _EXECUTE_CLAIM) as database, ThreadPoolExecutor(2) as pool:
        controller = _controller(database, authority, trust, fixture)
        first, second = pool.map(controller.claim_claimed_publication_successor, (command, command))
    assert first == second
    with psycopg.connect(controller_database) as connection:
        claims = connection.execute(
            "SELECT claim_id FROM v4_production_effect_permit_claims WHERE operation_id=%s ORDER BY generation",
            (send.operation_id,),
        ).fetchall()
    assert claims == [(send.claim_id,), (first.successor_claim_id,)]


@pytest.mark.parametrize("held_source", ["signed"], indirect=True)
@pytest.mark.parametrize("denial", [
    "fixture_missing", "unattested", "different_run", "pre_issue_attestation", "reused_attestation_id",
    "authority_missing", "different_authorization", "old_route", "expired", "altered_issue",
])
def test_fixture_controller_rejects_untrusted_claim(controller_database, issued_source, denial):
    authority, trust, issue, send = issued_source
    original = issue.command.stage.command
    command = recovery.ProductionClaimedPublicationSuccessorClaimCommand(uuid4(), issue)
    decision = recovery.ProductionClaimedPublicationSuccessorClaimAuthorization(
        command, uuid4(), uuid4(), datetime.now(timezone.utc) + timedelta(seconds=10),
    )
    attestation = recovery.ProductionClaimedPublicationSuccessorClaimRunAttestation(
        command, uuid4(), original.workflow_namespace, original.workflow_id, original.run_id,
        datetime.now(timezone.utc),
    )
    fixture = recovery.ProductionClaimedPublicationSuccessorClaimFixture(lambda received: attestation)
    authority.authorize_claimed_publication_successor_claim = lambda received: decision
    if denial == "fixture_missing":
        fixture = None
    if denial == "unattested":
        attestation = None
    if denial == "different_run":
        attestation = replace(attestation, run_id=str(uuid4()))
    if denial == "pre_issue_attestation":
        attestation = replace(attestation, observed_at=issue.recorded_at - timedelta(microseconds=1))
    if denial == "reused_attestation_id":
        attestation = replace(attestation, attestation_id=decision.decision_id)
    if denial == "authority_missing":
        authority.authorize_claimed_publication_successor_claim = None
    if denial == "different_authorization":
        decision = replace(decision, command=replace(command, command_id=uuid4()))
    if denial == "old_route":
        decision = replace(decision, route_decision_id=issue.route_decision_id)
    if denial == "expired":
        decision = replace(decision, expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    if denial == "altered_issue":
        command = replace(command, issue=replace(issue, successor_permit_id=uuid4()))
        decision = replace(decision, command=command)
        attestation = replace(attestation, command=command)

    before = _publication_liabilities(controller_database, send.operation_id)
    with _restricted_role(controller_database, _EXECUTE_CLAIM) as database:
        with pytest.raises(PermissionError):
            _controller(database, authority, trust, fixture).claim_claimed_publication_successor(command)
    assert _publication_liabilities(controller_database, send.operation_id) == before
