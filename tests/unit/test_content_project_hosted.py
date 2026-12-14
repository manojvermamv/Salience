"""Disposable single-program control-plane exercises. Never target an existing queue."""
import asyncio
import json
import os
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from salience.api.app import create_configured_app
from salience.creative.project_queue import GenerateJob, ProjectQueue
from salience.creative.project_store import Project


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    project = Project(tmp_path / "project")
    plan = project.init(Path(__file__).parents[1] / "fixtures/editable_plans/library-audio.json")
    worker = tmp_path / "worker"
    worker.write_text('#!/bin/sh\nexec ffmpeg -v error -nostdin -f lavfi -i sine=duration=28 "$2"\n')
    worker.chmod(0o700)
    recipe = dict(contract_version="FictionalGenerationRecipe@v1", language="es-ES",
                  identity=dict(kind="fictional", handle="test"), voice=dict(kind="synthetic", handle="tone"),
                  model="tone", approval_ref="fixture")
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps(dict(defaults=dict(speech="test"), providers=dict(test=dict(
        adapter="local-worker", enabled=True, approved=True, cost_micros=0, capabilities=["speech"],
        max_duration_seconds=30, model="tone", worker=dict(executable=str(worker),
        sha256=sha256(worker.read_bytes()).hexdigest(), kinds=["speech"], timeout_seconds=10,
        approved_recipes=[recipe]))))))
    from salience.creative.project_providers import media_route
    key = uuid4()
    request = tmp_path / f"{key}.json"
    request.write_text(json.dumps(dict(plan_sha256=plan["plan_sha256"], revision=1, provider="test",
        kind="speech", slot=None, prompt="private test", approval=dict(operator="test", reference="fixture"),
        generation_recipe=recipe)))
    pin = media_route(policy, "speech", request).pin
    job = ProjectQueue(project).enqueue(key, 1, GenerateJob("speech"), route_pin=pin)
    program = uuid4()
    queue = f"test-salience-{uuid4()}"
    for name, value in dict(CONTROL_PLANE_TOKEN="fixture", SALIENCE_EFFECTS_ENABLED="false",
            SALIENCE_DEPLOYMENT_MODE="fixture", WORKER_TASK_QUEUE=queue,
            SALIENCE_PROJECT_ROOT=project.root, SALIENCE_PROJECT_POLICY=policy,
            SALIENCE_PROJECT_EXCHANGE=tmp_path, SALIENCE_PROJECT_PROGRAM=program,
            SALIENCE_PROJECT_WORKSPACE=uuid4(), SALIENCE_PROJECT_OWNER_TOKEN="owner").items():
        monkeypatch.setenv(name, str(value))
    return (project, queue, f"/v1/creative/programs/{program}/jobs/{key}",
            dict(dry_run=True, approved=True, revision_sha256=job["revision_sha256"], attempts=0),
            {"Authorization": "Bearer owner", "X-Salience-Scopes": "control:read,control:write"})


def test_scoped_owner_and_approval(hosted, monkeypatch):
    project, _, url, body, headers = hosted
    client = TestClient(create_configured_app())
    assert client.get(url, headers=headers).status_code == 200
    assert client.get(url, headers=dict(headers, Authorization="Bearer fixture")).status_code == 403
    assert client.get(url.replace(url.split("/")[4], str(uuid4())), headers=headers).status_code == 404
    for bad in (dict(approved=False), dict(dry_run=False), dict(path="anything")):
        assert client.post(url + "/submit", headers=headers, json=body | bad).status_code == 422
    assert client.post(url + "/submit", headers=headers, json=body | dict(revision_sha256="0"*64)).status_code == 409
    assert client.post(url + "/cancel", headers=headers).json()["status"] == "cancelled"
    monkeypatch.setenv("SALIENCE_EFFECTS_ENABLED", "true")
    with pytest.raises(ValueError):
        create_configured_app()


@pytest.mark.skipif(not os.getenv("DISPOSABLE_PROJECT_TEMPORAL"), reason="disposable Temporal required")
def test_durable_delivery(hosted, monkeypatch):
    from temporalio.client import Client
    from salience.workflows.worker import build_deployable_worker, WorkflowScenarioState, IntelligenceWorkflowState
    from salience.creative.project_host import ProjectHost
    project, queue, url, body, headers = hosted
    target = os.environ["DISPOSABLE_PROJECT_TEMPORAL"]
    monkeypatch.setenv("TEMPORAL_TARGET", target)
    key = url.split("/")[-1]
    request = project.root.parent / f"{key}.json"
    original = request.read_bytes()
    request.unlink()
    async def exercise():
        client = await Client.connect(target)
        def worker():
            return build_deployable_worker(client, task_queue=queue, dummy_state=WorkflowScenarioState(),
                intelligence_state=IntelligenceWorkflowState(None, None, None), project_host=ProjectHost.configured())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_configured_app()),
                                     base_url="http://fixture", headers=headers) as api:
            async def submit(action, payload):
                reply = await api.post(url + "/" + action, json=payload)
                assert reply.status_code == 202, reply.text
                return reply.json()["workflow_id"]
            # Lose the approval before the first worker starts. No execution may occur.
            first = await submit("submit", body)
            permit = next((project.root / "queue").glob("*.permit"))
            permit.unlink()
            from temporalio.client import WorkflowFailureError
            async with worker():
                with pytest.raises(WorkflowFailureError):
                    await asyncio.wait_for(client.get_workflow_handle(first).result(), 20)
            assert (await api.get(url)).json()["attempts"] == 0
            assert first == await submit("submit", body)
            assert first == await submit("submit", body)
            async with worker():
                result = await asyncio.wait_for(client.get_workflow_handle(first).result(), 20)
                assert result["status"] == "unavailable"
            request.write_bytes(original)
            second = await submit("resume", body | dict(attempts=1))
            assert first != second
            async with worker():
                result = await asyncio.wait_for(client.get_workflow_handle(second).result(), 20)
                job = (await api.get(url)).json()
                assert result["status"] == job["status"] == "succeeded"
                assert job["attempts"] == 2
                assert job["result"]["asset_sha256"] == sha256(request.with_suffix(".wav").read_bytes()).hexdigest()
                assert (await api.post(url + "/cancel")).json() == job
                history = str((await client.get_workflow_handle(second).fetch_history()).events)
                assert str(project.root) not in history and "private test" not in history
    asyncio.run(exercise())


def test_no_rebind_or_unapproved_dispatch(hosted, monkeypatch):
    from salience.creative.project_host import ProjectHost
    project, _, url, body, headers = hosted
    host = ProjectHost.configured()
    key = url.split("/")[-1]
    command = host.command(host.inspect(key), 0, False)
    with pytest.raises((OSError, ValueError)):
        host.execute(command)
    monkeypatch.setenv("SALIENCE_PROJECT_PROGRAM", str(uuid4()))
    with pytest.raises(ValueError):
        create_configured_app()
    assert ProjectQueue(project).status(key)["attempts"] == 0


def test_interrupt_requires_explicit_reconciliation_and_cancel_during_execution(hosted, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from salience.creative.project_host import ProjectHost
    project, _, url, body, headers = hosted
    host = ProjectHost.configured()
    key = url.split("/")[-1]
    command = host.command(host.inspect(key), 0, False)
    host.approve(command)
    def crash(*args, **kwargs):
        raise SystemExit()
    monkeypatch.setattr("salience.creative.project_host.dispatch_project_job", crash)
    with pytest.raises(SystemExit):
        host.execute(command)
    assert host.execute(command)["status"] == "interrupted"
    client = TestClient(create_configured_app())
    assert client.post(url + "/resume", json=body | dict(attempts=1), headers=headers).status_code == 409
    retry = host.command(host.inspect(key), 1, True)
    host.approve(retry)
    started, finish = Event(), Event()
    def blocked(*args, cancelled, **kwargs):
        started.set()
        assert finish.wait(5) and cancelled()
        raise InterruptedError()
    monkeypatch.setattr("salience.creative.project_host.dispatch_project_job", blocked)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(host.execute, retry)
        assert started.wait(5)
        assert client.post(url + "/cancel", headers=headers).json()["cancel_requested"]
        finish.set()
        assert future.result()["status"] == "cancelled"
    assert host.execute(retry)["attempts"] == 2


def test_temporal_cancellation_waits_for_generation_stop(hosted, monkeypatch):
    from threading import Event
    from salience.creative.project_host import ProjectHost
    from salience.workflows.project import ProjectActivities
    project, _, url, _, _ = hosted
    host = ProjectHost.configured()
    key = url.split("/")[-1]
    command = host.command(host.inspect(key), 0, False)
    host.approve(command)
    started = Event()

    def blocked(*args, cancelled, **kwargs):
        import time
        started.set()
        for _ in range(250):
            if cancelled():
                raise InterruptedError()
            time.sleep(.01)
        raise AssertionError("worker did not see cancellation")

    monkeypatch.setattr("salience.creative.project_host.dispatch_project_job", blocked)
    monkeypatch.setattr("salience.workflows.project.activity.heartbeat", lambda: None)

    async def cancel():
        task = asyncio.create_task(ProjectActivities(host).execute(command))
        assert await asyncio.to_thread(started.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())
    assert host.inspect(key)["status"] == "cancelled"


def test_pending_capability_visible_but_never_implicitly_pinned(hosted):
    project, _, url, body, headers = hosted
    key = uuid4()
    job = ProjectQueue(project).enqueue(key, 1, GenerateJob("speech"),
        pending_request_sha256="a" * 64, unavailable="speech unavailable")
    url = url.rsplit("/", 1)[0] + "/" + str(key)
    client = TestClient(create_configured_app())
    assert client.get(url, headers=headers).json() == job
    assert client.post(url + "/submit", headers=headers, json=body).status_code == 409
    assert client.post(url + "/cancel", headers=headers).json()["status"] == "cancelled"


def test_process_loss_after_claim_cannot_auto_regenerate(hosted):
    import subprocess
    import sys
    from salience.creative.project_host import ProjectHost

    project, _, url, _, _ = hosted
    key = url.split("/")[-1]
    host = ProjectHost.configured()
    command = host.command(host.inspect(key), 0, False)
    host.approve(command)
    # Exit a disposable process while it owns the real advisory lock.
    process = subprocess.run([sys.executable, "-c", """
import json, os, sys
import salience.creative.project_host as module
module.dispatch_project_job = lambda *args, **kwargs: os._exit(23)
module.ProjectHost.configured().execute(json.loads(sys.argv[1]))
""", json.dumps(command)], timeout=15)
    assert process.returncode == 23
    restarted = ProjectHost.configured()
    assert restarted.execute(command)["status"] == "interrupted"
    assert restarted.inspect(key)["attempts"] == 1
    assert not (project.root.parent / f"{key}.wav").exists()


def test_interrupted_cancel_does_not_imply_success_or_allow_hosted_resume(hosted, monkeypatch):
    from salience.creative.project_host import ProjectHost
    project, _, url, body, headers = hosted
    key = url.split("/")[-1]
    host = ProjectHost.configured()
    command = host.command(host.inspect(key), 0, False)
    host.approve(command)
    client = TestClient(create_configured_app())

    def crash(*args, **kwargs):
        assert client.post(url + "/cancel", headers=headers).json()["cancel_requested"]
        raise SystemExit()

    monkeypatch.setattr("salience.creative.project_host.dispatch_project_job", crash)
    with pytest.raises(SystemExit):
        host.execute(command)
    assert host.inspect(key)["status"] == "interrupted"
    assert client.post(url + "/resume", headers=headers,
                       json=body | dict(attempts=1, reconcile=True)).status_code == 409
