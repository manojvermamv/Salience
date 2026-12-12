import hashlib
import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest

from salience.creative.production_plan import build_video_production_plan
from salience.creative.production_review import plan_digest
from salience.intelligence.video_intent import VideoIntent


def _make_project(tmp_path):
    from salience.creative.project_store import Project

    plan = build_video_production_plan(
        brief_id="assembly-fixture",
        brief_version=1,
        target_profile_key="preview",
        target_profile_version=1,
        intent=VideoIntent(
            objective="Exercise local assembly",
            visual_style="live_action_style",
            audience="operators",
            language="en",
            region="GB",
            duration_seconds=35,
            required_actions=("First", "Second", "Third", "Fourth"),
            requires_subject_motion=True,
            allow_still_fallback=False,
        ),
    )
    source = tmp_path / "plan.json"
    source.write_text(plan.model_dump_json(), encoding="utf-8")
    project = Project(tmp_path / "project")
    project.init(source)
    return project, plan


def _ffmpeg(*arguments):
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", *map(str, arguments)],
        check=True,
        capture_output=True,
        timeout=30,
    )


def _put(project, kind, source, *, slot=None):
    return project.put(
        kind, source, expected_revision=project.show()["revision"],
        slot=slot, rights="synthetic fixture", attested_by="test",
    )["revision"]


def _captions(path, text):
    path.write_text(f"WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n{text}\n", encoding="utf-8")
    return path


@pytest.fixture
def complete_project(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("media tools unavailable")
    project, plan = _make_project(tmp_path)
    for slot, size, rate in ((1, "96x64", 10), (2, "128x72", 12), (3, "72x128", 24), (4, "90x66", 25)):
        shot = tmp_path / f"{slot}.mp4"
        _ffmpeg("-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}", "-t", 9, "-c:v", "mpeg4", shot)
        _put(project, "shot", shot, slot=slot)
    speech = tmp_path / "speech.wav"
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440", "-t", 2, speech)
    _put(project, "speech", speech)
    revision = _put(project, "captions", _captions(tmp_path / "first.vtt", "Fixture dialogue."))
    return project, plan, revision


def test_assembly_rejects_incomplete_revision(tmp_path):
    from salience.creative.project_assembly import assemble_project

    project, _ = _make_project(tmp_path)
    with pytest.raises(ValueError, match="missing.*shot"):
        assemble_project(project, 1)

    assert not (project.root / "exports" / "1").exists()


def test_assembly_publishes_35_second_master_and_reuses_normalized_shots(complete_project, tmp_path, monkeypatch):
    from salience.creative.project_assembly import assemble_project

    project, plan, revision = complete_project
    with ThreadPoolExecutor(max_workers=2) as pool:
        builds = [pool.submit(assemble_project, project, revision) for _ in range(2)]
        receipt, concurrent = [build.result() for build in builds]
    export = project.root / "exports" / str(revision)
    master = export / "master.mp4"
    vtt = export / "captions.vtt"
    assert receipt == concurrent == json.loads((export / "receipt.json").read_text())
    assert receipt["status"] == "review_pending"
    assert receipt["revision"] == revision
    assert receipt["plan_sha256"] == plan_digest(plan)
    assert receipt["original_plan_sha256"] == hashlib.sha256((tmp_path / "plan.json").read_bytes()).hexdigest()
    assert receipt["asset_sha256"] == hashlib.sha256(master.read_bytes()).hexdigest()
    assert receipt["captions_sha256"] == hashlib.sha256(vtt.read_bytes()).hexdigest()
    assert "Fixture dialogue." in vtt.read_text()
    metadata = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(master)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    media = json.loads(metadata.stdout)
    assert float(media["format"]["duration"]) == pytest.approx(35, abs=0.02)
    assert [stream["codec_name"] for stream in media["streams"]] == ["h264", "aac"]
    assert float(media["streams"][0]["duration"]) == pytest.approx(35, abs=0.02)
    assert float(media["streams"][1]["duration"]) == pytest.approx(35, abs=0.02)

    new_revision = _put(project, "captions", _captions(tmp_path / "second.vtt", "Corrected fixture dialogue."))
    def unexpected_mux(*args):
        pytest.fail("caption-only edits should reuse the verified master without invoking FFmpeg")

    monkeypatch.setattr("salience.creative.project_assembly._mux_speech", unexpected_mux)
    edited = assemble_project(project, new_revision)
    assert edited["reused_master_revision"] == revision
    assert edited["asset_sha256"] == receipt["asset_sha256"]
    assert edited["captions_sha256"] != receipt["captions_sha256"]
    assert edited["reused_shots"] == [1, 2, 3, 4]
    assert json.loads((export / "receipt.json").read_text()) == receipt
    assert "Corrected fixture dialogue." in (
        project.root / "exports" / str(new_revision) / "captions.vtt"
    ).read_text()


def test_assembly_checks_source_digest(complete_project):
    from salience.creative.project_assembly import assemble_project

    project, _, revision = complete_project
    asset = project.asset(project.load(revision)["shots"]["2"])
    asset.chmod(0o600)
    asset.write_bytes(b"changed since ingest")

    with pytest.raises(ValueError, match="digest"):
        assemble_project(project, revision)

    assert not (project.root / "exports" / str(revision)).exists()


def test_assembly_rejects_media_that_ends_before_the_planned_shot(complete_project, tmp_path):
    from salience.creative.project_assembly import assemble_project

    project, _, _ = complete_project
    short = tmp_path / "short.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=64x64:rate=10", "-t", 1, "-c:v", "mpeg4", short)
    revision = _put(project, "shot", short, slot=1)

    with pytest.raises(ValueError, match="shot 1.*short"):
        assemble_project(project, revision)

    assert not (project.root / "exports" / str(revision)).exists()
