"""Observe the exact stopped worker on the isolated, producerless local P1 route."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import json
import re
import subprocess
from uuid import UUID

import psycopg
from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import (
    DescribeNamespaceRequest,
    DescribeTaskQueueRequest,
    ListSchedulesRequest,
)
from temporalio.client import Client
from temporalio.service import TLSConfig


_RPC_TIMEOUT = timedelta(seconds=4)
_OBSERVATION_TIMEOUT_SECONDS = 20
_DOCKER_SOCKET = "unix:///var/run/docker.sock"
_TEMPORAL_SERVER_NAME = "p1q-temporal"
_ENTRYPOINT = [
    "/usr/local/bin/python", "-I", "-B", "-S",
    "/run/salience-control/launch-v4-publication-worker.py",
]
_BINDING_KEYS = (
    "route_id", "slot_id", "owner_id", "fencing_epoch", "route_manifest_sha256",
    "artifact_lock_sha256", "build_id", "image_id", "container_id", "started_at",
    "stop_requested_at", "temporal_server_name", "namespace", "namespace_id", "task_queue",
)
_INSPECT_FIELDS = {
    "id": ".Id",
    "image": ".Image",
    "path": ".Path",
    "args": ".Args",
    "entrypoint": ".Config.Entrypoint",
    "cmd": ".Config.Cmd",
    "restart_policy": ".HostConfig.RestartPolicy.Name",
    "restart_count": ".RestartCount",
    "pid_mode": ".HostConfig.PidMode",
    "status": ".State.Status",
    "running": ".State.Running",
    "restarting": ".State.Restarting",
    "paused": ".State.Paused",
    "dead": ".State.Dead",
    "pid": ".State.Pid",
    "started_at": ".State.StartedAt",
    "finished_at": ".State.FinishedAt",
}
_INSPECT_FORMAT = "{" + ",".join(
    f'{json.dumps(key)}:{{{{json {field}}}}}' for key, field in _INSPECT_FIELDS.items()
) + "}"
_QUEUE_TYPES = {
    "workflow": TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW,
    "activity": TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY,
}
_TIMESTAMP = re.compile(
    r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})"
)


def _instant(value: str) -> tuple[datetime, int]:
    """Keep Docker and protobuf nanoseconds when checking event order."""
    match = _TIMESTAMP.fullmatch(value)
    if match is None:
        raise ValueError("invalid RFC 3339 timestamp")
    seconds, fraction, zone = match.groups()
    return datetime.fromisoformat(seconds + zone), int((fraction or "").ljust(9, "0"))


def _require_binding(binding: dict, tls: TLSConfig) -> dict:
    try:
        binding = {key: binding[key] for key in _BINDING_KEYS}
        epoch = binding["fencing_epoch"]
        if (
            type(epoch) is not int or epoch < 1
            or any(
                not isinstance(binding[key], str) or not binding[key].strip()
                for key in _BINDING_KEYS if key not in ("fencing_epoch", "stop_requested_at")
            )
            or any(
                str(UUID(binding[key])) != binding[key]
                for key in ("route_id", "slot_id", "owner_id", "namespace_id")
            )
            or any(
                re.fullmatch(r"[a-f0-9]{64}", binding[key]) is None
                for key in ("route_manifest_sha256", "artifact_lock_sha256", "container_id")
            )
            or re.fullmatch(r"sha256:[a-f0-9]{64}", binding["image_id"]) is None
            or binding["temporal_server_name"] != _TEMPORAL_SERVER_NAME
            or (binding["stop_requested_at"] is not None and not (
                _instant(binding["started_at"]) < _instant(binding["stop_requested_at"])
                <= _instant(datetime.now(UTC).isoformat())
            ))
        ):
            raise ValueError("incomplete binding")
    except (KeyError, TypeError, ValueError):
        raise PermissionError("the before-stop qualification binding is invalid") from None
    if (
        not isinstance(tls, TLSConfig)
        or not tls.server_root_ca_cert or not tls.client_cert or not tls.client_private_key
        or (tls.verification_server_name or tls.domain) != _TEMPORAL_SERVER_NAME
        or tls.domain not in (None, _TEMPORAL_SERVER_NAME)
    ):
        raise PermissionError("the qualification Temporal server requires pinned mTLS")
    return binding


def _inspect_worker(binding: dict) -> dict:
    try:
        route_id, slot_id, owner_id = (binding[key] for key in ("route_id", "slot_id", "owner_id"))
        if (
            re.fullmatch(r"[a-f0-9]{64}", binding["container_id"]) is None
            or any(str(UUID(value)) != value for value in (route_id, slot_id, owner_id))
            or not _instant(binding["started_at"]) < _instant(datetime.now(UTC).isoformat())
        ):
            raise ValueError("invalid container binding")
    except (AttributeError, KeyError, TypeError, ValueError):
        raise PermissionError("the before-stop qualification container binding is invalid") from None
    command = [
        "--deployment-wiring", "--mode", "current", "--worker-kind", "deployable",
        "--route-id", route_id, "--slot-id", slot_id, "--owner-id", owner_id,
    ]
    expected = {
        "id": binding["container_id"], "image": binding["image_id"],
        "path": _ENTRYPOINT[0], "args": _ENTRYPOINT[1:] + command,
        "entrypoint": _ENTRYPOINT, "cmd": command,
        # With the default PID namespace, the container's init exit also ends its child processes.
        "restart_policy": "no", "restart_count": 0, "pid_mode": "",
        "restarting": False, "paused": False, "dead": False,
        "started_at": binding["started_at"],
    }
    try:
        process = subprocess.run(
            [
                "/usr/bin/docker", "--host", _DOCKER_SOCKET, "container", "inspect",
                "--format", _INSPECT_FORMAT, binding["container_id"],
            ],
            capture_output=True, text=True, check=True, timeout=_RPC_TIMEOUT.total_seconds(),
            env={"PATH": "/usr/bin:/bin"},
        )
        observed = json.loads(process.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise PermissionError("the qualification container inspection is unavailable") from None
    if not isinstance(observed, dict) or any(
        type(observed.get(key)) is not type(value) or observed[key] != value
        for key, value in expected.items()
    ):
        raise PermissionError("Docker reported a different qualification worker")
    return observed


def capture_running_worker(binding: dict) -> None:
    """Require a running exact Docker boot before the controller issues the stop."""
    observed = _inspect_worker(binding)
    if (
        observed.get("status") != "running"
        or observed.get("running") is not True
        or type(observed.get("pid")) is not int or observed["pid"] <= 0
    ):
        raise PermissionError("the bound qualification worker is not running")


def _inspect_stopped(binding: dict) -> str:
    observed = _inspect_worker(binding)
    try:
        finished_at = observed["finished_at"]
        stopped = _instant(finished_at)
    except (KeyError, TypeError, ValueError):
        raise PermissionError("the qualification container exit time is unavailable") from None
    if (
        observed.get("status") != "exited"
        or observed.get("running") is not False
        or type(observed.get("pid")) is not int or observed["pid"] != 0
        or not (
            _instant(binding["stop_requested_at"] or binding["started_at"])
            <= stopped <= _instant(datetime.now(UTC).isoformat())
        )
    ):
        raise PermissionError("the bound qualification worker has no matching process exit")
    return finished_at


async def _temporal_readback(
    binding: dict, temporal_target: str, tls: TLSConfig, finished_at: str,
) -> dict[str, list[dict[str, str]]]:
    namespace = binding["namespace"]
    try:
        async with asyncio.timeout(_RPC_TIMEOUT.total_seconds()):
            client = await Client.connect(temporal_target, namespace=namespace, tls=tls)
        service = client.workflow_service
        described = await service.describe_namespace(
            DescribeNamespaceRequest(namespace=namespace), timeout=_RPC_TIMEOUT,
        )
    except Exception:
        raise PermissionError("qualification Temporal namespace readback is unavailable") from None
    if (
        client.namespace != namespace
        or described.namespace_info.name != namespace
        or described.namespace_info.id != binding["namespace_id"]
    ):
        raise PermissionError("Temporal reported a different qualification namespace")

    try:
        responses = await asyncio.gather(*(
            service.describe_task_queue(
                DescribeTaskQueueRequest(
                    namespace=namespace, task_queue=TaskQueue(name=binding["task_queue"]),
                    task_queue_type=queue_type,
                ),
                timeout=_RPC_TIMEOUT,
            )
            for queue_type in _QUEUE_TYPES.values()
        ))
        schedules = await service.list_schedules(
            ListSchedulesRequest(namespace=namespace, maximum_page_size=1), timeout=_RPC_TIMEOUT,
        )
    except Exception:
        raise PermissionError("qualification Temporal active-work readback is unavailable") from None
    if schedules.schedules or schedules.next_page_token:
        raise PermissionError("the qualification namespace did not conclusively have zero schedules")

    history = {}
    started, finished = _instant(binding["started_at"]), _instant(finished_at)
    for name, response in zip(_QUEUE_TYPES, responses, strict=True):
        history[name] = []
        for poller in response.pollers:
            try:
                accessed = poller.last_access_time.ToJsonString()
                historical = started <= _instant(accessed) < finished
            except ValueError:
                historical = False
            build_id = poller.worker_version_capabilities.build_id
            if (
                not historical or poller.identity != binding["owner_id"]
                or build_id != binding["build_id"]
            ):
                raise PermissionError("Temporal reported an unexpected or current qualification poller")
            history[name].append({
                "identity": poller.identity, "build_id": build_id, "last_access_time": accessed,
            })
    return history


async def _require_zero_executions(
    observation_dsn: str, namespace_id: str, *, expected_database: str, expected_system_id: str,
) -> None:
    """Read persisted workflow executions from the Temporal PostgreSQL primary."""
    if (
        not isinstance(expected_database, str) or not expected_database.strip()
        or not isinstance(expected_system_id, str)
        or re.fullmatch(r"-?[1-9][0-9]{0,19}", expected_system_id) is None
    ):
        raise PermissionError("qualification Temporal PostgreSQL identity pins are invalid")
    expected_identity = (False, True, expected_database, expected_system_id)
    try:
        async with await psycopg.AsyncConnection.connect(
            observation_dsn, connect_timeout=int(_RPC_TIMEOUT.total_seconds()),
            target_session_attrs="primary",
            options="-c default_transaction_read_only=on -c statement_timeout=4000 "
                    "-c lock_timeout=4000 -c row_security=off",
        ) as connection:
            primary = await connection.execute(
                "SELECT pg_catalog.pg_is_in_recovery(),"
                " pg_catalog.current_setting('transaction_read_only') = 'on',"
                " pg_catalog.current_database(), system_identifier::text"
                " FROM pg_catalog.pg_control_system()",
            )
            identity = await primary.fetchone()
            if identity == expected_identity:
                rows = await connection.execute(
                    "SELECT count(namespace_id) FROM public.executions WHERE namespace_id = %s",
                    (UUID(namespace_id).bytes,),
                )
                count = await rows.fetchone()
    except Exception:
        raise PermissionError("qualification Temporal persistence readback is unavailable") from None
    if identity != expected_identity:
        raise PermissionError("qualification Temporal persistence differs from its pinned read-only primary")
    if count != (0,):
        raise PermissionError("the qualification namespace has persisted workflow executions")


async def observe_stopped_worker(
    *, binding: dict, observation_dsn: str, temporal_target: str, tls: TLSConfig,
    expected_database: str, expected_system_id: str,
) -> dict:
    """Corroborate a stopped container and an empty namespace or raise PermissionError."""
    binding = _require_binding(binding, tls)
    try:
        async with asyncio.timeout(_OBSERVATION_TIMEOUT_SECONDS):
            finished_at = await asyncio.to_thread(_inspect_stopped, binding)
            history = await _temporal_readback(binding, temporal_target, tls, finished_at)
            await _require_zero_executions(
                observation_dsn, binding["namespace_id"],
                expected_database=expected_database, expected_system_id=expected_system_id,
            )
            confirmed_finished_at = await asyncio.to_thread(_inspect_stopped, binding)
    except TimeoutError:
        raise PermissionError("qualification stop observation timed out") from None
    if confirmed_finished_at != finished_at:
        raise PermissionError("the qualification container exit changed during observation")
    return {
        **binding, "finished_at": finished_at, "observed_at": datetime.now(UTC).isoformat(),
        "poller_history": history, "poller_counts": {name: len(pollers) for name, pollers in history.items()},
        "namespace_workflow_executions": 0, "namespace_schedules": 0, "complete": True,
    }
