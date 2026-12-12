import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
import shutil
import subprocess
import wave

import pytest

from salience.creative.production_plan import build_video_production_plan
from salience.intelligence.video_intent import VideoIntent


@pytest.fixture
def plan_path(tmp_path):
    intent = VideoIntent(
        objective="Illustrate an edge AI workflow",
        visual_style="documentary",
        audience="Engineering teams",
        language="en",
        region="US",
        duration_seconds=35,
        required_actions=("Inspect the equipment", "Review the readings"),
        requires_subject_motion=True,
        allow_still_fallback=False,
    )
    path = tmp_path / "original-plan.json"
    path.write_text(
        build_video_production_plan(
            brief_id="edge", brief_version=1, target_profile_key="short",
            target_profile_version=1, intent=intent,
        ).model_dump_json(indent=2) + "\n"
    )
    return path


@pytest.fixture
def captions(tmp_path):
    path = tmp_path / "subtitles.vtt"
    path.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:05.000\nInspect the equipment.\n")
    return path


@pytest.fixture
def project(tmp_path, plan_path):
    from salience.creative.project_store import Project

    project = Project(tmp_path / "project")
    project.init(plan_path)
    return project


def test_project_preserves_exact_plan_bytes_at_initial_revision(project, plan_path):
    original = plan_path.read_bytes()
    assert project.show() == {
        "revision": 1, "plan_sha256": hashlib.sha256(original).hexdigest(),
        "shots": {}, "speech": None, "captions": None,
    }
    plan_path.unlink()
    assert project.plan().brief_id == "edge"
    assert (project.root / "plan.json").read_bytes() == original
    assert project.root.stat().st_mode & 0o077 == 0


def test_project_pins_immutable_revisions_and_content_addressed_assets(project, captions):
    digest = hashlib.sha256(captions.read_bytes()).hexdigest()
    revision = project.put(
        "captions", captions, expected_revision=1, rights="approval/42", attested_by="operator",
    )
    record = revision["captions"]
    assert revision["revision"] == 2
    assert project.load(1)["captions"] is None
    assert project.show() == project.load(2) == revision
    assert record["sha256"] == digest
    assert record["rights"] == "approval/42"
    assert record["attested_by"] == "operator"
    assert project.asset(record).name == digest
    captions.write_text("replacement bytes")
    assert hashlib.sha256(project.asset(record).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize(
    ("options", "kind", "match"),
    [
        ({"rights": "  "}, "captions", "rights"),
        ({"attested_by": " "}, "captions", "identity"),
        ({"expected_revision": 2}, "captions", "revision"),
        ({"slot": 4}, "shot", "slot"),
        ({"slot": 1}, "captions", "slot"),
        ({}, "unknown", "kind"),
    ],
)
def test_invalid_put_keeps_head_and_assets_intact(project, captions, options, kind, match):
    arguments = {"expected_revision": 1, "rights": "approval/42", "attested_by": "operator"}
    arguments.update(options)
    with pytest.raises(ValueError, match=match):
        project.put(kind, captions, **arguments)
    assert project.show()["revision"] == 1
    assert not list((project.root / "assets").iterdir())


@pytest.mark.parametrize(
    "text",
    [
        "WEBVTT\n\n00:00:04.000 --> 00:00:02.000\nReversed\n",
        "WEBVTT\n\n00:00:34.000 --> 00:00:36.000\nToo long\n",
        "WEBVTT\n\n00:00:04.000 --> 00:00:05.000\n\n",
        "WEBVTT\n\n00:00:04.000 --> 00:00:05.000\n<c>Unsupported markup</c>\n",
    ],
)
def test_rejects_invalid_webvtt_before_creating_revision(project, captions, text):
    captions.write_text(text)
    with pytest.raises(ValueError, match="caption"):
        project.put("captions", captions, expected_revision=1, rights="original", attested_by="operator")
    assert project.show()["revision"] == 1


def test_probes_media_for_expected_stream_types(project, captions, tmp_path):
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        pytest.skip("installed FFmpeg and FFprobe required")
    speech = tmp_path / "speech.wav"
    with wave.open(str(speech), "wb") as track:
        track.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        track.writeframes(b"\x00\x00" * 8000)
    shot = tmp_path / "shot.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=64x64:r=4:d=1",
         "-c:v", "mpeg4", str(shot)],
        check=True,
    )
    args = {"rights": "original", "attested_by": "operator"}
    with pytest.raises(ValueError, match="shot"):
        project.put("shot", speech, expected_revision=1, slot=1, **args)
    with pytest.raises(ValueError, match="speech"):
        project.put("speech", shot, expected_revision=1, **args)
    with pytest.raises(ValueError, match="speech"):
        project.put("speech", captions, expected_revision=1, **args)
    record = project.put("shot", shot, expected_revision=1, slot=1, **args)["shots"]["1"]
    assert project.asset(record).read_bytes() == shot.read_bytes()
    record = project.put("speech", speech, expected_revision=2, **args)["speech"]
    assert project.asset(record).read_bytes() == speech.read_bytes()


def test_rejects_symlink_sources_and_symlinked_project_directory(project, captions, tmp_path):
    from salience.creative.project_store import Project

    alias = tmp_path / "alias.vtt"
    alias.symlink_to(captions)
    with pytest.raises(ValueError, match="regular"):
        project.put("captions", alias, expected_revision=1, rights="original", attested_by="operator")
    alias_root = tmp_path / "alias-root"
    alias_root.symlink_to(project.root, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        Project(alias_root).show()


def test_rejects_modified_stored_plan_and_asset_bytes(project, captions):
    record = project.put(
        "captions", captions, expected_revision=1, rights="original", attested_by="operator",
    )["captions"]
    path = project.asset(record)
    path.chmod(0o600)
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest"):
        project.asset(record)
    plan = project.root / "plan.json"
    plan.chmod(0o600)
    plan.write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest"):
        project.plan()


def test_concurrent_edits_to_one_head_commit_once(project, captions):
    def edit(operator):
        try:
            project.put(
                "captions", captions, expected_revision=1, rights="original", attested_by=operator,
            )
        except ValueError as error:
            assert "revision" in str(error)
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(edit, ("one", "two"))) == [False, True]
    assert project.show()["revision"] == 2


def test_fifos_are_rejected_without_opening_a_blocking_read(project, tmp_path):
    fifo = tmp_path / "input.vtt"
    os.mkfifo(fifo)
    with pytest.raises(ValueError, match="regular"):
        project.put("captions", fifo, expected_revision=1, rights="original", attested_by="operator")


def test_attached_album_art_is_not_accepted_as_shot_footage(project, tmp_path):
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        pytest.skip("installed FFmpeg and FFprobe required")
    cover = tmp_path / "cover.m4a"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc",
         "-f", "lavfi", "-i", "testsrc2=s=64x64:r=1:d=1", "-map", "0:a", "-map", "1:v",
         "-t", "1", "-c:a", "aac", "-c:v", "mjpeg", "-threads:v", "1",
         "-disposition:v", "attached_pic", str(cover)],
        check=True,
    )
    with pytest.raises(ValueError, match="shot"):
        project.put("shot", cover, expected_revision=1, slot=1, rights="original", attested_by="operator")
    assert project.show()["revision"] == 1


def test_revision_rejects_asset_records_without_operator_attestation(project, captions):
    project.put("captions", captions, expected_revision=1, rights="original", attested_by="operator")
    revision_path = project.root / "revisions" / "2.json"
    revision_path.chmod(0o600)
    revision_path.write_text(revision_path.read_text().replace('"attested_by": "operator"', '"attested_by": ""'))
    with pytest.raises(ValueError, match="identity"):
        project.load(2)
