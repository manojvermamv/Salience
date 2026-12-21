"""The fixture app starts stage work only through the base (/v1/base)."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from salience.api.app import create_app, create_configured_app
from salience.api.dependencies import InMemoryControlPlane

TOKEN = "fixture-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "X-Salience-Scopes": "control:read,control:write"}

# Routes that started research, briefs, creative runs, publications, schedules or agent runs
# outside the base, with no goal, gate, budget, timeline or stop.
REMOVED = {
    ("POST", "/v1/intelligence/runs"),
    ("POST", "/v1/intelligence/schedules"),
    ("POST", "/v1/intelligence/opportunities/{opportunity_id}/briefs"),
    ("POST", "/v1/creative/runs"),
    ("POST", "/v1/publications/requests"),
    ("POST", "/v1/publications/schedules"),
    ("POST", "/v1/agents/{agent_id}/runs"),
}

# Allowed exceptions mounted by default: reads, webhooks, a stop, setup and the smoke-check job.
KEPT = {
    ("POST", "/v1/creative/providers/{provider_id}/webhooks"),
    ("POST", "/v1/publishers/{provider_id}/webhooks"),
    ("POST", "/v1/publications/runs/{job_id}/cancel"),
    ("POST", "/v1/workspaces"),
    ("POST", "/v1/workspaces/{workspace_id}/programs"),
    ("POST", "/v1/jobs/dummy"),
    ("GET", "/v1/jobs/{job_id}"),
    ("GET", "/v1/jobs/{job_id}/inspection"),
    ("GET", "/v1/jobs/{job_id}/audit"),
    ("GET", "/v1/jobs/{job_id}/provenance"),
    ("GET", "/v1/jobs/{job_id}/costs"),
    ("GET", "/v1/jobs/{job_id}/trace"),
    ("GET", "/v1/agents"),
    ("GET", "/v1/agents/{agent_id}"),
    ("GET", "/v1/intelligence/runs/{job_id}"),
    ("GET", "/v1/intelligence/briefs/{brief_id}"),
    ("GET", "/v1/intelligence/briefs/{brief_id}/lineage"),
    ("GET", "/v1/creative/runs/{job_id}"),
    ("GET", "/v1/creative/runs/{job_id}/script"),
    ("GET", "/v1/creative/runs/{job_id}/asset"),
    ("GET", "/v1/creative/runs/{job_id}/package"),
    ("GET", "/v1/creative/packages/{ready_package_id}/lineage"),
    ("GET", "/v1/publications/runs/{job_id}"),
}

# The way in that replaces the removed routes.
BASE_ENTRY = {
    ("POST", "/v1/base/goals"),
    ("POST", "/v1/base/runs"),
    ("POST", "/v1/base/goals/{goal_id}/cycles"),
}


def _route_pairs(app: FastAPI) -> set[tuple[str, str]]:
    # FastAPI 0.141 mounts included routers lazily, so read the mounted routes from the schema;
    # the HTTP check below also catches a route left out of the schema.
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }


def _concrete(path: str) -> str:
    for name in ("opportunity_id", "agent_id"):
        path = path.replace("{" + name + "}", "00000000-0000-4000-8000-000000000000")
    return path


@pytest.fixture(params=["create_app", "configured"])
def fixture_app(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    if request.param == "create_app":
        return create_app(control_token=TOKEN, control_plane=InMemoryControlPlane())
    # Building the configured fixture app opens no connection; nothing here starts its lifespan.
    monkeypatch.setenv("SALIENCE_DEPLOYMENT_MODE", "fixture")
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://unused:unused@127.0.0.1:9/unused")
    monkeypatch.setenv("TEMPORAL_TARGET", "127.0.0.1:9")
    monkeypatch.setenv("BASE_RUNNER_ENABLED", "false")
    monkeypatch.setenv("SALIENCE_PARALLEL_AGENT_TEAMS_ENABLED", "false")
    monkeypatch.setenv("V4_LEGACY_DISPATCH_ENABLED", "false")
    for name in ("SALIENCE_PROJECT_REGISTRY", "SALIENCE_PROJECT_ROOT", "BASE_NOTIFY_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    return create_configured_app()


def test_fixture_app_has_no_direct_stage_writes(fixture_app: FastAPI) -> None:
    assert _route_pairs(fixture_app) & REMOVED == set()
    client = TestClient(fixture_app)
    for method, path in sorted(REMOVED):
        response = client.request(method, _concrete(path), headers=HEADERS, json={})
        assert response.status_code in {404, 405}, (method, path, response.status_code)


def test_fixture_app_keeps_allowed_routes(fixture_app: FastAPI) -> None:
    pairs = _route_pairs(fixture_app)
    assert KEPT - pairs == set()
    assert BASE_ENTRY - pairs == set()
