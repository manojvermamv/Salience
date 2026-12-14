import json
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from salience.api.app import create_app
from salience.creative.project_queue import GenerateJob, ProjectQueue
from salience.creative.project_store import Project


def test_provider_api_requires_auth_scope_and_a_configured_pin(tmp_path):
    from salience.api.routes.project_jobs import ProjectJobs

    project = Project(tmp_path / "project")
    project.init(Path(__file__).parents[1] / "fixtures/editable_plans/library-audio.json")
    job = uuid4()
    ProjectQueue(project).enqueue(job, 1, GenerateJob("speech"))
    policy = tmp_path / "private.json"
    policy.write_text(json.dumps({"providers": {}}))
    routes = ProjectJobs(project, policy, tmp_path, read_token="observer")
    root = "/v1/creative/project"
    url = f"{root}/jobs/{job}"
    read = {"Authorization": "Bearer test-token", "X-Salience-Scopes": "control:read"}
    write = dict(read, **{"X-Salience-Scopes": "control:write"})
    assert TestClient(create_app(control_token="test-token")).get(url, headers=read).status_code == 404
    client = TestClient(create_app(control_token="test-token", project_jobs=routes))
    observer = {"Authorization": "Bearer observer", "X-Salience-Scopes": "control:read,control:write"}
    assert client.get(root + "/providers", headers=observer).status_code == 200
    assert client.post(url + "/run", headers=observer).status_code in (401, 403)
    assert client.get(root + "/providers").status_code == 401
    assert client.get(root + "/providers", headers=read).json()["speech"]["status"] == "unconfigured"
    assert client.post(url + "/run", headers=read).status_code == 403
    assert client.get(url, headers=write).status_code == 403
    assert client.post(url + "/run", headers=write).status_code == 404
    assert client.post(url + "/cancel", headers=write).status_code == 404
    assert ProjectQueue(project).status(job)["attempts"] == 0


def test_operator_pinned_api_runs_exact_request_and_rejects_drift(tmp_path):
    from hashlib import sha256
    from salience.api.routes.project_jobs import ProjectJobs
    from salience.creative.project_providers import media_route

    project = Project(tmp_path / "project")
    plan = project.init(Path(__file__).parents[1] / "fixtures/editable_plans/library-audio.json")
    worker = tmp_path / "tone"
    worker.write_text('#!/bin/sh\nexec ffmpeg -v error -nostdin -f lavfi -i sine=duration=28 "$2"\n')
    worker.chmod(0o700)
    recipe = {"contract_version": "FictionalGenerationRecipe@v1", "language": "es-ES",
              "identity": {"kind": "fictional", "handle": "fixture"},
              "voice": {"kind": "synthetic", "handle": "tone"},
              "model": "tone-v1", "approval_ref": "test"}
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"defaults": {"speech": "tone"}, "providers": {"tone": {
        "adapter": "local-worker", "enabled": True, "approved": True, "cost_micros": 0,
        "capabilities": ["speech"], "max_duration_seconds": 30, "model": "tone-v1",
        "worker": {"executable": str(worker), "sha256": sha256(worker.read_bytes()).hexdigest(),
                   "kinds": ["speech"], "timeout_seconds": 10, "approved_recipes": [recipe]},
    }}}))
    jobs = ProjectJobs(project, policy, tmp_path)
    client = TestClient(create_app(control_token="fixture", project_jobs=jobs))
    headers = {"Authorization": "Bearer fixture", "X-Salience-Scopes": "control:write,control:read"}
    for cancel in (False, True):
        job = uuid4()
        path = tmp_path / f"{job}.json"
        output = path.with_suffix(".wav")
        payload = json.dumps({"plan_sha256": plan["plan_sha256"], "revision": 1, "provider": "tone",
                              "kind": "speech", "slot": None, "prompt": "fixture tone",
                              "approval": {"operator": "test", "reference": "test"},
                              "generation_recipe": recipe})
        path.write_text(payload)
        pin = media_route(policy, "speech", path).pin
        ProjectQueue(project).enqueue(job, 1, GenerateJob("speech"), route_pin=pin)
        url = f"/v1/creative/project/jobs/{job}"
        assert client.get(url, headers=headers).json()["route_pin"] == pin
        if cancel:
            assert client.post(url + "/cancel", headers=headers).json()["status"] == "cancelled"
            assert client.post(url + "/run", headers=headers).json()["status"] == "cancelled"
            assert not output.exists()
            continue
        path.write_text(payload + " ")
        assert client.post(url + "/run", headers=headers).json()["status"] == "unavailable"
        assert not output.exists()
        path.write_text(payload)
        result = client.post(url + "/run?retry=true", headers=headers).json()
        assert result["status"] == "succeeded"
        assert result["result"]["asset_sha256"] == sha256(output.read_bytes()).hexdigest()
        assert client.post(url + "/run", headers=headers).json() == result
        assert str(tmp_path) not in json.dumps(result)
