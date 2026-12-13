from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from salience.creative import project_planner
from salience.creative.project_providers import resolve
from salience.creative.project_store import Project


@pytest.fixture
def endpoint(tmp_path, monkeypatch):
    plan = json.loads((Path(__file__).parents[1] / "fixtures/editable_plans/seed-short.json").read_bytes())
    plan["video_intent"]["contract_version"] = "VideoIntent@v1"
    brief = {key: plan[key] for key in (
        "brief_id", "brief_version", "target_profile_key", "target_profile_version", "format", "video_intent",
    )}
    path = tmp_path / "brief.json"
    path.write_text(json.dumps(brief | {"brief_text": "private garden brief"}))
    fixture = SimpleNamespace(brief=path, calls=[], output=plan, status=200, model=None)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            fixture.calls.append((self.path, self.headers.get("Authorization"), body))
            if hasattr(fixture, "stall"):
                fixture.stall.wait(timeout=5)
            self.send_response(fixture.status)
            if fixture.status == 307:
                self.send_header("Location", "/refuse")
            self.end_headers()
            content = fixture.output if isinstance(fixture.output, str) else json.dumps(fixture.output)
            try:
                self.wfile.write(json.dumps({
                    "model": fixture.model if fixture.model is not None else body["model"],
                    "choices": [{"message": {"content": content}}],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 7},
                }).encode())
            except (BrokenPipeError, ConnectionResetError):
                pass

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        fixture.url = f"http://127.0.0.1:{server.server_port}/v1"
        for name in ("demo", "other"):
            monkeypatch.setenv(f"SALIENCE_PROVIDER_{name.upper()}", f"secret-{name}")
        try:
            yield fixture
        finally:
            server.shutdown()
            thread.join()


def _route(endpoint, capability="planning", provider="demo", **limits):
    policy = endpoint.brief.parent / "providers.json"
    policy.write_text(json.dumps({
        "providers": {
            name: {
                "adapter": "openai-compatible", "capabilities": ["planning", "research"],
                "enabled": True, "approved": True, "cost_micros": 0,
                "model": f"{name}-v1", "credential_env": f"SALIENCE_PROVIDER_{name.upper()}",
                "base_url": endpoint.url, "timeout_seconds": 2, **limits,
            } for name in ("demo", "other")
        },
        "defaults": {"planning": "demo", "research": "demo"},
        "overrides": {"research": ["other"]},
    }))
    policy.chmod(0o600)
    return resolve(policy, capability, None if provider == "demo" else provider)


def test_draft_records_selected_model_and_hashes_without_prompt_or_credentials(endpoint, tmp_path):
    project = Project(tmp_path / "project")
    route = _route(endpoint)
    result = project_planner.configured_draft(project, endpoint.brief, route)
    assert result["status"] == "initialized"
    assert result["brief_sha256"] == sha256(endpoint.brief.read_bytes()).hexdigest()
    assert result["route"] == route.pin
    evidence = result["invocation"]
    assert project.show()["planning"] == {
        "brief_sha256": result["brief_sha256"], "invocation": evidence, "route": route.pin,
    }
    assert evidence["model"] == "demo-v1"
    assert evidence["usage"] == {"input_tokens": 11, "output_tokens": 7}
    assert len(evidence["input_hash"]) == len(evidence["output_hash"]) == 64
    assert evidence["status"] == "succeeded"
    assert "private garden brief" not in json.dumps(result)
    assert "secret-demo" not in json.dumps(result)
    assert project.editable_plan(project.show()).narrative == endpoint.output["narrative"]
    with pytest.raises(ValueError, match="already initialized"):
        project_planner.configured_draft(project, endpoint.brief, route)
    assert len(endpoint.calls) == 1


def test_research_switches_selected_model_and_credential(endpoint):
    endpoint.output = {"summary": "Planting guide", "questions": ["Which soil?"]}
    for name in ("demo", "other"):
        route = _route(endpoint, "research", name)
        result = project_planner.configured_research(endpoint.brief, route)
        assert result["verified"] is False
        assert result["research"] == endpoint.output
        assert result["route"] == route.pin
        assert result["invocation"]["runtime_id"] == name
        path, auth, body = endpoint.calls[-1]
        assert path == "/v1/chat/completions"
        assert auth == f"Bearer secret-{name}"
        assert body["model"] == f"{name}-v1"
        assert "private garden brief" in body["messages"][0]["content"]
    assert len(endpoint.calls) == 2


@pytest.mark.parametrize("failure", ["model", "redirect", "duplicate", "size", "schema", "credential", "env", "timing"])
def test_unsafe_response_fails_closed_without_disclosing_content(endpoint, tmp_path, failure):
    if failure == "model":
        endpoint.model = "unexpected-private-model"
    elif failure == "redirect":
        endpoint.status = 307
    elif failure == "duplicate":
        endpoint.output = '{"brief_id":"bad",' + json.dumps(endpoint.output)[1:]
    elif failure == "size":
        endpoint.output = " " * 1048577 + json.dumps(endpoint.output)
    elif failure == "schema":
        endpoint.output["approval"] = "private output"
    elif failure == "env":
        endpoint.output["narrative"] = "echo SALIENCE_PROVIDER_DEMO"
    elif failure == "credential":
        endpoint.output["narrative"] = "echo secret-demo"
    else:
        endpoint.output["shots"][0]["end_ms"] = 100
    project = Project(tmp_path / "project")
    with pytest.raises(ValueError) as exc:
        project_planner.configured_draft(project, endpoint.brief, _route(endpoint))
    assert "private" not in str(exc.value)
    assert "secret-demo" not in str(exc.value)
    assert not project.root.exists()
    assert len(endpoint.calls) == 1


def test_research_refuses_authority_fields_and_oversized_input(endpoint):
    with pytest.raises(ValueError):
        project_planner.configured_research(endpoint.brief, _route(endpoint, "research", max_input_bytes=10))
    assert not endpoint.calls
    endpoint.output = {"summary": "Gardening", "questions": ["Why?"], "verified": True}
    with pytest.raises(ValueError):
        project_planner.configured_research(endpoint.brief, _route(endpoint, "research"))
    assert len(endpoint.calls) == 1


def test_research_normalizes_trailing_slash(endpoint):
    endpoint.url += "/"
    endpoint.output = {"summary": "Planting guide", "questions": ["Which soil?"]}
    project_planner.configured_research(endpoint.brief, _route(endpoint, "research"))
    assert endpoint.calls[0][0] == "/v1/chat/completions"


def test_research_rejects_prompt_expansion_past_route_limit(endpoint):
    limit = endpoint.brief.stat().st_size
    endpoint.output = {"summary": "Planting guide", "questions": ["Which soil?"]}
    with pytest.raises(ValueError):
        project_planner.configured_research(endpoint.brief, _route(endpoint, "research", max_input_bytes=limit))
    assert not endpoint.calls


@pytest.mark.parametrize("echo", ["secret-demo", "SALIENCE_PROVIDER_DEMO"])
def test_research_refuses_credential_echo(endpoint, echo):
    endpoint.output = {"summary": "Planting guide", "questions": [echo]}
    with pytest.raises(ValueError) as exc:
        project_planner.configured_research(endpoint.brief, _route(endpoint, "research"))
    assert echo not in str(exc.value)


def test_stalled_endpoint_times_out_without_retry_or_initialization(endpoint, tmp_path):
    endpoint.stall = Event()
    project = Project(tmp_path / "project")
    try:
        with pytest.raises(ValueError, match="timed out"):
            project_planner.configured_draft(project, endpoint.brief, _route(endpoint, timeout_seconds=1))
    finally:
        endpoint.stall.set()
    assert not project.root.exists()
    assert len(endpoint.calls) == 1


def test_model_rechecks_cost_at_dispatch(endpoint, tmp_path):
    from dataclasses import replace

    route = _route(endpoint)
    route = replace(route, config=route.config.model_copy(update={"cost_micros": 1}))
    with pytest.raises(ValueError, match="disabled"):
        project_planner.configured_draft(Project(tmp_path / "project"), endpoint.brief, route)
    assert not endpoint.calls
