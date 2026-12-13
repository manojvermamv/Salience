from hashlib import sha256
import json
from pathlib import Path
from shutil import which
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient


def test_required_composition_stays_editable_when_renderer_is_unavailable(tmp_path):
    from salience.creative.project_dispatch import dispatch_project_job
    from salience.creative.project_queue import AssembleJob, ProjectQueue
    from salience.creative.project_store import Project

    raw = Path(__file__).parents[1] / "fixtures" / "editable_plans" / "seed-short.json"
    document = json.loads(raw.read_bytes())
    document["asset_requirements"] = [{"id": "pot", "kind": "image", "description": "Pot reference"}]
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(document))
    project = Project(tmp_path / "project")
    project.init(plan)
    queue = ProjectQueue(project)
    job = uuid4()
    queue.enqueue(job, 1, AssembleJob())
    blocked = queue.run(job, lambda record: dispatch_project_job(project, record))
    assert blocked["status"] == "unavailable" and "bind-asset" in blocked["reason"] and "pot" in blocked["reason"]
    assert project.show()["revision"] == 1
    document["asset_requirements"] = []
    plan.write_text(json.dumps(document))
    assert project.edit_plan(plan, 1)["revision"] == 2
    assert queue.status(job)["revision"] == 1


@pytest.mark.skipif(not which("ffmpeg") or not which("ffprobe"), reason="media tools unavailable")
def test_queue_drives_reviewable_video_and_independent_audio(tmp_path, capsys):
    from salience.cli import main
    from salience.creative.project_review import create_review_app
    from salience.creative.project_store import Project

    fixture = Path(__file__).parents[1] / "fixtures" / "editable_plans"

    def run(project, *args):
        main(["creative", "project", "--directory", str(project), *args])
        return json.loads(capsys.readouterr().out)

    def enqueue(project, action, revision, *options):
        job = str(uuid4())
        result = run(project, "enqueue", action, "--job-id", job, "--revision", str(revision), *options)
        assert result["status"] == "queued"
        return job

    def worker(project, registry, name, kind, revision, slot, output, job=None):
        job = job or enqueue(project, "generate", revision, "--kind", kind, *(
            ("--slot", str(slot)) if slot else ()
        ))
        plan = Project(project).load(revision)
        request = tmp_path / "request.json"
        recipe = registry["providers"][name]["approved_recipes"][0]
        request.write_text(json.dumps({
            "plan_sha256": plan["plan_sha256"], "revision": revision, "provider": name,
            "kind": kind, "slot": slot, "prompt": "Deterministic software fixture",
            "approval": {"operator": "fixture operator", "reference": "fixture"},
            "generation_recipe": recipe,
            "input_sha256": {"pot": plan["inputs"]["pot"]["sha256"]} if slot == 2 else {},
        }))
        config = tmp_path / "registry.json"
        config.write_text(json.dumps(registry))
        result = run(project, "run-job", job, *(("--retry",) if run(project, "job-status", job)["status"] != "queued" else ()),
                     "--registry", str(config), "--provider", name, "--request", str(request),
                     "--output", str(output))
        assert result["status"] == "succeeded"
        assert result["result"]["asset_sha256"] == sha256(output.read_bytes()).hexdigest()
        return job

    def setup_worker(kind, language):
        executable = tmp_path / f"{kind}-{language}"
        ffmpeg = which("ffmpeg")
        media = (
            "-f lavfi -i testsrc2=size=96x64:rate=24 -t 9 -c:v libx264 -threads 1"
            if kind == "shot" else f"-f lavfi -i sine=frequency=440 -t {28 if language == 'es-ES' else 17} -c:a pcm_s16le"
        )
        executable.write_text(f'#!/bin/sh\nexec "{ffmpeg}" -nostdin -v error {media} "$2"\n')
        executable.chmod(0o700)
        recipe = {
            "contract_version": "FictionalGenerationRecipe@v1", "language": language,
            "identity": {"kind": "fictional", "handle": "fixture"},
            "voice": {"kind": "synthetic", "handle": "fixture"},
            "model": "ffmpeg-fixture", "approval_ref": "fixture",
        }
        return {"providers": {kind: {
            "executable": str(executable), "sha256": sha256(executable.read_bytes()).hexdigest(),
            "approved_input_kinds": ["image"], "kinds": [kind], "timeout_seconds": 30, "approved_recipes": [recipe],
        }}}

    def draft(project, document):
        brief = tmp_path / f"{project.name}-brief.json"
        brief.write_text(json.dumps({
            **{key: document[key] for key in ("brief_id", "brief_version", "target_profile_key",
                                               "target_profile_version", "format", "video_intent")},
            "brief_text": document["narrative"],
        }))
        response = tmp_path / f"{project.name}-fixture-response.json"
        response.write_text(json.dumps(document))
        planner = tmp_path / f"{project.name}-fixture-planner"
        planner.write_text(f'#!/bin/sh\nexec /bin/cp "{response}" "$2"\n')
        planner.chmod(0o700)
        return run(project, "draft", "--brief", str(brief), "--planner-executable", str(planner),
                   "--planner-sha256", sha256(planner.read_bytes()).hexdigest())

    video = tmp_path / "video"
    source = json.loads((fixture / "seed-short.json").read_bytes())
    source["asset_requirements"] = [{"id": "pot", "kind": "image", "description": "Pot fixture"}]
    source["shots"][1]["asset_ids"] = ["pot"]
    source["transitions"] = [
        {"from_shot": 1, "to_shot": 2, "kind": "crossfade", "duration_ms": 400},
        {"from_shot": 2, "to_shot": 3, "kind": "dip_to_black", "duration_ms": 400},
    ]
    source["text_overlays"] = [{"kind": "label", "position": "top", "start_ms": 500,
                               "end_ms": 1800, "text": "Fixture label 50%: 'safe'"}]
    plan = tmp_path / "video-plan.json"
    assert draft(video, source)["revision"] == 1
    job = enqueue(video, "generate", 1, "--kind", "shot", "--slot", "1")
    assert run(video, "run-job", job)["status"] == "unavailable"
    assert run(video, "show")["revision"] == 1
    operator = ("--rights", "fixture rights only", "--attested-by", "fixture")
    revision = 1
    for slot in (1, 2, 3):
        if slot == 2:
            import subprocess

            image = tmp_path / "pot.png"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64",
                            "-threads", "1", "-frames:v", "1", str(image)], check=True)
            revision = run(video, "bind-asset", "pot", str(image), "--revision",
                           str(revision), *operator)["revision"]
        output = tmp_path / f"shot-{slot}.mp4"
        worker(video, setup_worker("shot", "en-GB"), "shot", "shot", revision, slot, output,
               job if slot == 1 else None)
        revision = run(video, "put", "shot", str(output), "--slot", str(slot),
                       "--revision", str(revision), *operator)["revision"]
    voice = tmp_path / "video.wav"
    worker(video, setup_worker("speech", "en-GB"), "speech", "speech", revision, None, voice)
    revision = run(video, "put", "speech", str(voice), "--revision", str(revision), *operator)["revision"]
    assembled = run(video, "run-job", enqueue(video, "assemble", revision))
    assert assembled["status"] == "succeeded"
    delivery = tmp_path / "reel.mp4"
    exported = run(video, "run-job", enqueue(video, "export", revision, "--profile", "instagram-reels"),
                   "--output", str(delivery))
    assert exported["status"] == "succeeded"
    assert exported["result"]["platform_acceptance"] == "not_run"
    private = TestClient(create_review_app(Project(video), revision, "fixture-token"),
                         base_url="http://127.0.0.1")
    url = "/review/fixture-token/"
    assert "<video" in private.get(url).text
    assert private.get(url+"master.mp4", headers={"Range": "bytes=0-63"}).status_code == 206
    assert "Press one basil seed" in private.get(url+"captions.vtt").text
    receipt = json.loads((video / "exports" / str(revision) / "receipt.json").read_bytes())
    review = tmp_path / "review.json"
    review.write_text(json.dumps({
        "contract_version": "VideoReview@v1",
        **{field: receipt[field] for field in (
            "revision_sha256", "plan_sha256", "asset_sha256", "captions_sha256",
        )},
        "checks": {name: {"status": "pass", "evidence": "Fixture record only"}
                   for name in receipt["required_review_checks"]},
        "action_timestamps_ms": {"2": 4000, "3": 13000},
        "claims_and_labels_evidence": "Fixture review contract only",
    }))
    assert run(video, "review", "--revision", str(revision), "--review", str(review),
               "--reviewer", "fixture")["status"] == "complete"
    source["shots"][1]["visual_instructions"] = "Use a wider angle instead."
    plan.write_text(json.dumps(source))
    edited = run(video, "edit-plan", "--revision", str(revision), "--plan", str(plan))
    assert edited["shots"].keys() == {"1", "3"}
    assert set(Project(video).load(revision)["shots"]) == {"1", "2", "3"}

    audio = tmp_path / "audio"
    assert draft(audio, json.loads((fixture / "library-audio.json").read_bytes()))["revision"] == 1
    narration = tmp_path / "audio-candidate.wav"
    worker(audio, setup_worker("speech", "es-ES"), "speech", "speech", 1, None, narration)
    assert run(audio, "put", "speech", str(narration), "--revision", "1", *operator)["revision"] == 2
    audio_out = tmp_path / "audio-export.wav"
    result = run(audio, "run-job", enqueue(audio, "export-audio", 2), "--output", str(audio_out))
    assert result["status"] == "succeeded"
    assert audio_out.is_file()
    private_audio = TestClient(create_review_app(Project(audio), 2, "audio-token"),
                               base_url="http://127.0.0.1")
    assert "<audio" in private_audio.get("/review/audio-token/").text
    playback = private_audio.get("/review/audio-token/speech", headers={"Range": "bytes=0-63"})
    assert playback.status_code == 206
    assert playback.headers["content-type"] == "audio/wav"

    audio_receipt = json.loads((audio / "exports/2/receipt.json").read_bytes())
    review.write_text(json.dumps({
        "contract_version": "AudioReview@v1",
        **{field: audio_receipt[field] for field in ("revision_sha256", "plan_sha256", "asset_sha256")},
        "checks": {name: {"status": "pass", "evidence": "Synthetic contract exercise only"}
                   for name in audio_receipt["required_review_checks"]},
    }))
    assert run(audio, "review", "--revision", "2", "--review", str(review),
               "--reviewer", "fixture")["status"] == "complete"
