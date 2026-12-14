from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from temporalio.client import Client
from temporalio.service import TLSConfig
from google.protobuf.timestamp_pb2 import Timestamp

from salience.cycles.production_routing import (
    PRODUCTION_ACTIVITY_ALLOWLIST, PRODUCTION_WORKFLOW_ALLOWLIST,
    ProductionRouteManifestV1, RouteLease, RouteSlotReadback, RouteTupleV1,
    route_manifest_sha256, route_tuple_sha256,
)
from salience.workflows.temporal_readback import WorkerReadback


@pytest.fixture
def boundary(monkeypatch):
    from salience.workflows.qualification_temporal import (
        QualificationDrainObservation, QualificationTemporalAdapter, QualificationWorkerIdentity,
    )

    host = "qual.example.invalid:7233"
    route_tuple = RouteTupleV1(
        uuid4(), uuid4(), host, "qual", "qualification-queue", "production-publication",
        PRODUCTION_WORKFLOW_ALLOWLIST, PRODUCTION_ACTIVITY_ALLOWLIST, (), "exact-head",
    )
    route = ProductionRouteManifestV1(
        uuid4(), route_tuple, route_tuple_sha256(route_tuple), "build", (uuid4(),),
        "a" * 64, "b" * 64, "c" * 64,
    )
    identity = QualificationWorkerIdentity(route.worker_build_id, route.artifact_sha256, route.image_sha256)
    scope = (route.route_id, route.slots[0])
    observation = WorkerReadback(
        *scope, uuid4(), 1, route_manifest_sha256(route), route.artifact_lock_sha256,
        host, route_tuple.namespace, route_tuple.task_queue,
        frozenset(route_tuple.workflow_types), frozenset(route_tuple.activity_types),
        0, 0, datetime.now(timezone.utc), True,
    )
    namespace_id = uuid4()
    state = SimpleNamespace(observation=observation, pollers=[], returned_id=namespace_id,
                            connects=[], queues=[])
    tls = TLSConfig(client_cert=b"test-certificate", client_private_key=b"test-key")

    async def observe(*request):
        assert request == scope
        if state.observation is None:
            return None
        return QualificationDrainObservation(state.observation, state.observation.observed_at)

    async def describe_namespace(request, *, timeout):
        assert request.namespace == route_tuple.namespace
        return SimpleNamespace(namespace_info=SimpleNamespace(
            name=request.namespace, id=str(state.returned_id),
        ))

    async def describe_task_queue(request, *, timeout):
        assert request.namespace == route_tuple.namespace and request.task_queue.name == route_tuple.task_queue
        state.queues.append(request.task_queue_type)
        return SimpleNamespace(pollers=state.pollers)

    async def connect(endpoint, *, namespace, tls):
        state.connects.append((endpoint, namespace, tls))
        return SimpleNamespace(namespace=namespace, workflow_service=SimpleNamespace(
            describe_namespace=describe_namespace, describe_task_queue=describe_task_queue,
        ))

    monkeypatch.setattr(Client, "connect", connect)
    adapter = QualificationTemporalAdapter(route, namespace_id, tls, identity, observe)
    return adapter, route, state, scope, tls, identity


@pytest.mark.asyncio
async def test_connector_reuses_exact_tls_and_checks_actual_namespace(boundary):
    adapter, route, state, _, tls, identity = boundary
    with pytest.raises(PermissionError, match="exact"):
        await adapter.temporal_connect("alternate.invalid:7233", namespace="qual")
    assert state.connects == []
    client = await adapter.temporal_connect(route.route_tuple.temporal_endpoint_id, namespace="qual")
    assert state.connects == [(route.route_tuple.temporal_endpoint_id, "qual", tls)]
    assert (client.route_build_id, client.route_artifact_sha256, client.route_image_sha256) == (
        identity.build_id, identity.artifact_sha256, identity.image_sha256,
    )
    state.returned_id = uuid4()
    with pytest.raises(PermissionError, match="namespace"):
        await adapter.temporal_connect(route.route_tuple.temporal_endpoint_id, namespace="qual")


def test_schedule_composition_rechecks_lease_and_reuses_one_authority(boundary, monkeypatch):
    from salience.workflows.qualification_route_authority import QualificationRouteAuthority
    from salience.workflows.qualification_schedule_deployment import build_schedule_control

    adapter, route, state, scope, _, _ = boundary
    lease = RouteLease(
        *scope, state.observation.owner_id, 1, datetime.now(timezone.utc) + timedelta(seconds=30),
        route_manifest_sha256(route), route.artifact_lock_sha256,
    )
    renewed = replace(lease, expires_at=lease.expires_at + timedelta(seconds=30))
    authority = QualificationRouteAuthority("fixture-lease-db")
    current = renewed
    monkeypatch.setattr(authority, "read_slot", lambda *ids: RouteSlotReadback(
        *ids, True, "leased", current, current.fencing_epoch,
    ))
    captured = []
    original = adapter.build_schedule_target

    def build(*args, **kwargs):
        captured.append(kwargs)
        return original(*args, **kwargs)

    class Alerts:
        def emit_hold(self, *args):
            raise AssertionError("composition should not dispatch alerts")

    monkeypatch.setattr(adapter, "build_schedule_target", build)
    args = dict(
        workspace_id=uuid4(), route=route, expected_lease=lease, route_authority=authority,
        temporal=adapter, enrollment=(), source_approval_ids={}, action_sha256={},
        create_time_ns={}, alerts=Alerts(),
    )
    monkeypatch.delenv("SALIENCE_EFFECTS_ENABLED", raising=False)
    with pytest.raises(PermissionError, match="disabled"):
        build_schedule_control("fixture-app-db", **args)
    monkeypatch.setenv("SALIENCE_EFFECTS_ENABLED", "false")
    control = build_schedule_control("fixture-app-db", **args)
    assert control.route_lease == renewed
    assert control.route_authority is authority
    assert captured[0]["route_authority"] is authority
    assert captured[0]["route_lease"] == renewed
    current = replace(renewed, fencing_epoch=2)
    with pytest.raises(PermissionError, match="lease"):
        build_schedule_control("fixture-app-db", **args)
    assert len(captured) == 1


@pytest.mark.asyncio
async def test_readback_needs_independent_active_work_evidence_and_checks_both_pollers(boundary):
    adapter, _, state, scope, _, _ = boundary
    trusted = state.observation
    for observation in (None, replace(trusted, complete=False),
                        replace(trusted, observed_at=trusted.observed_at-timedelta(minutes=1))):
        state.observation = observation
        with pytest.raises(PermissionError, match="readback"):
            await adapter.read_worker(*scope)
    assert state.connects == []
    state.observation = trusted
    assert await adapter.read_worker(*scope) == trusted
    assert len(set(state.queues)) == 2
    historical = Timestamp()
    historical.FromDatetime(trusted.observed_at - timedelta(seconds=1))
    state.pollers = [SimpleNamespace(
        identity=str(trusted.owner_id), last_access_time=historical,
        worker_version_capabilities=SimpleNamespace(build_id="build"),
    )]
    assert await adapter.read_worker(*scope) == trusted
    historical.FromDatetime(trusted.observed_at + timedelta(microseconds=1))
    with pytest.raises(PermissionError, match="pollers"):
        await adapter.read_worker(*scope)
    state.pollers = [SimpleNamespace(identity="any-known-or-unexpected-poller")]
    with pytest.raises(PermissionError, match="pollers"):
        await adapter.read_worker(*scope)
