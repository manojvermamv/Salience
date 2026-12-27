import os
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from salience.workflows.persistence import CanonicalJobStore

from salience.api.app import create_app
from salience.base.contracts import Actor
from salience.base.panic import UnknownWorkspace
from salience.base.runtime import postgres_runtime
from salience.base.store_memory import InMemoryEvidence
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


@pytest.mark.asyncio
async def test_goal_for_a_program_outside_the_workspace_is_rejected(client: TestClient) -> None:
    jobs = CanonicalJobStore(DATABASE_URL)
    workspace = await jobs.create_workspace(slug=f"base-api-{uuid4().hex}", display_name="Base API")
    other = await jobs.create_workspace(slug=f"base-api-{uuid4().hex}", display_name="Other")
    foreign = await jobs.create_content_program(
        workspace_id=other.workspace_id, slug="loop", name="Loop", niche="n"
    )
    mine = await jobs.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="n"
    )
    body = {"workspace_id": workspace.workspace_id, "niche": "n"}
    for program_id in (str(uuid4()), foreign.content_program_id):
        response = client.post("/v1/base/goals", headers=OWNER, json={**body, "content_program_id": program_id})
        assert response.status_code == 422, response.text
        assert "workspace or program does not exist" in response.text
    ok = client.post("/v1/base/goals", headers=OWNER, json={**body, "content_program_id": mine.content_program_id})
    assert ok.status_code == 201, ok.text


def _notifications(workspace_id: str) -> list[tuple]:
    with psycopg.connect(DATABASE_URL) as connection:
        return connection.execute(
            "SELECT cycle_id, kind, summary FROM base_notifications WHERE workspace_id = %s AND kind = 'stopped_all'",
            (workspace_id,),
        ).fetchall()


@pytest.mark.asyncio
async def test_stop_all_status_and_restart_on_postgres(client: TestClient) -> None:
    jobs = CanonicalJobStore(DATABASE_URL)
    workspace = await jobs.create_workspace(slug=f"base-panic-{uuid4().hex}", display_name="Panic")
    program = await jobs.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="n"
    )
    wid = workspace.workspace_id
    body = {"workspace_id": wid, "content_program_id": program.content_program_id, "niche": "gardens"}
    goal = client.post("/v1/base/goals", headers=OWNER, json={**body, "mode": "approval"})
    assert goal.status_code == 201, goal.text
    goal_id = goal.json()["goal_id"]
    cycle = client.post(f"/v1/base/goals/{goal_id}/cycles", headers=OWNER).json()
    assert cycle["state"] == "held"
    status = client.get(f"/v1/base/status?workspace_id={wid}", headers=OWNER).json()
    assert status["counts"] == {"held": 1} and status["all_quiet"] is False
    assert [w["goal_niche"] for w in status["working"]] == ["gardens"]

    response = client.post("/v1/base/stop-all", headers=OWNER, json={"workspace_id": wid, "reason": "panic"})

    assert response.status_code == 200, response.text
    assert response.json()["stopped"] == {
        "goals_stopped": 1,
        "cycles_stopped": 1,
        "failures": [],
        "work": [
            {
                "what": "“gardens”", "state": "stopped", "may_cost_micros": 0, "address": None,
                "says": "“gardens” was stopped.",
            }
        ],
        "permissions_ended": "",
    }
    assert response.json()["status"]["all_quiet"] is True
    assert _notifications(wid) == [(None, "stopped_all", "Everything in this workspace was stopped by owner: panic.")]
    again = client.post("/v1/base/stop-all", headers=OWNER, json={"workspace_id": wid, "reason": "panic"})
    assert again.json()["stopped"] == {"goals_stopped": 0, "cycles_stopped": 0, "failures": [], "work": [], "permissions_ended": ""}
    assert len(_notifications(wid)) == 1
    assert client.post(f"/v1/base/goals/{goal_id}/cycles", headers=OWNER).status_code == 422

    restarted = client.post(f"/v1/base/goals/{goal_id}/start", headers=OWNER)
    assert restarted.status_code == 200 and restarted.json()["stopped"] is False
    assert client.post(f"/v1/base/goals/{goal_id}/cycles", headers=OWNER).status_code == 202
    assert client.post(f"/v1/base/goals/{uuid4()}/start", headers=OWNER).status_code == 404


@pytest.mark.asyncio
async def test_workspace_without_goals_is_refused_on_postgres(client: TestClient) -> None:
    jobs = CanonicalJobStore(DATABASE_URL)
    empty = await jobs.create_workspace(slug=f"base-empty-{uuid4().hex}", display_name="Empty")
    panic = client.app.state.base.panic
    for wrong in (empty.workspace_id, str(uuid4())):
        with pytest.raises(UnknownWorkspace):
            await panic.status(wrong)
        with pytest.raises(UnknownWorkspace):
            await panic.stop_all(wrong, Actor("owner"), "panic")
        response = client.post("/v1/base/stop-all", headers=OWNER, json={"workspace_id": wrong, "reason": "panic"})
        assert response.status_code == 404
        assert response.json()["detail"] == "This workspace has no goals. Check the workspace id."
        assert client.get(f"/v1/base/status?workspace_id={wrong}", headers=OWNER).status_code == 404


@pytest.mark.asyncio
async def test_one_off_run_on_postgres(client: TestClient) -> None:
    jobs = CanonicalJobStore(DATABASE_URL)
    workspace = await jobs.create_workspace(slug=f"base-run-{uuid4().hex}", display_name="Run")
    program = await jobs.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="n"
    )
    body = {"workspace_id": workspace.workspace_id, "content_program_id": program.content_program_id, "niche": "n"}
    response = client.post("/v1/base/runs", headers=OWNER, json={**body, "mode": "approval"})
    assert response.status_code == 202, response.text
    goal_id = response.json()["goal"]["goal_id"]
    assert response.json()["goal"]["spec"]["max_cycles"] == 1
    again = client.post(f"/v1/base/goals/{goal_id}/cycles", headers=OWNER)
    assert again.status_code == 422 and again.json()["detail"] == "This goal has made all that it was to make."
    goals = client.get(f"/v1/base/goals?workspace_id={workspace.workspace_id}", headers=OWNER).json()
    assert [g["goal_id"] for g in goals] == [goal_id]
    cycles = client.get(f"/v1/base/goals/{goal_id}/cycles", headers=OWNER).json()
    assert len(cycles) == 1 and "timeline" not in cycles[0] and "outputs" in cycles[0]
