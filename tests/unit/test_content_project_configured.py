"""Real loopback model transport and synthetic offline workers. No live model or identity."""
from hashlib import sha256
import asyncio
import os
import json
from shutil import which
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from salience.cli import main
from salience.creative.project_review import create_review_app
from salience.creative.project_store import Project
from test_content_project_model_routes import endpoint


@pytest.mark.skipif(not which("ffmpeg") or not which("ffprobe"), reason="local media tools unavailable")
@pytest.mark.parametrize("durable", [False, pytest.param(True, marks=pytest.mark.skipif(
    not os.getenv("DISPOSABLE_PROJECT_TEMPORAL"), reason="disposable Temporal required"))])
def test_configured_provider_pipeline(endpoint, tmp_path, capsys, monkeypatch, durable):
    project = Project(tmp_path / "video")
    policy = tmp_path / "configuration.json"
    model = dict(adapter="openai-compatible", capabilities=["planning", "research"],
                 enabled=True, approved=True, cost_micros=0, model="demo-v1",
                 credential_env="SALIENCE_PROVIDER_DEMO", base_url=endpoint.url)
    config = {"providers": {"demo": model, "other": dict(model, model="other-v1",
                                                      credential_env="SALIENCE_PROVIDER_OTHER")},
              "defaults": {"planning": "demo", "research": "other"}, "overrides": {"planning": ["other"]}}

    if durable:
        program = uuid4()
        for name, value in dict(CONTROL_PLANE_TOKEN="fixture", SALIENCE_EFFECTS_ENABLED="false",
                SALIENCE_DEPLOYMENT_MODE="fixture", WORKER_TASK_QUEUE=f"test-{uuid4()}",
                TEMPORAL_TARGET=os.environ["DISPOSABLE_PROJECT_TEMPORAL"],
                SALIENCE_PROJECT_ROOT=project.root, SALIENCE_PROJECT_POLICY=policy,
                SALIENCE_PROJECT_EXCHANGE=tmp_path, SALIENCE_PROJECT_PROGRAM=program,
                SALIENCE_PROJECT_WORKSPACE=uuid4(), SALIENCE_PROJECT_OWNER_TOKEN="owner").items():
            monkeypatch.setenv(name, str(value))

    def run(*args):
        policy.write_text(json.dumps(config))
        if durable and args[0] == "run-job":
            if "--request" in args:
                (tmp_path / f"{args[1]}.json").write_bytes(request.read_bytes())
            return asyncio.run(_deliver(program, args[1], "--retry" in args))
        main(["creative", "project", "--directory", str(project.root), *map(str, args)])
        raw = capsys.readouterr().out
        assert "secret-demo" not in raw and "SALIENCE_PROVIDER_" not in raw
        return json.loads(raw)

    plan = endpoint.output
    endpoint.output = {"summary": "Fixture only", "questions": ["What is verified?"]}
    assert run("research", "--brief", endpoint.brief, "--config", policy)["verified"] is False
    endpoint.output = plan
    draft = run("draft", "--brief", endpoint.brief, "--config", policy)
    assert [call[2]["model"] for call in endpoint.calls] == ["other-v1", "demo-v1"]
    assert project.show()["planning"]["route"] == draft["route"]
    assert project.show()["planning"]["invocation"]["status"] == "succeeded"
    plan["shots"][0]["visual_instructions"] = "A wider overhead establishing view."
    edited = tmp_path / "edited.json"
    edited.write_text(json.dumps(plan))
    assert run("edit-plan", "--revision", 1, "--plan", edited)["revision"] == 2
    for cap in ("speech", "footage", "lip_sync"):
        kind = "speech" if cap == "speech" else "shot"
        worker = tmp_path / cap
        media = ("sine=frequency=440 -t 17 -c:a pcm_s16le" if kind == "speech"
                 else "testsrc2=size=96x64:rate=24 -t 9 -c:v libx264 -threads 1")
        check = "test -s speech-input || exit 1" if cap == "lip_sync" else "test ! -e speech-input || exit 1"
        worker.write_text(f'#!/bin/sh\n{check}\nexec ffmpeg -v error -nostdin -f lavfi -i {media} "$2"\n')
        worker.chmod(0o700)
        name = f"test-{cap}"
        recipe = {"contract_version": "FictionalGenerationRecipe@v1", "language": "en-GB",
                  "identity": {"kind": "fictional", "handle": "fixture"},
                  "voice": {"kind": "synthetic", "handle": "fixture"},
                  "model": name, "approval_ref": "fixture"}
        config["providers"][name] = dict(adapter="local-worker", model=name, enabled=True,
            approved=True, cost_micros=0, capabilities=[cap], max_duration_seconds=20,
            worker=dict(executable=str(worker), sha256=sha256(worker.read_bytes()).hexdigest(),
                        kinds=[kind], timeout_seconds=30, approved_recipes=[recipe]))
        config["defaults"][cap] = name

    request = tmp_path / "request.json"
    for revision, (cap, slot) in enumerate([("speech", None), ("footage", 1), ("lip_sync", 2), ("footage", 3)], 2):
        key = str(uuid4())
        name = config["defaults"][cap]
        entry = config["providers"][name]
        recipe = dict(entry["worker"]["approved_recipes"][0])
        if cap == "lip_sync":
            recipe["speech_sha256"] = project.show()["speech"]["sha256"]
        kind = "shot" if slot else "speech"
        args = ["--slot", slot] if slot else []
        output = tmp_path / (f"{slot}.mp4" if slot else "voice.wav")
        if durable:
            output = tmp_path / (key + output.suffix)
        request.write_text(json.dumps({
            "plan_sha256": project.show()["plan_sha256"], "revision": revision,
            "provider": name, "kind": kind, "slot": slot, "prompt": "Synthetic software test",
            "approval": {"operator": "fixture", "reference": "test-only"}, "generation_recipe": recipe,
        }))
        options = ["--config", policy, "--request", request]
        queued = run("enqueue", "generate", "--job-id", key, "--revision", revision, "--kind", kind,
                     *args, *options)
        pin = queued["route_pin"]
        assert pin["provider"] == name and pin["capability"] == cap
        assert pin["request_sha256"] == sha256(request.read_bytes()).hexdigest()
        invoke = ["run-job", key, *options, "--output", output]
        if slot is None:
            entry["enabled"] = False
            assert run(*invoke)["status"] == "unavailable"
            assert not output.exists()
            entry["enabled"] = True
            invoke.append("--retry")
        result = run(*invoke)
        assert result["status"] == "succeeded", result
        assert run(*invoke) == result
        assert result["result"]["asset_sha256"] == sha256(output.read_bytes()).hexdigest()
        receipt = next((project.root / "avatar-candidates").glob(f"{revision}-*.json"))
        assert json.loads(receipt.read_bytes())["route"] == pin
        run("put", kind, output, *args, "--revision", revision, "--rights", "test only", "--attested-by", "fixture")
    manifest = project.show()
    assert manifest["shots"]["2"]["speech_sha256"] == manifest["speech"]["sha256"]
    key = str(uuid4())
    run("enqueue", "assemble", "--job-id", key, "--revision", 6)
    assert run("run-job", key)["status"] == "succeeded"
    client = TestClient(create_review_app(project, 6, "test"), base_url="http://127.0.0.1")
    assert client.get("/review/test/master.mp4", headers={"Range": "bytes=0-63"}).status_code == 206
    assert "basil" in client.get("/review/test/captions.vtt").text
    receipt = json.loads((project.root / "exports/6/receipt.json").read_bytes())
    review = tmp_path / "review.json"
    review.write_text(json.dumps({
        "contract_version": "VideoReview@v1",
        **{key: receipt[key] for key in ("revision_sha256", "plan_sha256", "asset_sha256", "captions_sha256")},
        "checks": {key: {"status": "pass", "evidence": "Contract fixture only"}
                   for key in receipt["required_review_checks"]},
        "action_timestamps_ms": {"2": 4000, "3": 13000}, "claims_and_labels_evidence": "Fixture only",
    }))
    assert run("review", "--revision", 6, "--review", review, "--reviewer", "fixture")["status"] == "complete"
    for profile in ("youtube-shorts", "instagram-reels", "tiktok"):
        key = str(uuid4())
        run("enqueue", "export", "--job-id", key, "--profile", profile, "--revision", 6)
        result = run("run-job", key, "--output", tmp_path / f"{profile}.mp4")
        assert result["status"] == "succeeded" and result["result"]["platform_acceptance"] == "not_run"
        assert result["result"]["master_sha256"] == receipt["asset_sha256"]

async def _deliver(program, key, retry):
    import httpx
    from temporalio.client import Client
    from salience.api.app import create_configured_app
    from salience.creative.project_host import ProjectHost
    from salience.workflows.worker import build_deployable_worker, WorkflowScenarioState, IntelligenceWorkflowState

    client = await Client.connect(os.environ["TEMPORAL_TARGET"])
    worker = build_deployable_worker(client, task_queue=os.environ["WORKER_TASK_QUEUE"],
        dummy_state=WorkflowScenarioState(), intelligence_state=IntelligenceWorkflowState(None, None, None),
        project_host=ProjectHost.configured())
    headers = {"Authorization": "Bearer owner", "X-Salience-Scopes": "control:read,control:write"}
    url = f"/v1/creative/programs/{program}/jobs/{key}"
    async with worker, httpx.AsyncClient(transport=httpx.ASGITransport(app=create_configured_app()),
                                         base_url="http://fixture", headers=headers) as api:
        job = (await api.get(url)).json()
        data = dict(dry_run=True, approved=True, revision_sha256=job["revision_sha256"], attempts=int(retry))
        submitted = await api.post(url + ("/resume" if retry else "/submit"), json=data)
        assert submitted.status_code == 202, submitted.text
        handle = client.get_workflow_handle(submitted.json()["workflow_id"])
        result = await asyncio.wait_for(handle.result(), 120)
        job = (await api.get(url)).json()
        assert result["result"] == job["result"]
        if job["payload"]["action"] == "assemble":
            for name, field in (("master.mp4", "asset_sha256"), ("captions.vtt", "captions_sha256")):
                media = await api.get(url + "/media/" + name)
                assert media.status_code == 200
                assert sha256(media.content).hexdigest() == result["result"][field]
                part = await api.get(url + "/media/" + name, headers={"Range": "bytes=0-15"})
                assert part.status_code == 206 and part.content == media.content[:16]
        return job
