"""Verify atomic settlement of the exact accepted claimed fixture successor."""

from uuid import uuid4

import psycopg
import pytest

import test_p1_production_recovery_case_opening as opening
from test_p1_claimed_publication_successor_claim import (
    _claim, accounting, cycles, held_publication, issued_publication, policy,
)


@pytest.fixture(scope="module")
def stage_database():
    with opening._opening_database("0064_p1_claimed_successor_claim") as database:
        yield database


@pytest.fixture
def settlement_source(issued_publication):
    case, opened, issue, command = issued_publication
    with psycopg.connect(case["database"]) as connection:
        claim = _claim(connection, opened.work_id, command)
        snapshot, = connection.execute(
            "SELECT request_snapshot FROM v4_production_effect_permits WHERE permit_id=%s",
            (claim["successor_permit_id"],),
        ).fetchone()
    return case["database"], {
        "operation_id": claim["operation_id"],
        "workspace_id": claim["workspace_id"],
        "original_key": case["request"].idempotency_key,
        "claim": claim,
        "issue": issue,
        "request_snapshot": snapshot,
        "dispatch": {
            "claim_command_id": claim["command_id"],
            "decision_id": str(uuid4()),
            "route_decision_id": str(uuid4()),
        },
    }


def _settle(connection, source, acceptance_id, *, reconciled=False):
    from salience.cycles._claimed_publication_successor_settlement import (
        settle_claimed_publication_successor,
    )
    return settle_claimed_publication_successor(
        connection, source=source, acceptance_id=acceptance_id, reconciled=reconciled,
    )


def _evidence(connection, snapshot):
    return connection.execute(
        """
        SELECT job.state, job.output_payload, effect.status, effect.provider_reference,
               effect.reconciliation_state, plan.actual_cost_micros, reservation.status,
               (SELECT count(*) FROM remote_publication_receipts WHERE publication_attempt_id=%(publication_attempt_id)s),
               (SELECT count(*) FROM publication_status_events
                WHERE publication_attempt_id=%(publication_attempt_id)s AND state='accepted'),
               (SELECT count(*) FROM job_checkpoints WHERE job_id=job.id AND state='publication.accepted'),
               (SELECT count(*) FROM cost_ledger_entries WHERE budget_reservation_id=reservation.id
                  AND usage->>'kind'='settlement'),
               (SELECT count(*) FROM audit_events WHERE job_id=job.id),
               (SELECT count(*) FROM publications WHERE publication_request_id=%(publication_request_id)s)
        FROM jobs job
        JOIN external_effects effect ON effect.job_id=job.id AND effect.id=%(external_effect_id)s
        JOIN publication_plans plan ON plan.id=%(publication_plan_id)s
        JOIN budget_reservations reservation ON reservation.id=plan.budget_reservation_id
        WHERE job.id=%(job_id)s
        """,
        snapshot,
    ).fetchone()


def test_successor_settles_once_and_replays_the_original_result(settlement_source):
    database, source = settlement_source
    acceptance_id = uuid4()
    snapshot = source["request_snapshot"]
    with psycopg.connect(database) as connection:
        result = _settle(connection, source, acceptance_id)
        assert result["publication_state"] == "accepted"
        assert result["job_id"] == snapshot["job_id"]
        assert result["publication_attempt_id"] == snapshot["publication_attempt_id"]
    with psycopg.connect(database) as connection:
        evidence = _evidence(connection, snapshot)
        assert evidence[:7] == (
            "succeeded", {key: value for key, value in result.items() if key not in {"job_id", "trace_id"}},
            "completed", str(acceptance_id), {"reconciled": False}, 0, "settled",
        )
        assert evidence[7:11] == (1, 1, 1, 1)
        assert evidence[12] == 0
        assert result == _settle(connection, source, acceptance_id, reconciled=True)
        assert _evidence(connection, snapshot) == evidence
        with pytest.raises(PermissionError), connection.transaction():
            _settle(connection, source, uuid4())
        assert _evidence(connection, snapshot) == evidence


def test_successor_settlement_shares_the_callers_transaction(settlement_source):
    database, source = settlement_source
    snapshot = source["request_snapshot"]
    with psycopg.connect(database) as connection:
        baseline = _evidence(connection, snapshot)
        with connection.transaction(force_rollback=True):
            assert _settle(connection, source, uuid4(), reconciled=True)["publication_state"] == "accepted"
            assert _evidence(connection, snapshot)[0] == "succeeded"
    with psycopg.connect(database) as connection:
        assert _evidence(connection, snapshot) == baseline


def test_successor_denies_conflicting_original_funding(settlement_source):
    database, source = settlement_source
    snapshot = source["request_snapshot"]
    with psycopg.connect(database) as connection:
        connection.execute(
            "UPDATE budget_reservations SET external_effect_id=NULL WHERE id=%s",
            (snapshot["budget_reservation_id"],),
        )
    with psycopg.connect(database) as connection:
        baseline = _evidence(connection, snapshot)
        with pytest.raises(PermissionError), connection.transaction():
            _settle(connection, source, uuid4())
        assert _evidence(connection, snapshot) == baseline
