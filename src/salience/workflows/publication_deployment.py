"""Compose the effects-disabled lifecycle for an authenticated publication route."""

from __future__ import annotations

import asyncio
import os
import signal
from collections.abc import Callable
from contextlib import ExitStack
from typing import TYPE_CHECKING

from salience.cycles.production_routing import (
    ROUTE_FENCE_AUTHORITY_VERSION,
    RouteLeaseAuthority,
)
from salience.workflows.temporal_readback import WorkerDrainReceipt
from salience.workflows.worker import run_authenticated_current_route

if TYPE_CHECKING:
    from salience.workflows.worker import _CurrentRouteExecution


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
