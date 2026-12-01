"""Registration-only route leases against a disposable PostgreSQL database."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import os
from pathlib import Path
from threading import Barrier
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


def test_registration_only_authority_always_denies_actions(lease_database, claim):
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
        action_kind="provider_dispatch",
    )
    decision = authority.authorize_action(request)
    assert decision.request == request
    assert not decision.authorized
    assert decision.decision_id is None
    assert decision.reason_code == "route_fence_denied"
