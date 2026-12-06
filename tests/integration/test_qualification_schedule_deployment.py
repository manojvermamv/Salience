"""Exercise the qualification composition with PostgreSQL and Temporal."""

from dataclasses import fields
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from salience.cycles.production_routing import RouteLeaseClaim, route_manifest_sha256
from salience.workflows.qualification_route_authority import QualificationRouteAuthority
from salience.workflows.qualification_schedule_deployment import build_schedule_control
from test_qualification_route_authority import _AUTHORIZE, _RESERVE, _SCHEMA, _enroll, lease_database
from test_qualification_temporal_schedule import namespace, schedules


def test_composed_dispatch_denies_revocation_and_retains_one_exact_receipt(
    lease_database, schedules, monkeypatch,
):
    database, login, dsn, _ = lease_database
    temporal, bound, excluded, at_handle, _ = schedules
    route = temporal.route
    claim = RouteLeaseClaim(
        route.route_id, route_manifest_sha256(route), route.artifact_lock_sha256,
        bound.slot_id, bound.owner_id, route.worker_build_id,
    )
    _enroll(database, login, claim)
    authority = QualificationRouteAuthority(dsn)
    lease = authority.claim_slot(claim)
    approval = uuid4()
    with psycopg.connect(database) as owner:
        for name in ("qualification-schedule-authority.sql", "qualification-schedule-dispatch.sql"):
            owner.execute(_SCHEMA.with_name(name).read_text())
        for signature in (_AUTHORIZE, _RESERVE):
            owner.execute(sql.SQL("GRANT EXECUTE ON FUNCTION " + signature + " TO {}")
                          .format(sql.Identifier(login)))
        owner.execute(
            """INSERT INTO salience_route_qualification.schedule_grants (
               deployment_id, environment_id, route_id, slot_id, owner_id, fencing_epoch,
               route_manifest_sha256, artifact_lock_sha256, route_tuple_sha256,
               operation_id, permit_id, action_kind, expires_at
               ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'schedule_pause',
                         clock_timestamp() + interval '1 hour')""",
            (route.route_tuple.deployment_id, route.route_tuple.environment_id,
             route.route_id, lease.slot_id, lease.owner_id, lease.fencing_epoch,
             lease.route_manifest_sha256, lease.artifact_lock_sha256, route.route_tuple_sha256,
             bound.goal_id, approval),
        )

    pins = {}
    timestamps = {}
    for item in (bound, excluded):
        raw = at_handle(item, lambda handle: handle.describe()).raw_description
        pins[item.remote_schedule_id] = sha256(
            raw.schedule.action.start_workflow.SerializeToString(deterministic=True)
        ).hexdigest()
        timestamps[item.remote_schedule_id] = raw.info.create_time.ToNanoseconds()

    class Alerts:
        def emit_hold(self, *args):
            pytest.fail("no hold alert expected in this transport exercise")

    monkeypatch.setenv("SALIENCE_EFFECTS_ENABLED", "false")
    control = build_schedule_control(
        database, workspace_id=bound.workspace_id, route=route, expected_lease=lease,
        route_authority=authority, temporal=temporal, enrollment=(bound, excluded),
        source_approval_ids={bound.remote_schedule_id: approval},
        action_sha256=pins, create_time_ns=timestamps, alerts=Alerts(),
    )
    binding = SimpleNamespace(
        **{field.name: getattr(bound, field.name) for field in fields(bound)},
        target_alias=route.route_tuple.temporal_endpoint_id,
        namespace=route.route_tuple.namespace,
        member_snapshot={"task_queue": bound.task_queue},
        source_approval_id=uuid4(),
    )
    with pytest.raises(PermissionError, match="canonical schedule approval"):
        control._validate_binding_route(binding)
    binding.source_approval_id = approval
    control._validate_binding_route(binding)
    binding.goal_id = uuid4()
    with pytest.raises(PermissionError, match="canonical schedule goal"):
        control._validate_binding_route(binding)
    command = uuid4()
    initial = at_handle(bound, lambda handle: handle.describe()).raw_description
    with pytest.raises(PermissionError, match="dispatch"):
        control.target.pause(bound.remote_schedule_id, str(command))
    denied = at_handle(bound, lambda handle: handle.describe()).raw_description
    assert denied.schedule == initial.schedule
    assert denied.conflict_token == initial.conflict_token
    with psycopg.connect(database) as owner:
        assert owner.execute(
            "SELECT count(*) FROM salience_route_qualification.schedule_dispatch_receipts"
        ).fetchone() == (0,)
        owner.execute("UPDATE salience_route_qualification.schedule_grants SET enabled=true")

    control.target.pause(bound.remote_schedule_id, str(command))
    applied = at_handle(bound, lambda handle: handle.describe()).raw_description
    assert applied.conflict_token != initial.conflict_token
    assert str(command) in applied.schedule.state.notes
    control.target.pause(bound.remote_schedule_id, str(command))
    replay = at_handle(bound, lambda handle: handle.describe()).raw_description
    assert replay.conflict_token == applied.conflict_token
    with psycopg.connect(database) as owner:
        assert owner.execute(
            """SELECT command_id, grant_snapshot->>'operation_id', grant_snapshot->>'permit_id'
               FROM salience_route_qualification.schedule_dispatch_receipts
               JOIN salience_route_qualification.schedule_decisions USING (decision_id)"""
        ).fetchall() == [(command, str(bound.goal_id), str(approval))]
