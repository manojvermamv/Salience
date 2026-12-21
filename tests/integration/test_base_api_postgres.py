import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from salience.api.app import create_app
from salience.base.runtime import postgres_runtime
from salience.base.store import InMemoryEvidence
from support.base_fakes import FakePipeline

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
OWNER = {"Authorization": "Bearer t"}


@pytest.fixture
def client() -> TestClient:
    runtime = postgres_runtime(FakePipeline(InMemoryEvidence()), DATABASE_URL)
    return TestClient(create_app(control_token="t", base_runtime=runtime))


def test_malformed_and_unknown_ids_are_not_found(client: TestClient) -> None:
    assert client.get("/v1/base/cycles/not-a-uuid", headers=OWNER).status_code == 404
    assert client.get(f"/v1/base/cycles/{uuid4()}", headers=OWNER).status_code == 404
    assert client.get(f"/v1/base/approvals/{uuid4()}", headers=OWNER).status_code == 404
    assert client.get("/v1/base/approvals/not-a-uuid", headers=OWNER).status_code == 404
    assert client.get("/v1/base/goals/not-a-uuid", headers=OWNER).status_code == 404
    assert client.post("/v1/base/goals/not-a-uuid/cycles", headers=OWNER).status_code == 404


def test_goal_for_a_missing_workspace_is_rejected(client: TestClient) -> None:
    body = {"workspace_id": str(uuid4()), "content_program_id": str(uuid4()), "niche": "n"}
    response = client.post("/v1/base/goals", headers=OWNER, json=body)
    assert response.status_code == 422
    assert "workspace or program does not exist" in response.text
    malformed = client.post("/v1/base/goals", headers=OWNER, json={**body, "workspace_id": "abc"})
    assert malformed.status_code == 422
