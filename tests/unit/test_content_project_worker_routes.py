from dataclasses import replace
import json
import shlex
import shutil
from uuid import uuid4

import pytest

from salience.creative.project_generation import generate_candidate
from salience.creative.project_providers import media_route
from test_content_project_generation import _fictional_recipe, _worker, generation


VIDEO = 'exec ffmpeg -v error -nostdin -f lavfi -i testsrc2=size=80x64:rate=10 -t 5 -c:v mpeg4 "$2"'
AUDIO = 'exec ffmpeg -v error -nostdin -f lavfi -i sine -t 5 -c:a pcm_s16le "$2"'
media = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="media tools unavailable")


def _configured(tmp_path, generation, script, capability="footage"):
    project, request = generation
    recipe = _fictional_recipe()
    request.setdefault("generation_recipe", recipe)
    if capability == "speech":
        request.update(kind="speech", slot=None)
    registry, _ = _worker(tmp_path, script, approved_recipes=[recipe])
    policy = tmp_path / "policy.json"
    capabilities = ["speech", "lip_sync", "footage"]
    policy.write_text(json.dumps({
        "defaults": {name: "fixture" for name in capabilities},
        "providers": {"fixture": {
            "adapter": "local-worker", "enabled": True, "approved": True, "cost_micros": 0,
            "model": recipe["model"], "max_duration_seconds": 5, "capabilities": capabilities,
            "worker": json.loads(registry.read_text())["providers"]["fixture"],
        }},
    }))
    path = tmp_path / "request.json"
    path.write_text(json.dumps(request))
    route = media_route(policy, request["kind"], path)
    output = tmp_path / ("out.wav" if capability == "speech" else "out.mp4")
    return dict(project=project, revision=request["revision"], registry=None, provider="fixture", kind=request["kind"],
                request=path, output=output, slot=request["slot"], route=route)


@media
def test_worker_route_records_reviewed_speech_and_video_provenance(tmp_path, generation):
    project, request = generation
    speech = _configured(tmp_path, generation, AUDIO, "speech")
    receipt = generate_candidate(**speech)
    assert receipt["route"] == speech["route"].pin
    manifest = project.put("speech", speech["output"], expected_revision=1, rights="approved", attested_by="op")
    request.update(kind="shot", revision=2, slot=1)
    request["generation_recipe"]["speech_sha256"] = manifest["speech"]["sha256"]
    shot = _configured(tmp_path, generation, 'test -f speech-input || exit 3\n' + VIDEO, "lip_sync")
    receipt = generate_candidate(**shot)
    assert receipt["route"] == shot["route"].pin
    assert receipt["request_sha256"] == shot["route"].request_sha256
    assert receipt["speech_input_rights"] == "approved"
    evidence = next((project.root / "avatar-candidates").glob("2-shot-*.json"))
    assert json.loads(evidence.read_bytes())["route"] == shot["route"].pin


@pytest.mark.parametrize("case", ["digest", "model", "duration", "lip_sync", "footage", "provider", "untyped"])
def test_route_mismatch_blocks_worker_before_launch(tmp_path, generation, case):
    if case == "footage":
        generation[1]["generation_recipe"] = {**_fictional_recipe(), "speech_sha256": "a" * 64}
    if case == "untyped":
        generation[1]["generation_recipe"] = None
        with pytest.raises(ValueError, match="recipe"):
            _configured(tmp_path, generation, "exit 1")
        return
    marker = tmp_path / "started"
    kwargs = _configured(tmp_path, generation, f"touch {shlex.quote(str(marker))}")
    route = kwargs["route"]
    if case == "digest":
        kwargs["request"].write_bytes(kwargs["request"].read_bytes() + b" ")
    if case == "model":
        route = replace(route, config=route.config.model_copy(update={"model": "other"}))
    if case == "duration":
        route = replace(route, config=route.config.model_copy(update={"max_duration_seconds": 4}))
    if case == "lip_sync":
        route = replace(route, capability="lip_sync")
    if case == "footage":
        route = replace(route, capability="footage")
    if case == "provider":
        route = replace(route, provider="other")
    kwargs["route"] = route
    with pytest.raises(ValueError, match="route|recipe|duration|speech"):
        generate_candidate(**kwargs)
    assert not marker.exists()


def test_configured_worker_denies_personal_voice_before_retrieval(tmp_path, generation, monkeypatch):
    from salience.creative import project_avatars

    project, request = generation
    monkeypatch.setattr(project_avatars, "authorize_avatar", lambda *a, **kw: {})
    project_avatars.select_avatars(project, 1, {
        "program_id": str(uuid4()), "channel": "video", "territory": "GB",
        "selection": {"defaults": {"voice": {"artifact_id": str(uuid4()), "revision": 1}}},
    })
    request.update(revision=2)
    kwargs = _configured(tmp_path, generation, "exit 1", "speech")
    with pytest.raises(ValueError, match="personal"):
        generate_candidate(**kwargs)


@media
@pytest.mark.parametrize(("script", "capability"), [
    (VIDEO.replace("testsrc2", "color"), "footage"),
    (VIDEO.replace("-t 5", "-t 1"), "footage"),
    (VIDEO.replace("-t 5", "-t 6"), "footage"),
    (VIDEO.replace(' "$2"', ' -f mov "$2"'), "footage"),
    (AUDIO.replace("pcm_s16le", "adpcm_ima_wav"), "speech"),
    (AUDIO.replace("-t 5", "-t 6"), "speech"),
    (AUDIO.replace("-t 5", "-t 1"), "speech"),
])
def test_bad_worker_output_is_never_published(tmp_path, generation, script, capability):
    kwargs = _configured(tmp_path, generation, script, capability)
    with pytest.raises(ValueError, match="duration|moving|MP4|PCM"):
        generate_candidate(**kwargs)
    assert not kwargs["output"].exists()
    assert not (generation[0].root / "avatar-candidates").exists()


@pytest.mark.parametrize("legacy", [True, False])
def test_worker_cancellation_stops_running_process(tmp_path, generation, legacy):
    marker = tmp_path / "started"
    kwargs = _configured(tmp_path, generation, f"touch {shlex.quote(str(marker))}\nsleep 20")
    if legacy:
        kwargs.update(route=None, registry=tmp_path / "registry.json")
    with pytest.raises(InterruptedError):
        generate_candidate(**kwargs, cancelled=marker.exists)
    assert marker.exists()
    assert not kwargs["output"].exists()


@pytest.mark.parametrize("legacy", [True, False])
def test_lip_sync_denies_personal_speech_even_without_an_active_avatar(tmp_path, generation, legacy):
    project, request = generation
    manifest = project.show()
    manifest.update(revision=2, speech={
        "kind": "speech", "sha256": "a" * 64, "rights": "approved", "attested_by": "operator",
        "avatar_inputs": [{"role": "voice", "artifact_id": str(uuid4()), "revision": 1}],
    })
    project._commit(manifest)
    request.update(revision=2, generation_recipe={**_fictional_recipe(), "speech_sha256": "a" * 64})
    kwargs = _configured(tmp_path, generation, "exit 1", "lip_sync")
    if legacy:
        kwargs.update(route=None, registry=tmp_path / "registry.json")
    with pytest.raises(ValueError, match="personal speech"):
        generate_candidate(**kwargs)


@media
def test_cancellation_before_delivery_leaves_no_output(tmp_path, generation):
    kwargs = _configured(tmp_path, generation, AUDIO, "speech")
    evidence = generation[0].root / "avatar-candidates"
    with pytest.raises(InterruptedError):
        generate_candidate(**kwargs, cancelled=evidence.exists)
    assert not list(evidence.glob("*.json"))
    assert not kwargs["output"].exists()


def test_wrong_adapter_cannot_be_passed_to_worker(tmp_path, generation):
    from salience.creative.project_providers import LocalModel

    kwargs = _configured(tmp_path, generation, "exit 1")
    model = LocalModel(
        adapter="openai-compatible", model="demo", enabled=True, approved=True, cost_micros=0,
        capabilities=["planning"], base_url="http://127.0.0.1:80/v1", credential_env="SALIENCE_PROVIDER_DEMO",
    )
    kwargs["route"] = replace(kwargs["route"], config=model, capability="planning")
    with pytest.raises(ValueError, match="route"):
        generate_candidate(**kwargs)


@pytest.mark.parametrize("change", [{"enabled": False}, {"approved": False}, {"cost_micros": 1}])
def test_dispatch_rechecks_operator_limits(tmp_path, generation, change):
    marker = tmp_path / "ran"
    kwargs = _configured(tmp_path, generation, f"touch {shlex.quote(str(marker))}")
    route = kwargs["route"]
    kwargs["route"] = replace(route, config=route.config.model_copy(update=change))
    with pytest.raises(ValueError, match="disabled"):
        generate_candidate(**kwargs)
    assert not marker.exists()


def test_missing_decoder_does_not_launch_worker(tmp_path, generation, monkeypatch):
    marker = tmp_path / "started"
    kwargs = _configured(tmp_path, generation, f"touch {shlex.quote(str(marker))}")
    original = shutil.which
    monkeypatch.setattr(shutil, "which", lambda tool: None if tool == "ffmpeg" else original(tool))
    with pytest.raises(ValueError, match="FFmpeg"):
        generate_candidate(**kwargs)
    assert not marker.exists()


def test_policy_revocation_after_selection_does_not_launch_worker(tmp_path, generation):
    marker = tmp_path / "started"
    kwargs = _configured(tmp_path, generation, f"touch {shlex.quote(str(marker))}")
    policy = tmp_path / "policy.json"
    data = json.loads(policy.read_bytes())
    data["providers"]["fixture"]["approved"] = False
    policy.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="disabled"):
        generate_candidate(**kwargs)
    assert not marker.exists()


def test_queue_cancel_reaches_running_configured_worker(tmp_path, generation):
    from concurrent.futures import ThreadPoolExecutor
    from functools import partial
    from time import monotonic, sleep
    from salience.creative.project_queue import GenerateJob, ProjectQueue
    from salience.creative.project_dispatch import dispatch_project_job

    marker = tmp_path / "running"
    job = uuid4()
    kwargs = _configured(tmp_path, generation, f"touch {shlex.quote(str(marker))}\nsleep 20")
    queue = ProjectQueue(kwargs["project"])
    route = kwargs["route"]
    queue.enqueue(job, 1, GenerateJob("shot", 1), route_pin=route.pin)
    dispatch = partial(dispatch_project_job, kwargs["project"], request=kwargs["request"],
                       output=kwargs["output"], route=route, cancelled=partial(queue.cancelled, job))
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(queue.run, job, dispatch, route_pin=route.pin)
        deadline = monotonic() + 4
        while not marker.exists() and monotonic() < deadline and not running.done():
            sleep(.02)
        assert marker.exists()
        assert queue.cancel(job)["cancel_requested"]
        assert running.result(timeout=3)["status"] == "cancelled"
    assert not kwargs["output"].exists()
    assert not (kwargs["project"].root / "avatar-candidates").exists()


@media
def test_cli_resumes_missing_provider_with_original_request_only(tmp_path, generation, capsys):
    from salience.cli import main

    kwargs = _configured(tmp_path, generation, AUDIO, "speech")
    policy = tmp_path / "policy.json"
    approved = policy.read_bytes()
    policy.write_text('{"providers":{}}')
    job = str(uuid4())
    request = kwargs["request"]
    options = ["--config", str(policy), "--request", str(request)]

    def run(*args):
        main(["creative", "project", "--directory", str(kwargs["project"].root), *args])
        return json.loads(capsys.readouterr().out)

    held = run("enqueue", "generate", "--kind", "speech", "--revision", "1", "--job-id", job, *options)
    assert held["status"] == "unavailable"
    policy.write_bytes(approved)
    original = request.read_bytes()
    request.write_bytes(original + b" ")
    retry = ["run-job", job, "--retry", *options, "--output", str(kwargs["output"])]
    assert run(*retry)["status"] == "unavailable"
    assert not kwargs["output"].exists()
    request.write_bytes(original)
    wrong = json.loads(approved)
    wrong["providers"]["other"] = wrong["providers"]["fixture"]
    wrong["defaults"]["speech"] = "other"
    policy.write_text(json.dumps(wrong))
    held = run(*retry)
    assert held["status"] == "unavailable" and held["route_pin"] is None
    policy.write_bytes(approved)
    result = run(*retry)
    assert result["status"] == "succeeded"
    assert result["route_pin"] == kwargs["route"].pin
    assert run(*retry) == result
