"""Exercise the published fixture successor staging controller."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import uuid4

import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from salience.cycles import production_recovery as recovery
from salience.cycles.production_dispatch import FixturePublicationHoldWait
from salience.fixtures.publication_send_barrier import FixturePublicationBarrierScope, FixturePublicationSend
from test_p1_claimed_publication_closure_evidence import _evidence, _record
from test_p1_claimed_publication_closure_intake import _close
from test_p1_claimed_reserved_recovery import seed_claimed_reserved_publication
from test_p1_production_policy_revocation import accounting, cycles, policy
from test_p1_production_recovery import _task9_set_stop_scope
from test_p1_production_recovery_case_opening import (
    _opening_database,
    _publication_liabilities,
    _restricted_role,
)


_EXECUTE_STAGE = (
    "EXECUTE ON FUNCTION public.v4_read_claimed_publication_successor_source_v1(uuid)",
    "EXECUTE ON FUNCTION public.v4_stage_claimed_publication_successor_v1(uuid,jsonb)",
)
_DURATION = timedelta(minutes=2)


@pytest.fixture(scope="module")
def controller_database():
    with _opening_database("0062_p1_claimed_successor_stage") as database:
        yield database


@pytest.fixture
def held_source(controller_database, monkeypatch, request, tmp_path):
    monkeypatch.setenv("TEST_DATABASE_URL", controller_database)
    case, authority, opening = seed_claimed_reserved_publication(
        request.getfixturevalue("accounting"), controller_database,
    )
    original, binding = case["request"], case["publication_binding"]
    send = FixturePublicationSend(
        original.operation_id, opening.request_fingerprint, original.provider_id, str(original.account_id),
        original.idempotency_key, case["opening_permit_id"], case["opening_claim_id"], 1,
    )
    predecessor = (send.operation_id, send.permit_id, 1, binding.workflow_id, binding.workflow_run_id)
    wait = FixturePublicationHoldWait(predecessor, _DURATION, datetime.now(timezone.utc) + _DURATION)
    dispatch = case["dispatch"]
    assert dispatch.record_publication_liability_held(
        binding.publication_request_id, "reconcile", "reconciliation_unresolved", fixture_wait=wait,
    )
    deadline = dispatch.fixture_publication_wait_deadline(binding.publication_request_id, predecessor)
    assert deadline is not None
    signer = Ed25519PrivateKey.generate()
    scope = FixturePublicationBarrierScope(original.route.environment_id, "default", uuid4())
    trust = recovery.ProductionClaimedPublicationClosureTrust(scope, signer.public_key())
    _, proof = _close(tmp_path / "barrier.sqlite", signer, scope, send)
    authority.authorize_claimed_publication_closure = lambda command: (
        recovery.ProductionClaimedPublicationClosureAuthorization(
            command, uuid4(), uuid4(), datetime.now(timezone.utc) + timedelta(seconds=30),
        )
    )
    opener = _controller(controller_database, authority, trust)
    opened = opener.open_case(opening)
    if request.param == "forged":
        with psycopg.connect(controller_database) as connection:
            _record(connection, opened, _evidence(case, opening.request_fingerprint) | {
                "namespace": scope.namespace,
                "barrier_id": str(scope.barrier_id),
                "closure_id": str(proof.closure_id),
                "signer_sha256": sha256(signer.public_key().public_bytes_raw()).hexdigest(),
            })
    else:
        opener.record_claimed_publication_closure(opened.work_id, proof)
    command = recovery.ProductionClaimedPublicationSuccessorStageCommand(
        work_id=opened.work_id, command_id=uuid4(), closure_id=proof.closure_id,
        workflow_namespace=scope.namespace, workflow_id=binding.workflow_id, run_id=binding.workflow_run_id,
        case_revision=opened.resulting_revision, workspace_stop_revision=1, goal_stop_revision=1,
        hold_deadline=deadline,
    )
    return authority, trust, command, send, opened, opening


def _controller(database, authority, trust):
    return recovery.ProductionRecoveryCaseController(
        recovery.ProductionRecoveryWorkRepository(database),
        authority=authority, commands=None, closure_trust=trust,
    )


@pytest.mark.parametrize("held_source", ["signed"], indirect=True)
def test_restricted_controller_stages_exact_receipt_and_requests_authority_again(controller_database, held_source):
    authority, trust, command, send, opened, _ = held_source
    decision = recovery.ProductionClaimedPublicationSuccessorStageAuthorization(
        command, uuid4(), uuid4(), datetime.now(timezone.utc) + timedelta(seconds=30),
    )
    calls = []

    def authorize(received):
        calls.append(received)
        return decision

    authority.authorize_claimed_publication_successor_stage = authorize
    before = _publication_liabilities(controller_database, send.operation_id)
    with _restricted_role(controller_database, _EXECUTE_STAGE) as database:
        controller = _controller(database, authority, trust)
        staged = controller.stage_claimed_publication_successor(command)
        assert controller.stage_claimed_publication_successor(command) == staged
    assert calls == [command, command]
    assert staged.command == command
    assert (staged.case_id, staged.operation_id, staged.permit_id, staged.claim_id) == (
        opened.case_id, send.operation_id, send.permit_id, send.claim_id,
    )
    assert (staged.decision_id, staged.route_decision_id) == (decision.decision_id, decision.route_decision_id)
    assert staged.recorded_at < decision.expires_at
    assert _publication_liabilities(controller_database, send.operation_id) == before


@pytest.mark.parametrize("held_source", ["signed"], indirect=True)
@pytest.mark.parametrize("denial", ["no_trust", "wrong_scope", "wrong_key", "no_authority", "mismatch", "expired"])
def test_controller_denies_untrusted_or_stale_stage(controller_database, held_source, denial):
    authority, trust, command, send, _, _ = held_source
    if denial == "no_trust":
        trust = None
    if denial == "wrong_scope":
        trust = replace(trust, scope=replace(trust.scope, barrier_id=uuid4()))
    if denial == "wrong_key":
        trust = replace(trust, public_key=Ed25519PrivateKey.generate().public_key())
    authority.authorize_claimed_publication_successor_stage = None
    if denial in {"mismatch", "expired"}:
        authority.authorize_claimed_publication_successor_stage = lambda received: (
            recovery.ProductionClaimedPublicationSuccessorStageAuthorization(
                replace(received, command_id=uuid4()) if denial == "mismatch" else received,
                uuid4(), uuid4(), datetime.now(timezone.utc) + timedelta(seconds=-1 if denial == "expired" else 30),
            )
        )
    before = _publication_liabilities(controller_database, send.operation_id)
    with _restricted_role(controller_database, _EXECUTE_STAGE) as database:
        with pytest.raises(PermissionError):
            _controller(database, authority, trust).stage_claimed_publication_successor(command)
    assert _publication_liabilities(controller_database, send.operation_id) == before
    with psycopg.connect(controller_database) as connection:
        assert connection.execute(
            "SELECT count(*) FROM v4_claimed_publication_successor_stages WHERE work_id=%s", (command.work_id,),
        ).fetchone() == (0,)


@pytest.mark.parametrize("held_source", ["forged"], indirect=True)
def test_controller_verifies_the_retained_signature_before_authorizing(controller_database, held_source):
    authority, trust, command, _, _, _ = held_source

    def authorize(received):
        pytest.fail("the authority callback received a stage without valid fixture finality")

    authority.authorize_claimed_publication_successor_stage = authorize
    with _restricted_role(controller_database, _EXECUTE_STAGE) as database:
        with pytest.raises(PermissionError, match="signature is invalid"):
            _controller(database, authority, trust).stage_claimed_publication_successor(command)


@pytest.mark.parametrize("held_source", ["signed"], indirect=True)
def test_writer_rechecks_stop_revision_after_authorization(controller_database, held_source):
    authority, trust, command, send, _, opening = held_source

    def authorize(received):
        with psycopg.connect(controller_database) as connection:
            _task9_set_stop_scope(
                connection, opening.workspace_id, "workspace", 2, True, opening.actor_id, "stage-stop",
            )
            _task9_set_stop_scope(
                connection, opening.workspace_id, "workspace", 3, False, opening.actor_id, "stage-clear",
            )
        return recovery.ProductionClaimedPublicationSuccessorStageAuthorization(
            received, uuid4(), uuid4(), datetime.now(timezone.utc) + timedelta(seconds=30),
        )

    authority.authorize_claimed_publication_successor_stage = authorize
    before = _publication_liabilities(controller_database, send.operation_id)
    with _restricted_role(controller_database, _EXECUTE_STAGE) as database:
        with pytest.raises(PermissionError):
            _controller(database, authority, trust).stage_claimed_publication_successor(command)
    assert _publication_liabilities(controller_database, send.operation_id) == before
    with psycopg.connect(controller_database) as connection:
        assert connection.execute(
            "SELECT count(*) FROM v4_claimed_publication_successor_stages WHERE work_id=%s", (command.work_id,),
        ).fetchone() == (0,)
