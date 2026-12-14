import json
from uuid import uuid4

import pytest


def config(tmp_path):
    item = dict(adapter="openai-compatible", enabled=True, approved=True, model="local-v1",
                capabilities=["planning", "research"], cost_micros=0,
                base_url="http://127.0.0.1:9876/v1", credential_env="SALIENCE_PROVIDER_DEMO")
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({
        "providers": {"one": item, "two": dict(item, model="local-v2"),
                      "off": dict(item, enabled=False)},
        "defaults": {"planning": "one", "research": "off"},
        "overrides": {"planning": ["two"]},
    }))
    return path


def test_discovery_and_explicit_switching(tmp_path, monkeypatch, capsys):
    from salience.cli import main
    from salience.creative.project_providers import discover, resolve

    path = config(tmp_path)
    monkeypatch.delenv("SALIENCE_PROVIDER_DEMO", raising=False)
    assert discover(path)["planning"]["status"] == "unconfigured"
    monkeypatch.setenv("SALIENCE_PROVIDER_DEMO", "private-test-string")
    main(["creative", "project", "providers", "--config", str(path)])
    output = capsys.readouterr().out
    for hidden in ("SALIENCE_PROVIDER_DEMO", "private-test-string", "127.0.0.1"):
        assert hidden not in output
    result = json.loads(output)
    assert result["planning"]["status"] == "available"
    assert result["research"]["status"] == "disabled"
    assert result["lip_sync"]["status"] == "unconfigured"
    assert resolve(path, "planning").provider == "one"
    assert resolve(path, "planning", "two").config.model == "local-v2"
    with pytest.raises(ValueError, match="override"):
        resolve(path, "research", "two")
    with pytest.raises(ValueError, match="disabled"):
        resolve(path, "research")


@pytest.mark.parametrize("edit", [
    {"base_url": "http://127.0.0.1@untrusted.invalid"},
    {"base_url": "http://127.0.0.1:1234/?secret=x"},
    {"capabilities": ["footage"]}, {"api_key": "hidden"}, {"enabled": 1},
    {"credential_env": "PATH"}, {"fallback": "two"}, {"model": "bad\nname"},
])
def test_invalid_config_redacted(tmp_path, edit):
    from salience.creative.project_providers import discover

    path = config(tmp_path)
    data = json.loads(path.read_text())
    data["providers"]["one"].update(edit)
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="invalid provider configuration") as exc:
        discover(path)
    assert "hidden" not in str(exc.value)


def test_budget_approval_and_duplicate_keys(tmp_path, monkeypatch):
    from salience.creative.project_providers import resolve

    monkeypatch.setenv("SALIENCE_PROVIDER_DEMO", "fixture")
    path = config(tmp_path)
    data = json.loads(path.read_text())
    for changes in (dict(cost_micros=1), dict(cost_micros=0, approved=False)):
        data["providers"]["one"].update(changes)
        path.write_text(json.dumps(data))
        with pytest.raises(ValueError, match="disabled"):
            resolve(path, "planning")
        assert resolve(path, "planning", "two").provider == "two"
    path.write_text('{"providers": {}, "providers": {}}')
    with pytest.raises(ValueError, match="invalid provider configuration"):
        resolve(path, "planning")


def test_missing_configured_route_keeps_job_editable(tmp_path, capsys):
    from pathlib import Path
    from salience.cli import main

    def invoke(*args):
        main(["creative", "project", "--directory", str(tmp_path / "project"), *args])
        return json.loads(capsys.readouterr().out)

    plan = Path(__file__).parents[1] / "fixtures/editable_plans/library-audio.json"
    invoke("init", "--plan", str(plan))
    key = str(uuid4())
    invoke("enqueue", "generate", "--job-id", key, "--revision", "1", "--kind", "speech")
    request = tmp_path / "request.json"
    request.write_text("{}")
    result = invoke("run-job", key, "--config", str(config(tmp_path)), "--request", str(request))
    assert result["status"] == "unavailable" and "speech" in result["reason"]
    assert invoke("show")["revision"] == 1
    assert invoke("cancel-job", key)["status"] == "cancelled"


def test_policy_permissions_are_checked_on_open_descriptor(tmp_path, monkeypatch):
    import os
    from salience.creative.project_providers import discover

    path = config(tmp_path)
    original = os.open

    def swap(file, *args, **kwargs):
        if file == path:
            path.chmod(0o666)
        return original(file, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap)
    with pytest.raises(ValueError, match="invalid provider configuration"):
        discover(path)


def test_provider_schema_describes_the_operator_file(tmp_path, capsys):
    from jsonschema import validate
    from salience.cli import main

    main(["creative", "project", "provider-schema"])
    schema = json.loads(capsys.readouterr().out)
    validate(json.loads(config(tmp_path).read_bytes()), schema)
    assert set(schema["$defs"]) >= {"LocalModel", "LocalWorker"}


def test_configured_enqueue_with_missing_worker_is_resumable_and_cannot_downgrade(tmp_path, capsys):
    from pathlib import Path
    from salience.cli import main

    def run(*args):
        main(["creative", "project", "--directory", str(tmp_path / "project"), *map(str, args)])
        return json.loads(capsys.readouterr().out)

    path = config(tmp_path)
    plan = Path(__file__).parents[1] / "fixtures/editable_plans/library-audio.json"
    run("init", "--plan", plan)
    key = str(uuid4())
    request = tmp_path / "review.json"
    request.write_text('{"kind": "speech"}')
    args = ["enqueue", "generate", "--job-id", key, "--revision", 1, "--kind", "speech",
            "--config", path, "--request", request]
    held = run(*args)
    assert held["status"] == "unavailable" and "speech" in held["reason"]
    assert run(*args) == held
    assert run("show")["revision"] == 1
    retry = run("run-job", key, "--retry", "--registry", path, "--provider", "one", "--request", request)
    assert retry["status"] == "unavailable" and "--config" in retry["reason"]
