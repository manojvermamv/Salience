import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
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


@pytest.fixture
def rollback_execution(tmp_path):
    workspace_id = uuid4()
    lock_sha = "a" * 64
    return SimpleNamespace(
        workspace_id=workspace_id,
        launch_lock_sha256=lock_sha,
        interpreter_path=sys.executable,
        runtime_root=str(tmp_path),
        command=(sys.executable, "-I", "-B", "-S", "-c", "raise SystemExit(17)"),
        environment={
            "SALIENCE_DEPLOYMENT_MODE": "production",
            "SALIENCE_EFFECTS_ENABLED": "false",
            "SALIENCE_PUBLICATION_WORKER_START_MODE": "rollback-restart-v2",
            "SALIENCE_PUBLICATION_ROLLBACK_WORKSPACE_ID": str(workspace_id),
            "SALIENCE_PUBLICATION_WORKER_LAUNCH_LOCK_SHA256": lock_sha,
        },
    )


def _rollback_executor(execution, timeout_seconds=5):
    from salience.workflows.publication_deployment import build_rollback_executor

    return build_rollback_executor(
        workspace_id=execution.workspace_id,
        launch_lock_sha256=execution.launch_lock_sha256,
        timeout_seconds=timeout_seconds,
    )


def test_rollback_executor_uses_exact_child_command_working_directory_and_environment(
    rollback_execution, tmp_path, monkeypatch, capfd,
):
    monkeypatch.setenv("ROLLBACK_PARENT_ONLY", "parent value")
    rollback_execution.command = (
        *rollback_execution.command[:-1],
        "import os; from pathlib import Path; "
        "assert 'ROLLBACK_PARENT_ONLY' not in os.environ; "
        "Path('child').write_text(os.environ['SALIENCE_EFFECTS_ENABLED']); "
        "print('child stdout'); print('child stderr', file=__import__('sys').stderr)",
    )
    assert _rollback_executor(rollback_execution)(rollback_execution) == 0
    assert (tmp_path / "child").read_text() == "false"
    assert capfd.readouterr() == ("", "")


def test_rollback_executor_returns_nonzero_status(rollback_execution):
    assert _rollback_executor(rollback_execution)(rollback_execution) == 17


@pytest.mark.parametrize(
    "key",
    [
        "SALIENCE_DEPLOYMENT_MODE",
        "SALIENCE_EFFECTS_ENABLED",
        "SALIENCE_PUBLICATION_WORKER_START_MODE",
        "SALIENCE_PUBLICATION_ROLLBACK_WORKSPACE_ID",
        "SALIENCE_PUBLICATION_WORKER_LAUNCH_LOCK_SHA256",
    ],
)
def test_rollback_executor_requires_explicit_pinned_environment(rollback_execution, key):
    execute = _rollback_executor(rollback_execution)
    del rollback_execution.environment[key]
    with pytest.raises(PermissionError, match="rollback"):
        execute(rollback_execution)


@pytest.mark.parametrize(
    ("field", "replacement"),
    [("workspace_id", uuid4()), ("launch_lock_sha256", "b" * 64), ("interpreter_path", "/elsewhere")],
)
def test_rollback_executor_rejects_mismatched_handoff(rollback_execution, field, replacement):
    execute = _rollback_executor(rollback_execution)
    setattr(rollback_execution, field, replacement)
    with pytest.raises(PermissionError, match="rollback"):
        execute(rollback_execution)


def test_rollback_executor_reaps_a_timed_out_child(rollback_execution, tmp_path):
    rollback_execution.command = (
        *rollback_execution.command[:-1],
        "import os, time; from pathlib import Path; "
        "Path('pid').write_text(str(os.getpid())); time.sleep(30)",
    )
    with pytest.raises(TimeoutError, match="rollback worker exceeded its execution deadline"):
        _rollback_executor(rollback_execution, timeout_seconds=0.5)(rollback_execution)
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "pid").read_text()), 0)


@pytest.mark.parametrize("timeout_seconds", [0, -1, True, float("nan"), float("inf")])
def test_rollback_executor_rejects_invalid_deadline(rollback_execution, timeout_seconds):
    with pytest.raises(ValueError, match="deadline"):
        _rollback_executor(rollback_execution, timeout_seconds=timeout_seconds)


def _read_started_pid(marker, process=None):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if marker.exists() and (pid := marker.read_text()):
            return int(pid)
        if process is not None and process.poll() is not None:
            pytest.fail("test supervisor exited before worker startup")
        time.sleep(0.01)
    pytest.fail("test worker did not start")


def test_rollback_executor_cleans_up_worker_on_supervisor_sigterm(rollback_execution, tmp_path):
    rollback_execution.command = (
        *rollback_execution.command[:-1],
        "import os, time; from pathlib import Path; "
        "Path('pid').write_text(str(os.getpid())); time.sleep(30)",
    )
    supervisor_code = """
import json, signal, sys
from types import SimpleNamespace
from uuid import UUID
from salience.workflows.publication_deployment import build_rollback_executor

execution = SimpleNamespace(**json.loads(sys.argv[1]))
execution.workspace_id = UUID(execution.workspace_id)
execute = build_rollback_executor(
    workspace_id=execution.workspace_id,
    launch_lock_sha256=execution.launch_lock_sha256,
    timeout_seconds=10,
)
old_handlers = (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM))
try:
    execute(execution)
except RuntimeError as error:
    assert str(error) == 'rollback worker execution interrupted by shutdown signal'
    assert old_handlers == (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM))
else:
    raise AssertionError('supervisor termination must interrupt the executor')
"""
    with subprocess.Popen(
        (sys.executable, "-c", supervisor_code, json.dumps(vars(rollback_execution), default=str)),
        env={"PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")},
    ) as supervisor:
        worker_pid = None
        try:
            worker_pid = _read_started_pid(tmp_path / "pid", supervisor)
            supervisor.terminate()
            assert supervisor.wait(timeout=2) == 0
            with pytest.raises(ProcessLookupError):
                os.kill(worker_pid, 0)
        finally:
            if supervisor.poll() is None:
                supervisor.kill()
            if worker_pid is not None:
                try:
                    os.kill(worker_pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def test_rollback_executor_cleans_up_descendants_when_worker_exits(rollback_execution, tmp_path):
    rollback_execution.command = (
        *rollback_execution.command[:-1],
        "import subprocess, sys; from pathlib import Path; "
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        "Path('descendant').write_text(str(child.pid))",
    )
    assert _rollback_executor(rollback_execution)(rollback_execution) == 0
    descendant = int((tmp_path / "descendant").read_text())
    status = Path(f"/proc/{descendant}/status")
    try:
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            try:
                if "State:\tZ" in status.read_text():
                    return
            except FileNotFoundError:
                return
            time.sleep(0.01)
        pytest.fail("worker process left a running descendant after exit")
    finally:
        try:
            os.kill(descendant, signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_rollback_executor_rejects_background_thread(rollback_execution):
    with ThreadPoolExecutor() as thread:
        result = thread.submit(_rollback_executor(rollback_execution), rollback_execution)
        with pytest.raises(RuntimeError, match="main thread"):
            result.result()
