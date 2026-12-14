"""Check retained closure against the original held publication in PostgreSQL."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from salience.cycles import production_recovery as recovery
from salience.cycles.production_dispatch import FixturePublicationHoldWait, ProductionEffectDispatch
from test_p1_claimed_publication_closure_intake import (
    _authorized_controller,
    _close,
    accounting,
    claimed_source,
    closure_database,
    cycles,
    policy,
)
from test_p1_claimed_reserved_recovery import _legacy_read
from test_p1_production_policy_revocation import LocalRouteFence
from test_p1_production_recovery import _read_context


def test_held_closure_requires_exact_live_predecessor(claimed_source, tmp_path):
    from salience.cycles._claimed_publication_handoff import read_held_claimed_publication_closure

    opener, opened, scope, send, _ = claimed_source
    database = opener.repository.database_url
    signer = Ed25519PrivateKey.generate()
    _, proof = _close(tmp_path / "barrier.sqlite", signer, scope, send)
    with opener.repository._connect() as connection:
        snapshot = connection.execute(
            "SELECT request_snapshot FROM v4_production_effect_permits WHERE permit_id=%s",
            (send.permit_id,),
        ).fetchone()["request_snapshot"]
    dispatch = ProductionEffectDispatch(database, LocalRouteFence())
    request = UUID(snapshot["publication_request_id"])
    predecessor = (send.operation_id, send.permit_id, 1, snapshot["workflow_id"], snapshot["workflow_run_id"])
    duration = timedelta(seconds=30)
    assert dispatch.record_publication_liability_held(
        request, "reconcile", "reconciliation_unresolved",
        fixture_wait=FixturePublicationHoldWait(predecessor, duration, datetime.now(timezone.utc) + duration),
    )
    deadline = dispatch.fixture_publication_wait_deadline(request, predecessor)
    assert deadline is not None
    arguments = {
        "publication_request_id": request, "operation_id": send.operation_id, "permit_id": send.permit_id,
        "workflow_id": predecessor[3], "run_id": predecessor[4], "workflow_namespace": scope.namespace,
        "expected_deadline": deadline, "closure_id": proof.closure_id,
    }
    assert read_held_claimed_publication_closure(database, **arguments) is False

    def authorize(command):
        return recovery.ProductionClaimedPublicationClosureAuthorization(
            command, uuid4(), uuid4(), datetime.now(timezone.utc) + duration,
        )

    trust = recovery.ProductionClaimedPublicationClosureTrust(scope, signer.public_key())
    controller = _authorized_controller(database, opener, trust, authorize)
    controller.record_claimed_publication_closure(opened.work_id, proof)
    assert read_held_claimed_publication_closure(database, **arguments) is True
    for field, wrong in (
        ("publication_request_id", uuid4()), ("operation_id", uuid4()), ("permit_id", uuid4()),
        ("workflow_id", "different-workflow"), ("run_id", "different-run"),
        ("workflow_namespace", "different-namespace"), ("workflow_namespace", ""), ("closure_id", uuid4()),
        ("expected_deadline", deadline - timedelta(microseconds=1)),
    ):
        assert read_held_claimed_publication_closure(database, **(arguments | {field: wrong})) is False, field

    work = opener.repository.get_work(opened.work_id)
    context = _read_context(opener.repository, recovery, work)
    _legacy_read(opener.repository, work, context, "unknown", "unknown")
    assert read_held_claimed_publication_closure(database, **arguments) is False
