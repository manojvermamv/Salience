import pytest
from fastapi.testclient import TestClient

from salience.api.app import create_app
from salience.base.runtime import in_memory_runtime
from salience.base.store import InMemoryEvidence
from support.base_fakes import FakePipeline

OWNER = {"Authorization": "Bearer t"}
PUBLISH = {"publisher_account_id": "acct", "budget_id": "pub-budget"}


def spec(**kwargs) -> dict:
    return {"workspace_id": "w", "content_program_id": "p", "niche": "n", **kwargs}


@pytest.fixture
def client() -> TestClient:
    evidence = InMemoryEvidence()
    evidence.add("w", "p", "a supported claim", supporting=1)
    pipeline = FakePipeline(evidence)
    pipeline.register("w", "p", "n")
    runtime = in_memory_runtime(pipeline, evidence=evidence)
    return TestClient(create_app(control_token="t", base_runtime=runtime))


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def make_goal(client: TestClient, **kwargs) -> str:
    response = client.post("/v1/base/goals", headers=OWNER, json=spec(**kwargs))
    assert response.status_code == 201, response.text
    return response.json()["goal_id"]


def start_cycle(client: TestClient, goal_id: str) -> dict:
    response = client.post(f"/v1/base/goals/{goal_id}/cycles", headers=OWNER)
    assert response.status_code == 202, response.text
    return response.json()


def decide(client: TestClient, approval_id: str, headers: dict = OWNER, digest: str | None = None):
    approval = client.get(f"/v1/base/approvals/{approval_id}", headers=headers).json()
    return client.post(
        f"/v1/base/approvals/{approval_id}/decision",
        headers=headers,
        json={"action": "approve", "reason": "Looks right", "subject_sha256": digest or approval["subject_sha256"]},
    )


def waiting_approval(client: TestClient) -> tuple[dict, str]:
    goal_id = make_goal(client, mode="approval", publish=PUBLISH)
    cycle = start_cycle(client, goal_id)
    assert cycle["state"] == "waiting"
    return cycle, cycle["pending_approval_id"]


def test_create_goal_defaults_to_draft(client: TestClient) -> None:
    response = client.post("/v1/base/goals", headers=OWNER, json=spec())
    assert response.status_code == 201
    body = response.json()
    assert body["spec"]["mode"] == "draft"
    assert body["stopped"] is False
    assert client.get(f"/v1/base/goals/{body['goal_id']}", headers=OWNER).json() == body


def test_approval_goal_walks_every_gate_to_completed(client: TestClient) -> None:
    goal_id = make_goal(
        client, mode="approval", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id="b"
    )
    cycle = start_cycle(client, goal_id)
    gates = []
    while cycle["state"] == "waiting":
        approval = client.get(f"/v1/base/approvals/{cycle['pending_approval_id']}", headers=OWNER).json()
        gates.append(approval["gate"])
        response = decide(client, approval["approval_id"])
        assert response.status_code == 200, response.text
        cycle = client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()
    assert gates == ["evidence", "create", "publish"]
    assert cycle["state"] == "completed"
    assert len(cycle["timeline"]) >= 7
    assert all({"at", "kind", "summary"} <= set(entry) for entry in cycle["timeline"])


def test_autonomous_cycle_completes_in_the_start_response(client: TestClient) -> None:
    goal_id = make_goal(
        client, mode="autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id="b"
    )
    assert start_cycle(client, goal_id)["state"] == "completed"


def test_stale_digest_is_a_conflict(client: TestClient) -> None:
    _, approval_id = waiting_approval(client)
    response = decide(client, approval_id, digest="0" * 64)
    assert response.status_code == 409
    assert client.get(f"/v1/base/approvals/{approval_id}", headers=OWNER).json()["status"] == "pending"


def test_deciding_twice_is_a_conflict(client: TestClient) -> None:
    _, approval_id = waiting_approval(client)
    approval = client.get(f"/v1/base/approvals/{approval_id}", headers=OWNER).json()
    assert decide(client, approval_id).status_code == 200
    again = decide(client, approval_id, digest=approval["subject_sha256"])
    assert again.status_code == 409


def test_unknown_token_is_unauthorised(client: TestClient) -> None:
    assert client.get("/v1/base/approvals", headers=bearer("nope")).status_code == 401
    assert client.get("/v1/base/approvals").status_code == 401


def test_reviewer_can_decide_but_not_administer(client: TestClient) -> None:
    created = client.post("/v1/base/reviewers", headers=OWNER, json={"name": "robin"})
    assert created.status_code == 201
    token = created.json()["token"]
    assert created.json()["name"] == "robin"
    reviewer = bearer(token)
    goal_id = make_goal(client, mode="approval", publish=PUBLISH)
    cycle = start_cycle(client, goal_id)

    assert client.post("/v1/base/goals", headers=reviewer, json=spec()).status_code == 403
    assert client.post(f"/v1/base/goals/{goal_id}/mode", headers=reviewer, json={"mode": "draft"}).status_code == 403
    assert client.post(f"/v1/base/goals/{goal_id}/stop", headers=reviewer).status_code == 403
    assert client.post("/v1/base/reviewers", headers=reviewer, json={"name": "x"}).status_code == 403
    assert client.get("/v1/base/notifications", headers=reviewer).status_code == 403
    assert client.get(f"/v1/base/goals/{goal_id}", headers=reviewer).status_code == 200

    response = decide(client, cycle["pending_approval_id"], headers=reviewer)
    assert response.status_code == 200
    assert response.json()["decided_by"] == "reviewer:robin"


def test_duplicate_reviewer_name_is_a_conflict(client: TestClient) -> None:
    assert client.post("/v1/base/reviewers", headers=OWNER, json={"name": "robin"}).status_code == 201
    assert client.post("/v1/base/reviewers", headers=OWNER, json={"name": "robin"}).status_code == 409


def test_overrides_may_only_tighten(client: TestClient) -> None:
    response = client.post("/v1/base/goals", headers=OWNER, json=spec(overrides={"create": "auto"}))
    assert response.status_code == 422


def test_mode_and_stop_update_the_goal(client: TestClient) -> None:
    goal_id = make_goal(client)
    response = client.post(
        f"/v1/base/goals/{goal_id}/mode", headers=OWNER, json={"mode": "approval", "overrides": {"publish": "person"}}
    )
    assert response.status_code == 200
    assert response.json()["spec"]["mode"] == "approval"
    assert client.post(f"/v1/base/goals/{goal_id}/mode", headers=OWNER, json={"mode": "bogus"}).status_code == 422
    stopped = client.post(f"/v1/base/goals/{goal_id}/stop", headers=OWNER)
    assert stopped.status_code == 200 and stopped.json()["stopped"] is True


def test_resume_and_end_return_the_cycle(client: TestClient) -> None:
    cycle, _ = waiting_approval(client)
    ended = client.post(f"/v1/base/cycles/{cycle['cycle_id']}/end", headers=OWNER)
    assert ended.status_code == 200 and ended.json()["state"] == "stopped"
    assert client.post(f"/v1/base/cycles/{cycle['cycle_id']}/resume", headers=OWNER).status_code == 422


def test_approval_list_filters_by_status(client: TestClient) -> None:
    _, approval_id = waiting_approval(client)
    pending = client.get("/v1/base/approvals?status=pending", headers=OWNER).json()
    assert [a["approval_id"] for a in pending] == [approval_id]
    assert client.get("/v1/base/approvals?status=approved", headers=OWNER).json() == []
    assert client.get("/v1/base/approvals?status=bogus", headers=OWNER).status_code == 422


def test_notifications_are_listed_for_the_owner(client: TestClient) -> None:
    waiting_approval(client)
    response = client.get("/v1/base/notifications", headers=OWNER)
    assert response.status_code == 200
    assert isinstance(response.json(), list)


def test_unknown_ids_are_not_found(client: TestClient) -> None:
    assert client.get("/v1/base/cycles/nope", headers=OWNER).status_code == 404
    assert client.get("/v1/base/goals/nope", headers=OWNER).status_code == 404
    assert client.get("/v1/base/approvals/nope", headers=OWNER).status_code == 404
    assert client.post("/v1/base/goals/nope/cycles", headers=OWNER).status_code == 404


def test_existing_routes_still_work(client: TestClient) -> None:
    assert client.get("/health/live").status_code == 200


def test_default_app_has_a_lazy_in_memory_runtime() -> None:
    client = TestClient(create_app(control_token="t"))
    assert client.get("/v1/base/approvals", headers=OWNER).json() == []
