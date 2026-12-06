import asyncio
import hashlib
import os
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
import pytest
from temporalio.api.common.v1 import Payload, Payloads
from temporalio.api.workflowservice.v1 import RegisterNamespaceRequest
from temporalio.client import (
    Client, ScheduleUpdate, Schedule, ScheduleActionStartWorkflow, ScheduleIntervalSpec, ScheduleSpec, ScheduleState,
)
from temporalio.service import RPCError, RPCStatusCode, TLSConfig

from salience.cycles.production_routing import (
    PRODUCTION_ACTIVITY_ALLOWLIST, PRODUCTION_WORKFLOW_ALLOWLIST,
    ProductionRouteManifestV1, RouteLease, RouteLeaseClaim, RouteTupleV1, route_manifest_sha256, route_tuple_sha256,
)
from salience.cycles.production_schedule_control import TemporalScheduleDescriptor
from test_qualification_route_authority import _enroll, _SCHEDULE_SCHEMA, lease_database
from salience.workflows.qualification_route_authority import QualificationRouteAuthority
from salience.workflows.qualification_temporal_schedule import QualificationTemporalScheduleTarget
from salience.workflows.qualification_temporal import QualificationTemporalAdapter, QualificationWorkerIdentity


@pytest.fixture(scope="module")
def namespace():
    name = "qualification-schedules-" + uuid4().hex
    async def register():
        client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"])
        request = RegisterNamespaceRequest(namespace=name)
        request.workflow_execution_retention_period.FromTimedelta(timedelta(days=1))
        await client.workflow_service.register_namespace(request)
    asyncio.run(register())
    return name


@pytest.fixture
def schedules(namespace, monkeypatch):
    endpoint = os.environ["TEST_TEMPORAL_TARGET"]
    queue = "qualification-synthetic"
    binding = RouteTupleV1(
        uuid4(), uuid4(), endpoint, namespace, queue, "production-publication",
        PRODUCTION_WORKFLOW_ALLOWLIST, PRODUCTION_ACTIVITY_ALLOWLIST, (), "exact-head",
    )
    route = ProductionRouteManifestV1(
        uuid4(), binding, route_tuple_sha256(binding), "qualification", (uuid4(),),
        "a" * 64, "b" * 64, "c" * 64,
    )
    identity = QualificationWorkerIdentity(route.worker_build_id, route.artifact_sha256, route.image_sha256)
    adapter = QualificationTemporalAdapter(
        route, uuid4(), TLSConfig(client_cert=b"test", client_private_key=b"test"), identity, lambda *_: None,
    )

    async def connect(address, *, namespace):
        assert (address, namespace) == (endpoint, binding.namespace)
        return await Client.connect(address, namespace=namespace)

    monkeypatch.setattr(adapter, "temporal_connect", connect)
    payloads = Payloads(payloads=[Payload(metadata={"encoding": b"json/plain"}, data=b'{"synthetic":true}')])
    base = TemporalScheduleDescriptor(
        remote_schedule_id="qual-" + uuid4().hex, classification="bound", owner_ref="fixture",
        exclusion_reason=None, workflow_type=binding.workflow_types[0], action_id="synthetic-" + uuid4().hex,
        argument_sha256=hashlib.sha256(payloads.SerializeToString(deterministic=True)).hexdigest(),
        task_queue=queue, route_id=route.route_id, route_tuple_sha256=route.route_tuple_sha256,
        slot_id=route.slots[0], owner_id=uuid4(), fencing_epoch=1,
        route_manifest_sha256=route_manifest_sha256(route), artifact_lock_sha256=route.artifact_lock_sha256,
        cadence_policy_revision="synthetic-v1", interval_seconds=3600,
        first_v4_slot=datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(hours=2),
        remote_state="running", next_action=None, running_action_count=0, source_kind="intelligence_research",
        schedule_id=uuid4(), workspace_id=uuid4(), goal_id=uuid4(), goal_revision=1, source_actor_id=uuid4(),
        source_owner_subject_id=uuid4(), schedule_operator_subject_id=uuid4(),
    )
    excluded = replace(
        base, remote_schedule_id="excluded-" + uuid4().hex, classification="out_of_scope",
        exclusion_reason="explicitly excluded", source_kind=None, schedule_id=None, workspace_id=None,
        goal_id=None, goal_revision=None, source_actor_id=None, source_owner_subject_id=None,
        schedule_operator_subject_id=None,
    )

    async def at_handle(item, operation):
        client = await connect(endpoint, namespace=namespace)
        return await operation(client.get_schedule_handle(item.remote_schedule_id))

    created = []
    async def create():
        client = await connect(endpoint, namespace=namespace)
        for item in (base, excluded):
            deadline = time.monotonic() + 30
            while True:
                try:
                    await client.create_schedule(item.remote_schedule_id, Schedule(
                        ScheduleActionStartWorkflow(item.workflow_type, {"synthetic": True}, id=item.action_id, task_queue=queue),
                        ScheduleSpec(intervals=[ScheduleIntervalSpec(every=timedelta(hours=1))]),
                        state=ScheduleState(paused=True),
                    ))
                    created.append(item)
                    break
                except RPCError as error:
                    if error.status != RPCStatusCode.NOT_FOUND or time.monotonic() >= deadline:
                        raise
                    await asyncio.sleep(.25)
        for _ in range(80):
            visible = {item.id async for item in await client.list_schedules()}
            if visible == {item.remote_schedule_id for item in created}:
                return
            await asyncio.sleep(.25)
        pytest.fail("Temporal visibility failed to converge")
    try:
        asyncio.run(create())
        lease = RouteLease(
            base.route_id, base.slot_id, base.owner_id, base.fencing_epoch,
            datetime.now(timezone.utc) + timedelta(hours=1), base.route_manifest_sha256, base.artifact_lock_sha256,
        )
        digests = {}
        created_at = {}
        for item in created:
            desc = asyncio.run(at_handle(item, lambda handle: handle.describe()))
            created_at[item.remote_schedule_id] = desc.raw_description.info.create_time.ToNanoseconds()
            action = desc.raw_description.schedule.action.start_workflow
            digests[item.remote_schedule_id] = hashlib.sha256(action.SerializeToString(deterministic=True)).hexdigest()

        approval_ids = {base.remote_schedule_id: uuid4()}
        reserved = {}

        def reserve(request, command_id, fingerprint):
            if command_id in reserved:
                assert reserved[command_id] == (request, fingerprint)
                return False
            reserved[command_id] = (request, fingerprint)
            return True

        def build(enrollment, *, reserve_dispatch=reserve, **options):
            pins = {item.remote_schedule_id: digests[item.remote_schedule_id] for item in enrollment}
            timestamps = {item.remote_schedule_id: created_at[item.remote_schedule_id] for item in enrollment}
            if "route_authority" in options:
                return adapter.build_schedule_target(
                    enrollment, route_lease=options.pop("route_lease", lease), action_sha256=pins, create_time_ns=timestamps, **options,
                )
            return QualificationTemporalScheduleTarget(
                route, lease, enrollment, pins, timestamps, adapter.temporal_connect,
                source_approval_ids=options.get("source_approval_ids", approval_ids),
                reserve_dispatch=reserve_dispatch,
            )

        yield adapter, base, excluded, lambda item, op: asyncio.run(at_handle(item, op)), build
    finally:
        for item in created:
            asyncio.run(at_handle(item, lambda handle: handle.delete()))


def test_enrolled_inventory_pause_resume_and_exact_retry(schedules):
    adapter, bound, excluded, at_handle, build = schedules
    target = build((bound, excluded))
    page = target.list_page(None)
    assert page.next_page_token is None
    assert [item.remote_schedule_id for item in page.items] == [excluded.remote_schedule_id, bound.remote_schedule_id]
    assert all(item.remote_state == "paused" for item in page.items)
    remote = bound.remote_schedule_id
    assert target.history_page(remote, None).items == ()
    pause_key, resume_key = str(uuid4()), str(uuid4())
    target.pause(remote, pause_key)
    assert target.describe(remote).paused
    watermark = bound.first_v4_slot
    target.resume_after(remote, resume_key, watermark)
    result = target.describe(remote)
    assert not result.paused and result.resume_after == watermark
    assert result.resume_command_key == resume_key
    assert result.next_action == watermark + timedelta(hours=1)
    def token():
        return at_handle(bound, lambda h: h.describe()).raw_description.conflict_token
    original = token()
    target.resume_after(remote, resume_key, watermark)
    assert token() == original
    with pytest.raises(PermissionError):
        target.resume_after(remote, str(uuid4()), watermark)
    target.pause(remote, str(uuid4()))
    assert target.describe(remote).paused


def test_denies_wrong_scope_drift_and_partial_inventory(schedules):
    adapter, bound, excluded, at_handle, build = schedules
    remote = bound.remote_schedule_id
    target = build((bound, excluded))
    before = at_handle(excluded, lambda h: h.describe()).raw_description
    for outside in (excluded.remote_schedule_id, "unknown"):
        with pytest.raises(PermissionError):
            target.pause(outside, str(uuid4()))
        with pytest.raises(PermissionError):
            target.resume_after(outside, str(uuid4()), bound.first_v4_slot)
    assert before.schedule == at_handle(excluded, lambda h: h.describe()).raw_description.schedule
    with pytest.raises(PermissionError):
        build((bound,)).list_page(None)
    for changed in (replace(bound, argument_sha256="0"*64), replace(bound, interval_seconds=7200),
                    replace(bound, action_id="unexpected")):
        with pytest.raises(PermissionError):
            build((changed, excluded)).pause(remote, str(uuid4()))
    with pytest.raises(PermissionError):
        build((replace(bound, route_id=uuid4()), excluded))


def test_running_and_closed_action_history(schedules, namespace):
    adapter, bound, excluded, at_handle, build = schedules
    target = build((bound, excluded))
    remote = bound.remote_schedule_id
    async def trigger_and_close(handle):
        await handle.trigger()
        for _ in range(50):
            desc = await handle.describe()
            if desc.info.recent_actions:
                execution = desc.raw_description.info.recent_actions[-1].start_workflow_result
                workflow_id = execution.workflow_id
                return workflow_id, execution.run_id
            await asyncio.sleep(.1)
        pytest.fail("synthetic action did not start")
    workflow_id, run_id = at_handle(bound, trigger_and_close)
    try:
        history = target.history_page(remote, None).items
        assert len(history) == 1 and history[0].outcome_class == "running"
        assert history[0].completed_at is None and history[0].started_at is not None
        with pytest.raises(PermissionError):
            target.resume_after(remote, str(uuid4()), bound.first_v4_slot)
    finally:
        async def terminate():
            client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"], namespace=namespace)
            await client.get_workflow_handle(workflow_id, run_id=run_id).terminate()
        asyncio.run(terminate())
    history = target.history_page(remote, None).items
    assert history[0].outcome_class == "terminated"
    assert history[0].completed_at >= history[0].started_at
    assert history[0].workflow_id_sha256 == hashlib.sha256(workflow_id.encode()).hexdigest()


def test_refuses_incomplete_retained_history(schedules, monkeypatch):
    adapter, bound, excluded, _, build = schedules
    connect = adapter.temporal_connect

    async def truncated(address, *, namespace):
        client = await connect(address, namespace=namespace)
        original = client.workflow_service.describe_schedule
        async def describe(*args, **kwargs):
            response = await original(*args, **kwargs)
            response.info.action_count += 1
            return response
        monkeypatch.setattr(client.workflow_service, "describe_schedule", describe)
        return client

    monkeypatch.setattr(adapter, "temporal_connect", truncated)
    target = build((bound, excluded))
    with pytest.raises(PermissionError, match="history"):
        target.history_page(bound.remote_schedule_id, None)


def test_ack_without_applied_pause_holds(schedules, monkeypatch):
    adapter, bound, excluded, _, build = schedules
    connect = adapter.temporal_connect

    async def ignored(address, *, namespace):
        client = await connect(address, namespace=namespace)
        async def acknowledge(request, **kwargs):
            assert any(request.conflict_token)
        monkeypatch.setattr(client.workflow_service, "update_schedule", acknowledge)
        return client

    monkeypatch.setattr(adapter, "temporal_connect", ignored)
    target = build((bound, excluded))
    with pytest.raises(PermissionError, match="readback"):
        target.pause(bound.remote_schedule_id, str(uuid4()))


def test_changed_workflow_configuration_and_wrong_lease_hold(schedules):
    _, bound, excluded, at_handle, build = schedules
    target = build((bound, excluded))

    async def change(handle):
        def update(args):
            args.description.schedule.action.execution_timeout = timedelta(seconds=500)
            return ScheduleUpdate(schedule=args.description.schedule)
        await handle.update(update)
        for _ in range(30):
            if (await handle.describe()).schedule.action.execution_timeout == timedelta(seconds=500):
                return
            await asyncio.sleep(.2)
        pytest.fail("Temporal schedule update did not apply")

    at_handle(bound, change)
    with pytest.raises(PermissionError, match="action"):
        target.pause(bound.remote_schedule_id, str(uuid4()))
    with pytest.raises(PermissionError, match="lease"):
        build((replace(bound, owner_id=uuid4()), excluded))


def test_uncertain_applied_command_reconciles_using_exact_request(schedules, monkeypatch):
    adapter, bound, excluded, at_handle, build = schedules
    original = at_handle(bound, lambda h: h.describe()).raw_description
    connect = adapter.temporal_connect
    key = str(uuid4())

    async def uncertain(address, *, namespace):
        client = await connect(address, namespace=namespace)
        update = client.workflow_service.update_schedule
        async def apply_and_timeout(request, **kwargs):
            assert request.request_id == key and request.conflict_token == original.conflict_token
            await update(request, **kwargs)
            raise TimeoutError
        monkeypatch.setattr(client.workflow_service, "update_schedule", apply_and_timeout)
        return client

    monkeypatch.setattr(adapter, "temporal_connect", uncertain)
    target = build((bound, excluded))
    target.pause(bound.remote_schedule_id, key)
    current = at_handle(bound, lambda h: h.describe()).raw_description
    assert key in current.schedule.state.notes
    assert current.schedule.action == original.schedule.action
    assert current.schedule.spec == original.schedule.spec
    assert current.schedule.policies == original.schedule.policies
    target.pause(bound.remote_schedule_id, key)


def test_bound_epoch_cadence_must_match_canonical_slot(schedules):
    _, bound, excluded, _, build = schedules
    off_cadence = replace(bound, first_v4_slot=bound.first_v4_slot + timedelta(seconds=3))
    with pytest.raises(PermissionError, match="cadence"):
        build((off_cadence, excluded)).describe(bound.remote_schedule_id)


def test_exact_resume_replay_after_later_action_is_read_only(schedules, namespace):
    _, bound, excluded, at_handle, build = schedules
    first = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    bound = replace(bound, first_v4_slot=first)
    target = build((bound, excluded))
    key = str(uuid4())
    watermark = first + timedelta(hours=2)
    target.resume_after(bound.remote_schedule_id, key, watermark)

    async def trigger(handle):
        await handle.trigger()
        for _ in range(40):
            raw = (await handle.describe()).raw_description
            if raw.info.recent_actions:
                return raw.info.recent_actions[-1].start_workflow_result
            await asyncio.sleep(.1)
        pytest.fail("later action did not start")
    execution = at_handle(bound, trigger)
    try:
        assert target.describe(bound.remote_schedule_id).running_action_count == 1
        before = at_handle(bound, lambda h: h.describe()).raw_description
        target.resume_after(bound.remote_schedule_id, key, watermark)
        after = at_handle(bound, lambda h: h.describe()).raw_description
        assert after.conflict_token == before.conflict_token
        assert after.schedule == before.schedule
    finally:
        async def terminate():
            client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"], namespace=namespace)
            await client.get_workflow_handle(execution.workflow_id, run_id=execution.run_id).terminate()
        asyncio.run(terminate())


def test_recreated_schedule_requires_new_approved_incarnation(schedules, namespace):
    _, bound, excluded, at_handle, build = schedules
    target = build((bound, excluded))
    original = at_handle(bound, lambda h: h.describe())
    at_handle(bound, lambda h: h.delete())

    async def recreate():
        client = await Client.connect(os.environ["TEST_TEMPORAL_TARGET"], namespace=namespace)
        handle = await client.create_schedule(bound.remote_schedule_id, original.schedule)
        return await handle.describe()
    recreated = asyncio.run(recreate())
    assert original.raw_description.info.create_time != recreated.raw_description.info.create_time
    assert original.raw_description.schedule == recreated.raw_description.schedule
    for operation in (
        lambda: target.describe(bound.remote_schedule_id), lambda: target.history_page(bound.remote_schedule_id, None),
        lambda: target.pause(bound.remote_schedule_id, str(uuid4())),
        lambda: target.resume_after(bound.remote_schedule_id, str(uuid4()), bound.first_v4_slot),
    ):
        with pytest.raises(PermissionError, match="incarnation"):
            operation()
    assert recreated.raw_description.schedule == at_handle(bound, lambda h: h.describe()).raw_description.schedule


@pytest.mark.parametrize("status", (RPCStatusCode.DEADLINE_EXCEEDED, RPCStatusCode.UNAVAILABLE))
def test_post_update_readback_transport_failure_holds(schedules, monkeypatch, status):
    adapter, bound, excluded, _, build = schedules
    connect = adapter.temporal_connect
    error = RPCError("injected readback failure", status, b"")

    async def lose_readback(address, *, namespace):
        client = await connect(address, namespace=namespace)
        service = client.workflow_service
        update = service.update_schedule

        async def unavailable(*args, **kwargs):
            raise error

        async def acknowledge_then_disconnect(request, **kwargs):
            await update(request, **kwargs)
            monkeypatch.setattr(service, "describe_schedule", unavailable)

        monkeypatch.setattr(service, "update_schedule", acknowledge_then_disconnect)
        return client

    monkeypatch.setattr(adapter, "temporal_connect", lose_readback)
    target = build((bound, excluded))
    with pytest.raises(PermissionError, match="readback unavailable") as held:
        target.pause(bound.remote_schedule_id, str(uuid4()))
    assert held.value.__cause__ is error


def test_dispatch_denial_and_unknown_result_send_at_most_once(schedules, monkeypatch):
    adapter, bound, excluded, _, build = schedules
    key = uuid4()
    approval_id = uuid4()
    events = []
    receipts = {}
    enabled = False
    connect = adapter.temporal_connect

    def reserve(request, command_id, fingerprint):
        events.append("reserve")
        assert request.operation_id == bound.goal_id and request.permit_id == approval_id
        assert request.action_kind == "schedule_pause" and request.fencing_epoch == bound.fencing_epoch
        assert command_id == key
        if not enabled:
            raise PermissionError("fixture revoked before dispatch")
        if command_id in receipts:
            assert receipts[command_id] == fingerprint
            return False
        receipts[command_id] = fingerprint
        return True

    async def transport(address, *, namespace):
        client = await connect(address, namespace=namespace)
        async def lost_without_applying(request, *, timeout):
            assert UUID(request.request_id) in receipts
            assert timedelta(0) < timeout < timedelta(seconds=3)
            events.append("send")
            raise TimeoutError
        monkeypatch.setattr(client.workflow_service, "update_schedule", lost_without_applying)
        return client

    monkeypatch.setattr(adapter, "temporal_connect", transport)
    target = build((bound, excluded), reserve_dispatch=reserve, source_approval_ids={bound.remote_schedule_id: approval_id})
    with pytest.raises(PermissionError, match="revoked"):
        target.pause(bound.remote_schedule_id, str(key))
    assert events == ["reserve"]
    enabled = True
    for _ in range(2):
        with pytest.raises(PermissionError, match="readback"):
            target.pause(bound.remote_schedule_id, str(key))
    assert events == ["reserve", "reserve", "send", "reserve"]


def test_builder_requires_deployment_authority_and_bound_approval(schedules):
    _, bound, excluded, _, build = schedules
    with pytest.raises((TypeError, ValueError), match="authority"):
        build((bound, excluded), route_authority=object(), source_approval_ids={bound.remote_schedule_id: uuid4()})
    with pytest.raises((ValueError, PermissionError), match="approval"):
        build((bound, excluded), source_approval_ids={})


def test_temporal_observes_committed_postgres_reservation_and_never_resends(schedules, lease_database, monkeypatch):
    adapter, bound, excluded, at_handle, build = schedules
    database, login, dsn, _ = lease_database
    route = adapter.route
    authority = QualificationRouteAuthority(dsn)
    claim = RouteLeaseClaim(
        bound.route_id, bound.route_manifest_sha256, bound.artifact_lock_sha256,
        bound.slot_id, bound.owner_id, route.worker_build_id,
    )
    _enroll(database, login, claim)
    approval = uuid4()
    with psycopg.connect(database, autocommit=True) as owner:
        owner.execute(_SCHEDULE_SCHEMA.read_text())
        owner.execute(_SCHEDULE_SCHEMA.with_name("qualification-schedule-dispatch.sql").read_text())
        owner.execute(sql.SQL(
            "GRANT EXECUTE ON FUNCTION salience_route_qualification.reserve_schedule_dispatch("
            "uuid,uuid,uuid,uuid,uuid,bigint,text,text,text,uuid,uuid,text,uuid,text) TO {}"
        ).format(sql.Identifier(login)))
        owner.execute(
            """INSERT INTO salience_route_qualification.schedule_grants
               (deployment_id,environment_id,route_id,slot_id,owner_id,fencing_epoch,
                route_manifest_sha256,artifact_lock_sha256,route_tuple_sha256,operation_id,
                permit_id,action_kind,enabled,expires_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'schedule_pause',true,now()+interval '1 hour')""",
            (route.route_tuple.deployment_id, route.route_tuple.environment_id, bound.route_id, bound.slot_id,
             bound.owner_id, bound.fencing_epoch, bound.route_manifest_sha256, bound.artifact_lock_sha256,
             bound.route_tuple_sha256, bound.goal_id, approval),
        )
    lease = authority.claim_slot(claim)
    sent = []
    connect = adapter.temporal_connect

    async def check_at_send(address, *, namespace):
        client = await connect(address, namespace=namespace)
        update = client.workflow_service.update_schedule

        async def send(request, *, timeout):
            with psycopg.connect(database) as independent:
                receipt = independent.execute(
                    """SELECT d.grant_snapshot FROM salience_route_qualification.schedule_dispatch_receipts r
                       JOIN salience_route_qualification.schedule_decisions d USING(decision_id)
                       WHERE r.command_id=%s""", (UUID(request.request_id),),
                ).fetchone()
            assert receipt and receipt[0]["permit_id"] == str(approval)
            assert receipt[0]["operation_id"] == str(bound.goal_id)
            sent.append(request.request_id)
            if len(sent) == 1:
                raise TimeoutError  # The transaction committed; transport outcome stays unknown.
            await update(request, timeout=timeout)

        monkeypatch.setattr(client.workflow_service, "update_schedule", send)
        return client

    monkeypatch.setattr(adapter, "temporal_connect", check_at_send)
    target = build((bound, excluded), route_authority=authority, route_lease=lease,
                   source_approval_ids={bound.remote_schedule_id: approval})
    unknown, accepted = str(uuid4()), str(uuid4())
    for _ in range(2):
        with pytest.raises(PermissionError, match="readback"):
            target.pause(bound.remote_schedule_id, unknown)
    assert sent == [unknown]
    target.pause(bound.remote_schedule_id, accepted)
    target.pause(bound.remote_schedule_id, accepted)
    assert accepted in at_handle(bound, lambda h: h.describe()).raw_description.schedule.state.notes
    with psycopg.connect(database) as owner:
        owner.execute("UPDATE salience_route_qualification.schedule_grants SET enabled=false")
    with pytest.raises(PermissionError):
        target.pause(bound.remote_schedule_id, str(uuid4()))
    assert sent == [unknown, accepted]


def test_elapsed_dispatch_budget_holds_without_sending(schedules, monkeypatch):
    adapter, bound, excluded, _, build = schedules
    connect = adapter.temporal_connect
    calls = []

    def slow_reservation(request, command_id, fingerprint):
        calls.append("reserved")
        time.sleep(3.05)
        return True

    async def transport(address, *, namespace):
        client = await connect(address, namespace=namespace)
        async def unexpected(*args, **kwargs):
            pytest.fail("an exhausted reservation reached the Temporal update")
        monkeypatch.setattr(client.workflow_service, "update_schedule", unexpected)
        return client

    monkeypatch.setattr(adapter, "temporal_connect", transport)
    target = build((bound, excluded), reserve_dispatch=slow_reservation)
    with pytest.raises(PermissionError, match="window expired"):
        target.pause(bound.remote_schedule_id, str(uuid4()))
    assert calls == ["reserved"]
