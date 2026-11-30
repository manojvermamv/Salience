"""Exercise restricted staging for the exact held generation-one publication."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from time import sleep
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import pytest

from salience.cycles.p1_recovery_rollback import read_p1_recovery_rollback_inventory_v9
from salience.cycles.production_dispatch import FixturePublicationHoldWait
import test_p1_production_recovery_case_opening as opening
from test_p1_claimed_publication_closure_evidence import _evidence, _record
from test_p1_claimed_reserved_recovery import seed_claimed_reserved_publication
from test_p1_production_policy_revocation import _wait_for_pg_lock, accounting, cycles, policy
from test_p1_production_recovery import _task9_set_stop_scope
from test_v4_migrations import _migration


_REVISION = "0062_p1_claimed_successor_stage"
_PREVIOUS_REVISION = "0061_p1_claimed_closure_evidence"
_STAGE = "public.v4_stage_claimed_publication_successor_v1"
_TABLE = "public.v4_claimed_publication_successor_stages"
_INVENTORY = "public.v4_p1_recovery_rollback_inventory_v9"


@pytest.fixture(scope="module")
def stage_database():
    with opening._opening_database("0062_p1_claimed_successor_stage") as database:
        yield database


@pytest.fixture
def held_publication(stage_database, monkeypatch, request):
    monkeypatch.setenv("TEST_DATABASE_URL", stage_database)
    case, authority, command = seed_claimed_reserved_publication(
        request.getfixturevalue("accounting"), stage_database,
    )
    permit = case["request"]
    binding = case["publication_binding"]
    hold = FixturePublicationHoldWait(
        (permit.operation_id, case["opening_permit_id"], 1, binding.workflow_id, binding.workflow_run_id),
        timedelta(minutes=2),
        datetime.now(timezone.utc) + timedelta(minutes=2),
    )
    assert case["dispatch"].record_publication_liability_held(
        binding.publication_request_id, "reconcile", "reconciliation_unresolved", fixture_wait=hold,
    )
    receipt = opening._controller(stage_database, authority).open_case(command)
    with psycopg.connect(stage_database) as connection:
        deadline, = connection.execute(
            """SELECT (payload->>'fixture_wait_until')::timestamptz FROM v4_cycle_events
               WHERE cycle_id=%s AND kind='production_publication_liability_held'""",
            (command.cycle_id,),
        ).fetchone()
        retained = _record(connection, receipt, _evidence(case, command.request_fingerprint))
    return case, receipt, {
        "command_id": str(uuid4()),
        "closure_id": retained["closure_id"],
        "workflow_namespace": retained["namespace"],
        "workflow_id": binding.workflow_id,
        "run_id": binding.workflow_run_id,
        "case_revision": receipt.resulting_revision,
        "workspace_stop_revision": 1,
        "goal_stop_revision": 1,
        "hold_deadline": deadline.isoformat(),
        "decision_id": str(uuid4()),
        "route_decision_id": str(uuid4()),
        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=15)).isoformat(),
    }


def _stage(connection, work_id, command):
    return connection.execute(f"SELECT {_STAGE}(%s,%s)", (work_id, Jsonb(command))).fetchone()[0]


def test_staging_retains_one_receipt_with_original_publication_liability(held_publication):
    case, opened, command = held_publication
    database = case["database"]
    with psycopg.connect(database) as connection:
        assert connection.execute(
            "SELECT to_regprocedure(%s)", (f"{_STAGE}(uuid,jsonb)",),
        ).fetchone()[0] is not None, "the migration must install the protected staging command"
    before = opening._publication_liabilities(database, opened.operation_id)
    with psycopg.connect(database) as connection:
        staged = _stage(connection, opened.work_id, command)
        assert staged == {
            **(command | {name: staged[name] for name in ("hold_deadline", "expires_at")}),
            "schema_version": "salience.p1-claimed-publication-successor-stage.v1",
            "work_id": str(opened.work_id),
            "workspace_id": str(case["request"].workspace_id),
            "case_id": str(opened.case_id),
            "operation_id": str(opened.operation_id),
            "permit_id": str(case["opening_permit_id"]),
            "claim_id": str(case["opening_claim_id"]),
            "recorded_at": staged["recorded_at"],
        }
        for name in ("hold_deadline", "expires_at"):
            assert datetime.fromisoformat(staged[name]) == datetime.fromisoformat(command[name])
        assert datetime.fromisoformat(staged["recorded_at"]) < datetime.fromisoformat(staged["expires_at"])
    with psycopg.connect(database) as connection:
        assert _stage(connection, opened.work_id, command) == staged
        with pytest.raises(psycopg.errors.InvalidParameterValue), connection.transaction():
            _stage(connection, opened.work_id, command | {"decision_id": str(uuid4())})
        inventory, = connection.execute(
            f"SELECT {_INVENTORY}(%s)", (case["request"].workspace_id,),
        ).fetchone()
        assert inventory["migration_head"] == _REVISION
        assert inventory["schema_version"] == "salience.p1-recovery-rollback-inventory.v9"
        assert inventory["claimed_successor_stages"] == [staged]
        assert inventory["relation_counts"]["claimed_successor_stages"] == 1
        assert not any("claimed_successor_stage" in blocker["kind"] for blocker in inventory["blockers"])
    assert opening._publication_liabilities(database, opened.operation_id) == before
    failed = _migration(database, "downgrade", _PREVIOUS_REVISION)
    assert failed.returncode != 0 and "claimed successor stage" in failed.stderr


def test_v9_readback_validates_the_stage_after_stops_are_set(held_publication):
    case, opened, command = held_publication
    request = case["request"]
    with psycopg.connect(case["database"]) as connection:
        staged = _stage(connection, opened.work_id, command)
        actor, = connection.execute(
            "SELECT owner_id FROM v4_production_recovery_work WHERE work_id=%s", (opened.work_id,),
        ).fetchone()
        for scope in ("workspace", f"goal:{request.goal_id}"):
            _task9_set_stop_scope(connection, request.workspace_id, scope, 2, True, actor, f"stage-stop-{scope}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            _stage(connection, opened.work_id, command)
    inventory = read_p1_recovery_rollback_inventory_v9(case["database"], workspace_id=request.workspace_id)
    assert inventory.inventory["claimed_successor_stages"] == [staged]


def test_inventory_reports_stage_definition_and_hold_lineage_drift(held_publication):
    case, opened, command = held_publication
    workspace_id = case["request"].workspace_id
    with psycopg.connect(case["database"]) as connection, connection.transaction(force_rollback=True):
        _stage(connection, opened.work_id, command)
        connection.execute("SET LOCAL session_replication_role=replica")
        connection.execute(
            "DELETE FROM v4_cycle_events WHERE kind='production_publication_liability_held' AND cycle_id=%s",
            (case["request"].cycle_id,),
        )
        connection.execute("SET LOCAL session_replication_role=origin")
        inventory, = connection.execute(f"SELECT {_INVENTORY}(%s)", (workspace_id,)).fetchone()
        assert {
            "kind": "production_claimed_successor_stage_lineage_mismatch",
            "work_id": str(opened.work_id),
            "command_id": command["command_id"],
        } in inventory["blockers"]
        connection.execute(f"ALTER FUNCTION {_STAGE}(uuid,jsonb) SET search_path=public")
        inventory, = connection.execute(f"SELECT {_INVENTORY}(%s)", (workspace_id,)).fetchone()
        assert {"kind": "production_claimed_successor_stage_definition_mismatch"} in inventory["blockers"]


def test_staging_denies_unknown_status_arriving_after_closure(held_publication):
    case, opened, command = held_publication
    with psycopg.connect(case["database"]) as connection:
        connection.execute(
            """INSERT INTO publication_status_events (
                   publication_attempt_id,sequence_no,state,source,safe_payload_hash
               ) VALUES (%s,100,'unknown','fixture',%s)""",
            (case["publication_binding"].publication_attempt_id, "c" * 64),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="current publication evidence"):
            with connection.transaction():
                _stage(connection, opened.work_id, command)
        assert connection.execute(
            f"SELECT count(*) FROM {_TABLE} WHERE work_id=%s", (opened.work_id,),
        ).fetchone() == (0,)


@pytest.mark.parametrize("condition", ["nonfinite", "expired", "short"])
def test_staging_requires_current_reserved_funds_through_command_expiry(held_publication, condition):
    case, opened, command = held_publication
    with psycopg.connect(case["database"]) as connection:
        mutation = {
            "nonfinite": "reserved_amount='NaN',estimated_amount='NaN'",
            "expired": "expires_at=clock_timestamp()-interval '1 second'",
            "short": "expires_at=clock_timestamp()+interval '5 seconds'",
        }[condition]
        connection.execute(
            f"UPDATE budget_reservations SET {mutation} WHERE id=%s",
            (case["production_reservation_id"],),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with connection.transaction():
                _stage(connection, opened.work_id, command)


def test_staging_rechecks_primary_clock_after_waiting_for_the_receipt_table(held_publication):
    case, opened, command = held_publication
    database = case["database"]
    application_name = f"p1-stage-expiry-{uuid4().hex}"

    def stage(expires_at):
        with psycopg.connect(database, application_name=application_name, options="-c jit=off") as connection:
            return _stage(connection, opened.work_id, command | {"expires_at": expires_at.isoformat()})

    with ThreadPoolExecutor(max_workers=1) as pool, psycopg.connect(database) as blocker:
        blocker.execute(f"LOCK TABLE {_TABLE} IN SHARE MODE")
        expiry = datetime.now(timezone.utc) + timedelta(seconds=2)
        future = pool.submit(stage, expiry)
        assert _wait_for_pg_lock(database, application_name)
        sleep(max(0, (expiry - datetime.now(timezone.utc)).total_seconds()) + 0.02)
        blocker.commit()
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="authority expired during the write"):
            future.result(timeout=5)
    with psycopg.connect(database) as connection:
        assert connection.execute(
            f"SELECT count(*) FROM {_TABLE} WHERE work_id=%s", (opened.work_id,),
        ).fetchone() == (0,)


def test_staging_denies_a_fixed_transaction_snapshot(held_publication):
    case, opened, command = held_publication
    with psycopg.connect(case["database"]) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="read committed"):
            with connection.transaction():
                _stage(connection, opened.work_id, command)


def test_empty_stage_migration_can_downgrade_and_reapply():
    with opening._opening_database(_PREVIOUS_REVISION) as database:
        for direction, target in (
            ("upgrade", _REVISION), ("downgrade", _PREVIOUS_REVISION), ("upgrade", _REVISION),
        ):
            result = _migration(database, direction, target)
            assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(("field", "value"), [
    ("workflow_namespace", "wrong-namespace"),
    ("workflow_id", "wrong-workflow"),
    ("run_id", "wrong-run"),
    ("case_revision", 2),
    ("workspace_stop_revision", 2),
    ("goal_stop_revision", 2),
    ("hold_deadline", "2099-01-01T00:00:00+00:00"),
    ("expires_at", "2000-01-01T00:00:00+00:00"),
    ("expires_at", "2099-01-01T00:00:00+00:00"),
    ("unexpected", "extra-field"),
])
def test_staging_rejects_a_stale_or_invalid_command(held_publication, field, value):
    case, opened, command = held_publication
    with psycopg.connect(case["database"]) as connection:
        with pytest.raises((psycopg.errors.InvalidParameterValue, psycopg.errors.InsufficientPrivilege)):
            with connection.transaction():
                _stage(connection, opened.work_id, command | {field: value})
        assert connection.execute(
            f"SELECT count(*) FROM {_TABLE} WHERE work_id=%s", (opened.work_id,),
        ).fetchone() == (0,)


def test_only_stage_grantee_can_stage_and_receipt_cannot_be_mutated(held_publication):
    case, opened, command = held_publication
    with psycopg.connect(case["database"]) as connection, connection.transaction(force_rollback=True):
        role = sql.Identifier(f"p1_stage_test_{uuid4().hex[:12]}")
        connection.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(role))
        connection.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
        connection.execute(sql.SQL("SET LOCAL ROLE {}").format(role))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            _stage(connection, opened.work_id, command)
        connection.execute("RESET ROLE")
        connection.execute(sql.SQL(f"GRANT EXECUTE ON FUNCTION {_STAGE}(uuid,jsonb) TO {{}}").format(role))
        connection.execute(sql.SQL(f"GRANT INSERT, UPDATE, DELETE, TRUNCATE, SELECT ON {_TABLE} TO {{}}").format(role))
        connection.execute(sql.SQL("SET LOCAL ROLE {}").format(role))
        _stage(connection, opened.work_id, command)
        connection.execute("SELECT set_config('salience.claimed_successor_stage_v1',%s,true)", (command["command_id"],))
        for statement in (
            f"INSERT INTO {_TABLE} SELECT * FROM {_TABLE}",
            f"UPDATE {_TABLE} SET workflow_id='changed'",
            f"DELETE FROM {_TABLE}",
            f"TRUNCATE {_TABLE}",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
                connection.execute(statement)
