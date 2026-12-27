"""The SDK's base client against the real /v1/base routes, in-process: model or route drift fails here."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from salience.api.app import create_app
from salience.base.contracts import GoalSpec, PublishTarget, RunRequest
from salience.base.runtime import in_memory_runtime
from salience.base.store_memory import InMemoryEvidence
from salience.sdk import base as sdk
from salience.sdk.views import CycleSummaryView
from support.base_fakes import FakePipeline

WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"
PUBLISH = PublishTarget(
    publisher_account_id="00000000-0000-4000-8000-000000000004",
    budget_id="00000000-0000-4000-8000-000000000005",
)


def assert_all_sent(value: Any) -> None:
    """Every field of every SDK view came from the reply; none was filled in by a default."""
    if isinstance(value, list):
        for item in value:
            assert_all_sent(item)
        return
    if not isinstance(value, BaseModel):
        return
    missing = set(type(value).model_fields) - value.model_fields_set
    assert not missing, f"{type(value).__name__} defaulted {sorted(missing)}: the route no longer sends them"
    for name in type(value).model_fields:
        assert_all_sent(getattr(value, name))


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch) -> tuple[sdk.BaseClient, FakePipeline]:
    evidence = InMemoryEvidence()
    evidence.add(WS, PROG, "a supported claim", supporting=1)
    evidence.add(WS, PROG, "a claim to turn down", supporting=1)
    pipeline = FakePipeline(evidence)
    pipeline.register(WS, PROG, "tea")
    runtime = in_memory_runtime(pipeline, evidence=evidence)
    app = TestClient(create_app(control_token="owner", control_plane=pipeline, base_runtime=runtime))

    def forward(method: str, url: str, **kwargs: Any) -> Any:
        kwargs.pop("timeout")
        return app.request(method, url, **kwargs)

    monkeypatch.setattr("salience.sdk.base.httpx.request", forward)
    return sdk.BaseClient("http://testserver", "owner"), pipeline


def test_every_base_operation_parses_with_the_sdk_models(setup: tuple[sdk.BaseClient, FakePipeline]) -> None:
    client, pipeline = setup
    spec = GoalSpec(workspace_id=WS, content_program_id=PROG, niche="tea", mode="approval", publish=PUBLISH)
    goal = client.create_goal(spec)
    assert_all_sent(goal)
    assert goal.spec["mode"] == "approval"

    cycle = client.start_cycle(goal.goal_id)
    assert_all_sent(cycle)
    assert (cycle.state, cycle.stage) == ("waiting", "evidence_gate")

    run = client.run(RunRequest(workspace_id=WS, content_program_id=PROG, niche="tea", mode="research_only"))
    assert_all_sent(run)
    assert run.goal.spec["max_cycles"] == 1 and run.cycle.state == "ended_at_ceiling"
    assert {"research_job_id", "research_brief_id", "opportunity_id"} <= set(run.cycle.outputs)

    goals = client.list_goals(WS)
    assert_all_sent(goals)
    assert [g.goal_id for g in goals] == [run.goal.goal_id, goal.goal_id]
    assert_all_sent(client.get_goal(goal.goal_id))

    cycles = client.goal_cycles(goal.goal_id)
    assert_all_sent(cycles)
    assert [type(c) for c in cycles] == [CycleSummaryView]

    shown = client.get_cycle(cycle.cycle_id)
    assert_all_sent(shown)
    assert shown.timeline and shown.pending_approval_id

    pending = client.list_approvals("pending")
    assert_all_sent(pending)
    (approval,) = pending
    assert approval.gate == "evidence" and approval.status == "pending"
    current = client.get_approval(approval.approval_id)
    assert_all_sent(current)
    turned_down = next(c["claim_id"] for c in current.subject["claims"] if c["text"] == "a claim to turn down")
    decided = client.decide(
        approval.approval_id,
        action="approve",
        reason="Checked the sources",
        subject_sha256=current.subject_sha256,
        rejected_claim_ids=[turned_down],
    )
    assert_all_sent(decided)
    assert decided.status == "approved" and decided.decided_by == "owner"
    after = client.get_cycle(cycle.cycle_id)
    assert after.stage == "create_gate" and "brief_id" in after.outputs and "brief_job_id" not in after.outputs
    assert any(entry.detail.get("turned_down") for entry in after.timeline)

    assert_all_sent(client.set_mode(goal.goal_id, "approval", {"publish": "person"}))
    assert client.get_goal(goal.goal_id).spec["overrides"] == {"publish": "person"}

    # A held cycle resumes; then the owner ends it. Its research proposes the claim the owner kept, so it reaches
    # the creative step, which cannot start.
    held_goal = client.create_goal({"workspace_id": WS, "content_program_id": PROG, "niche": "tea"})
    pipeline.propose_next(next(c["claim_id"] for c in current.subject["claims"] if c["text"] == "a supported claim"))
    pipeline.start_errors["start_creative"] = ValueError("the renderer is offline")
    held = client.start_cycle(held_goal.goal_id)
    assert (held.state, held.stage) == ("held", "creative")
    pipeline.start_errors.clear()
    pipeline.stall.add("creative")
    resumed = client.resume_cycle(held.cycle_id)
    assert_all_sent(resumed)
    assert resumed.state == "running"
    ended = client.end_cycle(held.cycle_id)
    assert_all_sent(ended)
    assert ended.state == "stopped"

    stopped = client.stop_goal(held_goal.goal_id)
    assert_all_sent(stopped)
    assert stopped.stopped
    assert_all_sent(client.start_goal(held_goal.goal_id))

    reviewer = client.add_reviewer("robin")
    assert_all_sent(reviewer)
    as_reviewer = sdk.BaseClient("http://testserver", reviewer.token)
    assert_all_sent(as_reviewer.list_approvals())

    notifications = client.notifications()
    assert notifications
    assert_all_sent(notifications)

    panic = client.stop_all(WS, "Stopping to check spend")
    assert_all_sent(panic)
    assert panic.stopped.cycles_stopped >= 1
    status = client.status(WS)
    assert_all_sent(status)
    assert status.all_quiet


def test_working_cycles_in_status_parse(setup: tuple[sdk.BaseClient, FakePipeline]) -> None:
    client, pipeline = setup
    pipeline.stall.add("research")
    run = client.run({"workspace_id": WS, "content_program_id": PROG, "niche": "tea"})
    assert run.cycle.state == "running"
    status = client.status(WS)
    assert_all_sent(status)
    (working,) = status.working
    assert (working.cycle_id, working.stage, working.state) == (run.cycle.cycle_id, "research", "running")


def test_refusals_reach_the_sdk_as_plain_errors(setup: tuple[sdk.BaseClient, FakePipeline]) -> None:
    client, _ = setup
    with pytest.raises(sdk.BaseApiError) as info:
        client.create_goal({"workspace_id": WS, "content_program_id": PROG, "niche": "n" * 501})
    assert info.value.status_code == 422 and info.value.message.startswith("niche: ")
    with pytest.raises(sdk.BaseApiError) as info:
        client.get_goal("../approvals")
    assert info.value.status_code == 404
