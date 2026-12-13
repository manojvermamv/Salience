from salience import cli


def test_project_cli_entrypoint(capsys):
    try:
        cli.main(["creative", "project", "--help"])
    except SystemExit as error:
        assert error.code == 0
    help_text = capsys.readouterr().out
    for operation in ("init", "put", "generate", "assemble", "serve", "review", "check-export"):
        assert operation in help_text


def test_project_export_profiles_inspect_actual_file(tmp_path, capsys):
    import json
    import shutil
    import subprocess

    import pytest

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("media tools unavailable")

    asset = tmp_path / "sample file.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=360x640:rate=24",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "4",
        "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-b:a", "128k", "-movflags", "+faststart", "-use_editlist", "0", str(asset),
    ], check=True)
    cli.main(["creative", "project", "check-export", "tiktok", str(asset)])
    assert json.loads(capsys.readouterr().out)["status"] == "local_profile_pass"
    cli.main(["creative", "project", "check-export", "youtube-shorts", str(asset)])
    assert json.loads(capsys.readouterr().out)["status"] == "local_profile_pass"
    cli.main(["creative", "project", "check-export", "instagram-reels", str(asset)])
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["status"] == "local_profile_pass"
    assert len(receipt["asset_sha256"]) == 64

    disguised = tmp_path / "quicktime.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-i", str(asset), "-map", "0",
        "-c", "copy", "-f", "mov", str(disguised),
    ], check=True)
    with pytest.raises(SystemExit) as error:
        cli.main(["creative", "project", "check-export", "tiktok", str(disguised)])
    assert error.value.code == 1
    assert "project_mp4_h264_aac_preset" in json.loads(capsys.readouterr().out)["violations"]

    corrupted = tmp_path / "bad.mp4"
    corrupted.write_bytes(asset.read_bytes()[:12000])
    with pytest.raises(SystemExit) as error:
        cli.main(["creative", "project", "check-export", "tiktok", str(corrupted)])
    assert error.value.code == 1
    assert json.loads(capsys.readouterr().out)["status"] == "local_profile_fail"


def test_cli_revision_to_master_and_review(tmp_path, capsys):
    import json
    import shutil
    import subprocess

    import pytest

    from salience.creative.production_plan import build_video_production_plan
    from salience.intelligence.video_intent import VideoIntent

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("media tools unavailable")
    intent = VideoIntent(
        objective="Show a test move", visual_style="live_action_style", audience="operator",
        language="en", region="GB", duration_seconds=5, required_actions=("Move",),
        requires_subject_motion=True, allow_still_fallback=False,
    )
    plan = build_video_production_plan(
        brief_id="fixture", brief_version=1, target_profile_key="fixture-short-video",
        target_profile_version=1, intent=intent,
    )
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(plan.model_dump_json())
    source = tmp_path / "shot.mp4"
    speech = tmp_path / "voice.wav"
    captions = tmp_path / "spoken.vtt"
    captions.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:04.000\nSynthetic words\n")
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x96:rate=24:duration=5",
        "-c:v", "libx264", "-threads", "1", str(source),
    ], check=True)
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=4", str(speech),
    ], check=True)
    root = tmp_path / "project"
    prefix = ["creative", "project", "--directory", str(root)]

    def call(*args):
        cli.main([*prefix, *args])
        return json.loads(capsys.readouterr().out)

    assert call("init", "--plan", str(plan_file))["revision"] == 1
    rights = ("--rights", "fixture-only", "--attested-by", "test runner")
    call("put", "shot", str(source), "--slot", "1", "--revision", "1", *rights)
    with pytest.raises(SystemExit) as error:
        call("assemble", "--revision", "2")
    assert error.value.code == 2
    capsys.readouterr()
    call("put", "speech", str(speech), "--revision", "2", *rights)
    call("put", "captions", str(captions), "--revision", "3", *rights)
    receipt = call("assemble", "--revision", "4")
    assert receipt["status"] == "review_pending"
    assert receipt["media"]["duration_seconds"] == pytest.approx(5, abs=0.04)
    for profile in ("youtube-shorts", "instagram-reels", "tiktok"):
        output = tmp_path / f"{profile}.mp4"
        derivative = call("export", profile, "--revision", "4", "--output", str(output))
        assert derivative["status"] == "local_profile_pass"
        assert derivative["profile"] == profile
        assert derivative["platform_acceptance"] == "not_run"
        assert derivative["master_sha256"] == receipt["asset_sha256"]
        assert derivative["captions_sha256"] == receipt["captions_sha256"]
        assert derivative["asset_sha256"] != receipt["asset_sha256"]
        assert output.is_file()
        with pytest.raises(SystemExit):
            call("export", profile, "--revision", "4", "--output", str(output))
        capsys.readouterr()

    request = tmp_path / "review.json"
    request.write_text(json.dumps({
        "contract_version": "VideoReview@v1", "plan_sha256": receipt["plan_sha256"],
        "asset_sha256": receipt["asset_sha256"], "captions_sha256": receipt["captions_sha256"],
        "revision_sha256": receipt["revision_sha256"],
        "checks": {name: {"status": "pass", "evidence": "synthetic fixture review record"}
                   for name in plan.review_requirements},
        "action_timestamps_ms": {"1": 500}, "claims_and_labels_evidence": "No factual claims in fixture",
    }))
    assert call("review", "--revision", "4", "--review", str(request),
                "--reviewer", "fixture reviewer")["status"] == "complete"
    captions.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:04.000\nCorrected fixture words\n")
    call("put", "captions", str(captions), "--revision", "4", *rights)
    edited = call("assemble", "--revision", "5")
    assert edited["reused_shots"] == [1]
    assert edited["captions_sha256"] != receipt["captions_sha256"]
    with pytest.raises(SystemExit) as error:
        call("review", "--revision", "5", "--review", str(request), "--reviewer", "fixture reviewer")
    assert error.value.code == 2


def test_export_receipt_cannot_hash_a_replacement_after_probe(tmp_path, monkeypatch):
    from hashlib import sha256

    from salience.creative import project_profiles as profiles

    asset = tmp_path / "file.mp4"
    replacement = tmp_path / "other.mp4"
    asset.write_bytes(b"file revision A")
    replacement.write_bytes(b"file revision B")

    def check(_profile, stable_path, _suffix, _size, _descriptor):
        replacement.replace(asset)
        assert stable_path.read_bytes() == b"file revision A"
        return []

    monkeypatch.setattr(profiles, "_check_media", check)
    receipt = profiles.check_export("tiktok", asset)
    assert receipt["asset_sha256"] == sha256(b"file revision A").hexdigest()
    assert receipt["asset_sha256"] != sha256(asset.read_bytes()).hexdigest()
