import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import time

import pytest

from salience.creative.production_plan import build_video_production_plan
from salience.intelligence.video_intent import VideoIntent


@pytest.fixture
def generation(tmp_path):
    from salience.creative.project_store import Project

    intent = VideoIntent(
        objective="Show an artisan at work", visual_style="live_action_style",
        audience="beginners", language="en", region="GB", duration_seconds=5,
        required_actions=("Show the artisan working",), requires_subject_motion=True,
        allow_still_fallback=False,
    )
    plan = build_video_production_plan(
        brief_id="brief", brief_version=1, target_profile_key="preview",
        target_profile_version=1, intent=intent,
    )
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(plan.model_dump_json(indent=2) + "\n", encoding="utf-8")
    project = Project(tmp_path / "project")
    project.init(plan_path)
    return project, {
        "plan_sha256": hashlib.sha256(plan_path.read_bytes()).hexdigest(),
        "revision": 1,
        "provider": "fixture",
        "kind": "shot",
        "slot": 1,
        "prompt": "Animate the artisan's hands; preserve the reviewed direction.",
        "approval": {"operator": "local-editor", "reference": "review-17"},
    }


def _worker(tmp_path, script, *, timeout=5, kinds=("shot", "speech"), approved_recipes=None):
    executable = tmp_path / "worker"
    executable.write_text("#!/bin/sh\n" + script, encoding="utf-8")
    executable.chmod(0o700)
    registry = tmp_path / "registry.json"
    config = {
        "executable": str(executable), "sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
        "kinds": kinds, "timeout_seconds": timeout,
    }
    if approved_recipes is not None:
        config["approved_recipes"] = approved_recipes
    registry.write_text(json.dumps({"providers": {"fixture": config}}), encoding="utf-8")
    return registry, executable


def _invoke(generation, tmp_path, registry, output, *, kind="shot", slot=1):
    from salience.creative.project_generation import generate_candidate

    project, request = generation
    request_path = tmp_path / "reviewed.json"
    request_path.write_text(json.dumps(request, indent=2), encoding="utf-8")
    return generate_candidate(project, 1, registry, "fixture", kind, request_path, output, slot=slot)


def _preflight(project, *options):
    from salience import cli

    cli.main([
        "creative", "project", "--directory", str(project.root),
        "preflight-generation", "--revision", "1", *options,
    ])


def test_preflight_defaults_to_ai_and_reports_both_missing_workers(generation, capsys):
    project, request = generation
    with pytest.raises(SystemExit) as error:
        _preflight(project)
    assert error.value.code == 1
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["mode"] == "ai"
    assert receipt["status"] == "configuration_blocked"
    assert receipt["plan_sha256"] == request["plan_sha256"]
    assert receipt["workers"]["shot"]["status"] == "blocked"
    assert receipt["workers"]["speech"]["status"] == "blocked"


def test_preflight_checks_independent_worker_pins_without_launching(generation, tmp_path, capsys):
    project, _ = generation
    marker = tmp_path / "invoked"
    script = f'touch {shlex.quote(str(marker))}\n'
    registry, shot = _worker(tmp_path, script, kinds=("shot",))
    speech = tmp_path / "speech-worker"
    speech.write_bytes(shot.read_bytes() + b"# speech worker\n")
    speech.chmod(0o700)
    config = json.loads(registry.read_text())
    config["providers"]["voice"] = {
        **config["providers"]["fixture"],
        "kinds": ["speech"], "executable": str(speech),
        "sha256": hashlib.sha256(speech.read_bytes()).hexdigest(),
    }
    registry.write_text(json.dumps(config))
    options = ("--registry", str(registry), "--shot-provider", "fixture", "--speech-provider", "voice")

    _preflight(project, *options)
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["status"] == "workers_pinned"
    assert receipt["generation_qualification"] == "not_run"
    assert receipt["workers"]["shot"]["executable_sha256"] == hashlib.sha256(shot.read_bytes()).hexdigest()
    assert receipt["workers"]["speech"]["executable_sha256"] == hashlib.sha256(speech.read_bytes()).hexdigest()

    speech.write_bytes(b"#!/bin/sh\nexit 0\n")
    with pytest.raises(SystemExit) as error:
        _preflight(project, *options)
    assert error.value.code == 1
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["workers"]["shot"]["status"] == "pinned"
    assert receipt["workers"]["speech"]["status"] == "blocked"
    assert "digest mismatch" in receipt["workers"]["speech"]["reason"]
    assert not marker.exists()


def test_preflight_rejects_a_shot_only_worker_for_speech(generation, tmp_path, capsys):
    registry, _ = _worker(tmp_path, "exit 3\n", kinds=("shot",))
    with pytest.raises(SystemExit) as error:
        _preflight(generation[0], "--registry", str(registry),
                   "--shot-provider", "fixture", "--speech-provider", "fixture")
    assert error.value.code == 1
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["workers"]["shot"]["status"] == "pinned"
    assert receipt["workers"]["speech"]["status"] == "blocked"
    assert "asset kind" in receipt["workers"]["speech"]["reason"]


def test_preflight_manual_intake_requires_explicit_selection(generation, capsys):
    _preflight(generation[0], "--mode", "manual")
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["mode"] == "manual"
    assert receipt["status"] == "manual_intake_selected"
    assert receipt["workers"] == {}
    assert receipt["generation_qualification"] == "not_run"


def test_preflight_reports_invalid_registry_as_blocked_without_echoing_contents(
    generation, tmp_path, capsys,
):
    registry = tmp_path / "invalid.json"
    registry.write_text('{"private-metadata": "private-value"}')
    with pytest.raises(SystemExit) as error:
        _preflight(generation[0], "--registry", str(registry),
                   "--shot-provider", "fixture", "--speech-provider", "voice")
    assert error.value.code == 1
    output = capsys.readouterr().out
    receipt = json.loads(output)
    for kind in ("shot", "speech"):
        assert receipt["workers"][kind]["status"] == "blocked"
        assert "registry" in receipt["workers"][kind]["reason"]
    assert "private-metadata" not in output
    assert "private-value" not in output


def test_approved_provider_stages_exact_request_and_returns_separate_candidate(
    generation, tmp_path, monkeypatch,
):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("media tools unavailable")
    monkeypatch.setenv("SALIENCE_TEST_CREDENTIAL", "private-fragment")
    expected = shlex.quote(str(tmp_path / "reviewed.json"))
    registry, executable = _worker(tmp_path,
        'test "$#" -eq 2 && test "$(stat -c %a .)" = 700 || exit 3\n'
        'test "${SALIENCE_TEST_CREDENTIAL-unset}" = unset || exit 4\n'
        'test "$1" = "$PWD/request.json" && test "$2" = "$PWD/candidate.mp4" || exit 5\n'
        f'cmp "$1" {expected} || exit 6\n'
        'exec ffmpeg -nostdin -v error -f lavfi -i testsrc2=size=80x64:rate=10 '
        '-t 1 -c:v mpeg4 "$2"\n',
    )
    output = tmp_path / "accepted-later.mp4"
    receipt = _invoke(generation, tmp_path, registry, output)
    project, request = generation

    assert receipt["status"] == "candidate_pending"
    assert receipt["output"] == str(output)
    assert receipt["revision"] == 1
    assert receipt["slot"] == 1
    assert receipt["plan_sha256"] == request["plan_sha256"]
    assert receipt["approval"] == request["approval"]
    assert receipt["executable_sha256"] == hashlib.sha256(executable.read_bytes()).hexdigest()
    assert receipt["request_sha256"] == hashlib.sha256((tmp_path / "reviewed.json").read_bytes()).hexdigest()
    assert receipt["asset_sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert receipt["media"]["video_codec"] == "mpeg4"
    assert project.load(1)["shots"] == {}
    assert not list(tmp_path.glob(".salience-generate-*"))


@pytest.mark.parametrize("change", [
    {"approval": None}, {"approval": {"operator": " ", "reference": "review-17"}},
    {"provider": "other"}, {"revision": True}, {"revision": 2}, {"slot": 2},
    {"plan_sha256": "f" * 64}, {"kind": "speech"}, {"output": "/unreviewed/path"},
])
def test_missing_or_mismatched_review_stops_before_launch(generation, tmp_path, change):
    marker = tmp_path / "invoked"
    registry, _ = _worker(tmp_path, f'touch {shlex.quote(str(marker))}\n')
    output = tmp_path / "blocked.mp4"
    generation[1].update(change)
    with pytest.raises(ValueError):
        _invoke(generation, tmp_path, registry, output)
    assert not marker.exists()
    assert not output.exists()


def test_changed_executable_is_rejected_before_launch(generation, tmp_path):
    marker = tmp_path / "invoked"
    registry, executable = _worker(tmp_path, f'touch {shlex.quote(str(marker))}\n')
    executable.write_text(executable.read_text() + "exit 0\n", encoding="utf-8")
    output = tmp_path / "blocked.mp4"
    with pytest.raises(ValueError, match="digest"):
        _invoke(generation, tmp_path, registry, output)
    assert not marker.exists()
    assert not output.exists()


def test_invalid_request_diagnostic_keeps_the_prompt_private(generation, tmp_path):
    registry, _ = _worker(tmp_path, "exit 3\n")
    generation[1].pop("approval")
    generation[1]["prompt"] = "private prompt"
    with pytest.raises(ValueError) as error:
        _invoke(generation, tmp_path, registry, tmp_path / "blocked.mp4")
    assert "approval" in str(error.value)
    assert "private prompt" not in str(error.value)


def test_speech_checks_original_plan_before_launch(generation, tmp_path):
    marker = tmp_path / "invoked"
    registry, _ = _worker(tmp_path, f'touch {shlex.quote(str(marker))}\n')
    generation[1].update(kind="speech", slot=None)
    plan = generation[0].root / "plan.json"
    plan.chmod(0o600)
    plan.write_bytes(plan.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="plan digest"):
        _invoke(generation, tmp_path, registry, tmp_path / "blocked.wav", kind="speech", slot=None)
    assert not marker.exists()


@pytest.mark.parametrize(("script", "message"), [
    ('printf partial > "$2"\nexit 7\n', "status 7"),
    ('printf partial > "$2"\nsleep 20\n', "timed out"),
    ('printf invalid > "$2"\n', "media"),
    ('ln -s "$1" "$2"\n', "regular file"),
    ('ln "$1" "$2"\n', "regular file"),
])
def test_failed_provider_cleans_staging_and_keeps_output_absent(generation, tmp_path, script, message):
    registry, _ = _worker(tmp_path, script, timeout=1)
    output = tmp_path / "blocked.mp4"
    with pytest.raises(ValueError, match=message):
        _invoke(generation, tmp_path, registry, output)
    assert not output.exists()
    assert not list(tmp_path.glob(".salience-generate-*"))


@pytest.mark.parametrize("status", [0, 7])
def test_provider_exit_cleans_up_background_children(generation, tmp_path, status):
    pid_path = tmp_path / "child-pid"
    registry, _ = _worker(tmp_path,
        f'sleep 30 & printf %s "$!" > {shlex.quote(str(pid_path))}\nexit {status}\n',
    )
    with pytest.raises(ValueError):
        _invoke(generation, tmp_path, registry, tmp_path / "blocked.mp4")

    child = int(pid_path.read_text())
    proc = Path(f"/proc/{child}/stat")
    deadline = time.monotonic() + 1
    try:
        while time.monotonic() < deadline:
            try:
                if proc.read_text().rsplit(") ", 1)[1].startswith("Z "):
                    return
            except FileNotFoundError:
                return
            time.sleep(0.01)
        pytest.fail("the provider left a child running")
    finally:
        try:
            os.kill(child, signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_oversized_provider_candidate_is_rejected_before_copy(generation, tmp_path):
    registry, _ = _worker(tmp_path, 'truncate -s 513M "$2"\n')
    output = tmp_path / "blocked.mp4"
    with pytest.raises(ValueError, match="candidate exceeds"):
        _invoke(generation, tmp_path, registry, output)
    assert not output.exists()


def test_oversized_reviewed_request_is_rejected_before_launch(generation, tmp_path):
    marker = tmp_path / "invoked"
    registry, _ = _worker(tmp_path, f'touch {shlex.quote(str(marker))}\n')
    generation[1]["prompt"] = "x" * (1024 * 1024)
    with pytest.raises(ValueError, match="JSON exceeds"):
        _invoke(generation, tmp_path, registry, tmp_path / "blocked.mp4")
    assert not marker.exists()


def test_generation_preserves_file_written_after_launch(generation, tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("media tools unavailable")
    output = tmp_path / "raced.mp4"
    registry, _ = _worker(tmp_path,
        f"printf winner > {shlex.quote(str(output))}\n"
        'exec ffmpeg -nostdin -v error -f lavfi -i testsrc2=size=80x64:rate=10 '
        '-t 1 -c:v mpeg4 "$2"\n',
    )
    with pytest.raises(ValueError, match="output already exists"):
        _invoke(generation, tmp_path, registry, output)
    assert output.read_bytes() == b"winner"


def test_approved_speech_requires_an_unscoped_audio_request(generation, tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("media tools unavailable")
    generation[1].update(kind="speech", slot=None)
    registry, _ = _worker(tmp_path,
        'exec ffmpeg -nostdin -v error -f lavfi -i sine=frequency=440 '
        '-t 1 -c:a pcm_s16le "$2"\n',
    )
    receipt = _invoke(generation, tmp_path, registry, tmp_path / "voice.wav", kind="speech", slot=None)
    assert receipt["kind"] == "speech"
    assert receipt["slot"] is None
    assert receipt["media"]["audio_codec"] == "pcm_s16le"


def test_generation_cannot_write_to_project_or_over_existing_output(generation, tmp_path):
    marker = tmp_path / "invoked"
    registry, _ = _worker(tmp_path, f'touch {shlex.quote(str(marker))}\n')
    existing = tmp_path / "existing.mp4"
    existing.write_bytes(b"original")
    for output in (Path(generation[0].root) / "bypass.mp4", existing):
        with pytest.raises(ValueError):
            _invoke(generation, tmp_path, registry, output)
    assert existing.read_bytes() == b"original"
    assert not marker.exists()


def _fictional_recipe():
    return {
        "contract_version": "FictionalGenerationRecipe@v1",
        "language": "en",
        "identity": {"kind": "fictional", "handle": "maya-reference-v1"},
        "voice": {"kind": "synthetic", "handle": "english-voice-v1"},
        "model": "worker-model-v1",
        "approval_ref": "rights-review-42",
    }


@pytest.mark.parametrize(("override", "message"), [
    ({"language": "fr"}, "language differs"),
    ({"identity": {"kind": "personal", "handle": "my-profile"}}, "identity.kind"),
    ({"voice": {"kind": "clone", "handle": "my-voice"}}, "voice.kind"),
    ({"speech_sha256": "a" * 64}, "speech input differs"),
])
def test_fictional_recipe_rejects_invalid_inputs_before_launch(
    generation, tmp_path, override, message,
):
    marker = tmp_path / "invoked"
    recipe = {**_fictional_recipe(), **override}
    registry, _ = _worker(tmp_path, f'touch {shlex.quote(str(marker))}\n',
                          approved_recipes=[_fictional_recipe()])
    generation[1]["generation_recipe"] = recipe
    with pytest.raises(ValueError, match=message):
        _invoke(generation, tmp_path, registry, tmp_path / "blocked.mp4")
    assert not marker.exists()


def test_fictional_recipe_stages_exact_revision_speech_and_records_provenance(generation, tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("media tools unavailable")
    from salience.creative.project_generation import generate_candidate

    speech = tmp_path / "approved-speech.wav"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440",
        "-t", "1", "-c:a", "pcm_s16le", str(speech),
    ], check=True)
    project, request = generation
    revision = project.put("speech", speech, expected_revision=1, rights="voice-rights",
                           attested_by="local-editor")
    expected = shlex.quote(str(speech))
    registry, _ = _worker(tmp_path,
        f'cmp "$PWD/speech-input" {expected} || exit 6\n'
        'exec ffmpeg -nostdin -v error -f lavfi -i testsrc2=size=80x64:rate=10 '
        '-t 1 -c:v mpeg4 "$2"\n',
        approved_recipes=[_fictional_recipe()],
    )
    recipe = {**_fictional_recipe(), "speech_sha256": revision["speech"]["sha256"]}
    request_path = tmp_path / "reviewed.json"
    request_path.write_text(json.dumps({**request, "revision": 2, "generation_recipe": recipe}))
    receipt = generate_candidate(project, 2, registry, "fixture", "shot", request_path,
                                 tmp_path / "candidate.mp4", slot=1)

    assert receipt["status"] == "candidate_pending"
    assert receipt["generation_recipe"] == recipe
    expected_digest = hashlib.sha256(
        json.dumps(recipe, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert receipt["generation_recipe_sha256"] == expected_digest
    assert receipt["speech_input_rights"] == "voice-rights"


@pytest.mark.parametrize(("request_recipe", "approved_recipes"), [
    (_fictional_recipe(), None),
    (None, [_fictional_recipe()]),
    ({**_fictional_recipe(), "identity": {"kind": "fictional", "handle": "unlisted"}}, [_fictional_recipe()]),
    ({**_fictional_recipe(), "voice": {"kind": "synthetic", "handle": "unlisted"}}, [_fictional_recipe()]),
    ({**_fictional_recipe(), "model": "unlisted"}, [_fictional_recipe()]),
    ({**_fictional_recipe(), "approval_ref": "unlisted"}, [_fictional_recipe()]),
    ({**_fictional_recipe(), "language": "EN"}, [_fictional_recipe()]),
])
def test_fictional_recipe_requires_matching_operator_approval(generation, tmp_path, request_recipe, approved_recipes):
    marker = tmp_path / "invoked"
    registry, _ = _worker(tmp_path, f'touch {shlex.quote(str(marker))}\n',
                          approved_recipes=approved_recipes)
    if request_recipe is not None:
        generation[1]["generation_recipe"] = request_recipe
    with pytest.raises(ValueError, match="operator-approved recipe"):
        _invoke(generation, tmp_path, registry, tmp_path / "blocked.mp4")
    assert not marker.exists()
