from uuid import uuid4
import json
import shlex
from shutil import which

import pytest

from test_content_project_generation import generation, _worker


def test_avatar_selection_creates_revision_only_after_authorization(generation, monkeypatch):
    from salience.creative import project_avatars

    project, _ = generation
    artifact, program = str(uuid4()), str(uuid4())
    command = {
        "program_id": program, "channel": "video", "territory": "GB",
        "selection": {"defaults": {"voice": {"artifact_id": artifact, "revision": 2}}},
    }

    def denied(*args, **kwargs):
        raise ValueError("revoked")

    monkeypatch.setattr(project_avatars, "authorize_avatar", denied)
    with pytest.raises(ValueError, match="revoked"):
        project_avatars.select_avatars(project, 1, command)
    assert project.show()["revision"] == 1

    seen = []
    monkeypatch.setattr(project_avatars, "authorize_avatar", lambda *args, **kw: seen.append((args, kw)))
    result = project_avatars.select_avatars(project, 1, command)
    assert result["revision"] == 2
    assert result["avatar_selection"]["selection"]["defaults"]["voice"]["revision"] == 2
    assert "avatar_selection" not in project.load(1)
    project_avatars.authorize_project_avatars(project, project.load(2), purpose="reuse")
    assert [call[1]["purpose"] for call in seen] == ["select", "reuse"]
    assert [call[0][2] for call in seen] == ["voice", "voice"]


def test_interrupted_avatar_attempt_cannot_be_replayed(generation):
    from salience.creative.project_avatars import begin_avatar_attempt

    project, _ = generation
    request_id = uuid4()
    begin_avatar_attempt(project, 1, request_id)
    with pytest.raises(ValueError, match="already started"):
        begin_avatar_attempt(project, 1, request_id)


@pytest.mark.skipif(not which("ffmpeg") or not which("ffprobe"), reason="media tools unavailable")
def test_avatar_generation_rechecks_rights_and_pins_candidate_for_audio(
    generation, tmp_path, monkeypatch,
):
    from salience.creative import project_avatars
    from salience.creative import project_generation
    from salience.creative.project_generation import generate_candidate

    project, request = generation
    artifact, program = str(uuid4()), str(uuid4())
    command = {
        "program_id": program, "channel": "audio", "territory": "GB",
        "selection": {"format": "audio", "defaults": {
            "voice": {"artifact_id": artifact, "revision": 2},
        }},
    }
    calls = []
    deny = {"deliver"}

    def authorize(settings, ref, role, *, purpose, channel=None, attempt_id=None):
        calls.append((str(ref.artifact_id), ref.revision, role, purpose))
        if purpose in deny:
            raise ValueError("revoked")
        return {"content_hash": "a" * 64}

    monkeypatch.setattr(project_avatars, "authorize_avatar", authorize)
    monkeypatch.setattr(project_avatars, "stage_avatar_media", lambda *args: args[-1].write_bytes(b"fixture"))
    monkeypatch.setattr(project_generation, "_check_avatar_isolation", lambda: None)
    original_worker = project_generation._run_worker

    def fixture_worker(*args, timeout_seconds, isolate_network):
        assert isolate_network is True
        original_worker(*args, timeout_seconds=timeout_seconds)

    monkeypatch.setattr(project_generation, "_run_worker", fixture_worker)
    manifest = project_avatars.select_avatars(project, 1, command)
    assert manifest["revision"] == 2
    marker = tmp_path / "launched"
    registry, _ = _worker(tmp_path, "test -f avatar-voice || exit 2\n"
                          f"touch {shlex.quote(str(marker))}\n"
                          "exec ffmpeg -nostdin -v error -f lavfi -i sine -t 1 \"$2\"\n")
    registry_body = json.loads(registry.read_text())
    registry_body["providers"]["fixture"]["local_avatar_inputs"] = ["voice"]
    registry.write_text(json.dumps(registry_body))
    approval = tmp_path / "request.json"
    request.update(revision=2, kind="speech", slot=None, avatar_attempt_id=str(uuid4()))
    approval.write_text(json.dumps(request))
    wav = tmp_path / "candidate.wav"

    def run():
        return generate_candidate(project, 2, registry, "fixture", "speech", approval, wav, slot=None)

    with pytest.raises(ValueError, match="revoked"):
        run()
    assert marker.exists() and not wav.exists()
    marker.unlink()
    deny.clear()
    with pytest.raises(ValueError, match="already started"):
        run()
    assert not marker.exists()
    request["avatar_attempt_id"] = str(uuid4())
    approval.write_text(json.dumps(request))
    receipt = run()
    assert receipt["avatar_inputs"] == [
        {"role": "voice", "artifact_id": artifact, "revision": 2, "sha256": "a" * 64},
    ]
    manifest = project.put("speech", wav, expected_revision=2, rights="fixture", attested_by="test")
    assert manifest["speech"]["avatar_inputs"] == receipt["avatar_inputs"]
    export = tmp_path / "narration.wav"
    rendered = project_avatars.export_audio(project, 3, export)
    assert rendered["playback_review"] == "not_run" and export.is_file()
    deny.add("deliver")
    with pytest.raises(ValueError, match="revoked"):
        project_avatars.export_audio(project, 3, tmp_path / "denied.wav")
    assert not (tmp_path / "denied.wav").exists()
    assert export.exists()


def test_cli_targeted_plan_edit_preserves_prior_revision_and_unchanged_slots(tmp_path, capsys):
    from pathlib import Path
    import subprocess
    from salience.cli import main
    from salience.creative.project_store import Project

    if not which("ffmpeg") or not which("ffprobe"):
        pytest.skip("media tools unavailable")
    fixtures = Path(__file__).parents[1] / "fixtures" / "editable_plans"
    short = fixtures / "seed-short.json"
    audio = fixtures / "library-audio.json"
    directory = tmp_path / "short"
    cli = ["creative", "project", "--directory", str(directory)]
    main(cli + ["init", "--plan", str(short)])
    main(["creative", "project", "--directory", str(tmp_path / "audio"), "init", "--plan", str(audio)])
    source = tmp_path / "fixture.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=8",
        "-t", "1", "-c:v", "mpeg4", str(source),
    ], check=True)
    for slot, revision in ((1, 1), (2, 2)):
        main(cli + ["put", "shot", str(source), "--slot", str(slot), "--revision", str(revision),
                    "--rights", "fixture rights", "--attested-by", "fixture operator"])
    changed = json.loads(short.read_bytes())
    changed["shots"][1]["visual_instructions"] = "Track from the right instead of from above."
    revised_path = tmp_path / "edit.json"
    revised_path.write_text(json.dumps(changed))
    main(cli + ["edit-plan", "--revision", "3", "--plan", str(revised_path)])
    capsys.readouterr()
    project = Project(directory)
    assert project.load(3)["shots"].keys() == {"1", "2"}
    assert project.show()["shots"] == {"1": project.load(3)["shots"]["1"]}
    assert project.editable_plan(project.load(3)).shots[1].visual_instructions != changed["shots"][1]["visual_instructions"]
    assert project.editable_plan(project.show()).shots[1].visual_instructions == changed["shots"][1]["visual_instructions"]
    audio_project = Project(tmp_path / "audio")
    assert audio_project.plan().shots == ()
    assert audio_project.plan().video_intent.language == "es-ES"


def test_personal_worker_requires_a_network_namespace(monkeypatch):
    import subprocess
    from salience.creative import project_generation

    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, args[0])

    monkeypatch.setattr(project_generation.subprocess, "run", fail)
    with pytest.raises(ValueError, match="isolated local avatar worker networking is unavailable"):
        project_generation._check_avatar_isolation()


@pytest.mark.skipif(not which("ffmpeg") or not which("ffprobe"), reason="media tools unavailable")
def test_voice_override_replaces_samples_at_exact_shot_edges(tmp_path):
    from array import array
    from types import SimpleNamespace
    import wave
    from salience.creative.media import MediaEngine
    from salience.creative.project_assembly import _mix_shot_speech

    def samples(filename, sample, count):
        with wave.open(str(tmp_path / filename), "wb") as track:
            track.setparams((1, 2, 48_000, 0, "NONE", ""))
            track.writeframes((array("h", [sample]) * count).tobytes())
        return tmp_path / filename

    speech = samples("base.wav", 800, 48_000)
    replacement = samples("override.wav", -800, 16_032)
    project = SimpleNamespace(asset=lambda _: replacement)
    manifest = {"shot_speech": {"1": {"fixture": True}}}
    shot = SimpleNamespace(sequence=1, start_ms=333, end_ms=667)
    plan = SimpleNamespace(shots=(shot,), video_intent=SimpleNamespace(duration_seconds=1))
    media = MediaEngine(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe", temporary_root=tmp_path)
    output = _mix_shot_speech(project, media, manifest, plan, {1}, speech, tmp_path)
    with wave.open(str(output)) as mixed:
        result = array("h", mixed.readframes(48_000))
    assert len(result) == 48_000
    assert tuple(result[i] for i in (15_983, 15_984, 32_015, 32_016)) == (800, -800, -800, 800)
