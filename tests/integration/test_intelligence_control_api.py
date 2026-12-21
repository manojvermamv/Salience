import asyncio

from fastapi.testclient import TestClient

from salience.api.app import create_app
from salience.api.dependencies import InMemoryControlPlane


def _headers() -> dict[str, str]:
    return {
        "Authorization": "Bearer intelligence-token",
        "X-Salience-Scopes": "control:read,control:write",
    }


def test_admin_can_inspect_dry_run_research_and_brief_jobs() -> None:
    plane = InMemoryControlPlane()
    app = create_app(control_token="intelligence-token", control_plane=plane)
    client = TestClient(app)
    workspace = client.post(
        "/v1/workspaces",
        headers=_headers(),
        json={"slug": "urban-garden", "display_name": "Urban garden"},
    ).json()
    program = client.post(
        f"/v1/workspaces/{workspace['workspace_id']}/programs",
        headers=_headers(),
        json={"slug": "editorial", "name": "Editorial", "niche": "Urban gardening"},
    ).json()

    # Research and briefs start through the base; the base calls the control plane in-process.
    started = asyncio.run(
        plane.start_intelligence(
            workspace_id=workspace["workspace_id"],
            content_program_id=program["content_program_id"],
            niche="Urban gardening",
            dry_run=True,
            idempotency_key="urban-garden-2026-09-12",
        )
    )
    research = client.get(f"/v1/intelligence/runs/{started.job_id}", headers=_headers())
    assert research.status_code == 200
    assert research.json()["state"] == "succeeded"
    assert research.json()["trace_id"]

    brief = asyncio.run(
        plane.start_content_brief(
            opportunity_id="opportunity-123",
            content_program_id=program["content_program_id"],
            idempotency_key="selected-brief-2026-09-12",
            dry_run=True,
        )
    )
    inspected = client.get(f"/v1/intelligence/runs/{brief.job_id}", headers=_headers())
    assert inspected.status_code == 200
    assert inspected.json()["output"]["selected_opportunity_id"] == "opportunity-123"
