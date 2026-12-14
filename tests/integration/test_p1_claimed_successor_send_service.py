"""Verify the guarded fixture send across PostgreSQL and the durable mock sink."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
import pytest

from salience.cycles import production_recovery as recovery
from salience.cycles import p1_recovery_rollback as rollback
from test_v4_migrations import _migration
from salience.fixtures.publication_send_barrier import FixturePublicationSendBarrier

import test_p1_claimed_publication_successor_stage_controller as stage_tests
from test_p1_claimed_publication_successor_stage_controller import held_source
from test_p1_claimed_publication_successor_issue_controller import staged_source
from test_p1_claimed_publication_successor_claim_controller import issued_source
from test_p1_production_recovery import _task9_set_stop_scope
from test_p1_production_policy_revocation import accounting, cycles, policy
from test_p1_production_recovery_case_opening import _opening_database


@pytest.fixture(scope="module")
def controller_database():
    with _opening_database(rollback.ROLLBACK_MIGRATION_HEAD_V12) as database:
        yield database


@pytest.fixture(autouse=True)
def gateway(monkeypatch):
    result = {}
    close = stage_tests._close

    def capture(*args):
        sink, proof = close(*args)
        result.update(sink=sink, proof=proof)
        return sink, proof

    monkeypatch.setattr(stage_tests, "_close", capture)
    return result


@pytest.fixture
def claimed_fixture(controller_database, issued_source):
    authority, trust, issue, predecessor = issued_source
    command = recovery.ProductionClaimedPublicationSuccessorClaimCommand(uuid4(), issue)
    execution = issue.command.stage.command
    authority.authorize_claimed_publication_successor_claim = lambda candidate: (
        recovery.ProductionClaimedPublicationSuccessorClaimAuthorization(
            candidate, uuid4(), uuid4(), min(issue.permit_expires_at, datetime.now(timezone.utc) + timedelta(seconds=15)),
        )
    )
    fixture = recovery.ProductionClaimedPublicationSuccessorClaimFixture(
        lambda candidate: recovery.ProductionClaimedPublicationSuccessorClaimRunAttestation(
            candidate, uuid4(), execution.workflow_namespace, execution.workflow_id, execution.run_id,
            datetime.now(timezone.utc),
        )
    )
    claim = recovery.ProductionRecoveryCaseController(
        recovery.ProductionRecoveryWorkRepository(controller_database),
        authority=authority, commands=None, closure_trust=trust, successor_claim_fixture=fixture,
    ).claim_claimed_publication_successor(command)
    return claim, execution, predecessor, trust


@pytest.mark.parametrize("held_source", ["signed"], indirect=True)
def test_successor_acceptance_reply_loss_is_recovered_after_cancellation(
    controller_database, claimed_fixture, gateway, monkeypatch,
):
    from salience.cycles._claimed_publication_successor_send import (
        FixtureClaimedPublicationSuccessorSender,
        FixtureSuccessorSendAuthorization,
    )

    claim, execution, predecessor, trust = claimed_fixture
    sink = gateway["sink"]
    original_accept = FixturePublicationSendBarrier.accept_successor
    remote_acceptances = []

    def accept_then_lose_reply(self, *args, **kwargs):
        accepted = original_accept(self, *args, **kwargs)
        remote_acceptances.append(accepted)
        raise OSError("fixture acceptance reply lost")

    def authorize(command, prior):
        return prior or FixtureSuccessorSendAuthorization(
            command, uuid4(), uuid4(), min(claim.expires_at, datetime.now(timezone.utc) + timedelta(seconds=12)),
        )

    sender = FixtureClaimedPublicationSuccessorSender(controller_database, trust, sink, authorize)
    args = (claim.command.command_id, execution.workflow_namespace, execution.workflow_id, execution.run_id)
    enrollment = {"expected_operation_id": predecessor.operation_id, "expected_predecessor_permit_id": predecessor.permit_id}
    with pytest.raises(PermissionError, match="enrolled fixture publication"):
        sender(*args, False, **(enrollment | {"expected_predecessor_permit_id": uuid4()}))
    monkeypatch.setattr(FixturePublicationSendBarrier, "accept_successor", accept_then_lose_reply)
    with pytest.raises(OSError, match="reply lost"):
        sender(*args, True, **enrollment)
    assert len(remote_acceptances) == 1
    with pytest.raises(PermissionError):
        sender(*args[:-1], "replacement-run", False, **enrollment)

    result = sender(*args, False, **enrollment, cancel_requested=True)
    assert result["publication_state"] == "accepted"
    assert result["fixture_submit_count"] == 1
    assert sender(*args, False, **enrollment) == result
    assert len(remote_acceptances) == 1
    with pytest.raises(PermissionError, match="permanently closed"):
        sink.accept_predecessor(predecessor)
    with psycopg.connect(controller_database) as connection:
        assert connection.execute(
            "SELECT count(*) FROM remote_publication_receipts WHERE id=%s AND remote_id=%s",
            (result["remote_receipt_id"], str(remote_acceptances[0])),
        ).fetchone() == (1,)
        assert connection.execute(
            """SELECT count(*) FROM cost_ledger_entries
               WHERE job_id=%s AND usage->>'kind' = 'settlement'""",
            (result["job_id"],),
        ).fetchone() == (1,)
        workspace, goal, owner = connection.execute(
            "SELECT workspace_id,goal_id,owner_id FROM v4_production_recovery_work WHERE work_id=%s",
            (execution.work_id,),
        ).fetchone()
        for scope in ("workspace", f"goal:{goal}"):
            _task9_set_stop_scope(connection, workspace, scope, 2, True, owner, f"send-settle-stop-{scope}")
    before = rollback.read_p1_recovery_rollback_inventory_v12(controller_database, workspace_id=workspace)
    assert len(before.route_claims) == 1
    with pytest.raises(rollback.RecoveryRollbackVerificationError, match="exact 0066"):
        rollback.read_p1_recovery_rollback_inventory_v13(controller_database, workspace_id=workspace)
    upgrade = _migration(controller_database, "upgrade", "head")
    assert upgrade.returncode == 0, upgrade.stderr
    with pytest.raises(rollback.RecoveryRollbackVerificationError, match="exact 0065"):
        rollback.read_p1_recovery_rollback_inventory_v12(controller_database, workspace_id=workspace)
    after = rollback.read_p1_recovery_rollback_inventory_v13(controller_database, workspace_id=workspace)
    assert after.migration_head == "0066_avatar_inventory"
    assert after.inventory == before.inventory | {
        "schema_version": rollback.ROLLBACK_INVENTORY_SCHEMA_V13,
        "migration_head": after.migration_head,
    }
    assert after.digest != before.digest
    assert after.route_claims == before.route_claims
    downgrade = _migration(controller_database, "downgrade", before.migration_head)
    assert downgrade.returncode == 0, downgrade.stderr
    assert rollback.read_p1_recovery_rollback_inventory_v12(controller_database, workspace_id=workspace) == before
