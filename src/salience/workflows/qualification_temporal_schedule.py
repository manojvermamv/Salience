"""Read and fence fixed-interval synthetic schedules in an enrolled namespace."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID

from temporalio.api.enums.v1 import ScheduleOverlapPolicy, WorkflowExecutionStatus
from temporalio.api.schedule.v1 import IntervalSpec, SchedulePolicies, ScheduleSpec
from temporalio.api.workflowservice.v1 import (
    DescribeScheduleRequest, DescribeWorkflowExecutionRequest, ListSchedulesRequest, UpdateScheduleRequest,
)
from temporalio.service import RPCError

from salience.cycles.production_dispatch import RouteFenceRequest
from salience.cycles.production_routing import ProductionRouteManifestV1, RouteLease, route_manifest_sha256
from salience.cycles.production_schedule_control import (
    TemporalScheduleAction, TemporalScheduleDescriptor, TemporalScheduleHistoryPage,
    TemporalScheduleInventoryPage, TemporalScheduleReadback,
)


_RPC_TIMEOUT = timedelta(seconds=3)
_COMMAND_PREFIX = "salience.qualification.v1"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _utc(timestamp):
    return timestamp.ToDatetime(tzinfo=timezone.utc)


def _start_after(watermark, every):
    return watermark + every - (watermark - _EPOCH) % every


def _command_note(action, key, watermark):
    boundary = watermark.isoformat() if watermark else ""
    return "|".join((_COMMAND_PREFIX, action, key, boundary))


def _command_readback(schedule, every):
    note = schedule.state.notes
    watermark = None
    key = None
    if note.startswith(_COMMAND_PREFIX):
        try:
            prefix, action, key, boundary = note.split("|")
            watermark = datetime.fromisoformat(boundary) if boundary else None
            if (prefix != _COMMAND_PREFIX or str(UUID(key)) != key
                or action != ("pause" if schedule.state.paused else "resume")
                or (action == "resume" and watermark is None)
                or (watermark is not None and watermark.utcoffset() != timedelta(0))):
                raise ValueError
        except ValueError as error:
            raise PermissionError("invalid qualification command note") from error
    if schedule.spec.HasField("start_time") != (watermark is not None) or (
        watermark is not None and _utc(schedule.spec.start_time) != _start_after(watermark, every)
    ):
        raise PermissionError("unexpected qualification resume window")
    return key, watermark


class QualificationTemporalScheduleTarget:
    """Synchronous schedule control boundary using a freshly verified connection per operation."""

    def __init__(
        self, route: ProductionRouteManifestV1, route_lease: RouteLease,
        enrollment: tuple[TemporalScheduleDescriptor, ...], action_sha256: Mapping[str, str],
        create_time_ns: Mapping[str, int], connect, *,
        source_approval_ids: Mapping[str, UUID],
        reserve_dispatch: Callable[[RouteFenceRequest, UUID, str], bool],
    ):
        if (not isinstance(route_lease, RouteLease) or route_lease.route_id != route.route_id
            or route_lease.slot_id not in route.slots or route_lease.route_manifest_sha256 != route_manifest_sha256(route)
            or route_lease.artifact_lock_sha256 != route.artifact_lock_sha256):
            raise PermissionError("schedule lease differs from authenticated route")
        self._lease = route_lease
        self._action_sha256 = dict(action_sha256)
        self._create_time_ns = dict(create_time_ns)
        self._binding = route.route_tuple
        self._connect = connect
        self._reserve_dispatch = reserve_dispatch
        if not callable(reserve_dispatch):
            raise TypeError("qualification schedule dispatch reservation required")
        self._source_approval_ids = dict(source_approval_ids)
        self._enrolled = {}
        for item in enrollment:
            if (
                not isinstance(item, TemporalScheduleDescriptor)
                or (item.slot_id, item.owner_id, item.fencing_epoch) != (route_lease.slot_id, route_lease.owner_id, route_lease.fencing_epoch)
                or item.remote_schedule_id in self._enrolled
                or item.route_id != route.route_id or item.route_tuple_sha256 != route.route_tuple_sha256
                or item.route_manifest_sha256 != route_manifest_sha256(route)
                or item.artifact_lock_sha256 != route.artifact_lock_sha256 or item.slot_id not in route.slots
                or (item.classification == "bound" and (
                    item.task_queue != self._binding.task_queue or item.workflow_type not in self._binding.workflow_types
                ))
            ):
                raise PermissionError("invalid or duplicated qualification schedule lease/enrollment")
            self._enrolled[item.remote_schedule_id] = item
        bound_ids = {key for key, item in self._enrolled.items() if item.classification == "bound"}
        if self._source_approval_ids.keys() != bound_ids or any(
            not isinstance(value, UUID) for value in self._source_approval_ids.values()
        ):
            raise PermissionError("exact source approval IDs required for bound schedules")
        if self._enrolled.keys() != self._action_sha256.keys() or any(
            not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
            for digest in self._action_sha256.values()
        ):
            raise PermissionError("exact complete schedule action pins required")
        if self._enrolled.keys() != self._create_time_ns.keys() or any(
            type(value) is not int or value <= 0 for value in self._create_time_ns.values()
        ):
            raise PermissionError("exact complete schedule incarnation pins required")

    def _item(self, remote_id, *, mutation=False):
        item = self._enrolled.get(remote_id)
        if item is None or (mutation and item.classification != "bound"):
            raise PermissionError("schedule is outside enrolled command scope")
        return item

    async def _run(self, operation, *args):
        async with asyncio.timeout(15):
            client = await self._connect(self._binding.temporal_endpoint_id, namespace=self._binding.namespace)
            return await operation(client, *args)

    async def _raw(self, client, item):
        response = await client.workflow_service.describe_schedule(
            DescribeScheduleRequest(namespace=client.namespace, schedule_id=item.remote_schedule_id), timeout=_RPC_TIMEOUT,
        )
        if (
            not response.info.HasField("create_time")
            or response.info.create_time.ToNanoseconds() != self._create_time_ns[item.remote_schedule_id]
        ):
            raise PermissionError("Temporal schedule incarnation differs from enrollment")
        schedule = response.schedule
        action = schedule.action.start_workflow
        digest = sha256(action.input.SerializeToString(deterministic=True)).hexdigest()
        if sha256(action.SerializeToString(deterministic=True)).hexdigest() != self._action_sha256[item.remote_schedule_id]:
            raise PermissionError("Temporal workflow action configuration differs from enrollment")
        if (action.workflow_type.name, action.workflow_id, action.task_queue.name, digest) != (
            item.workflow_type, item.action_id, item.task_queue, item.argument_sha256,
        ):
            raise PermissionError("Temporal schedule action differs from enrollment")
        every = timedelta(seconds=item.interval_seconds)
        if item.classification == "bound" and (item.first_v4_slot - _EPOCH) % every:
            raise PermissionError("enrolled first slot differs from the fixed UTC cadence")
        _, watermark = _command_readback(schedule, every)
        interval = IntervalSpec()
        interval.interval.FromTimedelta(every)
        expected = ScheduleSpec(interval=[interval])
        if watermark is not None:
            expected.start_time.FromDatetime(_start_after(watermark, every))
        policies = SchedulePolicies(overlap_policy=ScheduleOverlapPolicy.SCHEDULE_OVERLAP_POLICY_SKIP)
        policies.catchup_window.FromTimedelta(timedelta(days=365))
        if (schedule.spec != expected or schedule.policies != policies or schedule.state.limited_actions
            or schedule.state.remaining_actions or response.info.invalid_schedule_error or response.info.buffer_size):
            raise PermissionError("Temporal schedule cadence, policy or state differs from qualification scope")
        recent = response.info.recent_actions
        identities = {(r.start_workflow_result.workflow_id, r.start_workflow_result.run_id) for r in recent}
        if (response.info.action_count != len(recent) or len(identities) != len(recent)
            or any(not workflow or not run for workflow, run in identities)
            or any(not r.HasField("schedule_time") or not r.HasField("actual_time") for r in recent)
            or any((r.workflow_id, r.run_id) not in identities for r in response.info.running_workflows)):
            raise PermissionError("complete qualification schedule history is unavailable")
        return response

    async def _history(self, client, item, response):
        actions = []
        for recent in response.info.recent_actions:
            execution = recent.start_workflow_result
            result = await client.workflow_service.describe_workflow_execution(
                DescribeWorkflowExecutionRequest(namespace=client.namespace, execution=execution), timeout=_RPC_TIMEOUT,
            )
            info = result.workflow_execution_info
            running = info.status == WorkflowExecutionStatus.WORKFLOW_EXECUTION_STATUS_RUNNING
            if (info.execution != execution or info.type.name != item.workflow_type or info.task_queue != item.task_queue
                or not info.HasField("start_time") or not info.status or running == info.HasField("close_time")
                or info.status == WorkflowExecutionStatus.WORKFLOW_EXECUTION_STATUS_CONTINUED_AS_NEW):
                raise PermissionError("exact workflow run outcome required for schedule history")
            outcome = WorkflowExecutionStatus.Name(info.status).removeprefix("WORKFLOW_EXECUTION_STATUS_").lower()
            actions.append(TemporalScheduleAction(
                sha256(execution.SerializeToString(deterministic=True)).hexdigest(), _utc(recent.schedule_time),
                _utc(info.start_time), None if running else _utc(info.close_time), outcome,
                sha256(execution.workflow_id.encode()).hexdigest(),
            ))
        return tuple(sorted(actions, key=lambda a: (a.scheduled_slot, a.action_id_sha256)))

    async def _snapshot(self, client, item):
        raw = await self._raw(client, item)
        history = await self._history(client, item, raw)
        # Include both independently described open runs and scheduler-reported liabilities.
        running_ids = {
            sha256(execution.SerializeToString(deterministic=True)).hexdigest()
            for execution in raw.info.running_workflows
        }
        running_ids.update(a.action_id_sha256 for a in history if a.completed_at is None)
        running = len(running_ids)
        next_action = _utc(raw.info.future_action_times[0]) if raw.info.future_action_times else None
        return raw, history, running, next_action

    async def _inventory(self, client):
        seen, tokens, token = set(), set(), b""
        while True:
            page = await client.workflow_service.list_schedules(
                ListSchedulesRequest(namespace=client.namespace, maximum_page_size=100, next_page_token=token),
                timeout=_RPC_TIMEOUT,
            )
            for entry in page.schedules:
                if entry.schedule_id in seen or entry.schedule_id not in self._enrolled:
                    raise PermissionError("unexpected Temporal schedule inventory")
                seen.add(entry.schedule_id)
            token = page.next_page_token
            if not token:
                break
            if token in tokens:
                raise PermissionError("repeated Temporal inventory cursor")
            tokens.add(token)
        if seen != self._enrolled.keys():
            raise PermissionError("incomplete Temporal schedule inventory")
        descriptors = []
        for remote_id in sorted(seen):
            item = self._enrolled[remote_id]
            raw, _, running, next_action = await self._snapshot(client, item)
            descriptors.append(replace(item, remote_state="paused" if raw.schedule.state.paused else "running",
                                       next_action=next_action, running_action_count=running))
        return TemporalScheduleInventoryPage(tuple(descriptors), None)

    def list_page(self, page_token: str | None) -> TemporalScheduleInventoryPage:
        if page_token is not None:
            raise ValueError("unexpected terminal inventory cursor")
        return asyncio.run(self._run(self._inventory))

    async def _history_page(self, client, item):
        raw = await self._raw(client, item)
        return TemporalScheduleHistoryPage(await self._history(client, item, raw), None)

    def history_page(self, remote_schedule_id: str, page_token: str | None) -> TemporalScheduleHistoryPage:
        if page_token is not None:
            raise ValueError("unexpected terminal history cursor")
        return asyncio.run(self._run(self._history_page, self._item(remote_schedule_id)))

    async def _describe(self, client, item):
        raw, history, running, next_action = await self._snapshot(client, item)
        schedule = raw.schedule
        command_key, watermark = _command_readback(schedule, timedelta(seconds=item.interval_seconds))
        observed = dict(
            target_alias=self._binding.temporal_endpoint_id, namespace=client.namespace, paused=schedule.state.paused,
            next_action=next_action, last_slot=history[-1].scheduled_slot if history else None,
            resume_after=watermark, running_action_count=running,
            resume_command_key=command_key if not schedule.state.paused else None,
        )
        identity = {f.name: getattr(item, f.name) for f in fields(TemporalScheduleReadback) if f.name not in observed}
        return TemporalScheduleReadback(**identity, **observed)

    def describe(self, remote_schedule_id: str) -> TemporalScheduleReadback:
        return asyncio.run(self._run(self._describe, self._item(remote_schedule_id)))

    async def _update(self, client, item, key, watermark):
        if str(UUID(key)) != key:
            raise ValueError("canonical command UUID required")
        before, history, running, next_action = await self._snapshot(client, item)
        schedule = before.schedule
        pause = watermark is None
        every = timedelta(seconds=item.interval_seconds)
        _, previous = _command_readback(schedule, every)
        note = _command_note("pause" if pause else "resume", key, previous if pause else watermark)
        if schedule.state.notes == note and schedule.state.paused == pause:
            if not pause and (next_action is None or next_action <= watermark):
                raise PermissionError("strict later resume slot required")
            return
        if not pause and (running or (history and history[-1].scheduled_slot >= item.first_v4_slot)):
            raise PermissionError("drained paused predecessor required for resume")
        if not pause and not schedule.state.paused:
            raise PermissionError("exact paused predecessor or matching prior command required")
        if not any(before.conflict_token):
            raise PermissionError("Temporal schedule conflict token required")
        schedule.state.notes = note
        schedule.state.paused = pause
        if not pause:
            schedule.spec.start_time.FromDatetime(_start_after(watermark, every))
        if self._lease.expires_at <= datetime.now(timezone.utc):
            raise PermissionError("expired schedule lease")
        request = UpdateScheduleRequest(
            namespace=client.namespace, schedule_id=item.remote_schedule_id, schedule=schedule,
            request_id=key, conflict_token=before.conflict_token,
        )
        fence = RouteFenceRequest(
            deployment_id=self._binding.deployment_id, environment_id=self._binding.environment_id,
            route_id=item.route_id, slot_id=item.slot_id, owner_id=item.owner_id, fencing_epoch=item.fencing_epoch,
            route_manifest_sha256=item.route_manifest_sha256, artifact_lock_sha256=item.artifact_lock_sha256,
            route_tuple_sha256=item.route_tuple_sha256, operation_id=item.goal_id,
            permit_id=self._source_approval_ids[item.remote_schedule_id],
            action_kind="schedule_pause" if pause else "schedule_resume",
        )
        identity = {
            "version": "salience.qualification.schedule-dispatch.v1",
            "namespace": client.namespace, "endpoint": self._binding.temporal_endpoint_id,
            "schedule_id": item.remote_schedule_id, "create_time_ns": self._create_time_ns[item.remote_schedule_id],
            "action_sha256": self._action_sha256[item.remote_schedule_id], "verb": fence.action_kind,
            "watermark": watermark.isoformat() if watermark is not None else None,
        }
        fingerprint = sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _RPC_TIMEOUT.total_seconds()
        fresh = await asyncio.to_thread(self._reserve_dispatch, fence, UUID(key), fingerprint)
        if fresh is not True:
            # A committed reservation owns the sole send. This call has already
            # described the target and found no matching command postcondition.
            raise PermissionError("reserved schedule command lacks exact Temporal readback")
        remaining = min(timedelta(seconds=deadline - loop.time()), self._lease.expires_at - datetime.now(timezone.utc))
        if remaining <= timedelta(0):
            raise PermissionError("reserved schedule command dispatch window expired")
        try:
            await client.workflow_service.update_schedule(request, timeout=remaining)
        except (TimeoutError, RPCError):
            pass  # An uncertain RPC is resolved only by exact independent readback.
        for _ in range(12):
            try:
                actual, _, running, next_action = await self._snapshot(client, item)
            except (TimeoutError, RPCError) as error:
                raise PermissionError("exact Temporal schedule command readback unavailable") from error
            if (
                actual.schedule == request.schedule
                and any(actual.conflict_token)
                and actual.conflict_token != before.conflict_token
            ):
                if pause or (not running and next_action is not None and next_action > watermark):
                    return
            await asyncio.sleep(.15)
        raise PermissionError("exact Temporal schedule command readback unavailable")

    def pause(self, remote_schedule_id: str, command_key: str) -> None:
        item = self._item(remote_schedule_id, mutation=True)
        asyncio.run(self._run(self._update, item, command_key, None))

    def resume_after(self, remote_schedule_id: str, command_key: str, start_at: datetime) -> None:
        item = self._item(remote_schedule_id, mutation=True)
        if not isinstance(start_at, datetime) or start_at.utcoffset() is None:
            raise ValueError("aware resume watermark required")
        asyncio.run(self._run(self._update, item, command_key, start_at.astimezone(timezone.utc)))
