"""Compose the effects-disabled lifecycle for an authenticated publication route."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import ExitStack, suppress
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from salience.cycles.production_routing import (
    ROUTE_FENCE_AUTHORITY_VERSION,
    RouteLeaseAuthority,
)
from salience.workflows.temporal_readback import WorkerDrainReceipt
from salience.workflows.worker import run_authenticated_current_route

if TYPE_CHECKING:
    from salience.workflows.worker import _CurrentRouteExecution


class _RollbackExecution(Protocol):
    @property
    def interpreter_path(self) -> str: ...
    @property
    def command(self) -> tuple[str, ...]: ...
    @property
    def environment(self) -> Mapping[str, str]: ...
    @property
    def runtime_root(self) -> str: ...
    @property
    def workspace_id(self) -> UUID: ...
    @property
    def launch_lock_sha256(self) -> str: ...


def _supervise_rollback_process(
    command: tuple[str, ...], runtime_root: str, environment: dict[str, str], timeout_seconds: float,
) -> int:
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("rollback worker supervision requires the main thread")
    if signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
        raise RuntimeError("rollback worker supervision requires default child-exit handling")

    stop_requested = False

    def request_stop(_signum, _frame):
        nonlocal stop_requested
        stop_requested = True

    with ExitStack() as signal_handlers:
        for signum in (signal.SIGTERM, signal.SIGINT):
            previous_handler = signal.getsignal(signum)
            if previous_handler is None:
                raise RuntimeError("rollback worker shutdown signal handler cannot be restored")
            signal.signal(signum, request_stop)
            signal_handlers.callback(signal.signal, signum, previous_handler)

        if stop_requested:
            raise RuntimeError("rollback worker execution interrupted by shutdown signal")
        deadline = time.monotonic() + timeout_seconds
        try:
            process = subprocess.Popen(
                command,
                cwd=runtime_root,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except (OSError, ValueError):
            raise RuntimeError("rollback worker process could not start") from None

        try:
            while not stop_requested:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("rollback worker exceeded its execution deadline")
                # Keep the exited leader unreaped so its process-group ID cannot be reused.
                if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                    break
                time.sleep(min(remaining, 0.05))
        finally:
            try:
                # A Mac gives PermissionError when all that is left of the group has ended.
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)
            finally:
                status = process.wait()

        if stop_requested:
            raise RuntimeError("rollback worker execution interrupted by shutdown signal")
        return status


def build_rollback_executor(
    *, workspace_id: UUID, launch_lock_sha256: str, timeout_seconds: float,
) -> Callable[[_RollbackExecution], int]:
    """Run the launcher-authenticated command with a deployment-owned scope and deadline."""
    if not isinstance(workspace_id, UUID) or not isinstance(launch_lock_sha256, str) or not re.fullmatch(
        r"[a-f0-9]{64}", launch_lock_sha256,
    ):
        raise ValueError("rollback executor requires a workspace and an exact launch-lock digest")
    if type(timeout_seconds) not in (int, float) or not 0 < timeout_seconds < float("inf"):
        raise ValueError("rollback executor requires a positive finite deadline")

    expected_environment = {
        "SALIENCE_DEPLOYMENT_MODE": "production",
        "SALIENCE_EFFECTS_ENABLED": "false",
        "SALIENCE_PUBLICATION_WORKER_START_MODE": "rollback-restart-v2",
        "SALIENCE_PUBLICATION_ROLLBACK_WORKSPACE_ID": str(workspace_id),
        "SALIENCE_PUBLICATION_WORKER_LAUNCH_LOCK_SHA256": launch_lock_sha256,
    }

    def execute(execution: _RollbackExecution, /) -> int:
        command = execution.command
        environment = dict(execution.environment)
        if (
            execution.workspace_id != workspace_id
            or execution.launch_lock_sha256 != launch_lock_sha256
            or not command
            or command[0] != execution.interpreter_path
            or not os.path.isabs(execution.interpreter_path)
            or not os.path.isabs(execution.runtime_root)
            or any(environment.get(key) != value for key, value in expected_environment.items())
        ):
            raise PermissionError("rollback handoff does not match the pinned effects-disabled deployment")

        return _supervise_rollback_process(command, execution.runtime_root, environment, timeout_seconds)

    return execute


def build_current_route_executor(
    adapter: object,
    *,
    route_authority: RouteLeaseAuthority,
) -> Callable[[_CurrentRouteExecution], WorkerDrainReceipt]:
    """Validate deployment dependencies before the launcher claims a route lease."""
    if (
        os.environ.get("SALIENCE_EFFECTS_ENABLED", "false") != "false"
        or getattr(adapter, "effects_enabled", False) is not False
    ):
        raise PermissionError("publication route rehearsal requires effects to be disabled")

    if (
        getattr(route_authority, "protocol_version", None) != ROUTE_FENCE_AUTHORITY_VERSION
        or not all(
            callable(getattr(route_authority, method, None))
            for method in (
                "claim_slot",
                "renew_slot",
                "authorize_action",
                "release_slot",
                "terminate_slot",
                "read_slot",
            )
        )
    ):
        raise PermissionError("publication route rehearsal requires a route lease authority")

    temporal_connect = getattr(adapter, "temporal_connect", None)
    if not callable(temporal_connect):
        raise PermissionError("publication route rehearsal requires a Temporal connector")
    temporal_readback = getattr(adapter, "temporal_readback", None)
    if not callable(getattr(temporal_readback, "read_worker", None)):
        raise PermissionError("publication route rehearsal requires Temporal worker readback")

    def execute(execution: _CurrentRouteExecution, /) -> WorkerDrainReceipt:
        with asyncio.Runner() as runner, ExitStack() as signal_handlers:
            loop = runner.get_loop()
            stop_requested = asyncio.Event()

            def request_stop(_signum, _frame):
                loop.call_soon_threadsafe(stop_requested.set)

            for signum in (signal.SIGTERM, signal.SIGINT):
                previous_handler = signal.getsignal(signum)
                if previous_handler is None:
                    raise PermissionError("the previous shutdown signal handler cannot be restored")
                signal.signal(signum, request_stop)
                signal_handlers.callback(signal.signal, signum, previous_handler)

            return runner.run(
                run_authenticated_current_route(
                    execution,
                    route_authority=route_authority,
                    temporal_connect=temporal_connect,
                    temporal_readback=temporal_readback,
                    stop_requested=stop_requested,
                )
            )

    return execute


def compose_current_route(
    adapter: object,
) -> tuple[RouteLeaseAuthority, Callable[[_CurrentRouteExecution], WorkerDrainReceipt]]:
    """Bind the launcher and worker to the same deployment-owned route authority."""
    route_authority = getattr(adapter, "route_authority", None)
    return route_authority, build_current_route_executor(adapter, route_authority=route_authority)
