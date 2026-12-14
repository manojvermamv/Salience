from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path

import pytest


MODULE = Path(__file__).resolve().parents[2] / "deployment" / "v4" / "local_qualification_transfer.py"


def load_transfer():
    spec = importlib.util.spec_from_file_location("local_qualification_transfer", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def observation():
    now = datetime.now(timezone.utc)
    return {
        "complete": True,
        "namespace_workflow_executions": 0,
        "namespace_schedules": 0,
        "stopped": True,
        "stop_requested_at": (now - timedelta(seconds=3)).isoformat(),
        "finished_at": (now - timedelta(seconds=2)).isoformat(),
        "observed_at": (now - timedelta(seconds=1)).isoformat(),
    }


def test_proof_is_written_once_and_keeps_exact_evidence(tmp_path, observation):
    transfer = load_transfer()
    path = tmp_path / "transfer-proof.json"
    digest = transfer.retain_proof(path, observation)
    assert json.loads(path.read_bytes()) == observation
    assert transfer.sha256(path.read_bytes()).hexdigest() == digest
    with pytest.raises(FileExistsError):
        transfer.retain_proof(path, observation)
    assert json.loads(path.read_bytes()) == observation


@pytest.mark.parametrize("changes", [
    {"complete": False}, {"stopped": False}, {"namespace_workflow_executions": 1},
    {"namespace_schedules": 1}, {"observed_at": "2000-01-01T00:00:00+00:00"},
    {"finished_at": "2100-01-01T00:00:00+00:00"},
])
def test_transfer_refuses_incomplete_active_or_misordered_proof(observation, changes):
    transfer = load_transfer()
    with pytest.raises(PermissionError):
        transfer.require_fresh_proof(observation | changes)


@pytest.mark.parametrize("unplanned", [False, True], ids=["planned", "already-exited"])
def test_rearm_reconciles_timeout_only_when_the_matching_journal_is_visible(
    monkeypatch, observation, unplanned
):
    import subprocess
    from uuid import UUID, uuid4

    transfer = load_transfer()
    if unplanned:
        observation["started_at"] = observation["stop_requested_at"]
        observation["stop_requested_at"] = None
    observation.update(
        route_id=str(uuid4()), slot_id=str(uuid4()), owner_id=str(uuid4()),
        fencing_epoch=1, build_id="build",
        route_manifest_sha256="a" * 64, artifact_lock_sha256="b" * 64,
    )
    command = Path("/opt/qualification/admin-psql")
    new_owner = uuid4()
    digest = "c" * 64

    def timeout(admin, database, query):
        assert (admin, database) == (command, "p1q_lease")
        assert "UPDATE salience_route_qualification.slots" in query.as_string()
        expected = "true" if unplanned else "false"
        assert f"NOT {expected} OR expires_at <= clock_timestamp()" in query.as_string()
        raise subprocess.TimeoutExpired(cmd=str(command), timeout=8)

    def committed(admin, database, login, owner, proof, recorded_digest):
        assert (admin, database, login, owner) == (command, "p1q_lease", "new_login", new_owner)
        assert (UUID(proof["owner_id"]), recorded_digest) == (UUID(observation["owner_id"]), digest)
        return True

    monkeypatch.setattr(transfer, "run_admin", timeout)
    monkeypatch.setattr(transfer, "verify_journal", committed)
    transfer.rearm(command, "p1q_lease", "old_login", "new_login", new_owner, observation, digest)

    monkeypatch.setattr(transfer, "verify_journal", lambda *args: False)
    with pytest.raises(subprocess.TimeoutExpired):
        transfer.rearm(command, "p1q_lease", "old_login", "new_login", new_owner, observation, digest)


def test_interrupted_stop_intent_is_retried_for_the_same_live_boot(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    transfer = load_transfer()
    stop_request = tmp_path / "request.json"
    binding = {"container_id": "exact-container", "owner_id": "exact-owner"}
    settings = {
        "stop_request": str(stop_request),
        "admin_psql": "/operator/admin-psql",
        "lease_database": "lease",
        "old_login": "old",
    }
    transfer.retain_proof(stop_request, binding | {"stop_requested_at": "2026-12-03T00:00:00Z"})

    def not_stopped(request):
        assert request["container_id"] == binding["container_id"]
        raise PermissionError("still running")

    captures = []
    commands = []
    monkeypatch.setitem(sys.modules, "local_qualification_observer", SimpleNamespace(
        _inspect_stopped=not_stopped, capture_running_worker=captures.append,
    ))
    monkeypatch.setattr(transfer, "lease_matches", lambda *args: True)
    monkeypatch.setattr(transfer.subprocess, "run", lambda command, **kwargs: commands.append(command))

    actual = transfer.stop_worker(settings, binding)

    assert actual["signal_acknowledged"] is True
    assert captures == [binding]
    assert [command[-3:] for command in commands] == [
        ["kill", "--signal=TERM", "exact-container"], ["container", "wait", "exact-container"],
    ]
    assert stop_request.with_suffix(".signal.json").is_file()
