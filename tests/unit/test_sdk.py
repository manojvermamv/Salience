import pytest

from salience.sdk.client import SalienceClient


class Response:
    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict[str, str]:
        return {"agent_id": "research_agent", "status": "succeeded"}


def test_client_describes_research_agent(monkeypatch) -> None:
    requests: list[tuple[str, str, dict[str, object] | None]] = []

    def request(method, url, **kwargs):
        requests.append((method, url, kwargs.get("json")))
        return Response()

    monkeypatch.setattr("salience.sdk.client.httpx.request", request)
    client = SalienceClient("https://api.example", "token")

    assert client.agents.describe("research_agent").agent_id == "research_agent"
    assert requests == [("GET", "https://api.example/v1/agents/research_agent", None)]


def test_client_inspects_provider_neutral_creative_runs(monkeypatch) -> None:
    requests: list[tuple[str, str, dict[str, object] | None]] = []

    class CreativeResponse:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, object]:
            return {
                "job_id": "creative-job-1",
                "state": "running",
                "dry_run": True,
                "trace_id": "trace-1",
                "output": {"brief_id": "brief-1"},
            }

    def request(method, url, **kwargs):
        requests.append((method, url, kwargs.get("json")))
        return CreativeResponse()

    monkeypatch.setattr("salience.sdk.client.httpx.request", request)
    client = SalienceClient("https://api.example", "token")

    inspected = client.creative.inspect("creative-job-1")

    assert inspected.job_id == "creative-job-1"
    assert inspected.trace_id == "trace-1"
    assert requests == [("GET", "https://api.example/v1/creative/runs/creative-job-1", None)]


def test_client_inspects_governed_publication_through_http(monkeypatch) -> None:
    requests: list[tuple[str, str, dict[str, object] | None]] = []

    class PublicationResponse:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, object]:
            return {
                "job_id": "publication-job-1",
                "state": "running",
                "dry_run": False,
                "trace_id": "trace-1",
                "output": {"publication_request_id": "request-1"},
            }

    def request(method, url, **kwargs):
        requests.append((method, url, kwargs.get("json")))
        return PublicationResponse()

    monkeypatch.setattr("salience.sdk.client.httpx.request", request)
    client = SalienceClient("https://api.example", "token")

    inspected = client.publication.inspect("publication-job-1")

    assert inspected.job_id == "publication-job-1"
    assert inspected.trace_id == "trace-1"
    assert requests == [
        ("GET", "https://api.example/v1/publications/runs/publication-job-1", None)
    ]


def test_sdk_preserves_fixture_cutover_keys_and_shared_http_contract(monkeypatch) -> None:
    requests = []

    def request(method, url, **kwargs):
        requests.append((method, url, kwargs.get("json")))
        return Response()

    monkeypatch.setattr("salience.sdk.client.httpx.request", request)
    client = SalienceClient("https://api.example", "token")
    command = {"legacy_schedule_id": "legacy-1", "expected_revision": 2,
               "first_v4_slot": "2030-01-01T00:00:00+00:00", "idempotency_key": "prepare"}
    client.cycles.prepare_schedule_cutover("goal-1", command)
    client.cycles.inspect_schedule_cutover("goal-1")
    client.cycles.activate_schedule_cutover("goal-1", idempotency_key="activate")
    client.cycles.poll_schedule_cutover("goal-1", expected_revision=2, idempotency_key="poll")
    client.cycles.rollback_schedule_cutover("goal-1", idempotency_key="rollback")
    assert requests == [
        ("POST", "https://api.example/v1/v4/goals/goal-1/schedule-cutover", command),
        ("GET", "https://api.example/v1/v4/goals/goal-1/schedule-cutover", None),
        ("POST", "https://api.example/v1/v4/goals/goal-1/schedule-cutover/activate", {"idempotency_key": "activate"}),
        ("POST", "https://api.example/v1/v4/goals/goal-1/schedule-cutover/poll", {"expected_revision": 2, "idempotency_key": "poll"}),
        ("POST", "https://api.example/v1/v4/goals/goal-1/schedule-cutover/rollback", {"idempotency_key": "rollback"}),
    ]


@pytest.mark.parametrize(("area", "method"), [
    ("intelligence", "start"),
    ("intelligence", "schedule"),
    ("intelligence", "start_brief"),
    ("creative", "start"),
    ("publication", "start"),
    ("publication", "schedule"),
    ("agents", "run"),
])
def test_sdk_has_no_method_that_starts_stage_work_outside_the_base(area, method) -> None:
    client = SalienceClient("https://api.example", "token")
    assert not hasattr(getattr(client, area), method)
