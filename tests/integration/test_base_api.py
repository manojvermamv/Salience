from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from salience.api.app import create_app
from salience.base.runtime import in_memory_runtime
from salience.base.store_memory import InMemoryEvidence
from support.base_fakes import FakePipeline

OWNER = {"Authorization": "Bearer t"}
WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"
BUDGET = "00000000-0000-4000-8000-000000000003"
PUBLISH = {"publisher_account_id": "00000000-0000-4000-8000-000000000004", "budget_id": "00000000-0000-4000-8000-000000000005"}


def spec(**kwargs) -> dict:
    return {"workspace_id": WS, "content_program_id": PROG, "niche": "n", **kwargs}


@pytest.fixture
def client() -> TestClient:
    evidence = InMemoryEvidence()
    pipeline = FakePipeline(evidence)
    # An ordinary topic: every research run proposes this claim again.
    pipeline.stable_claims.add(evidence.add(WS, PROG, "a supported claim", supporting=1))
    pipeline.register(WS, PROG, "n")
    runtime = in_memory_runtime(pipeline, evidence=evidence, goal_budgets={BUDGET: 10_000_000})
    # The app reads runs from the same pipeline the base drives, as a configured app does.
    return TestClient(create_app(control_token="t", control_plane=pipeline, base_runtime=runtime))


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def make_goal(client: TestClient, **kwargs) -> str:
    response = client.post("/v1/base/goals", headers=OWNER, json=spec(**kwargs))
    assert response.status_code == 201, response.text
    goal_id = response.json()["goal_id"]
    if kwargs.get("max_cycle_spend_micros") and kwargs.get("mode") != "approval":
        until = (datetime.now(UTC) + timedelta(days=1)).isoformat()  # nobody is asked here, so its owner allowed it
        allowed = {"gate": "create", "most_micros": 10_000_000, "uses": 9, "until": until}
        given = client.post(f"/v1/base/goals/{goal_id}/permissions", headers=OWNER, json=allowed)
        assert given.status_code == 201, given.text
    return goal_id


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
        client, mode="approval", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET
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
        client, mode="autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET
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


def test_a_reviewer_who_was_removed_is_out_at_once(client: TestClient) -> None:
    token = client.post("/v1/base/reviewers", headers=OWNER, json={"name": "robin"}).json()["token"]
    client.post("/v1/base/reviewers", headers=OWNER, json={"name": "ann", "may_spend": True})
    listed = client.get("/v1/base/reviewers", headers=OWNER).json()
    assert [(one["name"], one["may_spend"], one["may_publish"]) for one in listed] == [
        ("robin", False, False), ("ann", True, False),
    ]
    assert "token" not in listed[0]
    cycle, approval_id = waiting_approval(client)
    assert decide(client, approval_id, headers=bearer(token)).status_code == 200
    assert client.post("/v1/base/reviewers/remove", headers=bearer(token), json={"name": "ann"}).status_code == 403
    assert client.get("/v1/base/reviewers", headers=bearer(token)).status_code == 403
    left = client.post("/v1/base/reviewers/remove", headers=OWNER, json={"name": "robin"})
    assert [one["name"] for one in left.json()] == ["ann"]
    assert client.get("/v1/base/approvals", headers=bearer(token)).status_code == 401
    # What they decided stays.
    decided = client.get(f"/v1/base/approvals/{approval_id}", headers=OWNER).json()
    assert (decided["status"], decided["decided_by"]) == ("approved", "reviewer:robin")
    again = client.post("/v1/base/reviewers/remove", headers=OWNER, json={"name": "robin"})
    assert (again.status_code, again.json()["detail"]) == (404, "There is no reviewer by that name.")


def test_a_reviewer_needs_the_right_to_let_money_be_spent(client: TestClient) -> None:
    tokens = {
        name: client.post("/v1/base/reviewers", headers=OWNER, json={"name": name, "may_spend": may}).json()["token"]
        for name, may in (("robin", False), ("ann", True))
    }
    goal_id = make_goal(client, mode="approval", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    cycle = start_cycle(client, goal_id)
    assert decide(client, cycle["pending_approval_id"], headers=bearer(tokens["robin"])).status_code == 200
    asked = client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()["pending_approval_id"]
    refused = decide(client, asked, headers=bearer(tokens["robin"]))
    assert refused.status_code == 403 and "not invited to allow what costs money" in refused.json()["detail"]
    assert decide(client, asked, headers=bearer(tokens["ann"])).status_code == 200


def test_stopping_a_goal_goes_on_when_one_cycle_cannot_be_ended() -> None:
    client, pipeline, runtime = pipeline_client()
    goal_id = make_goal(client, mode="draft")
    pipeline.start_errors = {"start_creative": ValueError("the renderer is offline")}
    held = [start_cycle(client, goal_id)["cycle_id"] for _ in range(3)]
    end = runtime.orchestrator.end

    async def breaks_once(cycle_id: str, *args, **kwargs):
        if cycle_id == held[0]:
            raise RuntimeError("secret words of the system")
        return await end(cycle_id, *args, **kwargs)

    def states() -> list[str]:
        return [client.get(f"/v1/base/cycles/{one}", headers=OWNER).json()["state"] for one in held]

    assert states() == ["held"] * 3
    runtime.orchestrator.end = breaks_once
    answer = client.post(f"/v1/base/goals/{goal_id}/stop", headers=OWNER)
    assert answer.status_code == 200 and answer.json()["stopped"] is True
    assert answer.json()["failures"] == [
        "One of its videos could not be ended: there was an error inside this system. Stop the goal again to try once more."
    ]
    assert states() == ["held", "stopped", "stopped"]
    runtime.orchestrator.end = end
    assert client.post(f"/v1/base/goals/{goal_id}/stop", headers=OWNER).json()["failures"] == []
    assert states() == ["stopped"] * 3


def test_duplicate_reviewer_name_is_a_conflict(client: TestClient) -> None:
    assert client.post("/v1/base/reviewers", headers=OWNER, json={"name": "robin"}).status_code == 201
    assert client.post("/v1/base/reviewers", headers=OWNER, json={"name": "robin"}).status_code == 409


@pytest.mark.parametrize(
    "bad",
    [
        {"workspace_id": "abc"},
        {"content_program_id": "p"},
        {"max_cycle_spend_micros": 1, "creative_budget_id": "b"},
        {"publish": {"publisher_account_id": "acct", "budget_id": BUDGET}},
        {"publish": {"publisher_account_id": BUDGET, "budget_id": "pub-budget"}},
    ],
)
def test_goal_ids_must_be_uuids(client: TestClient, bad: dict) -> None:
    assert client.post("/v1/base/goals", headers=OWNER, json=spec(**bad)).status_code == 422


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


def pipeline_client(goal_budgets: dict[str, int] | None = None) -> tuple[TestClient, FakePipeline, object]:
    evidence = InMemoryEvidence()
    pipeline = FakePipeline(evidence)
    # An ordinary topic: every research run proposes this claim again.
    pipeline.stable_claims.add(evidence.add(WS, PROG, "a supported claim", supporting=1))
    pipeline.register(WS, PROG, "n")
    runtime = in_memory_runtime(pipeline, evidence=evidence, goal_budgets=goal_budgets)
    return TestClient(create_app(control_token="t", base_runtime=runtime)), pipeline, runtime


def test_saved_decision_is_not_reported_as_an_error() -> None:
    client, pipeline, _ = pipeline_client()
    _, approval_id = waiting_approval(client)
    pipeline.start_errors = {"issue_checked_brief": RuntimeError("control plane down")}
    response = decide(client, approval_id)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"
    assert client.get(f"/v1/base/approvals/{approval_id}", headers=OWNER).json()["status"] == "approved"


def test_started_cycle_is_returned_even_when_advancing_fails() -> None:
    client, pipeline, _ = pipeline_client()
    goal_id = make_goal(client, mode="autonomous", publish=PUBLISH)
    pipeline.start_errors = {"start_intelligence": RuntimeError("control plane down")}
    response = client.post(f"/v1/base/goals/{goal_id}/cycles", headers=OWNER)
    assert response.status_code == 202, response.text
    assert (response.json()["state"], response.json()["stage"]) == ("running", "research")


def test_stop_advances_only_that_goals_cycles() -> None:
    client, _, runtime = pipeline_client()
    cycle, _ = waiting_approval(client)
    other, _ = waiting_approval(client)

    async def no_global_tick() -> int:
        raise AssertionError("stop must not tick every cycle")

    runtime.orchestrator.tick = no_global_tick
    response = client.post(f"/v1/base/goals/{cycle['goal_id']}/stop", headers=OWNER)
    assert response.status_code == 200, response.text
    assert client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()["state"] == "stopped"
    assert client.get(f"/v1/base/cycles/{other['cycle_id']}", headers=OWNER).json()["state"] == "waiting"


STOPS = {
    "end": lambda client, cycle: client.post(f"/v1/base/cycles/{cycle['cycle_id']}/end", headers=OWNER),
    "stop-goal": lambda client, cycle: client.post(f"/v1/base/goals/{cycle['goal_id']}/stop", headers=OWNER),
    "stop-all": lambda client, cycle: client.post("/v1/base/stop-all", headers=OWNER, json=STOP_ALL),
}


@pytest.mark.parametrize("way", STOPS)
@pytest.mark.parametrize(
    ("stage", "cancel", "word", "doing"),
    [
        ("research", "cancel_intelligence", "research", "Researching"),
        ("creative", "cancel_creative", "creative", "Making the video"),
        ("publication", "cancel_publication", "publishing", "Publishing"),
    ],
    ids=["research", "creative", "publication"],
)
def test_stopping_again_asks_again_when_the_request_failed(
    way: str, stage: str, cancel: str, word: str, doing: str
) -> None:
    client, pipeline, _ = pipeline_client({BUDGET: 10_000_000})
    pipeline.stall = {stage}
    pipeline.slow_cancel = True
    goal_id = make_goal(
        client, mode="autonomous", publish=PUBLISH, max_cycle_spend_micros=1_000, creative_budget_id=BUDGET
    )
    cycle = start_cycle(client, goal_id)
    assert (cycle["state"], cycle["stage"]) == ("running", stage)
    working = getattr(pipeline, cancel)

    async def unreachable(job_id: str) -> None:
        raise RuntimeError("temporal is down")

    def stop() -> None:
        response = STOPS[way](client, cycle)
        assert response.status_code == 200, response.text

    def lines() -> list[str]:
        timeline = client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()["timeline"]
        return [entry["summary"] for entry in timeline if entry["kind"] in ("stop_requested", "stop_failed")]

    def doing_now() -> list[str]:
        status = client.get(f"/v1/base/status?workspace_id={WS}", headers=OWNER).json()
        return [entry["sentence"] for entry in status["working"]]

    failed = f"The {word} step could not be asked to stop; it may still be running."
    asked = f"The {word} step was asked to stop."
    setattr(pipeline, cancel, unreachable)
    stop()
    assert (lines(), doing_now()) == ([failed], [f"{doing}; asking it to stop failed just now."])
    stop()
    assert lines() == [failed, failed]
    setattr(pipeline, cancel, working)
    stop()
    assert (lines(), doing_now()) == ([failed, failed, asked], [f"{doing}; asked to stop just now."])
    stop()
    assert lines() == [failed, failed, asked]
    assert [method for method, _ in pipeline.calls].count(cancel) == 1


def test_stop_goal_ends_its_held_cycles_and_closes_their_budgets() -> None:
    evidence = InMemoryEvidence()
    evidence.add(WS, PROG, "a supported claim", supporting=1)
    pipeline = FakePipeline(evidence)
    pipeline.register(WS, PROG, "n")
    runtime = in_memory_runtime(pipeline, evidence=evidence, goal_budgets={BUDGET: 10_000_000})
    client = TestClient(create_app(control_token="t", base_runtime=runtime))
    goal_id = make_goal(client, mode="draft", max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET)
    pipeline.creative_state = "denied"
    held = start_cycle(client, goal_id)
    assert (held["state"], held["stage"]) == ("held", "creative")

    response = client.post(f"/v1/base/goals/{goal_id}/stop", headers=OWNER)

    assert response.status_code == 200, response.text
    cycle = client.get(f"/v1/base/cycles/{held['cycle_id']}", headers=OWNER).json()
    assert cycle["state"] == "stopped"
    assert cycle["timeline"][-1]["summary"] == "The goal was stopped, so this stopped too."
    # Its budget refuses reservations at once, and nothing of the goal reads as still going.
    assert runtime.budgets._cycles[held["cycle_id"]].open is False
    status = client.get(f"/v1/base/status?workspace_id={WS}", headers=OWNER).json()
    assert (status["counts"], status["all_quiet"]) == ({"stopped": 1}, True)


def test_app_without_control_token_has_no_base_routes() -> None:
    assert any(path.startswith("/v1/base") for path in create_app(control_token="t").openapi()["paths"])
    app = create_app(control_token="")
    assert not [path for path in app.openapi()["paths"] if path.startswith("/v1/base")]
    assert app.state.base is None
    assert TestClient(app).get("/v1/base/approvals", headers={"Authorization": "Bearer x"}).status_code == 404


def _decision(client: TestClient, approval_id: str, **extra):
    approval = client.get(f"/v1/base/approvals/{approval_id}", headers=OWNER).json()
    return client.post(
        f"/v1/base/approvals/{approval_id}/decision",
        headers=OWNER,
        json={"action": "reject", "reason": "no", "subject_sha256": approval["subject_sha256"], **extra},
    ), approval


def test_decision_route_accepts_rejected_claim_ids() -> None:
    client, pipeline, _ = pipeline_client()
    cycle, approval_id = waiting_approval(client)
    approval = client.get(f"/v1/base/approvals/{approval_id}", headers=OWNER).json()
    claim_id = approval["subject"]["claims"][0]["claim_id"]
    response, _ = _decision(client, approval_id, rejected_claim_ids=[claim_id])
    assert response.status_code == 200, response.text
    assert client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()["state"] == "rejected"
    assert pipeline.evidence.rejected == {claim_id}


def test_decision_route_marks_rejected_claims_even_when_advancing_fails() -> None:
    client, pipeline, runtime = pipeline_client()
    cycle, approval_id = waiting_approval(client)
    approval = client.get(f"/v1/base/approvals/{approval_id}", headers=OWNER).json()
    claim_id = approval["subject"]["claims"][0]["claim_id"]

    async def runner_down(cycle_id: str, max_steps: int = 40):
        raise RuntimeError("runner down")

    runtime.orchestrator.run_until_blocked = runner_down
    response, _ = _decision(client, approval_id, rejected_claim_ids=[claim_id])
    assert response.status_code == 200, response.text
    # Nothing advanced the cycle, yet the person's rejection is already on the claim.
    assert client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()["state"] == "waiting"
    assert pipeline.evidence.rejected == {claim_id}


def test_decision_route_422_on_unknown_claim(client: TestClient) -> None:
    _, approval_id = waiting_approval(client)
    response, _ = _decision(client, approval_id, rejected_claim_ids=["not-a-claim"])
    assert response.status_code == 422
    assert client.get(f"/v1/base/approvals/{approval_id}", headers=OWNER).json()["status"] == "pending"


STOP_ALL = {"workspace_id": WS, "reason": "the bill looked wrong"}


def reviewer_headers(client: TestClient) -> dict:
    created = client.post("/v1/base/reviewers", headers=OWNER, json={"name": "robin"})
    assert created.status_code == 201, created.text
    return bearer(created.json()["token"])


def test_stop_all_route_owner_only(client: TestClient) -> None:
    cycle, approval_id = waiting_approval(client)
    reviewer = reviewer_headers(client)
    assert client.post("/v1/base/stop-all", headers=reviewer, json=STOP_ALL).status_code == 403
    assert client.post("/v1/base/stop-all", json=STOP_ALL).status_code == 401
    assert client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()["state"] == "waiting"

    response = client.post("/v1/base/stop-all", headers=OWNER, json=STOP_ALL)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stopped"] == {
        "goals_stopped": 1,
        "cycles_stopped": 1,
        "failures": [],
        "work": [
            {
                "what": "“n”", "state": "stopped", "may_cost_micros": 0, "address": None,
                "says": "“n” was stopped.",
            }
        ],
        "permissions_ended": "",
    }
    assert body["status"] == {
        "counts": {"stopped": 1},
        "working": [],
        "spent_today_micros": 0,
        "waiting_on_person": 0,
        "all_quiet": True,
        "posts": [],
        "posts_note": None,
        "held_by_cause": {},
        "undelivered": 0,
        "undelivered_says": "",
        "work": [],
    }
    assert client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()["state"] == "stopped"
    assert client.get(f"/v1/base/approvals/{approval_id}", headers=OWNER).json()["status"] == "cancelled"
    assert client.get(f"/v1/base/goals/{cycle['goal_id']}", headers=OWNER).json()["stopped"] is True
    assert client.post(f"/v1/base/goals/{cycle['goal_id']}/cycles", headers=OWNER).status_code == 422
    notes = [n for n in client.get("/v1/base/notifications", headers=OWNER).json() if n["kind"] == "stopped_all"]
    assert [(n["cycle_id"], n["summary"]) for n in notes] == [
        (None, "Everything in this workspace was stopped by owner: the bill looked wrong.")
    ]
    again = client.post("/v1/base/stop-all", headers=OWNER, json=STOP_ALL).json()
    assert again["stopped"] == {"goals_stopped": 0, "cycles_stopped": 0, "failures": [], "work": [], "permissions_ended": ""}


def test_status_route_for_reviewer(client: TestClient) -> None:
    cycle, _ = waiting_approval(client)
    reviewer = reviewer_headers(client)

    response = client.get(f"/v1/base/status?workspace_id={WS}", headers=reviewer)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "counts": {"waiting": 1},
        "working": [
            {
                "cycle_id": cycle["cycle_id"],
                "goal_niche": "n",
                "stage": "evidence_gate",
                "state": "waiting",
                "sentence": "Waiting for a person to check the research claims.",
                "spent_micros": None,
            }
        ],
        "spent_today_micros": 0,
        "waiting_on_person": 1,
        "all_quiet": False,
        "posts": [],
        "posts_note": None,
        "held_by_cause": {},
        "undelivered": 0,
        "undelivered_says": "",
        "work": [],
    }
    assert client.get(f"/v1/base/status?workspace_id={WS}").status_code == 401
    assert client.get("/v1/base/status?workspace_id=abc", headers=OWNER).status_code == 422
    assert client.get("/v1/base/status", headers=OWNER).status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"workspace_id": WS},
        {"workspace_id": WS, "reason": ""},
        {"workspace_id": WS, "reason": "   "},
        {"workspace_id": "abc", "reason": "panic"},
        {"reason": "panic"},
        {"workspace_id": WS, "reason": "panic", "everything": True},
    ],
)
def test_stop_all_requires_reason(client: TestClient, body: dict) -> None:
    cycle, _ = waiting_approval(client)
    response = client.post("/v1/base/stop-all", headers=OWNER, json=body)
    assert response.status_code == 422, response.text
    assert client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()["state"] == "waiting"
    assert client.get(f"/v1/base/goals/{cycle['goal_id']}", headers=OWNER).json()["stopped"] is False


def test_start_route_reactivates_a_stopped_goal(client: TestClient) -> None:
    cycle, _ = waiting_approval(client)
    goal_id = cycle["goal_id"]
    assert client.post("/v1/base/stop-all", headers=OWNER, json=STOP_ALL).status_code == 200
    assert client.post(f"/v1/base/goals/{goal_id}/cycles", headers=OWNER).status_code == 422
    assert client.post(f"/v1/base/goals/{goal_id}/start", headers=reviewer_headers(client)).status_code == 403

    response = client.post(f"/v1/base/goals/{goal_id}/start", headers=OWNER)

    assert response.status_code == 200, response.text
    assert response.json()["stopped"] is False
    assert start_cycle(client, goal_id)["state"] == "waiting"
    # Restarting the goal does not bring back the cycle the stop ended.
    assert client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()["state"] == "stopped"
    assert client.post("/v1/base/goals/nope/start", headers=OWNER).status_code == 404


NO_GOALS = "This workspace has no goals. Check the workspace id."


def test_unknown_workspace_is_not_found_on_both_routes(client: TestClient) -> None:
    cycle, _ = waiting_approval(client)
    # The program id or goal id pasted by mistake: refused, never reported as quiet.
    for wrong in (PROG, cycle["goal_id"]):
        stopped = client.post("/v1/base/stop-all", headers=OWNER, json={"workspace_id": wrong, "reason": "panic"})
        assert stopped.status_code == 404, stopped.text
        assert stopped.json()["detail"] == NO_GOALS
        status = client.get(f"/v1/base/status?workspace_id={wrong}", headers=OWNER)
        assert status.status_code == 404, status.text
        assert status.json()["detail"] == NO_GOALS
    assert client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()["state"] == "waiting"
    # Other unknown ids keep the generic message.
    assert client.get(f"/v1/base/goals/{PROG}", headers=OWNER).json()["detail"] == "Not found."


def test_one_off_run_creates_single_use_goal(client: TestClient) -> None:
    response = client.post("/v1/base/runs", headers=OWNER, json=spec(mode="approval", publish=PUBLISH))
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["goal"]["spec"]["max_cycles"] == 1
    assert body["cycle"]["goal_id"] == body["goal"]["goal_id"]
    again = client.post(f"/v1/base/goals/{body['goal']['goal_id']}/cycles", headers=OWNER)
    assert again.status_code == 422
    assert again.json()["detail"] == "This goal has made all that it was to make."


def test_run_body_rejects_max_cycles(client: TestClient) -> None:
    response = client.post("/v1/base/runs", headers=OWNER, json=spec(max_cycles=3))
    assert response.status_code == 422
    assert "max_cycles" in response.text
    assert client.post("/v1/base/runs", headers=OWNER, json=spec(bogus=1)).status_code == 422
    assert client.post("/v1/base/runs", headers=OWNER, json=[1]).status_code == 422
    assert client.post("/v1/base/runs", headers=bearer("nope"), json=spec()).status_code == 401


def test_research_only_run_exposes_research_outputs(client: TestClient) -> None:
    response = client.post("/v1/base/runs", headers=OWNER, json=spec(mode="research_only"))
    assert response.status_code == 202, response.text
    cycle = response.json()["cycle"]
    assert cycle["state"] == "ended_at_ceiling"
    assert {"research_job_id", "opportunity_id"} <= set(cycle["outputs"])
    assert all(isinstance(v, str) for v in cycle["outputs"].values())


def test_cycle_view_carries_outputs_and_detail(client: TestClient) -> None:
    cycle, approval_id = waiting_approval(client)
    assert decide(client, approval_id).status_code == 200
    view = client.get(f"/v1/base/cycles/{cycle['cycle_id']}", headers=OWNER).json()
    assert "brief_id" in view["outputs"]
    assert all("detail" in entry for entry in view["timeline"])
    assert any(e["detail"].get("decided_by") for e in view["timeline"])


def test_list_goals_newest_first_and_unknown_workspace_empty(client: TestClient) -> None:
    first, second = make_goal(client), make_goal(client)
    listed = client.get(f"/v1/base/goals?workspace_id={WS}", headers=OWNER)
    assert [g["goal_id"] for g in listed.json()] == [second, first]
    other = "00000000-0000-4000-8000-0000000000ff"
    assert client.get(f"/v1/base/goals?workspace_id={other}", headers=OWNER).json() == []
    assert client.get("/v1/base/goals?workspace_id=abc", headers=OWNER).status_code == 422
    assert client.get("/v1/base/goals", headers=OWNER).status_code == 422


def test_list_goal_cycles(client: TestClient) -> None:
    goal_id = make_goal(client, mode="approval", publish=PUBLISH)
    first = start_cycle(client, goal_id)
    second = start_cycle(client, goal_id)
    listed = client.get(f"/v1/base/goals/{goal_id}/cycles", headers=OWNER).json()
    assert [c["cycle_id"] for c in listed] == [second["cycle_id"], first["cycle_id"]]
    assert all("timeline" not in c and "outputs" in c for c in listed)
    unknown = "00000000-0000-4000-8000-0000000000ff"
    assert client.get(f"/v1/base/goals/{unknown}/cycles", headers=OWNER).status_code == 404
    assert client.get("/v1/base/goals/abc/cycles", headers=OWNER).status_code == 404


def test_list_routes_allow_reviewer(client: TestClient) -> None:
    goal_id = make_goal(client)
    token = client.post("/v1/base/reviewers", headers=OWNER, json={"name": "robin"}).json()["token"]
    assert client.get(f"/v1/base/goals?workspace_id={WS}", headers=bearer(token)).status_code == 200
    assert client.get(f"/v1/base/goals/{goal_id}/cycles", headers=bearer(token)).status_code == 200
    assert client.post("/v1/base/runs", headers=bearer(token), json=spec()).status_code == 403


def test_run_openapi_schema_lists_goal_fields(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    ref = schema["paths"]["/v1/base/runs"]["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    properties = schema["components"]["schemas"][ref.split("/")[-1]]["properties"]
    assert {"niche", "mode", "video_intent"} <= set(properties)
    assert "max_cycles" not in properties


def test_run_max_cycles_sentence_reaches_the_client(client: TestClient) -> None:
    response = client.post("/v1/base/runs", headers=OWNER, json=spec(max_cycles=3))
    assert response.status_code == 422
    assert "max_cycles is set by a run." in response.text


def test_run_request_fields_match_goal_spec() -> None:
    from salience.base.contracts import GoalSpec, RunRequest

    assert set(RunRequest.model_fields) == set(GoalSpec.model_fields) - {"max_cycles", "channel", "story"}


VIDEO = {
    "contract_version": "VideoIntent@v1", "objective": "Show a craft technique", "visual_style": "documentary",
    "audience": "beginners", "language": "en", "region": "IE", "duration_seconds": 60,
    "required_actions": ["Show the artisan working"], "requires_subject_motion": True, "allow_still_fallback": False,
}
TOPIC_SENTENCE = "structured video requests require a research topic of 1–160 characters"


@pytest.mark.parametrize(("path", "created"), [("/v1/base/goals", 201), ("/v1/base/runs", 202)])
def test_video_goal_needs_a_short_research_topic(client: TestClient, path: str, created: int) -> None:
    long = "n" * 161
    refused = client.post(path, headers=OWNER, json=spec(niche=long, video_intent=VIDEO))
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == TOPIC_SENTENCE
    blank = client.post(path, headers=OWNER, json=spec(niche="   ", video_intent=VIDEO))
    assert blank.status_code == 422 and blank.json()["detail"] == TOPIC_SENTENCE
    assert client.post(path, headers=OWNER, json=spec(niche=long)).status_code == created
    assert client.post(path, headers=OWNER, json=spec(niche="n" * 160, video_intent=VIDEO)).status_code == created
    assert client.get(f"/v1/base/goals?workspace_id={WS}", headers=OWNER).json()[0]["spec"]["niche"] == "n" * 160


@pytest.mark.parametrize("path", ["/v1/base/goals", "/v1/base/runs"])
def test_invalid_video_intent_or_unknown_field_is_refused(client: TestClient, path: str) -> None:
    bad = {**VIDEO, "allow_still_fallback": True}
    assert client.post(path, headers=OWNER, json=spec(video_intent=bad)).status_code == 422
    assert client.post(path, headers=OWNER, json=spec(video_intent={"objective": "x"})).status_code == 422
    assert client.post(path, headers=OWNER, json=spec(bogus=1)).status_code == 422
    assert client.get(f"/v1/base/goals?workspace_id={WS}", headers=OWNER).json() == []


def test_a_stored_goal_with_a_long_topic_still_loads() -> None:
    # The topic limit applies when a goal is created, never when a stored goal is read (panic paths read them).
    from salience.base.contracts import GoalSpec

    stored = GoalSpec.model_validate(spec(niche="n" * 300, video_intent=VIDEO))
    assert len(stored.niche) == 300 and stored.video_intent is not None


READ = {"Authorization": "Bearer t", "X-Salience-Scopes": "control:read"}


def test_cycle_outputs_name_the_checked_brief_and_the_research_brief(client: TestClient) -> None:
    response = client.post("/v1/base/runs", headers=OWNER, json=spec())
    assert response.status_code == 202, response.text
    outputs = response.json()["cycle"]["outputs"]
    # The brief step starts no run, so there is no brief run to name.
    assert list(outputs) == ["research_job_id", "research_brief_id", "opportunity_id", "brief_id", "creative_job_id"]
    research = client.get(f"/v1/intelligence/runs/{outputs['research_job_id']}", headers=READ).json()
    assert research["output"]["content_brief_id"] == outputs["research_brief_id"]
    brief = client.get(f"/v1/intelligence/briefs/{outputs['brief_id']}", headers=READ)
    assert brief.status_code == 200, brief.text
    assert brief.json()["claim_ids"] and set(brief.json()["claim_ids"]) <= set(research["output"]["claim_ids"])
    goal_id = response.json()["goal"]["goal_id"]
    listed = client.get(f"/v1/base/goals/{goal_id}/cycles", headers=OWNER).json()
    assert listed[0]["outputs"] == outputs
