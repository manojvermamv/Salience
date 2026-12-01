import asyncio
import signal
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from salience.cycles.production_routing import ROUTE_FENCE_AUTHORITY_VERSION
from salience.workflows.temporal_readback import WorkerDrainReceipt


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.delenv("SALIENCE_EFFECTS_ENABLED", raising=False)

    def unexpected_dependency_call(*args, **kwargs):
        pytest.fail("deployment composition must not access a route or Temporal")

    authority = SimpleNamespace(
        protocol_version=ROUTE_FENCE_AUTHORITY_VERSION,
        claim_slot=unexpected_dependency_call,
        renew_slot=unexpected_dependency_call,
        authorize_action=unexpected_dependency_call,
        release_slot=unexpected_dependency_call,
        terminate_slot=unexpected_dependency_call,
        read_slot=unexpected_dependency_call,
    )
    return SimpleNamespace(
        route_authority=authority,
        temporal_connect=unexpected_dependency_call,
        temporal_readback=SimpleNamespace(read_worker=unexpected_dependency_call),
    )


@pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT])
def test_composed_route_drains_on_shutdown_signal(monkeypatch, adapter, stop_signal):
    from salience.workflows import publication_deployment

    execution = object()
    now = datetime.now(timezone.utc)
    receipt = WorkerDrainReceipt(
        "stopped", uuid4(), uuid4(), uuid4(), 1, "1" * 64, "2" * 64, "3" * 64, now, now
    )

    def prior_handler(*_):
        pytest.fail("the route executor must handle the shutdown signal")

    prior = signal.signal(stop_signal, prior_handler)
    try:
        async def run_route(received, *, route_authority, temporal_connect, temporal_readback, stop_requested):
            assert received is execution
            assert route_authority is adapter.route_authority
            assert temporal_connect is adapter.temporal_connect
            assert temporal_readback is adapter.temporal_readback
            assert not stop_requested.is_set()
            signal.raise_signal(stop_signal)
            await asyncio.wait_for(stop_requested.wait(), timeout=1)
            return receipt

        monkeypatch.setattr(publication_deployment, "run_authenticated_current_route", run_route)
        authority, execute = publication_deployment.compose_current_route(adapter)
        assert authority is adapter.route_authority
        assert execute(execution) is receipt
        assert signal.getsignal(stop_signal) is prior_handler
    finally:
        signal.signal(stop_signal, prior)


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("temporal_connect", None),
        ("temporal_readback", SimpleNamespace(read_worker=False)),
        ("route_authority", SimpleNamespace(protocol_version=ROUTE_FENCE_AUTHORITY_VERSION)),
    ],
)
def test_composition_rejects_incomplete_adapters(adapter, field, replacement):
    from salience.workflows.publication_deployment import compose_current_route

    setattr(adapter, field, replacement)
    with pytest.raises(PermissionError):
        compose_current_route(adapter)


def test_composition_rejects_unsupported_route_authority_version(adapter):
    from salience.workflows.publication_deployment import compose_current_route

    adapter.route_authority.protocol_version = "unrecognized"
    with pytest.raises(PermissionError):
        compose_current_route(adapter)


def test_composition_rejects_effect_opt_in(monkeypatch, adapter):
    from salience.workflows.publication_deployment import compose_current_route

    monkeypatch.setenv("SALIENCE_EFFECTS_ENABLED", "true")
    with pytest.raises(PermissionError):
        compose_current_route(adapter)


def test_composition_rejects_adapter_effect_opt_in(adapter):
    from salience.workflows.publication_deployment import compose_current_route

    adapter.effects_enabled = True
    with pytest.raises(PermissionError):
        compose_current_route(adapter)


def test_signal_setup_failure_prevents_worker_start(monkeypatch, adapter):
    from salience.workflows import publication_deployment

    install_signal_handler = signal.signal
    prior_sigterm = signal.getsignal(signal.SIGTERM)

    def fail_sigint_setup(signum, handler):
        if signum == signal.SIGINT:
            raise OSError("signal handler setup unavailable")
        return install_signal_handler(signum, handler)

    async def start_route(*args, **kwargs):
        pytest.fail("worker started without both shutdown signal handlers")

    _, execute = publication_deployment.compose_current_route(adapter)
    monkeypatch.setattr(signal, "signal", fail_sigint_setup)
    monkeypatch.setattr(publication_deployment, "run_authenticated_current_route", start_route)
    with pytest.raises(OSError, match="signal handler setup unavailable"):
        execute(object())
    assert signal.getsignal(signal.SIGTERM) is prior_sigterm


def test_worker_startup_failure_propagates_and_restores_signals(monkeypatch, adapter):
    from salience.workflows import publication_deployment

    original_sigterm = signal.getsignal(signal.SIGTERM)
    original_sigint = signal.getsignal(signal.SIGINT)

    async def fail_startup(*args, **kwargs):
        raise RuntimeError("startup failed")

    monkeypatch.setattr(publication_deployment, "run_authenticated_current_route", fail_startup)
    execute = publication_deployment.build_current_route_executor(
        adapter, route_authority=adapter.route_authority
    )

    with pytest.raises(RuntimeError, match="startup failed"):
        execute(object())
    assert signal.getsignal(signal.SIGTERM) is original_sigterm
    assert signal.getsignal(signal.SIGINT) is original_sigint
