"""Signed owner access to independent fixture jobs on one deployment queue."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from hashlib import sha256
import wave
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import httpx
import jwt
import psycopg
import pytest

from salience.api.app import create_configured_app
from salience.creative.project_queue import ExportAudioJob, ProjectQueue
from salience.creative.project_store import Project
from test_avatar_inventory import avatar_seed, _bind_owner  # noqa: F401


@pytest.fixture
def programs(tmp_path, monkeypatch, avatar_seed):
    dburl, (workspace, program, actor), other, *_ = avatar_seed
    with psycopg.connect(dburl) as db:
        issuer, subject = db.execute("SELECT issuer,subject FROM identity_subjects WHERE id=%s", (actor,)).fetchone()
        second = str(uuid4())
        actor2, = db.execute("""INSERT INTO identity_subjects(workspace_id,issuer,subject,expires_at)
            VALUES (%s,%s,%s,now()+interval '1 day') RETURNING id""", (workspace, issuer, second)).fetchone()
        for who in (actor, actor2):
            for scope in ("control:read", "control:write"):
                db.execute("""INSERT INTO permission_grants(workspace_id,principal_type,principal_id,scope,expires_at)
                    VALUES (%s,'identity',%s,%s,now()+interval '1 day')""", (workspace, str(who), scope))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = tmp_path / "issuer.pem"
    public.write_bytes(key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
    now = datetime.now(timezone.utc)
    def signed(sub):
        return {"Authorization": "Bearer " + jwt.encode(dict(iss=issuer, sub=sub, aud="fixture", iat=now,
                nbf=now, exp=now+timedelta(minutes=5)), key, algorithm="RS256")}
    job_id = uuid4()
    entries = []
    for pid, owner in ((program, actor), (other, actor2)):
        _bind_owner(dburl, (workspace, pid, owner))
        root = tmp_path / str(pid)
        exchange = tmp_path / f"exchange-{pid}"
        exchange.mkdir(mode=0o700)
        project = Project(root)
        project.init(Path(__file__).parents[1] / "fixtures/editable_plans/library-audio.json")
        ProjectQueue(project).enqueue(job_id, 1, ExportAudioJob())
        entries.append(dict(program=str(pid), root=str(root), exchange=str(exchange), policy=str(tmp_path / "policy")))
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps(entries))
    for name, value in dict(SALIENCE_PROJECT_REGISTRY=registry, SALIENCE_WORKSPACE_ID=workspace,
            DATABASE_URL=dburl, SALIENCE_DEPLOYMENT_MODE="fixture", SALIENCE_EFFECTS_ENABLED="false",
            SALIENCE_IDENTITY_PUBLIC_KEY_FILE=public, SALIENCE_IDENTITY_ISSUER=issuer,
            SALIENCE_IDENTITY_AUDIENCE="fixture", TEMPORAL_TARGET=os.environ.get("DISPOSABLE_PROJECT_TEMPORAL") or os.environ["TEST_TEMPORAL_TARGET"],
            WORKER_TASK_QUEUE=f"test-{uuid4()}").items():
        monkeypatch.setenv(name, str(value))
    return registry, entries, job_id, (signed(subject), signed(second)), actor


def test_disjoint_registry(programs, monkeypatch):
    registry, entries, _, _, _ = programs
    for bad in (dict(exchange=entries[0]["exchange"]), dict(program=entries[0]["program"]),
                dict(root=entries[0]["exchange"]), dict(policy="relative")):
        registry.write_text(json.dumps([entries[0], entries[1] | bad]))
        with pytest.raises(ValueError):
            create_configured_app()
    registry.write_text(json.dumps(entries))
    monkeypatch.setenv("SALIENCE_PROJECT_OWNER_TOKEN", "mixed")
    with pytest.raises(ValueError):
        create_configured_app()


@pytest.mark.asyncio
async def test_jwt_and_durable_recheck(programs, monkeypatch):
    from temporalio.client import Client, WorkflowFailureError
    from salience.workflows.worker import build_deployable_worker, WorkflowScenarioState, IntelligenceWorkflowState
    registry, entries, job_id, (a, b), actor = programs
    url, foreign = [f"/v1/creative/programs/{e['program']}/jobs/{job_id}" for e in entries]
    app = create_configured_app()
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as api:
        assert (await api.get(url)).status_code == 401
        assert (await api.get(url, headers=b)).status_code == 403
        assert (await api.get(foreign, headers=a)).status_code == 403
        assert (await api.get(foreign + "/media/master.mp4", headers=a)).status_code == 403
        assert (await api.post(foreign + "/cancel", headers=a)).status_code == 403
        assert (await api.post(foreign + "/cancel", headers=b)).json()["status"] == "cancelled"
        status = await api.get(url, headers=a)
        assert status.headers["cache-control"] == "no-store"
        job = status.json()
        assert job["status"] == "queued"
        body = dict(revision_sha256=job["revision_sha256"], dry_run=True, approved=True, attempts=0)
        reply = await api.post(url + "/submit", headers=a, json=body)
        assert reply.status_code == 202
        from salience.creative.project_host import ProjectHost
        hosts = ProjectHost.configured()
        permit, = (Path(entries[0]["root"]) / "queue").glob("*.permit")
        command = json.loads(permit.read_bytes())
        assert command["actor"] == str(actor)
        with pytest.raises((PermissionError, ValueError, OSError)):
            hosts.execute(command | {"actor": str(uuid4())})
        def revoke(active):
            with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as db:
                db.execute("UPDATE avatar_program_owners SET active=%s WHERE actor_id=%s", (active, actor))
        revoke(False)
        assert (await api.get(url, headers=a)).status_code == 403
        client = await Client.connect(os.environ["TEMPORAL_TARGET"])
        worker = build_deployable_worker(client, task_queue=os.environ["WORKER_TASK_QUEUE"],
            dummy_state=WorkflowScenarioState(), intelligence_state=IntelligenceWorkflowState(None, None, None),
            project_host=hosts)
        async with worker:
            handle = client.get_workflow_handle(reply.json()["workflow_id"])
            with pytest.raises(WorkflowFailureError):
                await asyncio.wait_for(handle.result(), 20)
            history = await handle.fetch_history()
            assert a["Authorization"][7:] not in str(history.events)
            failures = [e.activity_task_failed_event_attributes for e in history.events
                        if e.HasField("activity_task_failed_event_attributes")]
            assert failures[0].failure.application_failure_info.non_retryable
            revoke(True)
            assert (await api.get(url, headers=a)).json()["attempts"] == 0
            with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as db:
                db.execute("UPDATE permission_grants SET effect='deny' WHERE principal_id=%s AND scope='control:write'", (str(actor),))
            assert (await api.post(url + "/submit", headers=a | {"X-Salience-Scopes": "control:write"}, json=body)).status_code == 403
            with pytest.raises(PermissionError):
                hosts.execute(command)
            with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as db:
                db.execute("UPDATE permission_grants SET effect='allow' WHERE principal_id=%s AND scope='control:write'", (str(actor),))
            retry = await api.post(url + "/submit", headers=a, json=body)
            assert retry.json() == reply.json()
            outcome = await asyncio.wait_for(handle.result(), 20)
            assert outcome["status"] == "unavailable" and outcome["attempts"] == 1

            # A new revision with attested synthetic audio can now export.
            wav = registry.parent / "test.wav"
            with wave.open(str(wav), "wb") as source:
                source.setparams((1, 2, 16000, 0, "NONE", ""))
                source.writeframes(bytes(28 * 16000 * 2))
            project = Project(Path(entries[0]["root"]))
            project.put("speech", wav, expected_revision=1, rights="fixture only", attested_by="test")
            new_id = uuid4()
            new_job = ProjectQueue(project).enqueue(new_id, 2, ExportAudioJob())
            new_url = url.replace(str(job_id), str(new_id))
            submitted = await api.post(new_url + "/submit", headers=a,
                                       json=body | dict(revision_sha256=new_job["revision_sha256"]))
            delivered = await asyncio.wait_for(
                client.get_workflow_handle(submitted.json()["workflow_id"]).result(), 20)
            assert delivered["status"] == "succeeded"
            media = new_url + "/media/narration.wav"
            content = await api.get(media, headers=a)
            assert content.status_code == 200
            assert sha256(content.content).hexdigest() == delivered["result"]["asset_sha256"]
            assert (await api.get(media, headers=b)).status_code == 403
            revoke(False)
            assert (await api.get(media, headers=a)).status_code == 403

            # Withdraw write authority between FFmpeg encode and handoff.
            revoke(True)
            from salience.creative import project_audio
            encode = project_audio._run_ffmpeg
            def revoke_after_encode(*args):
                encode(*args)
                revoke(False)
            monkeypatch.setattr(project_audio, "_run_ffmpeg", revoke_after_encode)
            project.put("speech", wav, expected_revision=2, rights="updated fixture", attested_by="test")
            attempt = uuid4()
            ProjectQueue(project).enqueue(attempt, 3, ExportAudioJob())
            bound = hosts.for_actor(UUID(entries[0]["program"]), UUID(os.environ["SALIENCE_WORKSPACE_ID"]), actor)
            cmd = bound.command(bound.inspect(attempt), 0, False)
            bound.approve(cmd)
            assert hosts.execute(cmd)["status"] == "failed"
            assert not (bound.exchange / f"{attempt}.wav").exists()
            assert not (project.root / "exports/3/narration.wav").exists()
