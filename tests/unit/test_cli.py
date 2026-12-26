import json

import pytest

from salience import cli


class Response:
    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict[str, str]:
        return {"job_id": "job-1", "state": "queued"}


def test_cli_uses_the_control_api_schema(monkeypatch, capsys) -> None:
    captured: dict[str, object] = {}

    def request(method, url, **kwargs):
        captured["method"] = method
        captured["url"] = url
        captured.update(kwargs)
        return Response()

    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "test-token")
    monkeypatch.setattr(cli.httpx, "request", request)

    cli.main(["jobs", "start-dummy", "--idempotency-key", "job-key"])

    assert captured["method"] == "POST"
    assert captured["url"] == "http://127.0.0.1:8000/v1/jobs/dummy"
    assert captured["json"] == {"dry_run": True, "idempotency_key": "job-key"}
    assert json.loads(capsys.readouterr().out)["job_id"] == "job-1"


def test_intelligence_resume_brief_uses_completed_job_and_only_gets(monkeypatch, capsys):
    calls = []
    responses = {
        "/v1/intelligence/runs/job": {
            "state": "succeeded", "output": {"state": "completed", "content_brief_id": "brief"},
        },
        "/v1/intelligence/briefs/brief": {"brief_id": "brief"},
        "/v1/intelligence/briefs/brief/lineage": {"claim_ids": []},
    }

    def request(*, method, path):
        calls.append((method, path))
        return responses[path]

    monkeypatch.setattr(cli, "_request", request)
    cli.main(["intelligence", "resume-brief", "job"])
    assert calls == [("GET", path) for path in responses]
    assert json.loads(capsys.readouterr().out) == {
        "content_brief_id": "brief",
        "brief": {"brief_id": "brief"},
        "lineage": {"claim_ids": []},
    }


@pytest.mark.parametrize(("run", "message"), [
    ({"state": "running", "output": {}}, "current state: running"),
    ({"state": "succeeded", "output": {"brief_id": "wrong-key"}}, "output.content_brief_id"),
])
def test_intelligence_resume_brief_stops_without_a_canonical_id(monkeypatch, capsys, run, message):
    calls = []

    def request(*, method, path):
        calls.append((method, path))
        return run

    monkeypatch.setattr(cli, "_request", request)
    with pytest.raises(SystemExit) as exc:
        cli.main(["intelligence", "resume-brief", "job"])
    assert exc.value.code == 2
    assert message in capsys.readouterr().err
    assert calls == [("GET", "/v1/intelligence/runs/job")]


@pytest.mark.parametrize("command", [
    ["intelligence", "start"],
    ["intelligence", "schedule"],
    ["intelligence", "brief"],
    ["creative", "start"],
    ["publication", "start"],
    ["publication", "schedule"],
    ["agents", "run"],
])
def test_cli_has_no_command_that_starts_stage_work_outside_the_base(monkeypatch, capsys, command):
    def request(*args, **kwargs):
        raise AssertionError("a removed command reached the control API")

    monkeypatch.setattr(cli.httpx, "request", request)
    with pytest.raises(SystemExit) as exc:
        cli.main(command)
    assert exc.value.code == 2
    assert "invalid choice" in capsys.readouterr().err
