from fastapi.testclient import TestClient

from salience.api.app import create_app
from salience.api.dependencies import InMemoryControlPlane


def admin_headers() -> dict[str, str]:
    return {
        "Authorization": "Bearer test-control-token",
        "X-Salience-Scopes": "control:read,control:write",
    }


def test_admin_can_create_workspace_and_content_program() -> None:
    app = create_app(
        control_token="test-control-token", control_plane=InMemoryControlPlane()
    )
    client = TestClient(app)

    workspace = client.post(
        "/v1/workspaces",
        headers=admin_headers(),
        json={"slug": "personal-finance", "display_name": "Personal Finance"},
    )
    assert workspace.status_code == 201
    program = client.post(
        f"/v1/workspaces/{workspace.json()['workspace_id']}/programs",
        headers=admin_headers(),
        json={
            "slug": "daily-brief",
            "name": "Daily Brief",
            "niche": "Personal finance",
        },
    )
    assert program.status_code == 201
    assert program.json()["workspace_id"] == workspace.json()["workspace_id"]


def test_control_plane_rejects_missing_token_or_scope() -> None:
    app = create_app(
        control_token="test-control-token", control_plane=InMemoryControlPlane()
    )
    client = TestClient(app)

    assert client.get("/health/live").status_code == 200
    body = {"slug": "bees", "display_name": "Bees"}
    assert client.post("/v1/workspaces", json=body).status_code == 401
    assert (
        client.post("/v1/workspaces", headers={"Authorization": "Bearer test-control-token"}, json=body).status_code
        == 403
    )
