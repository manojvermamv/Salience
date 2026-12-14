from hashlib import sha256
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from salience.creative.production_plan import build_video_production_plan
from salience.creative.production_review import plan_digest
from salience.intelligence.video_intent import VideoIntent


def test_loopback_review_app_ranges_captions_and_exact_review(tmp_path):
    from salience.creative.project_review import create_review_app, record_review
    from salience.creative.project_store import revision_digest

    intent = VideoIntent(
        objective="Test review", visual_style="live_action_style", audience="operator",
        language="en", region="GB", duration_seconds=5, required_actions=("Move",),
        requires_subject_motion=True, allow_still_fallback=False,
    )
    plan = build_video_production_plan(
        brief_id="test", brief_version=1, target_profile_key="fixture", target_profile_version=1,
        intent=intent,
    )
    project = SimpleNamespace(
        root=tmp_path, plan_for=lambda manifest: plan, editable_plan=lambda manifest: None,
        load=lambda revision: {"revision": revision, "plan_sha256": "1" * 64},
    )
    export = tmp_path / "exports/2"
    export.mkdir(parents=True)
    (export / "master.mp4").write_bytes(b"media bytes")
    (export / "captions.vtt").write_text("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nTest\n")
    receipt = {
        "revision": 2, "plan_sha256": plan_digest(plan), "original_plan_sha256": "1" * 64,
        "asset_sha256": sha256((export / "master.mp4").read_bytes()).hexdigest(),
        "captions_sha256": sha256((export / "captions.vtt").read_bytes()).hexdigest(),
    }
    receipt["revision_sha256"] = revision_digest(project.load(2))
    (export / "receipt.json").write_text(json.dumps(receipt))
    prefix = "/review/test-access"
    client = TestClient(create_review_app(project, 2, "test-access"), base_url="http://127.0.0.1")
    assert '<track' in client.get(prefix + "/").text
    assert client.get("/master.mp4").status_code == 404
    assert client.get(prefix + "/master.mp4", headers={"host": "foreign.example"}).status_code == 403
    partial = client.get(prefix + "/master.mp4", headers={"range": "bytes=0-4"})
    assert partial.status_code == 206 and partial.content == b"media"
    assert partial.headers["content-range"] == "bytes 0-4/11"
    assert client.get(prefix + "/captions.vtt").headers["content-type"].startswith("text/vtt")

    review = {
        "contract_version": "VideoReview@v1", "plan_sha256": receipt["plan_sha256"],
        "asset_sha256": receipt["asset_sha256"], "captions_sha256": receipt["captions_sha256"],
        "revision_sha256": receipt["revision_sha256"],
        "checks": {check: {"status": "pass", "evidence": "Manually checked"}
                   for check in plan.review_requirements},
        "action_timestamps_ms": {"1": 500}, "claims_and_labels_evidence": "No claims or simulated UI",
    }
    request = tmp_path / "review.json"
    request.write_text(json.dumps(review))
    result = record_review(project, 2, request, reviewer="test reviewer")
    assert result["status"] == "complete"
    assert result["captions_sha256"] == receipt["captions_sha256"]
    original = json.loads(request.read_text())
    request.write_text(json.dumps({**original, "revision_sha256": "0" * 64}))
    with pytest.raises(ValueError, match="revision digest"):
        record_review(project, 2, request, reviewer="test reviewer")
    request.write_text(json.dumps(original))
    (export / "captions.vtt").write_text("WEBVTT\n")
    with pytest.raises(ValueError, match="captions"):
        record_review(project, 2, request, reviewer="test reviewer")
    assert client.get(prefix + "/captions.vtt").status_code == 409


@pytest.fixture
def audio_project(tmp_path):
    from pathlib import Path
    from shutil import which
    import subprocess

    from salience.creative.project_store import Project

    if not which("ffmpeg") or not which("ffprobe"):
        pytest.skip("media tools unavailable")
    project = Project(tmp_path / "audio")
    project.init(Path(__file__).parents[1] / "fixtures/editable_plans/library-audio.json")
    source = tmp_path / "source.flac"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=28", str(source)],
                   check=True)
    project.put("speech", source, expected_revision=1, rights="fixture", attested_by="test")
    return project


def test_private_audio_export_playback_and_review(audio_project, tmp_path):
    from salience.creative.project_avatars import export_audio
    from salience.creative.project_review import create_review_app, record_review

    project = audio_project
    url = "/review/token/speech"
    preview = TestClient(create_review_app(project, 2, "token"), base_url="http://127.0.0.1")
    assert "preview" in preview.get("/review/token/").text
    assert preview.get(url).content.startswith(b"fLaC")
    request = tmp_path / "review.json"
    request.write_text("{}")
    with pytest.raises(ValueError, match="export-audio"):
        record_review(project, 2, request, reviewer="listener")
    delivery = tmp_path / "output.wav"
    result = export_audio(project, 2, delivery)
    directory = project.root / "exports/2"
    master = directory / "narration.wav"
    original = delivery.read_bytes()
    assert original.startswith(b"RIFF") and master.read_bytes() == original
    assert master.stat().st_mode & 0o777 == 0o400
    assert not delivery.samefile(master)
    receipt = json.loads((directory / "receipt.json").read_bytes())
    assert receipt["asset_sha256"] == result["asset_sha256"] == sha256(original).hexdigest()
    assert receipt["required_review_checks"] == ["audio_and_language", "rights"]
    client = TestClient(create_review_app(project, 2, "token"), base_url="http://127.0.0.1")
    assert receipt["asset_sha256"] in client.get("/review/token/").text
    assert client.get("/review/other/speech").status_code == 404
    assert client.get(url).content == original
    assert client.get(url, headers={"Range": "bytes=0-3"}).content == b"RIFF"
    review = {
        "contract_version": "AudioReview@v1",
        **{k: receipt[k] for k in ("revision_sha256", "plan_sha256", "asset_sha256")},
        "checks": {"audio_and_language": {"status": "pass", "evidence": "Checked pronunciation"}},
    }

    def submit(revision=2):
        request.write_text(json.dumps(review))
        return record_review(project, revision, request, reviewer="listener")

    assert submit()["status"] == "incomplete"
    review["checks"]["rights"] = {"status": "fail", "evidence": "   "}
    with pytest.raises(ValueError, match="evidence"):
        submit()
    review["checks"]["rights"]["evidence"] = "License missing"
    assert submit()["status"] == "failed"
    review["checks"]["rights"] = {"status": "pass", "evidence": "Checked license"}
    record = submit()
    assert record["status"] == "complete" and record["reviewer"] == "listener"
    assert record["review"] == review
    assert record in [json.loads(file.read_bytes()) for file in directory.glob("review-*.json")]
    for field in ("asset_sha256", "plan_sha256", "revision_sha256"):
        review[field] = "0" * 64
        with pytest.raises(ValueError, match="digest"):
            submit()
        review[field] = receipt[field]
    project.put("speech", tmp_path / "source.flac", expected_revision=2, rights="new", attested_by="test")
    export_audio(project, 3, tmp_path / "new.wav")
    with pytest.raises(ValueError, match="revision digest"):
        submit(3)
    second = tmp_path / "second.wav"
    export_audio(project, 2, second)
    assert second.read_bytes() == original
    assert submit() == record
    master.chmod(0o600)
    master.write_bytes(b"corrupt")
    assert client.get(url).status_code == 409
    with pytest.raises(ValueError, match="receipt"):
        submit()
    with pytest.raises(ValueError, match="receipt"):
        export_audio(project, 2, tmp_path / "other.wav")


def test_audio_rechecks_rights_after_export(audio_project, tmp_path, monkeypatch):
    from salience.creative import project_avatars
    from salience.creative.project_review import create_review_app, record_review

    project_avatars.export_audio(audio_project, 2, tmp_path / "output.wav")
    client = TestClient(create_review_app(audio_project, 2, "token"), base_url="http://127.0.0.1")

    def revoked(project, manifest, *, purpose, **kwargs):
        raise ValueError(f"revoked {purpose}")

    monkeypatch.setattr(project_avatars, "authorize_project_avatars", revoked)
    assert client.get("/review/token/speech").status_code == 409
    with pytest.raises(ValueError, match="revoked reuse"):
        record_review(audio_project, 2, tmp_path / "review.json", reviewer="listener")
    with pytest.raises(ValueError, match="revoked"):
        project_avatars.export_audio(audio_project, 2, tmp_path / "another.wav")


@pytest.mark.parametrize("seconds", [2, 29])
def test_audio_export_rejects_duration_mismatch(audio_project, tmp_path, seconds):
    import subprocess
    from salience.creative.project_audio import export_audio

    source = tmp_path / "wrong.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=duration={seconds}",
                    str(source)], check=True)
    audio_project.put("speech", source, expected_revision=2, rights="fixture", attested_by="tester")
    with pytest.raises(ValueError, match="duration"):
        export_audio(audio_project, 3, tmp_path / "wrong-export.wav")
    assert not (audio_project.root / "exports/3").exists()
    assert not (tmp_path / "wrong-export.wav").exists()
