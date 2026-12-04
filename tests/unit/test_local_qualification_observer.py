import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace
from uuid import UUID

import pytest
from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.namespace.v1 import NamespaceInfo
from temporalio.api.taskqueue.v1 import PollerInfo
from temporalio.api.workflowservice.v1 import (
    DescribeNamespaceResponse,
    DescribeTaskQueueResponse,
    ListSchedulesResponse,
)
from temporalio.service import TLSConfig


@pytest.fixture
def observer():
    path = Path(__file__).resolve().parents[2] / "deployment/v4/local_qualification_observer.py"
    spec = spec_from_file_location("local_qualification_observer", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def scenario(observer, monkeypatch):
    binding = {
        "route_id": "01111111-1111-4111-8111-111111111111",
        "slot_id": "02222222-2222-4222-8222-222222222222",
        "owner_id": "03333333-3333-4333-8333-333333333333",
        "fencing_epoch": 1,
        "route_manifest_sha256": "a" * 64,
        "artifact_lock_sha256": "b" * 64,
        "build_id": "qualification-build",
        "image_id": "sha256:" + "c" * 64,
        "container_id": "d" * 64,
        "started_at": "2026-01-01T00:00:00.111111111Z",
        "stop_requested_at": "2026-01-01T00:00:01Z",
        "temporal_server_name": "p1q-temporal",
        "namespace": "qualification",
        "namespace_id": "04444444-4444-4444-8444-444444444444",
        "task_queue": "qualification-queue",
    }
    entrypoint = ["/usr/local/bin/python", "-I", "-B", "-S",
                  "/run/salience-control/launch-v4-publication-worker.py"]
    command = ["--deployment-wiring", "--mode", "current", "--worker-kind", "deployable",
               "--route-id", binding["route_id"], "--slot-id", binding["slot_id"],
               "--owner-id", binding["owner_id"]]
    container = {
        "id": binding["container_id"], "image": binding["image_id"],
        "path": entrypoint[0], "args": entrypoint[1:] + command,
        "entrypoint": entrypoint, "cmd": command,
        "restart_policy": "no", "restart_count": 0, "pid_mode": "",
        "status": "exited", "running": False, "restarting": False, "paused": False,
        "dead": False, "pid": 0, "started_at": binding["started_at"],
        "finished_at": "2026-01-01T00:00:01.123456789Z",
    }
    poller = PollerInfo(identity=binding["owner_id"])
    poller.last_access_time.FromJsonString("2026-01-01T00:00:01.123456788Z")
    poller.worker_version_capabilities.build_id = binding["build_id"]
    state = SimpleNamespace(
        container=container,
        inspection_count=0,
        final_inspection={},
        workflow_count=0,
        schedule_count=0,
        namespace_id=binding["namespace_id"],
        recovery=False,
        database="temporal",
        system_id="7811111111111111111",
        pollers={TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW: [poller],
                 TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY: []},
    )

    def inspect_container(args, **kwargs):
        assert args[-1] == binding["container_id"]
        state.inspection_count += 1
        payload = container | (state.final_inspection if state.inspection_count > 1 else {})
        return CompletedProcess(args, 0, json.dumps(payload), "")

    class WorkflowService:
        async def describe_namespace(self, request, **kwargs):
            return DescribeNamespaceResponse(
                namespace_info=NamespaceInfo(name=request.namespace, id=state.namespace_id),
            )

        async def describe_task_queue(self, request, **kwargs):
            assert (request.namespace, request.task_queue.name) == (
                binding["namespace"], binding["task_queue"],
            )
            return DescribeTaskQueueResponse(pollers=state.pollers[request.task_queue_type])

        async def list_schedules(self, request, **kwargs):
            assert request.namespace == binding["namespace"]
            return ListSchedulesResponse(schedules=[{}] * state.schedule_count)

    async def connect_temporal(target, *, namespace, tls):
        assert target == "127.0.0.1:7233"
        return SimpleNamespace(namespace=namespace, workflow_service=WorkflowService())

    class Connection:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            pass

        async def execute(self, query, params=None):
            if "pg_is_in_recovery()" in query:
                assert "current_database()" in query and "pg_catalog.pg_control_system()" in query
                return SimpleNamespace(fetchone=verify_db)
            assert "count(namespace_id)" in query and "public.executions" in query
            assert params == (UUID(binding["namespace_id"]).bytes,)
            return SimpleNamespace(fetchone=count_workflows)

    async def verify_db():
        return state.recovery, True, state.database, state.system_id

    async def count_workflows():
        return (state.workflow_count,)

    async def connect_db(dsn, **kwargs):
        assert dsn == "secret-dsn"
        return Connection()

    monkeypatch.setattr(observer.subprocess, "run", inspect_container)
    monkeypatch.setattr(observer.Client, "connect", connect_temporal)
    monkeypatch.setattr(observer.psycopg.AsyncConnection, "connect", connect_db)

    async def observe():
        return await observer.observe_stopped_worker(
            binding=binding, observation_dsn="secret-dsn", temporal_target="127.0.0.1:7233",
            tls=TLSConfig(domain="p1q-temporal", server_root_ca_cert=b"ca",
                          client_cert=b"cert", client_private_key=b"key"),
            expected_database="temporal", expected_system_id="7811111111111111111",
        )

    return state, binding, observe


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [
    {"status": "running", "running": True, "pid": 1234},
    {"pid": 1234},
    {"pid_mode": "host"},
    {"image": "sha256:" + "e" * 64},
    {"cmd": ["--owner-id", "another-owner"]},
    {"started_at": "2026-01-01T00:00:00.111111112Z"},
    {"finished_at": "2026-01-01T00:00:00.999999999Z"},
    {"restart_policy": "always"},
])
async def test_rejects_container_without_exact_stop_evidence(scenario, changed):
    state, _, observe = scenario
    state.container.update(changed)
    with pytest.raises(PermissionError):
        await observe()


@pytest.mark.asyncio
async def test_accepts_confirmed_stop_with_only_historical_poller(scenario):
    _, binding, observe = scenario
    result = await observe()
    assert result["complete"] is True
    assert {key: result[key] for key in binding} == binding
    assert result["finished_at"] == "2026-01-01T00:00:01.123456789Z"
    assert result["poller_counts"] == {"workflow": 1, "activity": 0}
    assert result["poller_history"]["workflow"] == [{
        "identity": binding["owner_id"], "build_id": binding["build_id"],
        "last_access_time": "2026-01-01T00:00:01.123456788Z",
    }]
    assert result["namespace_workflow_executions"] == result["namespace_schedules"] == 0


@pytest.mark.asyncio
async def test_observes_exact_exit_without_claiming_a_stop_request(scenario):
    _, binding, observe = scenario
    binding["stop_requested_at"] = None
    result = await observe()
    assert result["stop_requested_at"] is None
    assert result["finished_at"] == "2026-01-01T00:00:01.123456789Z"
    assert result["namespace_workflow_executions"] == result["namespace_schedules"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["wrong_owner", "wrong_build", "at_exit"])
async def test_rejects_unexpected_or_current_activity_poller(scenario, change):
    state, binding, observe = scenario
    poller = PollerInfo(identity=binding["owner_id"])
    poller.worker_version_capabilities.build_id = binding["build_id"]
    poller.last_access_time.FromJsonString("2026-01-01T00:00:01.100Z")
    if change == "wrong_owner":
        poller.identity = "another-owner"
    elif change == "wrong_build":
        poller.worker_version_capabilities.build_id = "another-build"
    else:
        poller.last_access_time.FromJsonString(state.container["finished_at"])
    state.pollers[TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY] = [poller]
    with pytest.raises(PermissionError):
        await observe()


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "value"), [
    ("workflow_count", 1),
    ("schedule_count", 1),
    ("namespace_id", "05555555-5555-4555-8555-555555555555"),
    ("recovery", True),
    ("database", "wrong_temporal"),
    ("system_id", "7822222222222222222"),
    ("final_inspection", {"status": "running", "running": True, "pid": 1234}),
    ("final_inspection", {"finished_at": "2026-01-01T00:00:01.123456790Z"}),
])
async def test_rejects_work_or_inconsistent_observation(scenario, field, value):
    state, _, observe = scenario
    setattr(state, field, value)
    with pytest.raises(PermissionError):
        await observe()


@pytest.mark.parametrize("changed", [
    {"status": "exited", "running": False, "pid": 0},
    {"started_at": "2026-01-01T00:00:00.111111112Z"},
    {"pid_mode": "host"},
    {"status": "running", "running": True, "pid": 0},
    {"restart_policy": "always"},
])
def test_capture_rejects_unbound_running_worker(observer, scenario, changed):
    state, binding, _ = scenario
    state.container.update(status="running", running=True, pid=1234)
    state.container.update(changed)
    binding.pop("stop_requested_at")
    with pytest.raises(PermissionError):
        observer.capture_running_worker(binding)


def test_capture_accepts_exact_running_worker(observer, scenario):
    state, binding, _ = scenario
    state.container.update(status="running", running=True, pid=1234)
    binding.pop("stop_requested_at")
    observer.capture_running_worker(binding)
