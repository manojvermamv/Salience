"""Exercise the restricted authorization for sending a claimed successor."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
import pytest

import test_p1_production_recovery_case_opening as opening
from test_p1_claimed_publication_successor_claim import (
    _claim, accounting, cycles, held_publication, issued_publication, policy, stage_database,
)
from test_p1_production_recovery import _task9_set_stop_scope
from test_v4_migrations import _migration

_READER = "public.v4_read_claimed_publication_successor_send_v1"
_AUTHORIZE = "public.v4_authorize_claimed_publication_successor_send_v1"
_CANCEL = "public.v4_cancel_claimed_publication_successor_send_v1"
_INVENTORY = "public.v4_p1_recovery_rollback_inventory_v12"
_PREVIOUS = "0064_p1_claimed_successor_claim"


@pytest.fixture
def claimed_publication(issued_publication):
    case, opened, _, command = issued_publication
    with psycopg.connect(case["database"]) as connection:
        claim = _claim(connection, opened.work_id, command)
    execution = tuple(claim[key] for key in ("command_id", "workflow_namespace", "workflow_id", "run_id"))
    return case, opened, claim, execution


def _execute(connection, function, arguments):
    placeholders = ",".join(["%s"] * len(arguments))
    return connection.execute(f"SELECT {function}({placeholders})", arguments).fetchone()[0]


def _evidence(claim):
    return uuid4(), uuid4(), min(
        datetime.fromisoformat(claim["expires_at"]),
        datetime.now(timezone.utc) + timedelta(seconds=15),
    )


def test_send_retains_one_exact_authority_on_the_original_claim(claimed_publication):
    case, _, claim, execution = claimed_publication
    arguments = (*execution, *_evidence(claim))
    with psycopg.connect(case["database"]) as connection:
        reader = connection.execute(
            "SELECT to_regprocedure(%s)", (f"{_READER}(uuid,text,text,text)",),
        ).fetchone()[0]
        assert reader is not None, "the restricted successor send reader must be installed"
        source = _execute(connection, _READER, execution)
        assert source["claim"] == claim
        assert source["request_snapshot"]["generation"] == 2
        assert source["request_snapshot"]["workflow_run_id"] == claim["run_id"]
        assert source["dispatch"] is None and source["cancellation"] is None
        dispatch = _execute(connection, _AUTHORIZE, arguments)
        assert dispatch == {
            "schema_version": "salience.p1-claimed-publication-successor-send.v1",
            "claim_command_id": claim["command_id"],
            "decision_id": str(arguments[-3]),
            "route_decision_id": str(arguments[-2]),
            "recorded_at": dispatch["recorded_at"],
            "expires_at": arguments[-1].isoformat(),
        }
    with psycopg.connect(case["database"]) as connection:
        assert _execute(connection, _AUTHORIZE, arguments) == dispatch
        assert _execute(connection, _READER, execution)["dispatch"] == dispatch
        with pytest.raises(psycopg.errors.InvalidParameterValue), connection.transaction():
            _execute(connection, _AUTHORIZE, (*execution, *_evidence(claim)))
        inventory = _execute(connection, _INVENTORY, (case["request"].workspace_id,))
        assert inventory["claimed_successor_sends"] == [dispatch]
        assert inventory["relation_counts"]["claimed_successor_sends"] == 1
        assert not [item for item in inventory["blockers"] if "successor_send" in item["kind"]]
    failed = _migration(case["database"], "downgrade", _PREVIOUS)
    assert failed.returncode != 0 and "successor send evidence" in failed.stderr


@pytest.mark.parametrize("prior_send", [False, True])
def test_send_cancellation_denies_new_dispatch_and_allows_historical_read(claimed_publication, prior_send):
    case, _, claim, execution = claimed_publication
    arguments = (*execution, *_evidence(claim))
    with psycopg.connect(case["database"]) as connection:
        dispatch = _execute(connection, _AUTHORIZE, arguments) if prior_send else None
        cancellation = _execute(connection, _CANCEL, execution)
    with psycopg.connect(case["database"]) as connection:
        assert _execute(connection, _CANCEL, execution) == cancellation
        assert _execute(connection, _READER, execution)["dispatch"] == dispatch
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            _execute(connection, _AUTHORIZE, arguments)
        inventory = _execute(connection, _INVENTORY, (case["request"].workspace_id,))
        assert inventory["claimed_successor_send_cancellations"] == [cancellation]
        assert inventory["relation_counts"]["claimed_successor_send_cancellations"] == 1
        assert not [item for item in inventory["blockers"] if "successor_send" in item["kind"]]


@pytest.mark.parametrize("bad_argument", ["run", "claim_evidence", "same_evidence", "past", "infinite", "late"])
def test_send_denies_wrong_execution_or_authority(claimed_publication, bad_argument):
    case, _, claim, execution = claimed_publication
    decision, route, expiry = _evidence(claim)
    replacements = {
        "run": (*execution[:3], "replacement-run", decision, route, expiry),
        "claim_evidence": (*execution, claim["decision_id"], route, expiry),
        "same_evidence": (*execution, decision, decision, expiry),
        "past": (*execution, decision, route, "2000-01-01T00:00:00+00:00"),
        "infinite": (*execution, decision, route, "infinity"),
        "late": (*execution, decision, route, "2099-01-01T00:00:00+00:00"),
    }
    with psycopg.connect(case["database"]) as connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            _execute(connection, _AUTHORIZE, replacements[bad_argument])
        assert _execute(connection, _READER, execution)["dispatch"] is None


def test_send_denies_stopped_retry_and_preserves_retained_authority(claimed_publication):
    case, opened, claim, execution = claimed_publication
    arguments = (*execution, *_evidence(claim))
    with psycopg.connect(case["database"]) as connection:
        dispatch = _execute(connection, _AUTHORIZE, arguments)
    with psycopg.connect(case["database"]) as connection:
        actor, = connection.execute(
            "SELECT owner_id FROM v4_production_recovery_work WHERE work_id=%s", (opened.work_id,),
        ).fetchone()
        _task9_set_stop_scope(connection, case["request"].workspace_id, "workspace", 2, True, actor, "send-stop")
    with psycopg.connect(case["database"]) as connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            _execute(connection, _AUTHORIZE, arguments)
        assert _execute(connection, _READER, execution)["dispatch"] == dispatch


def test_send_permissions_require_the_fixture_grants(claimed_publication):
    case, _, claim, execution = claimed_publication
    with opening._restricted_role(case["database"]) as generic:
        with psycopg.connect(generic) as connection:
            for routine, arguments in (
                (_READER, execution), (_CANCEL, execution), (_AUTHORIZE, (*execution, *_evidence(claim))),
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"), connection.transaction():
                    _execute(connection, routine, arguments)


def test_send_expiry_stops_reauthorization_but_keeps_readback(claimed_publication):
    case, _, claim, execution = claimed_publication
    with psycopg.connect(case["database"]) as connection:
        expiry, = connection.execute(
            "SELECT least(clock_timestamp()+interval '4 seconds', %s::timestamptz)", (claim["expires_at"],),
        ).fetchone()
        arguments = (*execution, uuid4(), uuid4(), expiry)
        dispatch = _execute(connection, _AUTHORIZE, arguments)
    with psycopg.connect(case["database"]) as connection:
        connection.execute("SELECT pg_sleep_until(%s)", (expiry,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="requires current bounded authority"):
            with connection.transaction():
                _execute(connection, _AUTHORIZE, arguments)
    with psycopg.connect(case["database"]) as connection:
        connection.execute("SET TRANSACTION READ ONLY")
        assert _execute(connection, _READER, execution)["dispatch"] == dispatch


def test_send_lock_serializes_cancellation_during_the_fixture_handoff(claimed_publication):
    case, _, claim, execution = claimed_publication
    arguments = (*execution, *_evidence(claim))
    database = case["database"]
    with psycopg.connect(database) as connection:
        dispatch = _execute(connection, _AUTHORIZE, arguments)
    with psycopg.connect(database) as send_connection, psycopg.connect(database) as cancel_connection:
        assert _execute(send_connection, _AUTHORIZE, arguments) == dispatch
        with pytest.raises(psycopg.errors.LockNotAvailable), cancel_connection.transaction():
            cancel_connection.execute("SET LOCAL lock_timeout='100ms'")
            _execute(cancel_connection, _CANCEL, execution)
    with psycopg.connect(database) as connection:
        assert _execute(connection, _CANCEL, execution)["claim_command_id"] == claim["command_id"]


def test_send_denies_concurrent_settlement_of_the_original_reservation(claimed_publication):
    case, _, claim, execution = claimed_publication
    database = case["database"]
    with psycopg.connect(database) as accounting_connection, psycopg.connect(database) as send_connection:
        accounting_connection.execute(
            "SELECT id FROM public.budget_reservations WHERE id=%s FOR UPDATE",
            (case["request"].budget_reservation_id,),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="funding is concurrent"):
            with send_connection.transaction():
                _execute(send_connection, _AUTHORIZE, (*execution, *_evidence(claim)))
        assert _execute(send_connection, _READER, execution)["dispatch"] is None


@pytest.mark.parametrize("conflict", ["terminal_job", "acceptance_checkpoint", "settlement_ledger", "allocation"])
def test_send_denies_conflicting_canonical_settlement_evidence(claimed_publication, conflict):
    case, opened, claim, execution = claimed_publication
    with psycopg.connect(case["database"]) as connection:
        snapshot = _execute(connection, _READER, execution)["request_snapshot"]
        if conflict == "terminal_job":
            connection.execute("UPDATE jobs SET state='failed', finished_at=clock_timestamp() WHERE id=%(job_id)s", snapshot)
        elif conflict == "acceptance_checkpoint":
            connection.execute(
                """
                INSERT INTO job_checkpoints (job_id, sequence_no, state, checkpoint_payload, trace_id)
                VALUES (%(job_id)s, 1000, 'publication.accepted', '{"checkpoint":"publication.accepted"}', 'test')
                """,
                snapshot,
            )
        elif conflict == "settlement_ledger":
            connection.execute(
                """
                INSERT INTO cost_ledger_entries (budget_reservation_id, job_id, estimated_amount, usage, recorded_at)
                VALUES (%(budget_reservation_id)s, %(job_id)s, 0, '{"kind":"settlement"}', clock_timestamp())
                """,
                snapshot,
            )
        else:
            connection.execute(
                """
                INSERT INTO v4_allocation_reservations (reservation_id, allocation_id, budget_id)
                SELECT %(budget_reservation_id)s, allocation.id, %(budget_id)s
                FROM v4_cycle_allocations allocation
                JOIN v4_production_recovery_work work ON work.cycle_id=allocation.cycle_id
                WHERE work.work_id=%(work_id)s
                """,
                snapshot | {"work_id": opened.work_id},
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            _execute(connection, _AUTHORIZE, (*execution, *_evidence(claim)))
        assert _execute(connection, _READER, execution)["dispatch"] is None


def test_empty_send_migration_can_restore_the_claim_floor():
    with opening._opening_database(_PREVIOUS) as database:
        for direction, target in (("upgrade", "head"), ("downgrade", _PREVIOUS), ("upgrade", "head")):
            result = _migration(database, direction, target)
            assert result.returncode == 0, result.stdout + result.stderr
