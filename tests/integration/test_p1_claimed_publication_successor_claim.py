"""Exercise the protected fixture claim for an issued successor."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from salience.cycles.p1_recovery_rollback import (
    RecoveryRollbackVerificationError, validate_recovery_rollback_inventory_v11,
)

import test_p1_production_recovery_case_opening as opening
from test_p1_claimed_publication_successor_issue import (
    _issue, accounting, cycles, held_publication, policy,
)
from test_p1_claimed_publication_successor_stage import _stage
from test_p1_production_recovery import _task9_set_stop_scope
from test_v4_migrations import _migration


_WRITER = "public.v4_claim_claimed_publication_successor_v1"
_SOURCE = "public.v4_read_claimed_publication_successor_claim_source_v1"
_INVENTORY = "public.v4_p1_recovery_rollback_inventory_v11"
_PREVIOUS = "0063_p1_claimed_successor_issue"


@pytest.fixture(scope="module")
def stage_database():
    with opening._opening_database() as database:
        yield database


@pytest.fixture
def issued_publication(held_publication):
    case, opened, stage_command = held_publication
    hold_deadline = datetime.fromisoformat(stage_command["hold_deadline"])
    stage_expiry = min(datetime.now(timezone.utc) + timedelta(seconds=45), hold_deadline)
    stage_command |= {"expires_at": stage_expiry.isoformat()}
    with psycopg.connect(case["database"]) as connection:
        _stage(connection, opened.work_id, stage_command)
    issue_command = stage_command | {
        "command_id": str(uuid4()),
        "stage_command_id": stage_command["command_id"],
        "decision_id": str(uuid4()),
        "route_decision_id": str(uuid4()),
    }
    with psycopg.connect(case["database"]) as connection:
        issued = _issue(connection, opened.work_id, issue_command)
    command = {key: issue_command[key] for key in (
        "case_revision", "workspace_stop_revision", "goal_stop_revision", "workflow_namespace",
        "workflow_id", "run_id", "hold_deadline",
    )}
    command |= {
        "command_id": str(uuid4()),
        "issue_command_id": issued["command_id"],
        "successor_permit_id": issued["successor_permit_id"],
        "decision_id": str(uuid4()),
        "route_decision_id": str(uuid4()),
        "run_attestation_id": str(uuid4()),
        "run_attested_at": datetime.now(timezone.utc).isoformat(),
        "expires_at": min(
            datetime.fromisoformat(issued["permit_expires_at"]),
            datetime.now(timezone.utc) + timedelta(seconds=25),
        ).isoformat(),
    }
    return case, opened, issued, command


def _claim(connection, work_id, command):
    return connection.execute(f"SELECT {_WRITER}(%s,%s)", (work_id, Jsonb(command))).fetchone()[0]


def test_claim_atomically_records_the_exact_second_generation(issued_publication):
    case, opened, issued, command = issued_publication
    baseline = opening._publication_liabilities(case["database"], opened.operation_id)
    with psycopg.connect(case["database"]) as connection:
        assert connection.execute(
            "SELECT to_regprocedure(%s)", (f"{_WRITER}(uuid,jsonb)",),
        ).fetchone()[0] is not None, "the dedicated claim must be installed"
        source, = connection.execute(f"SELECT {_SOURCE}(%s)", (opened.work_id,)).fetchone()
        assert source["issue"] == issued and source["claim"] is None
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="dedicated claim"), connection.transaction():
            connection.execute(
                """INSERT INTO v4_production_effect_permit_claims
                   (claim_id,permit_id,operation_id,generation,route_fence_decision_id)
                   VALUES (%s,%s,%s,2,%s)""",
                (uuid4(), issued["successor_permit_id"], opened.operation_id, uuid4()),
            )
        command["run_attested_at"] = datetime.now(timezone.utc).isoformat()
        result = _claim(connection, opened.work_id, command)
    with psycopg.connect(case["database"]) as connection:
        assert _claim(connection, opened.work_id, command) == result
        with pytest.raises(psycopg.errors.InvalidParameterValue), connection.transaction():
            _claim(connection, opened.work_id, command | {"decision_id": str(uuid4())})
        rows = connection.execute(
            """SELECT claim_id::text,permit_id::text,generation,route_fence_decision_id::text
               FROM v4_production_effect_permit_claims WHERE operation_id=%s ORDER BY generation""",
            (opened.operation_id,),
        ).fetchall()
        assert rows[0][:3] == (issued["claim_id"], issued["permit_id"], 1)
        assert rows[1:] == [(
            result["successor_claim_id"], issued["successor_permit_id"], 2, command["route_decision_id"],
        )]
        assert connection.execute(
            """SELECT current_permit_id::text,generation,current_claim_id::text
               FROM v4_production_current_dispatch WHERE operation_id=%s""", (opened.operation_id,),
        ).fetchone() == (issued["successor_permit_id"], 2, result["successor_claim_id"])
        inventory, = connection.execute(
            f"SELECT {_INVENTORY}(%s)", (case["request"].workspace_id,),
        ).fetchone()
        assert inventory["claimed_successor_claims"] == [result]
        assert inventory["relation_counts"]["claimed_successor_claims"] == 1
        assert not [item for item in inventory["blockers"] if "claimed_successor" in item["kind"]]
        workspace = case["request"].workspace_id
        # Exercise independent lineage validation after the separate SQL blocker checks.
        clean = inventory | {"blockers": []}
        validate_recovery_rollback_inventory_v11(clean, workspace_id=workspace)
        events = [event for event in clean["recovery_events"] if event["event_id"] != result["command_id"]]
        missing_event = clean | {
            "recovery_events": events,
            "relation_counts": clean["relation_counts"] | {"v4_production_recovery_events": len(events)},
        }
        with pytest.raises(RecoveryRollbackVerificationError, match="event inventory"):
            validate_recovery_rollback_inventory_v11(missing_event, workspace_id=workspace)
        changed_attestation = clean | {
            "claimed_successor_claims": [result | {"run_attestation_id": str(uuid4())}],
        }
        with pytest.raises(RecoveryRollbackVerificationError, match="differs from its source"):
            validate_recovery_rollback_inventory_v11(changed_attestation, workspace_id=workspace)
    final = opening._publication_liabilities(case["database"], opened.operation_id)
    claim_state = {"production_current_dispatch", "production_permit_claims"}
    assert {key: value for key, value in final.items() if key not in claim_state} == {
        key: value for key, value in baseline.items() if key not in claim_state
    }
    failed = _migration(case["database"], "downgrade", _PREVIOUS)
    assert failed.returncode != 0 and "claimed successor claim receipt" in failed.stderr


@pytest.mark.parametrize(("field", "replacement"), [
    ("issue_command_id", lambda issue: issue["stage_command_id"]),
    ("successor_permit_id", lambda issue: issue["permit_id"]),
    ("run_id", lambda issue: "replacement-run"),
    ("decision_id", lambda issue: issue["decision_id"]),
    ("route_decision_id", lambda issue: issue["route_decision_id"]),
    ("expires_at", lambda issue: "2000-01-01T00:00:00+00:00"),
    ("expires_at", lambda issue: "2099-01-01T00:00:00+00:00"),
    ("run_attested_at", lambda issue: "2000-01-01T00:00:00+00:00"),
    ("run_attested_at", lambda issue: "2099-01-01T00:00:00+00:00"),
])
def test_claim_denies_rebound_issue_run_or_authority(issued_publication, field, replacement):
    case, opened, issued, command = issued_publication
    with psycopg.connect(case["database"]) as connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            _claim(connection, opened.work_id, command | {field: replacement(issued)})
        assert connection.execute(
            "SELECT current_claim_id FROM v4_production_current_dispatch WHERE operation_id=%s",
            (opened.operation_id,),
        ).fetchone() == (None,)


def test_claim_denies_newer_workspace_stop(issued_publication):
    case, opened, _, command = issued_publication
    with psycopg.connect(case["database"]) as connection:
        request = case["request"]
        actor, = connection.execute(
            "SELECT owner_id FROM v4_production_recovery_work WHERE work_id=%s", (opened.work_id,),
        ).fetchone()
        _task9_set_stop_scope(connection, request.workspace_id, "workspace", 2, True, actor, "claim-stop")
    with psycopg.connect(case["database"]) as connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connection.transaction():
            _claim(connection, opened.work_id, command)


def test_claim_role_cannot_use_generic_claim_with_forged_cookie(issued_publication):
    case, opened, issue, command = issued_publication
    claim_id = uuid4()
    with opening._restricted_role(case["database"], [
        "INSERT ON TABLE public.v4_production_effect_permit_claims",
    ]) as generic:
        with psycopg.connect(generic) as connection:
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied for function"):
                with connection.transaction():
                    _claim(connection, opened.work_id, command)
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match="dedicated claim"):
                with connection.transaction():
                    connection.execute(
                        "SELECT set_config('salience.claimed_successor_claim_v1',%s,true)",
                        (str(claim_id),),
                    )
                    connection.execute(
                        """INSERT INTO public.v4_production_effect_permit_claims
                           (claim_id,permit_id,operation_id,generation,route_fence_decision_id)
                           VALUES (%s,%s,%s,2,%s)""",
                        (claim_id, issue["successor_permit_id"], opened.operation_id, uuid4()),
                    )


def test_claim_replays_and_stays_in_inventory_after_active_stops(issued_publication):
    case, opened, _, command = issued_publication
    database, request = case["database"], case["request"]
    with psycopg.connect(database) as connection:
        receipt = _claim(connection, opened.work_id, command)
    with psycopg.connect(database) as connection:
        actor, = connection.execute(
            "SELECT owner_id FROM v4_production_recovery_work WHERE work_id=%s", (opened.work_id,),
        ).fetchone()
        for scope in ("workspace", f"goal:{request.goal_id}"):
            _task9_set_stop_scope(connection, request.workspace_id, scope, 2, True, actor, f"claim-stop-{scope}")
    with psycopg.connect(database) as connection:
        source, = connection.execute(f"SELECT {_SOURCE}(%s)", (opened.work_id,)).fetchone()
        assert source["claim"] == receipt
        assert _claim(connection, opened.work_id, command) == receipt
        inventory, = connection.execute(f"SELECT {_INVENTORY}(%s)", (request.workspace_id,)).fetchone()
        assert inventory["claimed_successor_claims"] == [receipt]
        assert not [item for item in inventory["blockers"] if "claimed_successor" in item["kind"]]


def test_claim_denies_concurrent_reservation_settlement(issued_publication):
    case, opened, _, command = issued_publication
    database = case["database"]
    with psycopg.connect(database) as accounting_connection, psycopg.connect(database) as claim_connection:
        accounting_connection.execute(
            "SELECT id FROM public.budget_reservations WHERE id=%s FOR UPDATE",
            (case["request"].budget_reservation_id,),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="funding is concurrent"):
            with claim_connection.transaction():
                _claim(claim_connection, opened.work_id, command)
        assert claim_connection.execute(
            "SELECT current_claim_id FROM public.v4_production_current_dispatch WHERE operation_id=%s",
            (opened.operation_id,),
        ).fetchone() == (None,)


def test_empty_claim_migration_can_downgrade_and_restore_the_issue_floor():
    with opening._opening_database(_PREVIOUS) as database:
        for direction, target in (("upgrade", "head"), ("downgrade", _PREVIOUS), ("upgrade", "head")):
            result = _migration(database, direction, target)
            assert result.returncode == 0, result.stdout + result.stderr
