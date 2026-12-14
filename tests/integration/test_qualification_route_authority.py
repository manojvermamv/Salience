"""Qualification route leases and schedule authority against disposable PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import os
from pathlib import Path
from threading import Barrier
from time import monotonic, sleep
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from salience.cycles.production_dispatch import RouteFenceRequest
from salience.cycles.production_routing import RouteLeaseAuthority, RouteLeaseClaim
from salience.workflows.qualification_route_authority import QualificationRouteAuthority


_SCHEMA = (
    Path(__file__).resolve().parents[2]
    / "deployment/v4/qualification-route-schema.sql"
)
_RUNTIME_GRANTS = """
    GRANT USAGE ON SCHEMA salience_route_qualification TO {role};
    GRANT EXECUTE ON FUNCTION
        salience_route_qualification.claim_slot(uuid, uuid, uuid, text, text, text),
        salience_route_qualification.renew_slot(uuid, uuid, uuid, bigint, timestamptz, text, text),
        salience_route_qualification.read_slot(uuid, uuid)
    TO {role};
"""


@pytest.fixture
def lease_database():
    source = os.environ["TEST_DATABASE_URL"]
    database_name = "route_qualification_" + uuid4().hex
    login = database_name + "_login"
    outsider = database_name + "_other"
    password = "disposable-route-qualification"
    database_url = urlunsplit(urlsplit(source)._replace(path="/" + database_name))
    with psycopg.connect(source, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
        for role in (login, outsider):
            admin.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(password)
                )
            )
        try:
            with psycopg.connect(database_url, autocommit=True) as deployment:
                deployment.execute(_SCHEMA.read_text())
                for role in (login, outsider):
                    deployment.execute(
                        sql.SQL(_RUNTIME_GRANTS).format(role=sql.Identifier(role))
                    )
            yield (
                database_url,
                login,
                make_conninfo(database_url, user=login, password=password),
                make_conninfo(database_url, user=outsider, password=password),
            )
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                    sql.Identifier(database_name)
                )
            )
            for role in (login, outsider):
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


@pytest.fixture
def claim():
    return RouteLeaseClaim(
        route_id=uuid4(),
        slot_id=uuid4(),
        owner_id=uuid4(),
        route_manifest_sha256="a" * 64,
        artifact_lock_sha256="b" * 64,
        build_id="qualification-build",
    )


def _enroll(database, login, claim, *, claim_enabled=True):
    with psycopg.connect(database) as owner:
        owner.execute(
            """
            INSERT INTO salience_route_qualification.slots (
                route_id, slot_id, login_role, approved_owner_id, route_manifest_sha256,
                artifact_lock_sha256, build_id, claim_enabled
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                claim.route_id,
                claim.slot_id,
                login,
                claim.owner_id,
                claim.route_manifest_sha256,
                claim.artifact_lock_sha256,
                claim.build_id,
                claim_enabled,
            ),
        )


def test_claim_requires_current_eligibility_exact_identity_and_scoped_login(
    lease_database, claim
):
    database, login, dsn, outsider_dsn = lease_database
    authority = QualificationRouteAuthority(dsn)
    outsider = QualificationRouteAuthority(outsider_dsn)
    assert isinstance(authority, RouteLeaseAuthority)
    with pytest.raises(PermissionError):
        authority.claim_slot(claim)
    _enroll(database, login, claim, claim_enabled=False)
    with pytest.raises(PermissionError):
        authority.claim_slot(claim)
    with psycopg.connect(database) as deployment:
        deployment.execute(
            "UPDATE salience_route_qualification.slots SET claim_enabled = true "
            "WHERE route_id = %s AND slot_id = %s",
            (claim.route_id, claim.slot_id),
        )
    for field, mismatched in (
        ("route_id", uuid4()),
        ("slot_id", uuid4()),
        ("owner_id", uuid4()),
        ("route_manifest_sha256", "c" * 64),
        ("artifact_lock_sha256", "d" * 64),
        ("build_id", "different-build"),
    ):
        with pytest.raises(PermissionError):
            authority.claim_slot(replace(claim, **{field: mismatched}))
    with pytest.raises(PermissionError):
        outsider.claim_slot(claim)

    lease = authority.claim_slot(claim)
    assert lease.fencing_epoch == 1
    assert authority.read_slot(claim.route_id, claim.slot_id).lease == lease
    assert outsider.read_slot(claim.route_id, claim.slot_id).state == "missing"
    with pytest.raises(PermissionError):
        outsider.renew_slot(lease)


def test_concurrent_claim_has_one_winner_and_runtime_has_no_table_access(
    lease_database, claim
):
    database, login, dsn, _ = lease_database
    _enroll(database, login, claim)
    barrier = Barrier(2, timeout=5)

    def attempt(request):
        barrier.wait()
        try:
            return QualificationRouteAuthority(dsn).claim_slot(request)
        except PermissionError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, (claim, claim)))
    leases = [lease for lease in results if lease is not None]
    assert len(leases) == 1
    assert leases[0].fencing_epoch == 1
    reopened = QualificationRouteAuthority(dsn)
    assert reopened.read_slot(claim.route_id, claim.slot_id).lease == leases[0]
    with psycopg.connect(dsn) as runtime, pytest.raises(
        psycopg.errors.InsufficientPrivilege
    ):
        runtime.execute("UPDATE salience_route_qualification.slots SET claim_enabled = true")


def test_expiry_and_worker_shutdown_keep_slot_held_until_operator_rearms(
    lease_database, claim
):
    database, login, dsn, successor_dsn = lease_database
    successor_login = psycopg.conninfo.conninfo_to_dict(successor_dsn)["user"]
    _enroll(database, login, claim)
    authority = QualificationRouteAuthority(dsn)
    lease = authority.claim_slot(claim)
    renewed = authority.renew_slot(lease)
    assert renewed.fencing_epoch == lease.fencing_epoch
    assert renewed.expires_at > lease.expires_at
    for stale in (
        lease,
        replace(renewed, owner_id=uuid4()),
        replace(renewed, fencing_epoch=2),
    ):
        with pytest.raises(PermissionError):
            authority.renew_slot(stale)

    for close in (authority.release_slot, authority.terminate_slot):
        with pytest.raises(PermissionError):
            close(renewed)
        assert authority.read_slot(claim.route_id, claim.slot_id).lease == renewed

    with psycopg.connect(database) as deployment:
        (database_now,) = deployment.execute("SELECT clock_timestamp()").fetchone()
        assert timedelta() < renewed.expires_at - database_now <= timedelta(seconds=30)
        (expiry,) = deployment.execute(
            "UPDATE salience_route_qualification.slots "
            "SET expires_at = clock_timestamp() - interval '1 second' "
            "WHERE route_id = %s AND slot_id = %s RETURNING expires_at",
            (claim.route_id, claim.slot_id),
        ).fetchone()
    expired_lease = replace(renewed, expires_at=expiry)
    assert authority.read_slot(claim.route_id, claim.slot_id).state == "expired"
    with pytest.raises(PermissionError):
        authority.renew_slot(expired_lease)
    successor = replace(claim, owner_id=uuid4())
    with pytest.raises(PermissionError):
        authority.claim_slot(successor)

    # Model a deployment owner's separately completed stop and drain verification.
    with psycopg.connect(database) as deployment:
        deployment.execute(
            "UPDATE salience_route_qualification.slots "
            "SET state = 'terminated', claim_enabled = true, "
            "login_role = %s, approved_owner_id = %s "
            "WHERE route_id = %s AND slot_id = %s AND owner_id = %s "
            "AND fencing_epoch = %s",
            (
                successor_login, successor.owner_id, claim.route_id, claim.slot_id,
                renewed.owner_id, renewed.fencing_epoch,
            ),
        )
    assert authority.read_slot(claim.route_id, claim.slot_id).state == "missing"
    with pytest.raises(PermissionError):
        authority.claim_slot(successor)
    replacement = QualificationRouteAuthority(successor_dsn)
    assert replacement.read_slot(claim.route_id, claim.slot_id).state == "terminated"
    with pytest.raises(PermissionError):
        replacement.claim_slot(claim)
    new_lease = replacement.claim_slot(successor)
    assert new_lease.fencing_epoch == 2
    with pytest.raises(PermissionError):
        replacement.renew_slot(expired_lease)


@pytest.mark.parametrize("action_kind", ["provider_dispatch", "schedule_pause"])
def test_registration_only_authority_always_denies_actions(lease_database, claim, action_kind):
    database, login, dsn, _ = lease_database
    _enroll(database, login, claim)
    authority = QualificationRouteAuthority(dsn)
    lease = authority.claim_slot(claim)
    request = RouteFenceRequest(
        deployment_id=uuid4(),
        environment_id=uuid4(),
        route_id=claim.route_id,
        slot_id=claim.slot_id,
        owner_id=claim.owner_id,
        fencing_epoch=lease.fencing_epoch,
        route_manifest_sha256=claim.route_manifest_sha256,
        artifact_lock_sha256=claim.artifact_lock_sha256,
        operation_id=uuid4(),
        permit_id=uuid4(),
        route_tuple_sha256="c" * 64,
        action_kind=action_kind,
    )
    decision = authority.authorize_action(request)
    assert decision.request == request
    assert not decision.authorized
    assert decision.decision_id is None
    assert decision.reason_code == "route_fence_denied"


_SCHEDULE_SCHEMA = _SCHEMA.with_name("qualification-schedule-authority.sql")
_AUTHORIZE = (
    "salience_route_qualification.authorize_schedule_action("
    "uuid, uuid, uuid, uuid, uuid, bigint, text, text, text, uuid, uuid, text)"
)


@pytest.fixture
def schedule_grant(lease_database, claim):
    database, login, dsn, outsider_dsn = lease_database
    authority = QualificationRouteAuthority(dsn)
    _enroll(database, login, claim)
    lease = authority.claim_slot(claim)
    request = RouteFenceRequest(
        deployment_id=uuid4(), environment_id=uuid4(),
        route_id=lease.route_id, slot_id=lease.slot_id, owner_id=lease.owner_id,
        fencing_epoch=lease.fencing_epoch, route_manifest_sha256=lease.route_manifest_sha256,
        artifact_lock_sha256=lease.artifact_lock_sha256, route_tuple_sha256="c" * 64,
        operation_id=uuid4(), permit_id=uuid4(), action_kind="schedule_pause",
    )
    with psycopg.connect(database) as owner:
        owner.execute(_SCHEDULE_SCHEMA.read_text())
        for role in (login, psycopg.conninfo.conninfo_to_dict(outsider_dsn)["user"]):
            owner.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION " + _AUTHORIZE + " TO {}")
                .format(sql.Identifier(role))
            )
        (grant_id,) = owner.execute(
            """
            INSERT INTO salience_route_qualification.schedule_grants (
                deployment_id, environment_id, route_id, slot_id, owner_id, fencing_epoch,
                route_manifest_sha256, artifact_lock_sha256, route_tuple_sha256,
                operation_id, permit_id, action_kind, enabled, expires_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true,
                      clock_timestamp() + interval '1 hour') RETURNING grant_id
            """,
            (request.deployment_id, request.environment_id, request.route_id, request.slot_id,
             request.owner_id, request.fencing_epoch, request.route_manifest_sha256,
             request.artifact_lock_sha256, request.route_tuple_sha256, request.operation_id,
             request.permit_id, request.action_kind),
        ).fetchone()
    return authority, lease, request, grant_id


def test_exact_grant_audits_each_invocation_across_renewal(schedule_grant, lease_database):
    authority, lease, request, grant_id = schedule_grant
    database, login, _, _ = lease_database
    first = authority.authorize_action(request)
    assert first.authorized and first.request is request
    authority.renew_slot(lease)
    second = authority.authorize_action(request)
    assert second.authorized and second.request is request
    assert first.decision_id != second.decision_id
    with psycopg.connect(database) as owner:
        rows = owner.execute(
            "SELECT decision_id, grant_id, login_role, grant_snapshot "
            "FROM salience_route_qualification.schedule_decisions"
        ).fetchall()
    assert {row[0] for row in rows} == {first.decision_id, second.decision_id}
    for _, recorded_grant, recorded_login, snapshot in rows:
        assert recorded_grant == grant_id and recorded_login == login
        for field in request.__dataclass_fields__:
            assert str(snapshot[field]) == str(getattr(request, field))


def _assert_denied(authority, request):
    result = authority.authorize_action(request)
    assert result.request is request
    assert not result.authorized and result.decision_id is None
    assert result.reason_code == "route_fence_denied"


def test_only_enrolled_schedule_scope_and_login_can_authorize(schedule_grant, lease_database):
    authority, _, request, _ = schedule_grant
    database, _, dsn, outsider_dsn = lease_database
    _assert_denied(QualificationRouteAuthority(outsider_dsn), request)
    for field, value in (
        ("deployment_id", uuid4()), ("environment_id", uuid4()), ("route_id", uuid4()),
        ("slot_id", uuid4()), ("owner_id", uuid4()), ("fencing_epoch", 2),
        ("route_manifest_sha256", "d" * 64), ("artifact_lock_sha256", "d" * 64),
        ("route_tuple_sha256", "d" * 64), ("route_tuple_sha256", None),
        ("operation_id", uuid4()), ("permit_id", uuid4()), ("action_kind", "schedule_resume"),
        ("action_kind", "provider_dispatch"),
    ):
        _assert_denied(authority, replace(request, **{field: value}))
    with psycopg.connect(dsn, autocommit=True) as runtime:
        for statement in (
            "SELECT * FROM salience_route_qualification.schedule_grants",
            "INSERT INTO salience_route_qualification.schedule_grants DEFAULT VALUES",
            "SELECT * FROM salience_route_qualification.schedule_decisions",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                runtime.execute(statement)
    with psycopg.connect(database) as owner, pytest.raises(psycopg.errors.CheckViolation):
        owner.execute(
            "UPDATE salience_route_qualification.schedule_grants SET action_kind='provider_dispatch'"
        )


def test_revocation_and_expiry_hold_granted_actions(schedule_grant, lease_database):
    authority, _, request, _ = schedule_grant
    database, login, _, _ = lease_database
    with psycopg.connect(database, autocommit=True) as owner:
        owner.execute("UPDATE salience_route_qualification.schedule_grants SET enabled=false")
        _assert_denied(authority, request)
        owner.execute(
            "UPDATE salience_route_qualification.schedule_grants "
            "SET enabled=true, expires_at=clock_timestamp()"
        )
        _assert_denied(authority, request)
        owner.execute(
            "UPDATE salience_route_qualification.schedule_grants "
            "SET expires_at=clock_timestamp() + interval '1 hour'"
        )
        owner.execute(
            sql.SQL("REVOKE EXECUTE ON FUNCTION " + _AUTHORIZE + " FROM {}")
            .format(sql.Identifier(login))
        )
        _assert_denied(authority, request)
        owner.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + _AUTHORIZE + " TO {}")
            .format(sql.Identifier(login))
        )
        owner.execute(
            "UPDATE salience_route_qualification.slots SET expires_at=clock_timestamp()"
        )
        _assert_denied(authority, request)
        assert owner.execute(
            "SELECT count(*) FROM salience_route_qualification.schedule_decisions"
        ).fetchone() == (0,)


@pytest.mark.parametrize("state", ["released", "terminated"])
def test_closed_slot_denies_current_grant(schedule_grant, lease_database, state):
    authority, _, request, _ = schedule_grant
    database, _, _, _ = lease_database
    assert authority.authorize_action(request).authorized
    with psycopg.connect(database) as owner:
        owner.execute(
            "UPDATE salience_route_qualification.slots SET state=%s "
            "WHERE route_id=%s AND slot_id=%s",
            (state, request.route_id, request.slot_id),
        )
    _assert_denied(authority, request)


def test_slot_transfer_requires_new_epoch_grant(schedule_grant, lease_database, claim):
    authority, _, request, _ = schedule_grant
    database, _, _, successor_dsn = lease_database
    successor = replace(claim, owner_id=uuid4())
    with psycopg.connect(database) as owner:
        owner.execute(
            "UPDATE salience_route_qualification.slots SET state='released', "
            "claim_enabled=true, login_role=%s, approved_owner_id=%s",
            (psycopg.conninfo.conninfo_to_dict(successor_dsn)["user"], successor.owner_id),
        )
    _assert_denied(authority, request)
    replacement = QualificationRouteAuthority(successor_dsn)
    lease = replacement.claim_slot(successor)
    _assert_denied(replacement, request)
    _assert_denied(replacement, replace(request, owner_id=lease.owner_id,
                                        fencing_epoch=lease.fencing_epoch))


def test_expiry_checked_after_waiting_for_grant_lock(schedule_grant, lease_database):
    authority, _, request, grant_id = schedule_grant
    database, login, _, _ = lease_database
    with (
        ThreadPoolExecutor(max_workers=1) as pool,
        psycopg.connect(database) as owner,
        psycopg.connect(database, autocommit=True) as observer,
    ):
        owner.execute(
            "SELECT grant_id FROM salience_route_qualification.schedule_grants "
            "WHERE grant_id = %s FOR UPDATE", (grant_id,),
        )
        pending = pool.submit(authority.authorize_action, request)
        deadline = monotonic() + 1.5
        while not observer.execute(
            "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE datname = current_database() "
            "AND usename = %s AND %s = ANY(pg_blocking_pids(pid)))",
            (login, owner.info.backend_pid),
        ).fetchone()[0]:
            assert monotonic() < deadline, "runtime did not wait on deployment transaction"
            sleep(0.01)
        owner.execute(
            "UPDATE salience_route_qualification.schedule_grants "
            "SET expires_at = clock_timestamp() WHERE grant_id = %s", (grant_id,),
        )
        owner.commit()
        decision = pending.result(timeout=3)
        assert not decision.authorized and decision.reason_code == "route_fence_denied"
        assert observer.execute(
            "SELECT count(*) FROM salience_route_qualification.schedule_decisions"
        ).fetchone() == (0,)


def test_schedule_grant_alone_cannot_reserve_a_command(schedule_grant):
    authority, _, request, _ = schedule_grant
    with pytest.raises(PermissionError):
        authority.reserve_schedule_dispatch(request, uuid4(), "e" * 64)


_RESERVE = (
    "salience_route_qualification.reserve_schedule_dispatch("
    "uuid, uuid, uuid, uuid, uuid, bigint, text, text, text, uuid, uuid, text, uuid, text)"
)


@pytest.fixture
def dispatch_grant(schedule_grant, lease_database):
    database, login, _, _ = lease_database
    with psycopg.connect(database) as owner:
        owner.execute(_SCHEMA.with_name("qualification-schedule-dispatch.sql").read_text())
        owner.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + _RESERVE + " TO {}")
            .format(sql.Identifier(login))
        )
    return schedule_grant


@pytest.mark.parametrize("action", ["schedule_pause", "schedule_resume"])
def test_concurrent_dispatch_reserves_one_durable_command(dispatch_grant, lease_database, action):
    authority, _, request, grant_id = dispatch_grant
    database, login, dsn, _ = lease_database
    command_id, fingerprint = uuid4(), "e" * 64
    with psycopg.connect(database) as owner:
        owner.execute("UPDATE salience_route_qualification.schedule_grants SET action_kind=%s",
                      (action,))
    request = replace(request, action_kind=action)
    barrier = Barrier(2, timeout=5)

    def reserve():
        barrier.wait()
        return authority.reserve_schedule_dispatch(request, command_id, fingerprint)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(reserve) for _ in range(2)]
        assert sorted(future.result() for future in futures) == [False, True]
    reopened = QualificationRouteAuthority(dsn)
    assert reopened.reserve_schedule_dispatch(request, command_id, fingerprint) is False
    with pytest.raises(PermissionError):
        reopened.reserve_schedule_dispatch(request, command_id, "d" * 64)
    with psycopg.connect(database) as owner:
        assert owner.execute(
            """
            SELECT r.command_id, r.fingerprint, d.grant_id, d.login_role,
                   d.grant_snapshot->>'action_kind'
            FROM salience_route_qualification.schedule_dispatch_receipts r
            JOIN salience_route_qualification.schedule_decisions d USING (decision_id)
            """
        ).fetchall() == [(command_id, fingerprint, grant_id, login, action)]
    with psycopg.connect(dsn) as runtime, pytest.raises(psycopg.errors.InsufficientPrivilege):
        runtime.execute("DELETE FROM salience_route_qualification.schedule_dispatch_receipts")


def test_dispatch_requires_live_grant_and_safe_time_remaining(dispatch_grant, lease_database):
    authority, _, request, _ = dispatch_grant
    database, _, _, _ = lease_database
    command_id, fingerprint = uuid4(), "e" * 64
    with psycopg.connect(database, autocommit=True) as owner:
        owner.execute("UPDATE salience_route_qualification.schedule_grants SET enabled=false")
        with pytest.raises(PermissionError):
            authority.reserve_schedule_dispatch(request, command_id, fingerprint)
        for interval in ("-1 second", "2 seconds"):
            owner.execute(
                "UPDATE salience_route_qualification.schedule_grants "
                "SET enabled=true, expires_at=clock_timestamp() + %s::interval", (interval,)
            )
            with pytest.raises(PermissionError):
                authority.reserve_schedule_dispatch(request, command_id, fingerprint)
        owner.execute("UPDATE salience_route_qualification.schedule_grants "
                      "SET expires_at=clock_timestamp() + interval '1 hour'")
        owner.execute("UPDATE salience_route_qualification.slots "
                      "SET expires_at=clock_timestamp() + interval '2 seconds'")
        with pytest.raises(PermissionError):
            authority.reserve_schedule_dispatch(request, command_id, fingerprint)
        assert owner.execute(
            "SELECT count(*) FROM salience_route_qualification.schedule_dispatch_receipts"
        ).fetchone() == (0,)


def test_dispatch_command_cannot_move_between_scopes(dispatch_grant, lease_database):
    authority, _, request, _ = dispatch_grant
    database, _, _, _ = lease_database
    command_id, fingerprint = uuid4(), "e" * 64
    assert authority.reserve_schedule_dispatch(request, command_id, fingerprint)
    with psycopg.connect(database, autocommit=True) as owner:
        for action in ("schedule_resume", "schedule_readback"):
            owner.execute("UPDATE salience_route_qualification.schedule_grants SET action_kind=%s",
                          (action,))
            with pytest.raises(PermissionError):
                authority.reserve_schedule_dispatch(replace(request, action_kind=action),
                                                    command_id, fingerprint)
        with pytest.raises(PermissionError):
            authority.reserve_schedule_dispatch(replace(request, action_kind="schedule_readback"),
                                                uuid4(), fingerprint)
