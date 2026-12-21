import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from salience.base.approvals import ApprovalService, FixtureAIReviewer
from salience.base.contracts import Actor, GoalSpec, PublishTarget
from salience.base.orchestrator import Orchestrator
from salience.base.store import InMemoryBaseStore, InMemoryEvidence
from support.base_fakes import FakePipeline

OWNER = Actor("owner")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
ZERO_SPEND = "The script passed its checks. Nothing was produced because this goal's spending limit is zero."
SANDBOX = "Sandbox mode only publishes to a sandbox account."


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 21, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Env:
    clock: Clock
    store: InMemoryBaseStore
    evidence: InMemoryEvidence
    pipeline: FakePipeline
    approvals: ApprovalService
    orch: Orchestrator
    goal_id: str

    def methods(self) -> list[str]:
        return [method for method, _ in self.pipeline.calls]

    async def last_summary(self, cycle_id: str) -> str:
        return (await self.store.list_events(cycle_id))[-1].summary

    async def assert_clean_summaries(self, cycle_id: str) -> None:
        events = await self.store.list_events(cycle_id)
        assert events
        for event in events:
            assert event.summary.endswith("."), event.summary
            assert not UUID.search(event.summary), event.summary


PUBLISH = PublishTarget(publisher_account_id="acct", budget_id="pub-budget")


async def build(mode: str, *, claims: int = 1, **spec_kwargs) -> Env:
    clock = Clock()
    store = InMemoryBaseStore(clock=clock)
    evidence = InMemoryEvidence()
    for i in range(claims):
        evidence.add("w", "p", f"claim {i}", supporting=1)
    pipeline = FakePipeline(evidence)
    pipeline.register("w", "p", "n")
    approvals = ApprovalService(store, ai=FixtureAIReviewer(), clock=clock)
    orch = Orchestrator(store=store, control=pipeline, approvals=approvals, evidence=evidence)
    spec = GoalSpec(workspace_id="w", content_program_id="p", niche="n", mode=mode, **spec_kwargs)
    goal = await store.create_goal(spec)
    return Env(clock, store, evidence, pipeline, approvals, orch, goal.goal_id)


async def approve_pending(env: Env, cycle_id: str, gate: str) -> None:
    cycle = await env.store.get_cycle(cycle_id)
    assert cycle.state == "waiting"
    approval = await env.store.get_approval(cycle.pending_approval_id)
    assert approval.gate == gate
    await env.approvals.decide(
        approval.approval_id, actor=OWNER, action="approve", reason="Looks right", subject_sha256=approval.subject_sha256
    )


@pytest.mark.asyncio
async def test_autonomous_runs_to_published_with_ai_approvals() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id="b")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    assert await env.last_summary(cycle.cycle_id) == "Published."
    approvals = await env.store.list_approvals()
    assert sorted(a.gate for a in approvals) == ["create", "evidence", "publish"]
    assert all(a.status == "approved" and a.decided_by == "ai:fixture-approver" for a in approvals)
    assert await env.store.list_approvals("pending") == []
    assert env.methods().count("start_publication") == 1
    publication = next(key for method, key in env.pipeline.calls if method == "start_publication")
    publish_approval = next(a for a in approvals if a.gate == "publish")
    run = next(iter(env.pipeline._publication_runs.values()))
    assert run.output["idempotency_key"] == publication
    assert run.output["publication_approval_request_id"] == publish_approval.approval_id
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_approval_mode_waits_for_owner_at_every_gate() -> None:
    env = await build("approval", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id="b")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "evidence_gate")
    for gate, next_stage in (("evidence", "create_gate"), ("create", "publish_gate")):
        await approve_pending(env, cycle.cycle_id, gate)
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
        assert (cycle.state, cycle.stage) == ("waiting", next_stage)
    await approve_pending(env, cycle.cycle_id, "publish")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    approvals = await env.store.list_approvals()
    assert len(approvals) == 3
    assert all(a.decided_by == "owner" for a in approvals)
    assert env.evidence.verified
    notifications = await env.store.list_notifications()
    assert len([n for n in notifications if n.kind == "approval_requested"]) == 3
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_research_only_ends_after_research() -> None:
    env = await build("research_only")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "ended_at_ceiling"
    assert await env.store.list_approvals() == []
    assert set(env.methods()) == {"start_intelligence"}
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_draft_ends_after_creative_without_publishing() -> None:
    env = await build("draft", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id="b")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("ended_at_ceiling", "creative")
    assert "start_creative" in env.methods()
    assert "start_publication" not in env.methods()
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_zero_spend_completes_without_producing() -> None:
    env = await build("autonomous", publish=PUBLISH)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    assert await env.last_summary(cycle.cycle_id) == ZERO_SPEND
    assert "start_publication" not in env.methods()
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_sandbox_mode_refuses_real_account() -> None:
    target = PublishTarget(publisher_account_id="acct", budget_id="pub-budget", sandbox=False)
    env = await build("sandbox_publish", publish=target, max_cycle_spend_micros=1, creative_budget_id="b")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    assert await env.last_summary(cycle.cycle_id) == SANDBOX
    assert "start_publication" not in env.methods()
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_no_claims_holds_cycle() -> None:
    env = await build("autonomous", claims=0)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "evidence_gate")
    summary = await env.last_summary(cycle.cycle_id)
    assert "no claims" in summary
    assert cycle.data["held_reason"] == summary
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_reject_at_create_stops_everything_after() -> None:
    env = await build("approval", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id="b")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    await approve_pending(env, cycle.cycle_id, "evidence")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    approval = await env.store.get_approval(cycle.pending_approval_id)
    assert approval.gate == "create"
    await env.approvals.decide(
        approval.approval_id, actor=OWNER, action="reject", reason="Not this one", subject_sha256=approval.subject_sha256
    )
    calls_before = list(env.pipeline.calls)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "rejected"
    assert env.pipeline.calls == calls_before
    assert "start_creative" not in env.methods()
    cycle = await env.orch.advance(cycle.cycle_id)
    assert cycle.state == "rejected"
    assert env.pipeline.calls == calls_before
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_expired_request_holds_cycle_and_resume_reopens_gate() -> None:
    env = await build("approval", publish=PUBLISH)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    first_id = cycle.pending_approval_id
    assert first_id
    before = len(await env.store.list_notifications())
    env.clock.now += timedelta(seconds=env.store._goals[env.goal_id].spec.approval_ttl_seconds + 1)
    assert await env.orch.tick() == 1
    cycle = await env.store.get_cycle(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "evidence_gate")
    assert (await env.store.get_approval(first_id)).status == "expired"
    notifications = await env.store.list_notifications()
    assert len(notifications) > before
    assert notifications[-1].kind == "held"
    assert set(env.methods()) == {"start_intelligence"}
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    assert (cycle.state, cycle.stage) == ("waiting", "evidence_gate")
    assert cycle.pending_approval_id and cycle.pending_approval_id != first_id
    assert (await env.store.get_approval(cycle.pending_approval_id)).status == "pending"
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_stop_goal_while_waiting_cancels_request() -> None:
    env = await build("approval", publish=PUBLISH)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    approval_id = cycle.pending_approval_id
    goal = await env.orch.stop_goal(env.goal_id, OWNER)
    assert goal.stopped
    await env.orch.tick()
    cycle = await env.store.get_cycle(cycle.cycle_id)
    assert cycle.state == "stopped"
    assert (await env.store.get_approval(approval_id)).status == "cancelled"
    assert "start_content_brief" not in env.methods()
    with pytest.raises(ValueError, match="goal is stopped"):
        await env.orch.start_cycle(env.goal_id, OWNER)
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_stop_goal_while_publishing_cancels_publication() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id="b")
    env.pipeline.stall = {"publication"}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("running", "publication")
    await env.orch.stop_goal(env.goal_id, OWNER)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert cycle.state == "stopped"
    run = await env.pipeline.get_publication(cycle.data["publication_job_id"])
    assert run.state == "cancelled"


@pytest.mark.asyncio
async def test_stalled_stage_is_not_restarted() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id="b")
    env.pipeline.stall = {"creative"}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    for _ in range(4):
        cycle = await env.orch.advance(cycle.cycle_id)
    assert cycle.stage == "creative"
    for _ in range(5):
        cycle = await env.orch.advance(cycle.cycle_id)
    assert env.methods().count("start_creative") == 1
    assert cycle.state == "running"
    assert cycle.data["attempts"] == {}
    revision = cycle.revision
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.revision == revision
    assert env.methods().count("start_creative") == 1


@pytest.mark.asyncio
async def test_denied_creative_holds_and_resume_is_capped() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id="b")
    env.pipeline.creative_state = "denied"
    env.pipeline.creative_denial = "the budget is exhausted"
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "creative")
    assert await env.last_summary(cycle.cycle_id) == "The creative step was refused: the budget is exhausted."
    for _ in range(3):
        cycle = await env.orch.resume(cycle.cycle_id, OWNER)
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
        assert (cycle.state, cycle.stage) == ("held", "creative")
    with pytest.raises(ValueError):
        await env.orch.resume(cycle.cycle_id, OWNER)
    keys = [key for method, key in env.pipeline.calls if method == "start_creative"]
    assert len(keys) == 4
    assert len(set(keys)) == 4
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_start_error_holds_cycle_and_resume_retries() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id="b")
    env.pipeline.start_errors = {
        "start_creative": PermissionError("non-dry-run creative effects require an explicitly enabled worker policy")
    }
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "creative")
    summary = await env.last_summary(cycle.cycle_id)
    assert summary.startswith("The creative step could not start:")
    assert summary.endswith(".") and not summary.endswith("..")
    assert cycle.data["held_reason"] == summary
    assert "creative_job_id" not in cycle.data
    notifications = await env.store.list_notifications()
    assert notifications[-1].kind == "held"
    env.pipeline.start_errors = {}
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    keys = [key for method, key in env.pipeline.calls if method == "start_creative"]
    assert len(set(keys)) == 2
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_missing_record_start_error_holds_without_leaking_id() -> None:
    env = await build("autonomous")
    env.pipeline.start_errors = {"start_content_brief": KeyError("123e4567-e89b-12d3-a456-426614174000")}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "brief")
    assert (await env.last_summary(cycle.cycle_id)).startswith("The brief step could not start:")
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_unexpected_start_error_propagates() -> None:
    env = await build("autonomous")
    env.pipeline.start_errors = {"start_intelligence": RuntimeError("boom")}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    with pytest.raises(RuntimeError):
        await env.orch.advance(cycle.cycle_id)


@pytest.mark.asyncio
async def test_only_owner_controls_cycles() -> None:
    env = await build("autonomous")
    reviewer = Actor("reviewer", "r")
    with pytest.raises(PermissionError):
        await env.orch.start_cycle(env.goal_id, reviewer)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    with pytest.raises(PermissionError):
        await env.orch.end(cycle.cycle_id, reviewer)
    with pytest.raises(PermissionError):
        await env.orch.resume(cycle.cycle_id, reviewer)
    with pytest.raises(PermissionError):
        await env.orch.stop_goal(env.goal_id, reviewer)
    with pytest.raises(ValueError):
        await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert cycle.state == "stopped"
    await env.assert_clean_summaries(cycle.cycle_id)
