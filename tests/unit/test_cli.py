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


def test_cli_uses_signed_fixture_cutover_contract(monkeypatch, capsys) -> None:
    captured = []

    def request(method, url, **kwargs):
        captured.append((method, url, kwargs.get("json"), kwargs["headers"]))
        return Response()

    monkeypatch.setenv("SALIENCE_CONTROL_JWT", "signed-fixture")
    monkeypatch.setattr(cli.httpx, "request", request)
    cli.main(["cycles", "cutover-prepare", "--goal-id", "goal-1", "--legacy-schedule-id", "legacy-1",
              "--expected-revision", "2", "--first-v4-slot", "2030-01-01T00:00:00+00:00", "--idempotency-key", "prepare"])
    cli.main(["cycles", "cutover-inspect", "--goal-id", "goal-1"])
    cli.main(["cycles", "cutover-activate", "--goal-id", "goal-1", "--idempotency-key", "activate"])
    cli.main(["cycles", "cutover-poll", "--goal-id", "goal-1", "--expected-revision", "2", "--idempotency-key", "poll"])
    cli.main(["cycles", "cutover-rollback", "--goal-id", "goal-1", "--idempotency-key", "rollback"])
    assert [entry[:3] for entry in captured] == [
        ("POST", "http://127.0.0.1:8000/v1/v4/goals/goal-1/schedule-cutover",
         {"legacy_schedule_id": "legacy-1", "expected_revision": 2, "first_v4_slot": "2030-01-01T00:00:00+00:00", "idempotency_key": "prepare"}),
        ("GET", "http://127.0.0.1:8000/v1/v4/goals/goal-1/schedule-cutover", None),
        ("POST", "http://127.0.0.1:8000/v1/v4/goals/goal-1/schedule-cutover/activate", {"idempotency_key": "activate"}),
        ("POST", "http://127.0.0.1:8000/v1/v4/goals/goal-1/schedule-cutover/poll", {"expected_revision": 2, "idempotency_key": "poll"}),
        ("POST", "http://127.0.0.1:8000/v1/v4/goals/goal-1/schedule-cutover/rollback", {"idempotency_key": "rollback"}),
    ]
    assert all(entry[3]["Authorization"] == "Bearer signed-fixture" for entry in captured)
    capsys.readouterr()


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


def test_control_requests_share_connection_settings_and_keep_separate_credentials(monkeypatch):
    calls = []

    def capture(method, url, **kwargs):
        calls.append((url, kwargs["timeout"], kwargs["headers"]["Authorization"]))
        return Response()

    monkeypatch.setenv("SALIENCE_CONTROL_URL", "https://example.invalid/prefix/")
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "legacy")
    monkeypatch.setenv("SALIENCE_CONTROL_JWT", "jwt")
    monkeypatch.setattr(cli, "CONTROL_TIMEOUT_SECONDS", 23)
    monkeypatch.setattr(cli.httpx, "request", capture)
    monkeypatch.setattr(cli.httpx, "stream", capture)
    cli._request(method="GET", path="/v1/jobs")
    cli._v4_request(method="GET", path="/v1/v4/goals")
    cli._v4_response(method="GET", path="/v1/v4/events")
    assert calls == [
        ("https://example.invalid/prefix/v1/jobs", 23, "Bearer legacy"),
        ("https://example.invalid/prefix/v1/v4/goals", 23, "Bearer jwt"),
        ("https://example.invalid/prefix/v1/v4/events", 23, "Bearer jwt"),
    ]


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
