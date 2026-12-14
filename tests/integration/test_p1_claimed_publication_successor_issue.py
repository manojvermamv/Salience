"""Exercise protected issuance for an exact held generation-one publication."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from salience.cycles.p1_recovery_rollback import read_p1_recovery_rollback_inventory_v10
from test_p1_production_recovery import _task9_set_stop_scope

import test_p1_production_recovery_case_opening as opening
from test_p1_claimed_publication_successor_stage import _stage, accounting, cycles, held_publication, policy
from test_v4_migrations import _migration


_ISSUE = "public.v4_issue_claimed_publication_successor_v1"
_INVENTORY = "public.v4_p1_recovery_rollback_inventory_v10"
_PREVIOUS = "0062_p1_claimed_successor_stage"


def _issue(connection, work_id, command):
    return connection.execute(f"SELECT {_ISSUE}(%s,%s)", (work_id, Jsonb(command))).fetchone()[0]


@pytest.fixture(scope="module")
def stage_database():
    with opening._opening_database("0063_p1_claimed_successor_issue") as database:
        yield database


@pytest.fixture
def staged_publication(held_publication):
    case, opened, command = held_publication
    with psycopg.connect(case["database"]) as connection:
        _stage(connection, opened.work_id, command)
    issued_command = command | {
        "command_id": str(uuid4()),
        "stage_command_id": command["command_id"],
        "decision_id": str(uuid4()),
        "route_decision_id": str(uuid4()),
        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=20)).isoformat(),
    }
    return case, opened, command, issued_command


def test_issuance_commits_one_guarded_successor_and_replays_its_receipt(staged_publication):
    case, opened, staged, command = staged_publication
    database = case["database"]
    with psycopg.connect(database) as connection:
        assert connection.execute(
            "SELECT to_regprocedure(%s)", (f"{_ISSUE}(uuid,jsonb)",),
        ).fetchone()[0] is not None, "the migration must install the protected issuance command"
        result = _issue(connection, opened.work_id, command)
    with psycopg.connect(database) as connection:
        assert _issue(connection, opened.work_id, command) == result
        with pytest.raises(psycopg.errors.InvalidParameterValue), connection.transaction():
            _issue(connection, opened.work_id, command | {"decision_id": str(uuid4())})
        rows = connection.execute(
            """SELECT permit_id,generation,request_snapshot,recovery_command_id
               FROM v4_production_effect_permits WHERE operation_id=%s ORDER BY generation""",
            (opened.operation_id,),
        ).fetchall()
        assert len(rows) == 2
        original, successor = rows
        assert original[:2] == (case["opening_permit_id"], 1)
        assert (str(successor[0]), successor[1], str(successor[3])) == (
            result["successor_permit_id"], 2, command["command_id"],
        )
        changed_fields = {
            key for key in original[2].keys() | successor[2].keys()
            if original[2].get(key) != successor[2].get(key)
        }
        assert changed_fields == {"generation", "recovery_command_id", "route_fence_decision_id"}
        assert datetime.fromisoformat(result["permit_expires_at"]) <= datetime.fromisoformat(staged["expires_at"])
        assert connection.execute(
            """SELECT current_permit_id,generation,current_claim_id FROM v4_production_current_dispatch
               WHERE operation_id=%s""", (opened.operation_id,),
        ).fetchone() == (successor[0], 2, None)
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="dedicated claim"), connection.transaction():
            connection.execute(
                """INSERT INTO v4_production_effect_permit_claims
                   (claim_id,permit_id,operation_id,generation,route_fence_decision_id)
                   VALUES (%s,%s,%s,2,%s)""",
                (uuid4(), successor[0], opened.operation_id, uuid4()),
            )
        assert connection.execute(
            "SELECT count(*) FROM v4_production_effect_permit_claims WHERE operation_id=%s",
            (opened.operation_id,),
        ).fetchone() == (1,)
        inventory, = connection.execute(f"SELECT {_INVENTORY}(%s)", (case["request"].workspace_id,)).fetchone()
        assert inventory["claimed_successor_issues"] == [result]
        assert inventory["relation_counts"]["claimed_successor_issues"] == 1
        assert not [item for item in inventory["blockers"] if "claimed_successor_issue" in item["kind"]]
    failed = _migration(database, "downgrade", _PREVIOUS)
    assert failed.returncode != 0 and "claimed successor issue" in failed.stderr


def test_v10_reads_populated_issuance_after_stops(staged_publication):
    case, opened, _, command = staged_publication
    database = case["database"]
    request = case["request"]
    with psycopg.connect(database) as connection:
        issue = _issue(connection, opened.work_id, command)
        actor, = connection.execute(
            "SELECT owner_id FROM v4_production_recovery_work WHERE work_id=%s", (opened.work_id,),
        ).fetchone()
        for scope in ("workspace", f"goal:{request.goal_id}"):
            _task9_set_stop_scope(connection, request.workspace_id, scope, 2, True, actor, f"issue-stop-{scope}")
    inventory = read_p1_recovery_rollback_inventory_v10(database, workspace_id=request.workspace_id)
    assert inventory.inventory["claimed_successor_issues"] == [issue]


@pytest.mark.parametrize(("field", "value"), [
    ("stage_command_id", "wrong"),
    ("workflow_namespace", "replacement-namespace"),
    ("workflow_id", "replacement-workflow"),
    ("run_id", "replacement-run"),
    ("case_revision", 2),
    ("workspace_stop_revision", 2),
    ("goal_stop_revision", 2),
    ("hold_deadline", "2099-01-01T00:00:00+00:00"),
    ("expires_at", "2000-01-01T00:00:00+00:00"),
    ("unexpected", "extra-field"),
])
def test_issuance_rejects_an_inexact_command(staged_publication, field, value):
    case, opened, _, command = staged_publication
    with psycopg.connect(case["database"]) as connection:
        with pytest.raises((psycopg.errors.InvalidParameterValue, psycopg.errors.InsufficientPrivilege)):
            with connection.transaction():
                _issue(connection, opened.work_id, command | {field: value})
        assert connection.execute(
            "SELECT generation FROM v4_production_current_dispatch WHERE operation_id=%s", (opened.operation_id,),
        ).fetchone() == (1,)


def test_empty_issue_migration_can_downgrade_and_reapply():
    with opening._opening_database(_PREVIOUS) as database:
        for direction, target in (("upgrade", "head"), ("downgrade", _PREVIOUS), ("upgrade", "head")):
            result = _migration(database, direction, target)
            assert result.returncode == 0, result.stdout + result.stderr
