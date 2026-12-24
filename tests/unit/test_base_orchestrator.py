import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from temporalio.service import RPCError, RPCStatusCode

from salience.told import NotAllowed, Refused
from salience.base.approvals import AIVerdict, ApprovalService, NoChecksReviewer, spend_rule
from salience.base.budgets import InMemoryBudgets
from salience.base.contracts import Actor, Cycle, GoalSpec, PublishTarget
from salience.base.orchestrator import Orchestrator
from salience.base.panic import PanicService
from salience.base.permissions import BY_PERMISSION
from salience.base.store import Conflict, CycleLimitReached, InMemoryBaseStore, InMemoryEvidence
from salience.intelligence.checked_brief import BRIEF_NOT_FOUND, CheckedBriefUnavailable, issue_checked_brief
from salience.intelligence.video_intent import VideoIntent
from salience.workflows.intelligence import TOOK_TOO_LONG
from support.allowed import PaysAsItLikes
from support.base_fakes import FakePipeline

OWNER = Actor("owner")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
RECORD = "123e4567-e89b-12d3-a456-426614174000"
ZERO_SPEND = "The script passed its checks. Nothing was produced because this goal's spending limit is zero."
SANDBOX = "Sandbox mode only publishes to a sandbox account."
PRE_UPDATE = "This cycle's research ran before an update; end the cycle and start a new one."
NO_VERIFIED = "The brief has no verified claims, so nothing can be written."
BRIEF_WRITTEN = "The brief is written from the checked claims."
NO_NEW_CLAIMS = "Research produced no new claims to check."
TOPIC_ONLY = "This cycle's research source cannot search for a video's topic, so there was no text to draft claims from."
NO_FINDINGS = "Research found nothing for this topic, so there were no claims to check."
FINDINGS_UNREVIEWED = (
    "Research found sources, but the one chosen for the video had no short excerpt to draft claims from."
)
NO_CLAIMS_SENTENCES = (NO_NEW_CLAIMS, TOPIC_ONLY, NO_FINDINGS, FINDINGS_UNREVIEWED)
EVERY_CLAIM_TURNED_DOWN = "Every claim this cycle's research found was turned down."
EVERY_CLAIM_CONTRADICTED = "Every claim this cycle's research found was contradicted by its sources."
EVERY_CLAIM_TURNED_DOWN_OR_CONTRADICTED = (
    "Every claim this cycle's research found was turned down or contradicted by its sources."
)
RESEARCH_CLAIMS_MISSING = "The claims this cycle's research found are missing."
SOME_RESEARCH_CLAIMS_MISSING = "Some claims this cycle's research found are missing."
NOTHING_MARKED = "Nothing was marked; these claims are asked again only if later research finds them again."
WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"
BUDGET = "00000000-0000-4000-8000-000000000003"
ACCT = "00000000-0000-4000-8000-000000000004"
PUB_BUDGET = "00000000-0000-4000-8000-000000000005"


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
    budgets: InMemoryBudgets

    def methods(self) -> list[str]:
        return [method for method, _ in self.pipeline.calls]

    async def last_summary(self, cycle_id: str) -> str:
        return (await self.store.list_events(cycle_id))[-1].summary

    async def assert_clean_summaries(self, cycle_id: str) -> None:
        events = await self.store.list_events(cycle_id)
        assert events
        for event in events:
            assert event.summary.endswith((".", "!", "?")), event.summary
            assert not UUID.search(event.summary), event.summary


class LosingStore(InMemoryBaseStore):
    """Raises Conflict once, without saving, for the first save whose cycle matches `lose_when`."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock=clock)
        self.lose_when: Callable[[Cycle], bool] | None = None
        self.lost = 0

    async def save_cycle(self, cycle, events):
        if self.lose_when is not None and self.lose_when(cycle):
            self.lose_when = None
            self.lost += 1
            raise Conflict("lost the race")
        return await super().save_cycle(cycle, events)


class YieldingStore(InMemoryBaseStore):
    """Yields to the event loop on reads and before creating approvals, so concurrent calls interleave."""

    async def get_cycle(self, cycle_id):
        await asyncio.sleep(0)
        return await super().get_cycle(cycle_id)

    async def create_approval(self, **kwargs):
        await asyncio.sleep(0)
        return await super().create_approval(**kwargs)


PUBLISH = PublishTarget(publisher_account_id=ACCT, budget_id=PUB_BUDGET)


async def build(
    mode: str,
    *,
    claims: int = 1,
    store_cls: type = InMemoryBaseStore,
    goal_limit: int = 100_000_000,
    ordinary_topic: bool = False,
    **spec_kwargs,
) -> Env:
    """`claims` are proposed by the first research run; with `ordinary_topic` every research run proposes them
    again, as research on a topic with stable claim fingerprints does."""
    clock = Clock()
    store = store_cls(clock=clock)
    evidence = InMemoryEvidence()
    added = [evidence.add(WS, PROG, f"claim {i}", supporting=1) for i in range(claims)]
    pipeline = FakePipeline(evidence)
    if ordinary_topic:
        pipeline.stable_claims.update(added)
    pipeline.register(WS, PROG, "n")
    approvals = ApprovalService(store, ai=NoChecksReviewer(), evidence=evidence, clock=clock)
    budgets = InMemoryBudgets({BUDGET: goal_limit}, store=store, clock=clock)
    orch = Orchestrator(
        store=store, control=pipeline, approvals=approvals, evidence=evidence, budgets=budgets, clock=clock,
        permissions=PaysAsItLikes(clock),
    )
    spec = GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n", mode=mode, **spec_kwargs)
    goal = await store.create_goal(spec)
    return Env(clock, store, evidence, pipeline, approvals, orch, goal.goal_id, budgets)


async def _statuses(env: Env, *claim_ids: str) -> dict[str, str]:
    return {c["claim_id"]: c["verification_status"] for c in await env.evidence.claims_for(WS, PROG, claim_ids)}


async def _unchecked_views(env: Env, cycle: Cycle) -> list[dict]:
    """The cycle's research claims nobody checked, as an evidence request lists them."""
    run = await env.pipeline.get_intelligence(cycle.data["research_job_id"])
    claims = await env.evidence.claims_for(WS, PROG, run.output["claim_ids"])
    keys = ("claim_id", "text", "supporting", "contradicting")
    return [{key: c[key] for key in keys} for c in claims if c["verification_status"] == "unverified"]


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
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    assert await env.last_summary(cycle.cycle_id) == "Published."
    approvals = await env.store.list_approvals()
    assert sorted(a.gate for a in approvals) == ["create", "evidence", "publish"]
    # Money needs what the owner allowed ahead of time, also in the offline fixture.
    assert {a.gate: (a.status, a.decided_by) for a in approvals} == {
        "evidence": ("approved", "ai:no-checks"), "create": ("approved", BY_PERMISSION),
        "publish": ("approved", "ai:no-checks"),
    }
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
    env = await build("approval", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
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
    env = await build("draft", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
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
async def test_default_goal_completes_without_claiming_a_video() -> None:
    env = await build("draft")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    assert await env.last_summary(cycle.cycle_id) == ZERO_SPEND
    assert not any("was made" in e.summary for e in await env.store.list_events(cycle.cycle_id))
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_creative_without_package_holds_when_spend_allowed() -> None:
    env = await build("draft", max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    original = env.pipeline.start_creative

    async def no_package(**kwargs):
        run = await original(**kwargs)
        run = replace(run, output={**run.output, "ready_package_id": None})
        env.pipeline._creative_runs[run.job_id] = run
        return run

    env.pipeline.start_creative = no_package
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "creative")
    assert await env.last_summary(cycle.cycle_id) == (
        "The creative step finished without producing a package. Spent $0.00 of $0.00."
    )


@pytest.mark.asyncio
async def test_sandbox_mode_refuses_real_account() -> None:
    target = PublishTarget(publisher_account_id=ACCT, budget_id=PUB_BUDGET, sandbox=False)
    env = await build("sandbox_publish", publish=target, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    assert await env.last_summary(cycle.cycle_id) == f"{SANDBOX} Spent $0.00 of $0.00."
    assert "start_publication" not in env.methods()
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_no_claims_holds_cycle() -> None:
    env = await build("autonomous", claims=0)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    # Ended at the gate with why research proposed no claims; nothing is asked and no brief is requested.
    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")
    summary = await env.last_summary(cycle.cycle_id)
    assert summary == "Research produced no new claims to check."
    assert await env.store.list_approvals() == []
    assert "issue_checked_brief" not in env.methods()
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_reject_at_create_stops_everything_after() -> None:
    env = await build("approval", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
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
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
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
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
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
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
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
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    env.pipeline.start_errors = {
        "start_creative": NotAllowed("non-dry-run creative effects require an explicitly enabled worker policy")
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
    env.pipeline.start_errors = {"issue_checked_brief": KeyError("123e4567-e89b-12d3-a456-426614174000")}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "brief")
    assert await env.last_summary(cycle.cycle_id) == "The brief step could not start: a record it needs was not found."
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_a_brief_that_stops_with_an_error_not_ours_says_only_that(caplog: pytest.LogCaptureFixture) -> None:
    env = await build("autonomous")
    env.pipeline.start_errors = {"issue_checked_brief": ValueError("invalid literal: 'sk-ABC'")}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    said = await env.last_summary(cycle.cycle_id)
    assert cycle.state == "held" and re.fullmatch(
        r"The brief step stopped with an error\. It is in the log at \d\d:\d\d\.", said
    )
    assert "ValueError at " in caplog.text and "sk-ABC" not in caplog.text + str(await env.store.list_events(cycle.cycle_id))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "summary"),
    [
        # A refusal that is already a sentence is shown as it is.
        (Refused(PRE_UPDATE), PRE_UPDATE),
        (CheckedBriefUnavailable("The research run wrote no brief."), "The research run wrote no brief."),
        (Refused(f"Run {RECORD} is gone."), "Run a record is gone."),
        (CheckedBriefUnavailable("Was the research run removed?"), "Was the research run removed?"),
        (Refused("The research run is gone!"), "The research run is gone!"),
        # A fragment follows the step's prefix.
        (CheckedBriefUnavailable(BRIEF_NOT_FOUND), f"The brief step could not start: {BRIEF_NOT_FOUND}."),
        (NotAllowed("only dry runs write briefs"), "The brief step could not start: only dry runs write briefs."),
    ],
)
async def test_brief_refusal_holds_with_a_plain_sentence(error: Exception, summary: str) -> None:
    env = await build("autonomous")
    env.pipeline.start_errors = {"issue_checked_brief": error}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "brief")
    assert await env.last_summary(cycle.cycle_id) == summary
    assert cycle.data["held_reason"] == summary
    assert (await env.store.list_events(cycle.cycle_id))[-1].detail["reason"] == str(error)
    assert "brief_id" not in cycle.data
    await env.assert_clean_summaries(cycle.cycle_id)


class _RecordsWithoutTopic:
    """The records the checked brief reads, for a research run whose stored first brief lost its topic."""

    async def content_brief_record(self, brief_id: str) -> dict[str, object]:
        return {
            "brief_id": brief_id, "workspace_id": WS, "content_program_id": PROG, "opportunity_id": RECORD,
            "package_id": RECORD, "strategy_version_id": None, "trace_id": "trace",
            "content": {"source_references": [], "strategic_package": {}},
        }

    async def opportunity_details(self, *, opportunity_id: str, program_id: str) -> dict[str, object]:
        return {"id": opportunity_id, "score": 1.0}

    async def package_details(self, *, package_id: str, program_id: str) -> dict[str, object]:
        return {"id": package_id, "diversity_fingerprint": "fingerprint"}

    async def claims_by_ids(self, *, workspace_id: str, program_id: str, claim_ids: list[str]) -> list[dict]:
        return []


@pytest.mark.asyncio
async def test_incomplete_research_brief_is_not_read_as_a_missing_record() -> None:
    env = await build("autonomous")

    async def issue(*, research_job_id: str):
        await issue_checked_brief(_RecordsWithoutTopic(), research_brief_id=RECORD, claim_ids=[])
        raise AssertionError("an incomplete research brief gives no checked brief")

    env.pipeline.issue_checked_brief = issue
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("held", "brief")
    summary = "The brief step could not start: the research run's brief is incomplete."
    assert await env.last_summary(cycle.cycle_id) == summary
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


@pytest.mark.asyncio
async def test_lost_save_after_person_gate_opened_reuses_the_request() -> None:
    env = await build("approval", publish=PUBLISH, store_cls=LosingStore)
    env.store.lose_when = lambda c: c.state == "waiting"
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert env.store.lost == 1
    for _ in range(3):
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    evidence = [a for a in await env.store.list_approvals() if a.gate == "evidence"]
    assert len(evidence) == 1
    assert (cycle.state, cycle.stage) == ("waiting", "evidence_gate")
    assert cycle.pending_approval_id == evidence[0].approval_id


@pytest.mark.asyncio
async def test_lost_save_after_auto_gate_reuses_the_approval() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET, store_cls=LosingStore)
    env.store.lose_when = lambda c: c.stage == "creative" and "creative_job_id" not in c.data
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    for _ in range(3):
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert env.store.lost == 1
    assert cycle.state == "completed"
    gates = sorted(a.gate for a in await env.store.list_approvals())
    assert gates == ["create", "evidence", "publish"]


@pytest.mark.asyncio
async def test_lost_save_after_start_creative_does_not_start_a_second_run() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET, store_cls=LosingStore)
    env.pipeline.stall = {"creative"}
    env.store.lose_when = lambda c: "creative_job_id" in c.data
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    for _ in range(3):
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert env.store.lost == 1
    assert (cycle.state, cycle.stage) == ("running", "creative")
    keys = {key for method, key in env.pipeline.calls if method == "start_creative"}
    assert len(keys) == 1
    assert len(env.pipeline._creative_runs) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["approval", "autonomous"])
async def test_lost_save_after_evidence_decision_is_harmless(mode) -> None:
    env = await build(mode, publish=PUBLISH, store_cls=LosingStore)
    env.store.lose_when = lambda c: c.stage == "brief"
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    if mode == "approval":
        await approve_pending(env, cycle.cycle_id, "evidence")
    for _ in range(3):
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert env.store.lost == 1
    assert cycle.stage not in ("research", "evidence_gate"), (cycle.state, cycle.stage, cycle.data.get("held_reason"))
    assert len(env.evidence.verified) == 1
    assert len([a for a in await env.store.list_approvals() if a.gate == "evidence"]) == 1


@pytest.mark.asyncio
async def test_concurrent_advance_opens_one_request() -> None:
    env = await build("approval", publish=PUBLISH, store_cls=YieldingStore)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert cycle.stage == "evidence_gate"
    await asyncio.gather(env.orch.advance(cycle.cycle_id), env.orch.advance(cycle.cycle_id))
    assert len(await env.store.list_approvals()) == 1
    cycle = await env.store.get_cycle(cycle.cycle_id)
    assert cycle.state == "waiting"


@pytest.mark.asyncio
async def test_waiting_without_request_is_held() -> None:
    env = await build("approval", publish=PUBLISH)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    await env.store.save_cycle(replace(cycle, pending_approval_id=None), [])
    cycle = await env.orch.advance(cycle.cycle_id)
    assert cycle.state == "held"
    assert await env.last_summary(cycle.cycle_id) == "This cycle lost track of its approval request."
    assert (await env.store.list_notifications())[-1].kind == "held"


@pytest.mark.asyncio
async def test_stop_after_publication_finished_does_not_cancel_it() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    env.pipeline.stall = {"publication"}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    job_id = cycle.data["publication_job_id"]
    env.pipeline._publication_runs[job_id] = replace(env.pipeline._publication_runs[job_id], state="succeeded")
    cancelled = []
    original = env.pipeline.cancel_publication

    async def spy(job):
        cancelled.append(job)
        return await original(job)

    env.pipeline.cancel_publication = spy
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert cycle.state == "stopped"
    assert cancelled == []
    assert env.pipeline._publication_runs[job_id].state == "succeeded"


@pytest.mark.asyncio
async def test_cancel_error_is_swallowed() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    env.pipeline.stall = {"publication"}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)

    async def broken(job):
        raise ValueError("cannot cancel")

    env.pipeline.cancel_publication = broken
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert cycle.state == "stopped"
    assert (cycle.data["halted_stage"], cycle.data["halt_failed"]) == ("publication", True)
    summaries = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert "The publishing step could not be asked to stop; it may still be running." in summaries
    assert "The publishing step was asked to stop." not in summaries


@pytest.mark.asyncio
async def test_ids_in_outside_text_are_scrubbed_from_summaries() -> None:
    record = "123e4567-e89b-12d3-a456-426614174000"
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    env.pipeline.creative_state = "denied"
    env.pipeline.creative_denial = f"budget {record} is exhausted"
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    events = await env.store.list_events(cycle.cycle_id)
    assert events[-1].summary == "The creative step was refused: budget a record is exhausted."
    assert events[-1].detail["reason"] == f"budget {record} is exhausted"
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_second_cycle_continues_when_claims_already_verified_autonomous() -> None:
    env = await build("autonomous", ordinary_topic=True, publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    first = await env.orch.start_cycle(env.goal_id, OWNER)
    first = await env.orch.run_until_blocked(first.cycle_id)
    assert len(env.evidence.verified) == 1
    second = await env.orch.start_cycle(env.goal_id, OWNER)
    second = await env.orch.run_until_blocked(second.cycle_id)
    assert second.state == first.state == "completed"
    own = [a for a in await env.store.list_approvals() if a.cycle_id == second.cycle_id]
    assert "evidence" not in [a.gate for a in own]
    events = await env.store.list_events(second.cycle_id)
    checked = [e for e in events if e.summary == "The research claims were already checked by ai:no-checks."]
    assert len(checked) == 1
    assert checked[0].detail["verified_by"] == ["ai:no-checks"]
    await env.assert_clean_summaries(second.cycle_id)


@pytest.mark.asyncio
async def test_second_cycle_skips_evidence_request_in_approval_mode_when_a_person_verified() -> None:
    env = await build("approval", ordinary_topic=True, publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    first = await env.orch.start_cycle(env.goal_id, OWNER)
    first = await env.orch.run_until_blocked(first.cycle_id)
    for gate in ("evidence", "create", "publish"):
        await approve_pending(env, first.cycle_id, gate)
        first = await env.orch.run_until_blocked(first.cycle_id)
    assert first.state == "completed"
    second = await env.orch.start_cycle(env.goal_id, OWNER)
    second = await env.orch.run_until_blocked(second.cycle_id)
    assert (second.state, second.stage) == ("waiting", "create_gate")
    own = [a for a in await env.store.list_approvals() if a.cycle_id == second.cycle_id]
    assert [a.gate for a in own] == ["create"]
    summaries = [e.summary for e in await env.store.list_events(second.cycle_id)]
    assert "The research claims were already checked by owner." in summaries
    for gate in ("create", "publish"):
        await approve_pending(env, second.cycle_id, gate)
        second = await env.orch.run_until_blocked(second.cycle_id)
    assert second.state == "completed"
    await env.assert_clean_summaries(second.cycle_id)


@pytest.mark.asyncio
async def test_approval_mode_rechecks_claims_an_ai_verified_earlier() -> None:
    env = await build("autonomous", ordinary_topic=True, publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    first = await env.orch.start_cycle(env.goal_id, OWNER)
    first = await env.orch.run_until_blocked(first.cycle_id)
    assert first.state == "completed"
    (claim_id,) = env.evidence.verified
    assert env.evidence.reviewed_by[claim_id] == "ai:no-checks"
    await env.store.set_mode(env.goal_id, "approval", {})
    second = await env.orch.start_cycle(env.goal_id, OWNER)
    second = await env.orch.run_until_blocked(second.cycle_id)
    assert (second.state, second.stage) == ("waiting", "evidence_gate")
    approval = await env.store.get_approval(second.pending_approval_id)
    assert (approval.gate, approval.approver_kind, approval.status) == ("evidence", "person", "pending")
    assert approval.summary == "Check the 1 claims an automated reviewer approved earlier."
    assert approval.subject == {
        "claims": [
            {
                "claim_id": claim_id,
                "text": "claim 0",
                "supporting": 1,
                "contradicting": 0,
                "previously_reviewed_by": "ai:no-checks",
            }
        ]
    }
    await approve_pending(env, second.cycle_id, "evidence")
    second = await env.orch.run_until_blocked(second.cycle_id)
    assert (second.state, second.stage) == ("waiting", "create_gate")
    assert env.evidence.reviewed_by[claim_id] == "owner"
    (stored,) = await env.evidence.claims_for(WS, PROG, [claim_id])
    assert (stored["verification_status"], stored["reviewed_by"]) == ("verified", "owner")
    await env.assert_clean_summaries(second.cycle_id)


MODE_GONE = "This goal's mode no longer includes this step."
PARKED = "This cycle hit an internal error and was parked."


@pytest.mark.asyncio
async def test_mode_changed_to_research_only_while_waiting_at_create_gate() -> None:
    env = await build("approval", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    await approve_pending(env, cycle.cycle_id, "evidence")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "create_gate")
    await env.store.set_mode(env.goal_id, "research_only", {})
    await approve_pending(env, cycle.cycle_id, "create")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("ended_at_ceiling", "creative")
    assert await env.last_summary(cycle.cycle_id) == MODE_GONE
    assert "start_creative" not in env.methods()
    assert "start_publication" not in env.methods()
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_mode_changed_to_research_only_at_the_evidence_gate_stops_before_the_brief() -> None:
    env = await build("approval", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "evidence_gate")
    await env.store.set_mode(env.goal_id, "research_only", {})
    await approve_pending(env, cycle.cycle_id, "evidence")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("ended_at_ceiling", "brief")
    assert await env.last_summary(cycle.cycle_id) == MODE_GONE
    assert (await env.store.list_notifications())[-1].summary == MODE_GONE
    assert [a.gate for a in await env.store.list_approvals()] == ["evidence"]
    assert "start_content_brief" not in env.methods()
    assert "start_creative" not in env.methods()
    await env.assert_clean_summaries(cycle.cycle_id)


class BrokenProgramPipeline(FakePipeline):
    """Raises on every research poll for one program; other programs work."""

    broken_program: str = ""

    async def start_intelligence(self, **kwargs):
        if kwargs["content_program_id"] == self.broken_program:
            raise RuntimeError("control plane exploded")
        return await super().start_intelligence(**kwargs)


@pytest.mark.asyncio
async def test_one_failing_cycle_does_not_stall_the_others_and_is_parked() -> None:
    env = await build("autonomous", publish=PUBLISH)
    broken_program = "00000000-0000-4000-8000-0000000000bb"
    pipeline = BrokenProgramPipeline(env.evidence)
    pipeline.register(WS, PROG, "n")
    pipeline.register(WS, broken_program, "n")
    pipeline.broken_program = broken_program
    env.orch._control = pipeline
    bad_goal = await env.store.create_goal(
        GoalSpec(workspace_id=WS, content_program_id=broken_program, niche="n", mode="autonomous")
    )
    bad = await env.orch.start_cycle(bad_goal.goal_id, OWNER)
    good = await env.orch.start_cycle(env.goal_id, OWNER)
    await env.orch.tick()
    assert (await env.store.get_cycle(good.cycle_id)).state == "completed"
    assert (await env.store.get_cycle(bad.cycle_id)).state == "running"
    await env.orch.tick()
    assert (await env.store.get_cycle(bad.cycle_id)).state == "running"
    await env.orch.tick()
    bad = await env.store.get_cycle(bad.cycle_id)
    assert bad.state == "held"
    events = await env.store.list_events(bad.cycle_id)
    assert events[-1].summary == PARKED
    assert events[-1].detail["error"] == "RuntimeError"  # its own words are in the log
    assert (await env.store.list_notifications())[-1].summary == PARKED


@pytest.mark.asyncio
async def test_failure_count_resets_after_a_successful_tick() -> None:
    env = await build("autonomous", publish=PUBLISH)
    env.pipeline.stall = {"research"}
    failing = {"on": False}
    original = env.pipeline.get_intelligence

    async def poll(job_id):
        if failing["on"]:
            raise RuntimeError("flaky")
        return await original(job_id)

    env.pipeline.get_intelligence = poll
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    await env.orch.tick()
    for outcome in (True, True, False, True, True):
        failing["on"] = outcome
        await env.orch.tick()
        assert (await env.store.get_cycle(cycle.cycle_id)).state == "running"
    failing["on"] = True
    await env.orch.tick()
    assert (await env.store.get_cycle(cycle.cycle_id)).state == "held"


@pytest.mark.asyncio
async def test_expiry_failure_does_not_stop_the_cycles() -> None:
    env = await build("autonomous", publish=PUBLISH)

    async def broken():
        raise RuntimeError("expiry broke")

    env.approvals.expire_due = broken
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    assert await env.orch.tick() == 1
    assert (await env.store.get_cycle(cycle.cycle_id)).state == "completed"


@pytest.mark.asyncio
async def test_stage_that_never_finishes_is_held_after_the_deadline() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    env.pipeline.stall = {"creative"}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("running", "creative")
    assert cycle.data["stage_started_at"] == env.clock.now.isoformat()
    env.clock.now += timedelta(seconds=899)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert cycle.state == "running"
    assert env.methods().count("start_creative") == 1
    env.clock.now += timedelta(seconds=2)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "creative")
    summaries = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert summaries[-2:] == ["The creative step has not finished after 15 minutes.", ASKED_CREATIVE]
    assert (await env.store.list_notifications())[-1].kind == "held"
    job_id = cycle.data["creative_job_id"]
    env.pipeline._creative_runs[job_id] = replace(env.pipeline._creative_runs[job_id], state="failed")
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    assert "stage_started_at" not in cycle.data
    # The run that was asked to stop has ended, so its stop request no longer describes the cycle.
    assert not {"halt_requested_at", "halted_stage", "halt_failed"} & set(cycle.data)
    cycle = await env.orch.advance(cycle.cycle_id)
    keys = [key for method, key in env.pipeline.calls if method == "start_creative"]
    assert len(keys) == 2 and len(set(keys)) == 2
    assert cycle.data["stage_started_at"] == env.clock.now.isoformat()
    await env.assert_clean_summaries(cycle.cycle_id)


async def _held_past_deadline(env: Env, stage: str) -> Cycle:
    env.pipeline.stall = {stage}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("running", stage)
    env.clock.now += timedelta(seconds=901)
    return await env.orch.advance(cycle.cycle_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["research", "creative"])
async def test_resume_refuses_while_the_earlier_run_is_still_going_and_reuses_it_once_it_succeeds(stage: str) -> None:
    env = await _spending_env()
    cycle = await _held_past_deadline(env, stage)
    assert (cycle.state, cycle.stage) == ("held", stage)
    job_id = _job_id(cycle, stage)
    # The deadline asked the run to stop; pretend it has not stopped yet.
    _runs(env, stage)[job_id] = replace(_runs(env, stage)[job_id], state="running")
    with pytest.raises(ValueError, match="The earlier run of this step has not stopped yet."):
        await env.orch.resume(cycle.cycle_id, OWNER)
    unchanged = await env.store.get_cycle(cycle.cycle_id)
    assert unchanged == cycle
    assert unchanged.data["attempts"] == {}
    _runs(env, stage)[job_id] = replace(_runs(env, stage)[job_id], state="succeeded")
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    assert cycle.state == "running"
    assert _job_id(cycle, stage) == job_id
    assert cycle.data["attempts"] == {}
    env.pipeline.stall = set()
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    assert env.methods().count(STARTS[stage]) == 1


@pytest.mark.asyncio
async def test_resume_after_research_stopped_researches_again() -> None:
    env = await _spending_env()
    cycle = await _held_past_deadline(env, "research")
    stopped = _job_id(cycle, "research")
    assert _runs(env, "research")[stopped].state == "cancelled"
    env.pipeline.stall = set()
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    assert not {"halt_requested_at", "halted_stage", "halt_failed"} & set(cycle.data)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert _job_id(cycle, "research") != stopped
    assert env.methods().count("start_intelligence") == 2


@pytest.mark.asyncio
async def test_publication_past_the_deadline_is_cancelled_when_held() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    cancelled = []
    original = env.pipeline.cancel_publication

    async def spy(job):
        cancelled.append(job)
        return await original(job)

    env.pipeline.cancel_publication = spy
    cycle = await _held_past_deadline(env, "publication")
    assert (cycle.state, cycle.stage) == ("held", "publication")
    assert cancelled == [cycle.data["publication_job_id"]]
    assert await env.last_summary(cycle.cycle_id) == "The publishing step was asked to stop."
    assert (await env.pipeline.get_publication(cycle.data["publication_job_id"])).state == "cancelled"
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert env.methods().count("start_publication") == 2
    assert len(cancelled) == 1


@pytest.mark.asyncio
async def test_mode_changed_to_draft_while_waiting_at_publish_gate_never_publishes() -> None:
    env = await build("approval", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    for gate in ("evidence", "create"):
        await approve_pending(env, cycle.cycle_id, gate)
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate")
    await env.store.set_mode(env.goal_id, "draft", {})
    await approve_pending(env, cycle.cycle_id, "publish")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("ended_at_ceiling", "publication")
    assert await env.last_summary(cycle.cycle_id) == MODE_GONE
    assert "start_publication" not in env.methods()


@pytest.mark.asyncio
async def test_mode_tightened_while_a_stage_is_running_lets_that_stage_finish() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    env.pipeline.stall = {"research"}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("running", "research")
    await env.store.set_mode(env.goal_id, "research_only", {})
    job_id = cycle.data["research_job_id"]
    env.pipeline._intelligence_runs[job_id] = replace(env.pipeline._intelligence_runs[job_id], state="succeeded")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "ended_at_ceiling"
    assert await env.last_summary(cycle.cycle_id) == "Research finished, and this goal's mode stops after research."


@pytest.mark.asyncio
async def test_person_evidence_request_includes_claims_an_ai_verified_earlier() -> None:
    env = await build("autonomous", ordinary_topic=True, publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    first = await env.orch.start_cycle(env.goal_id, OWNER)
    first = await env.orch.run_until_blocked(first.cycle_id)
    (ai_claim,) = env.evidence.verified
    new_claim = env.evidence.add(WS, PROG, "a new claim", supporting=1)
    await env.store.set_mode(env.goal_id, "approval", {})
    second = await env.orch.start_cycle(env.goal_id, OWNER)
    second = await env.orch.run_until_blocked(second.cycle_id)
    assert (second.state, second.stage) == ("waiting", "evidence_gate")
    own = [a for a in await env.store.list_approvals(cycle_id=second.cycle_id)]
    assert [a.gate for a in own] == ["evidence"]
    approval = own[0]
    assert approval.summary == "Check the 2 claims research found, including 1 an automated reviewer approved earlier."
    claims = {c["claim_id"]: c for c in approval.subject["claims"]}
    assert set(claims) == {ai_claim, new_claim}
    assert claims[ai_claim]["previously_reviewed_by"] == "ai:no-checks"
    assert "previously_reviewed_by" not in claims[new_claim]
    await approve_pending(env, second.cycle_id, "evidence")
    second = await env.orch.run_until_blocked(second.cycle_id)
    assert (second.state, second.stage) == ("waiting", "create_gate")
    assert env.evidence.reviewed_by == {ai_claim: "owner", new_claim: "owner"}
    await env.assert_clean_summaries(second.cycle_id)


@pytest.mark.asyncio
async def test_ai_approval_from_a_lost_save_is_not_reused_for_a_person_gate() -> None:
    env = await build("autonomous", publish=PUBLISH, store_cls=LosingStore)
    env.store.lose_when = lambda c: c.stage == "brief"
    original = env.evidence.verify_claims
    calls = {"n": 0}

    async def lost_verification(*args):
        # The lost step's verification did not land either, so the claim is still pending.
        calls["n"] += 1
        return 0 if calls["n"] == 1 else await original(*args)

    env.evidence.verify_claims = lost_verification
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert env.store.lost == 1
    assert (cycle.state, cycle.stage) == ("running", "evidence_gate")
    (ai_approval,) = await env.store.list_approvals()
    assert (ai_approval.status, ai_approval.decided_by) == ("approved", "ai:no-checks")
    await env.store.set_mode(env.goal_id, "approval", {})
    cycle = await env.orch.advance(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "evidence_gate")
    assert cycle.pending_approval_id != ai_approval.approval_id
    request = await env.store.get_approval(cycle.pending_approval_id)
    assert (request.approver_kind, request.status) == ("person", "pending")
    assert env.evidence.verified == set()


@pytest.mark.asyncio
async def test_pending_auto_leftover_is_cancelled_when_a_person_request_opens() -> None:
    env = await build("approval", publish=PUBLISH)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("running", "evidence_gate")
    claims = await _unchecked_views(env, cycle)
    leftover = await env.store.create_approval(
        workspace_id=WS, cycle_id=cycle.cycle_id, gate="evidence", approver_kind="auto",
        subject={"claims": claims}, summary="s", expires_at=env.clock.now + timedelta(days=1),
    )
    cycle = await env.orch.advance(cycle.cycle_id)
    assert cycle.state == "waiting" and cycle.pending_approval_id != leftover.approval_id
    gone = await env.store.get_approval(leftover.approval_id)
    assert (gone.status, gone.reason) == ("cancelled", "superseded by a person request")


async def _orphaned_auto_approval(env: Env):
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("running", "evidence_gate")
    claims = await _unchecked_views(env, cycle)
    await env.store.create_approval(
        workspace_id=WS, cycle_id=cycle.cycle_id, gate="evidence", approver_kind="auto",
        subject={"claims": claims}, summary="s", expires_at=env.clock.now + timedelta(days=1),
    )
    return cycle


@pytest.mark.asyncio
async def test_orphaned_auto_approval_is_reviewed_not_waited_on() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)
    cycle = await _orphaned_auto_approval(env)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert cycle.state != "waiting" and cycle.stage != "evidence_gate"
    summaries = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert not any("Waiting for a person" in s for s in summaries)
    evidence = [a for a in await env.store.list_approvals() if a.gate == "evidence"]
    assert len(evidence) == 1 and evidence[0].status == "approved"
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_escalated_approval_still_waits_for_person() -> None:
    env = await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)

    class Escalating:
        reviewer_id = "esc"

        async def review(self, gate, subject, summary):
            return AIVerdict("escalate", "unsure")

    env.approvals._ai = Escalating()
    cycle = await _orphaned_auto_approval(env)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "evidence_gate")
    evidence = [a for a in await env.store.list_approvals() if a.gate == "evidence"]
    assert len(evidence) == 1 and (evidence[0].status, evidence[0].approver_kind) == ("pending", "person")
    assert await env.last_summary(cycle.cycle_id) == "Waiting for a person to check the research claims."


ASKED_CREATIVE = "The creative step was asked to stop."
# The steps whose run can be asked to stop.
STOPPABLE = pytest.mark.parametrize("stage", ["research", "creative", "publication"])
STARTS = {"research": "start_intelligence", "creative": "start_creative"}
GETS = {"research": "get_intelligence", "creative": "get_creative", "publication": "get_publication"}
CANCELS = {"research": "cancel_intelligence", "creative": "cancel_creative", "publication": "cancel_publication"}
STEP_WORDS = {"research": "research", "creative": "creative", "publication": "publishing"}


async def _spending_env() -> Env:
    return await build("autonomous", publish=PUBLISH, max_cycle_spend_micros=1, creative_budget_id=BUDGET)


def _runs(env: Env, stage: str) -> dict[str, Any]:
    """The fake pipeline's runs of this stage, by job id."""
    runs: dict[str, dict[str, Any]] = {
        "research": env.pipeline._intelligence_runs,
        "creative": env.pipeline._creative_runs,
        "publication": env.pipeline._publication_runs,
    }
    return runs[stage]


def _job_id(cycle: Cycle, stage: str) -> str:
    return cycle.data[f"{stage}_job_id"]


def _asked(stage: str) -> str:
    return f"The {STEP_WORDS[stage]} step was asked to stop."


def _not_asked(stage: str) -> str:
    return f"The {STEP_WORDS[stage]} step could not be asked to stop; it may still be running."


async def _in_flight(env: Env, stage: str) -> Cycle:
    env.pipeline.stall = {stage}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("running", stage)
    return cycle


@STOPPABLE
@pytest.mark.asyncio
async def test_end_cycle_cancels_its_run(stage: str) -> None:
    env = await _spending_env()
    cycle = await _in_flight(env, stage)
    job_id = _job_id(cycle, stage)
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert (CANCELS[stage], job_id) in env.pipeline.calls
    assert _runs(env, stage)[job_id].state == "cancelled"
    assert cycle.state == "stopped"
    assert cycle.data["halted_stage"] == stage
    assert "halt_requested_at" in cycle.data
    summaries = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert _asked(stage) in summaries
    await env.assert_clean_summaries(cycle.cycle_id)


@STOPPABLE
@pytest.mark.asyncio
async def test_stop_goal_cancels_its_run(stage: str) -> None:
    env = await _spending_env()
    cycle = await _in_flight(env, stage)
    job_id = _job_id(cycle, stage)
    await env.orch.stop_goal(env.goal_id, OWNER)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert cycle.state == "stopped"
    assert (CANCELS[stage], job_id) in env.pipeline.calls
    assert _runs(env, stage)[job_id].state == "cancelled"
    assert cycle.data["halted_stage"] == stage
    assert _asked(stage) in [e.summary for e in await env.store.list_events(cycle.cycle_id)]


def _unreachable(env: Env, stage: str) -> Callable[[], None]:
    """Make asking this stage's run to stop fail, until the returned function is called."""
    working = getattr(env.pipeline, CANCELS[stage])

    async def unreachable(job_id):
        raise RPCError("workflow service unavailable", RPCStatusCode.UNAVAILABLE, b"")

    setattr(env.pipeline, CANCELS[stage], unreachable)
    return lambda: setattr(env.pipeline, CANCELS[stage], working)


async def _stop_lines(env: Env, cycle_id: str) -> list[str]:
    return [e.summary for e in await env.store.list_events(cycle_id) if e.kind in ("stop_requested", "stop_failed")]


@STOPPABLE
@pytest.mark.asyncio
async def test_ending_a_held_cycle_does_not_ask_its_run_twice(stage: str) -> None:
    env = await _spending_env()
    env.pipeline.slow_cancel = True
    held = await _held_past_deadline(env, stage)
    assert (held.state, await _stop_lines(env, held.cycle_id)) == ("held", [_asked(stage)])
    env.clock.now += timedelta(minutes=2)
    cycle = await env.orch.end(held.cycle_id, OWNER)
    assert cycle.state == "stopped"
    assert env.methods().count(CANCELS[stage]) == 1
    assert await _stop_lines(env, cycle.cycle_id) == [_asked(stage)]
    # The run is still stopping, since when it was asked.
    assert cycle.data["halt_requested_at"] == held.data["halt_requested_at"]


@STOPPABLE
@pytest.mark.asyncio
async def test_ending_a_held_cycle_asks_its_run_again_when_that_failed(stage: str) -> None:
    env = await _spending_env()
    restore = _unreachable(env, stage)
    cycle = await _held_past_deadline(env, stage)
    assert (cycle.state, cycle.data["halt_failed"]) == ("held", True)
    restore()
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert cycle.state == "stopped"
    assert _runs(env, stage)[_job_id(cycle, stage)].state == "cancelled"
    assert await _stop_lines(env, cycle.cycle_id) == [_not_asked(stage), _asked(stage)]


@STOPPABLE
@pytest.mark.asyncio
async def test_ending_a_stopped_cycle_again_asks_its_run_again_until_a_request_goes_out(stage: str) -> None:
    env = await _spending_env()
    env.pipeline.slow_cancel = True
    cycle = await _in_flight(env, stage)
    restore = _unreachable(env, stage)
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert (cycle.state, cycle.data["halt_failed"]) == ("stopped", True)

    # Each try says how it went, also when it fails again.
    env.clock.now += timedelta(minutes=1)
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert await _stop_lines(env, cycle.cycle_id) == [_not_asked(stage)] * 2
    assert cycle.data["halt_requested_at"] == env.clock.now.isoformat()

    restore()
    env.clock.now += timedelta(minutes=1)
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert (cycle.state, "halt_failed" in cycle.data) == ("stopped", False)
    assert cycle.data["halt_requested_at"] == env.clock.now.isoformat()
    assert await _stop_lines(env, cycle.cycle_id) == [_not_asked(stage), _not_asked(stage), _asked(stage)]

    # The request is on its way: pressing again adds nothing, and the cycle stopped only once.
    before = await env.store.list_events(cycle.cycle_id)
    for _ in range(3):
        assert await env.orch.end(cycle.cycle_id, OWNER) == cycle
    assert await env.store.list_events(cycle.cycle_id) == before
    assert env.methods().count(CANCELS[stage]) == 1
    assert [e.kind for e in before].count("stopped") == 1
    await env.assert_clean_summaries(cycle.cycle_id)


@STOPPABLE
@pytest.mark.parametrize("ended", ["succeeded", "gone"])
@pytest.mark.asyncio
async def test_ending_again_asks_nothing_of_a_run_that_is_over(stage: str, ended: str) -> None:
    env = await _spending_env()
    cycle = await _in_flight(env, stage)
    restore = _unreachable(env, stage)
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    restore()
    job_id = _job_id(cycle, stage)
    if ended == "succeeded":
        _runs(env, stage)[job_id] = replace(_runs(env, stage)[job_id], state="succeeded")
    else:
        async def nothing_to_signal(job):
            return None

        # Its job row says it runs, but Temporal knows no such workflow.
        setattr(env.pipeline, CANCELS[stage], nothing_to_signal)
    before = await env.store.list_events(cycle.cycle_id)
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert await env.store.list_events(cycle.cycle_id) == before
    assert CANCELS[stage] not in env.methods()
    # Nothing is left to stop, so the failed request no longer describes the cycle.
    assert not {"halt_requested_at", "halted_stage", "halt_failed"} & set(cycle.data)


@STOPPABLE
@pytest.mark.asyncio
async def test_a_stage_past_its_deadline_is_asked_to_stop(stage: str) -> None:
    env = await _spending_env()
    cycle = await _held_past_deadline(env, stage)
    assert (cycle.state, cycle.stage) == ("held", stage)
    job_id = _job_id(cycle, stage)
    assert (CANCELS[stage], job_id) in env.pipeline.calls
    assert _runs(env, stage)[job_id].state == "cancelled"
    assert cycle.data["halted_stage"] == stage
    # The timeline says so, the same way an end or a stop does.
    late = f"The {STEP_WORDS[stage]} step has not finished after 15 minutes."
    summaries = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    # Research costs nothing, so it is tried again by itself.
    again = ["Trying again at 00:16 UTC (1 of 3)."] if stage == "research" else []
    assert summaries[-2 - len(again) :] == [late, *again, _asked(stage)]
    assert cycle.data["held_reason"] == late
    await env.assert_clean_summaries(cycle.cycle_id)


@STOPPABLE
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        RPCError("workflow execution is unavailable", RPCStatusCode.UNAVAILABLE, b""),
        RuntimeError("connection reset"),
        KeyError("job-1"),
        ValueError("cannot cancel"),
    ],
    ids=["rpc", "runtime", "key", "value"],
)
async def test_end_stops_the_cycle_even_when_asking_its_run_to_stop_fails(stage: str, error, caplog) -> None:
    env = await _spending_env()
    cycle = await _in_flight(env, stage)

    async def broken(job_id):
        raise error

    setattr(env.pipeline, CANCELS[stage], broken)
    with caplog.at_level(logging.ERROR, logger="salience.base.orchestrator"):
        cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert cycle.state == "stopped"
    assert (cycle.data["halted_stage"], cycle.data["halt_failed"]) == (stage, True)
    assert cycle.data["halt_requested_at"] == env.clock.now.isoformat()
    summaries = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert _not_asked(stage) in summaries
    assert _asked(stage) not in summaries
    assert any(stage in r.getMessage() for r in caplog.records)
    await env.assert_clean_summaries(cycle.cycle_id)


@STOPPABLE
@pytest.mark.asyncio
async def test_stopped_goal_stops_the_cycle_even_when_asking_its_run_to_stop_fails(stage: str) -> None:
    env = await _spending_env()
    cycle = await _in_flight(env, stage)

    async def broken(job_id):
        raise RPCError("deadline exceeded", RPCStatusCode.DEADLINE_EXCEEDED, b"")

    setattr(env.pipeline, CANCELS[stage], broken)
    await env.orch.stop_goal(env.goal_id, OWNER)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert cycle.state == "stopped"
    assert _not_asked(stage) in [e.summary for e in await env.store.list_events(cycle.cycle_id)]


@STOPPABLE
@pytest.mark.asyncio
async def test_unreadable_run_is_still_asked_to_stop(stage: str) -> None:
    env = await _spending_env()
    env.pipeline.slow_cancel = True
    cycle = await _in_flight(env, stage)
    job_id = _job_id(cycle, stage)

    async def unreadable(job):
        raise RuntimeError("database down")

    setattr(env.pipeline, GETS[stage], unreadable)
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert cycle.state == "stopped"
    assert (CANCELS[stage], job_id) in env.pipeline.calls
    assert _asked(stage) in [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert "halt_failed" not in cycle.data


@STOPPABLE
@pytest.mark.asyncio
async def test_nothing_sent_to_stop_is_not_reported_as_asked(stage: str) -> None:
    env = await _spending_env()
    cycle = await _in_flight(env, stage)

    async def nothing_to_signal(job_id):
        # Like a job row whose workflow never started: there was nothing to ask.
        return None

    setattr(env.pipeline, CANCELS[stage], nothing_to_signal)
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert cycle.state == "stopped"
    summaries = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert _asked(stage) not in summaries and _not_asked(stage) not in summaries
    assert "halted_stage" not in cycle.data


@STOPPABLE
@pytest.mark.asyncio
async def test_halt_ignores_a_finished_run(stage: str) -> None:
    env = await _spending_env()
    cycle = await _in_flight(env, stage)
    job_id = _job_id(cycle, stage)
    _runs(env, stage)[job_id] = replace(_runs(env, stage)[job_id], state="succeeded")
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert cycle.state == "stopped"
    assert CANCELS[stage] not in env.methods()
    assert _runs(env, stage)[job_id].state == "succeeded"
    assert "halted_stage" not in cycle.data


@pytest.mark.asyncio
async def test_a_step_the_cycle_has_left_is_not_asked_to_stop() -> None:
    # Its run succeeded, or the cycle would not have moved on; a failed read does not make it run again.
    env = await _spending_env()
    cycle = await _in_flight(env, "creative")

    async def unreachable(job_id):
        raise RuntimeError("database down")

    env.pipeline.get_intelligence = env.pipeline.cancel_intelligence = unreachable
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    summaries = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert _asked("creative") in summaries
    assert _asked("research") not in summaries and _not_asked("research") not in summaries


async def _waiting_evidence(env: Env, cycle_id: str | None = None):
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "evidence_gate")
    return cycle, await env.store.get_approval(cycle.pending_approval_id)


async def _decide(env: Env, approval, action: str, ids=()):
    await env.approvals.decide(
        approval.approval_id, actor=OWNER, action=action, reason="because",
        subject_sha256=approval.subject_sha256, rejected_claim_ids=list(ids),
    )


@pytest.mark.asyncio
async def test_approve_with_some_claims_rejected_marks_only_those() -> None:
    env = await build("approval", claims=3)
    cycle, approval = await _waiting_evidence(env)
    bad, *good = [c["claim_id"] for c in approval.subject["claims"]]
    await _decide(env, approval, "approve", [bad])
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "create_gate")
    assert env.evidence.rejected == {bad}
    assert env.evidence.verified == set(good)
    events = await env.store.list_events(cycle.cycle_id)
    approved = next(e for e in events if e.kind == "approval_approved")
    assert approved.summary == "The evidence check was approved; 2 claims kept, 1 turned down."
    assert len(approved.detail["turned_down"]) == 1
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_reject_with_ids_leaves_the_rest_as_it_was() -> None:
    env = await build("autonomous", ordinary_topic=True, claims=2)
    first = await env.orch.start_cycle(env.goal_id, OWNER)
    await env.orch.run_until_blocked(first.cycle_id)
    ai_verified = set(env.evidence.verified)
    assert len(ai_verified) == 2
    await env.store.set_mode(env.goal_id, "approval", {})
    cycle, approval = await _waiting_evidence(env)
    bad, keep = [c["claim_id"] for c in approval.subject["claims"]]
    await _decide(env, approval, "reject", [bad])
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "rejected"
    assert env.evidence.rejected == {bad}
    assert env.evidence.verified == {keep}
    assert await _statuses(env, bad, keep) == {bad: "rejected", keep: "verified"}
    events = await env.store.list_events(cycle.cycle_id)
    rejected = next(e for e in events if e.kind == "rejected")
    assert len(rejected.detail["kept"]) == 1 and len(rejected.detail["turned_down"]) == 1
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_reject_without_ids_marks_nothing() -> None:
    env = await build("approval", claims=2)
    cycle, approval = await _waiting_evidence(env)
    await _decide(env, approval, "reject")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "rejected"
    assert env.evidence.rejected == set()
    assert await env.last_summary(cycle.cycle_id) == NOTHING_MARKED
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_rejected_claim_not_asked_next_cycle() -> None:
    env = await build("approval", ordinary_topic=True, claims=2)
    cycle, approval = await _waiting_evidence(env)
    bad, keep = [c["claim_id"] for c in approval.subject["claims"]]
    await _decide(env, approval, "reject", [bad])
    await env.orch.run_until_blocked(cycle.cycle_id)
    second, approval2 = await _waiting_evidence(env)
    assert [c["claim_id"] for c in approval2.subject["claims"]] == [keep]


@pytest.mark.asyncio
async def test_autonomous_goal_never_approves_a_person_rejected_claim() -> None:
    env = await build("approval", ordinary_topic=True, claims=2)
    cycle, approval = await _waiting_evidence(env)
    bad, keep = [c["claim_id"] for c in approval.subject["claims"]]
    await _decide(env, approval, "reject", [bad])
    await env.orch.run_until_blocked(cycle.cycle_id)
    await env.store.set_mode(env.goal_id, "autonomous", {})
    second = await env.orch.start_cycle(env.goal_id, OWNER)
    await env.orch.run_until_blocked(second.cycle_id)
    assert bad not in env.evidence.verified
    assert env.evidence.verified == {keep}


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["approval", "autonomous"])
async def test_all_claims_rejected_holds_cycle(mode) -> None:
    env = await build("approval", ordinary_topic=True, claims=1)
    cycle, approval = await _waiting_evidence(env)
    (only,) = [c["claim_id"] for c in approval.subject["claims"]]
    await _decide(env, approval, "reject", [only])
    await env.orch.run_until_blocked(cycle.cycle_id)
    await env.store.set_mode(env.goal_id, mode, {})
    second = await env.orch.start_cycle(env.goal_id, OWNER)
    second = await env.orch.run_until_blocked(second.cycle_id)
    assert second.state == "ended_empty"
    assert await env.last_summary(second.cycle_id) == EVERY_CLAIM_TURNED_DOWN


@pytest.mark.asyncio
async def test_recheck_carries_real_counts() -> None:
    env = await build("autonomous", claims=0)
    claim = env.evidence.add(WS, PROG, "strong claim", supporting=3, contradicting=0)
    env.pipeline.stable_claims.add(claim)
    first = await env.orch.start_cycle(env.goal_id, OWNER)
    await env.orch.run_until_blocked(first.cycle_id)
    assert claim in env.evidence.verified
    await env.store.set_mode(env.goal_id, "approval", {})
    _, approval = await _waiting_evidence(env)
    (view,) = approval.subject["claims"]
    assert (view["supporting"], view["contradicting"]) == (3, 0)


@pytest.mark.asyncio
async def test_person_rejection_survives_ending_the_cycle_before_it_advances() -> None:
    env = await build("approval", ordinary_topic=True, publish=PUBLISH)
    cycle, approval = await _waiting_evidence(env)
    (claim_id,) = [c["claim_id"] for c in approval.subject["claims"]]
    await env.approvals.decide(
        approval.approval_id,
        actor=Actor("reviewer", "robin"),
        action="reject",
        reason="wrong",
        subject_sha256=approval.subject_sha256,
        rejected_claim_ids=[claim_id],
    )
    # The owner ends the cycle before the runner applies the decision.
    await env.orch.end(cycle.cycle_id, OWNER)
    assert env.evidence.rejected == {claim_id}
    # Later the goal runs on its own: automation never approves the claim the person turned down.
    await env.store.set_mode(env.goal_id, "autonomous", {})
    second = await _run_cycle(env)
    assert claim_id not in env.evidence.verified
    assert second.state == "ended_empty"
    assert await env.last_summary(second.cycle_id) == EVERY_CLAIM_TURNED_DOWN


async def _park_on_decision(env: Env, cycle_id: str) -> None:
    """Applying the decision fails on three ticks in a row, so the cycle is parked."""
    original = env.evidence.reject_claims

    async def broken(*args):
        raise RuntimeError("database down")

    env.evidence.reject_claims = broken
    for _ in range(3):
        await env.orch.tick()
    env.evidence.reject_claims = original
    parked = await env.store.get_cycle(cycle_id)
    assert (parked.state, await env.last_summary(cycle_id)) == ("held", PARKED)


@pytest.mark.asyncio
async def test_person_rejection_survives_parking_and_resuming() -> None:
    env = await build("approval", claims=2)
    cycle, approval = await _waiting_evidence(env)
    bad, keep = [c["claim_id"] for c in approval.subject["claims"]]
    await _decide(env, approval, "reject", [bad])
    await _park_on_decision(env, cycle.cycle_id)
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    # Their answer was a no to the request, so nobody is asked about the rest of it.
    assert (cycle.state, len(await env.store.list_approvals())) == ("rejected", 1)
    assert keep not in env.evidence.verified
    assert env.evidence.rejected == {bad}


@pytest.mark.asyncio
async def test_person_approval_with_rejections_survives_parking_and_resuming() -> None:
    env = await build("approval", claims=2)
    cycle, approval = await _waiting_evidence(env)
    bad, good = [c["claim_id"] for c in approval.subject["claims"]]
    await _decide(env, approval, "approve", [bad])
    await _park_on_decision(env, cycle.cycle_id)
    await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    # Nobody is asked about the kept claim again, and the turned-down one stays rejected.
    assert (cycle.state, cycle.stage) == ("waiting", "create_gate")
    gates = [a.gate for a in await env.store.list_approvals(cycle_id=cycle.cycle_id)]
    assert gates.count("evidence") == 1
    assert (env.evidence.rejected, env.evidence.verified) == ({bad}, {good})


@pytest.mark.asyncio
async def test_person_reject_with_ids_leaves_the_rest_at_decision_time() -> None:
    env = await build("autonomous", ordinary_topic=True, claims=2)
    first = await env.orch.start_cycle(env.goal_id, OWNER)
    await env.orch.run_until_blocked(first.cycle_id)
    await env.store.set_mode(env.goal_id, "approval", {})
    cycle, approval = await _waiting_evidence(env)
    bad, keep = [c["claim_id"] for c in approval.subject["claims"]]
    await _decide(env, approval, "reject", [bad])
    # Before the runner applies anything. The claim that an automated reviewer kept was not spoken of, so it stays kept.
    assert (env.evidence.rejected, env.evidence.verified) == ({bad}, {keep})
    await env.orch.end(cycle.cycle_id, OWNER)
    assert await _statuses(env, bad, keep) == {bad: "rejected", keep: "verified"}


USED_UP = "The goal's budget is used up."
SET_ASIDE = (
    "The goal's budget is set aside for other unfinished cycles that draw on it; "
    "see `content base status` and end one to free it."
)
BUDGET_UNAVAILABLE = "This goal's budget is missing or closed."
UNKNOWN_BUDGET = "00000000-0000-4000-8000-000000000006"
NO_ALLOWANCE = "This cycle has no spending allowance."


async def _waiting_create(env: Env) -> Cycle:
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    await approve_pending(env, cycle.cycle_id, "evidence")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "create_gate")
    return cycle


async def _run_cycle(env: Env) -> Cycle:
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    return await env.orch.run_until_blocked(cycle.cycle_id)


@pytest.mark.asyncio
async def test_create_gate_subject_carries_cycle_ceiling() -> None:
    env = await build(
        "approval", publish=PUBLISH, max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET, goal_limit=5_000_000
    )
    cycle = await _waiting_create(env)
    approval = await env.store.get_approval(cycle.pending_approval_id)
    budget_id = cycle.data["cycle_budget_id"]
    assert budget_id != BUDGET
    assert approval.subject == {
        "brief_id": cycle.data["brief_id"],
        "dry_run": False,
        "max_cycle_spend_micros": 1_000_000,
        "cycle_budget_id": budget_id,
        "cycle_limit_micros": 1_000_000,
    }
    assert approval.status == "pending"
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_evidence_and_publish_subjects_keep_their_stored_shape() -> None:
    env = await build("approval", publish=PUBLISH, max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET)
    cycle, evidence = await _waiting_evidence(env)
    (claim_id,) = env.evidence._claims
    assert evidence.subject == {"claims": [{"claim_id": claim_id, "text": "claim 0", "supporting": 1, "contradicting": 0}]}
    for gate in ("evidence", "create"):
        await approve_pending(env, cycle.cycle_id, gate)
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate")
    publish = await env.store.get_approval(cycle.pending_approval_id)
    assert publish.subject == {
        "ready_package_id": cycle.data["ready_package_id"],
        "publisher_account_id": ACCT,
        "platform": "fixture",
        "destination": "fixture://account",
        "locale": "en",
        "territory": "global",
        "visibility": "private",
        "capability_profile_version": 1,
    }


@pytest.mark.asyncio
async def test_dry_run_create_subject_is_unchanged() -> None:
    env = await build("approval", publish=PUBLISH, creative_budget_id=BUDGET)
    cycle = await _waiting_create(env)
    approval = await env.store.get_approval(cycle.pending_approval_id)
    assert approval.subject == {"brief_id": cycle.data["brief_id"], "dry_run": True, "max_cycle_spend_micros": 0}
    assert "cycle_budget_id" not in cycle.data
    assert await env.budgets.cycle_spend(cycle.cycle_id) is None


async def _creative_running(env: Env) -> Cycle:
    """A cycle whose creative run is still going, so its budget stays open."""
    env.pipeline.stall = {"creative"}
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("running", "creative")
    return cycle


async def _finish_creative(env: Env, cycle: Cycle) -> Cycle:
    job_id = cycle.data["creative_job_id"]
    env.pipeline._creative_runs[job_id] = replace(env.pipeline._creative_runs[job_id], state="succeeded")
    return await env.orch.run_until_blocked(cycle.cycle_id)


@pytest.mark.asyncio
async def test_budget_held_by_a_running_sibling_holds_the_cycle_as_set_aside() -> None:
    env = await build("draft", ordinary_topic=True, max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET, goal_limit=1_000_000)
    await _creative_running(env)
    second = await _run_cycle(env)
    assert (second.state, second.stage) == ("held", "create_gate")
    assert await env.last_summary(second.cycle_id) == SET_ASIDE
    assert second.data["held_reason"] == SET_ASIDE
    assert "cycle_budget_id" not in second.data
    assert [a for a in await env.store.list_approvals(cycle_id=second.cycle_id) if a.gate == "create"] == []
    assert env.methods().count("start_creative") == 1
    await env.assert_clean_summaries(second.cycle_id)


async def _to_create_gate(env: Env) -> Cycle:
    """Start a cycle and answer its evidence request, if it asks one, so it waits at the create gate."""
    cycle = await _run_cycle(env)
    if (cycle.state, cycle.stage) == ("waiting", "evidence_gate"):
        await approve_pending(env, cycle.cycle_id, "evidence")
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    return cycle


@pytest.mark.asyncio
async def test_budget_held_by_unanswered_cycles_reads_as_set_aside_not_used_up() -> None:
    env = await build(
        "approval", ordinary_topic=True, publish=PUBLISH, max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET, goal_limit=2_000_000
    )
    first, second = [await _to_create_gate(env) for _ in range(2)]
    assert [(c.state, c.stage) for c in (first, second)] == [("waiting", "create_gate")] * 2
    # Nobody answers: both requests expire and their cycles are held, each still holding its share.
    env.clock.now += timedelta(days=2)
    await env.orch.tick()
    assert (await env.store.get_cycle(first.cycle_id)).state == "held"
    third = await _to_create_gate(env)
    assert (third.state, third.stage) == ("held", "create_gate")
    assert await env.last_summary(third.cycle_id) == SET_ASIDE
    assert sum(r.committed_micros for r in env.budgets._cycles.values()) == 0
    await env.assert_clean_summaries(third.cycle_id)
    # Ending one held cycle frees its share, as the sentence says.
    await env.orch.end(first.cycle_id, OWNER)
    third = await env.orch.resume(third.cycle_id, OWNER)
    assert (third.state, third.stage) == ("waiting", "create_gate")
    assert third.data["cycle_budget_id"]


@pytest.mark.asyncio
async def test_just_finished_sibling_does_not_hold_the_next_cycle() -> None:
    env = await build("draft", ordinary_topic=True, max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET, goal_limit=1_000_000)
    first = await _run_cycle(env)
    assert first.state == "ended_at_ceiling"
    # No tick ran, so the first cycle's budget is still open when the second reaches the create gate.
    second = await _run_cycle(env)
    assert second.state == "ended_at_ceiling"
    assert second.data["cycle_budget_id"] != first.data["cycle_budget_id"]
    assert USED_UP not in [e.summary for e in await env.store.list_events(second.cycle_id)]
    assert env.methods().count("start_creative") == 2


@pytest.mark.asyncio
async def test_finished_sibling_that_spent_the_whole_budget_still_holds() -> None:
    env = await build("draft", ordinary_topic=True, max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET, goal_limit=1_000_000)
    first = await _creative_running(env)
    env.budgets.record_spend(first.cycle_id, 1_000_000)
    first = await _finish_creative(env, first)
    assert first.state == "ended_at_ceiling"
    second = await _run_cycle(env)
    assert (second.state, second.stage) == ("held", "create_gate")
    assert await env.last_summary(second.cycle_id) == USED_UP


@pytest.mark.asyncio
async def test_held_cycle_resumes_once_the_budget_frees_up() -> None:
    env = await build("draft", ordinary_topic=True, max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET, goal_limit=1_000_000)
    first = await _creative_running(env)
    second = await _run_cycle(env)
    assert second.state == "held"
    env.pipeline.stall = set()
    first = await _finish_creative(env, first)
    assert first.state == "ended_at_ceiling"
    second = await env.orch.resume(second.cycle_id, OWNER)
    second = await env.orch.run_until_blocked(second.cycle_id)
    assert second.state == "ended_at_ceiling"
    assert second.data["cycle_budget_id"] != first.data["cycle_budget_id"]
    await env.assert_clean_summaries(second.cycle_id)


@pytest.mark.asyncio
async def test_tick_closes_finished_cycle_budgets() -> None:
    env = await build("draft", max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET)
    first = await _run_cycle(env)
    assert first.state == "ended_at_ceiling"
    closed: list[int] = []
    original = env.budgets.close_finished

    async def spy() -> int:
        closed.append(await original())
        return closed[-1]

    env.budgets.close_finished = spy
    await env.orch.tick()
    assert closed == [1]


@pytest.mark.asyncio
async def test_missing_goal_budget_holds_with_its_own_sentence() -> None:
    env = await build("draft", max_cycle_spend_micros=1_000_000, creative_budget_id=UNKNOWN_BUDGET)
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("held", "create_gate")
    assert await env.last_summary(cycle.cycle_id) == BUDGET_UNAVAILABLE
    assert cycle.data["held_reason"] == BUDGET_UNAVAILABLE
    assert [a for a in await env.store.list_approvals(cycle_id=cycle.cycle_id) if a.gate == "create"] == []
    assert "start_creative" not in env.methods()
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_tick_advances_cycles_when_closing_budgets_fails() -> None:
    env = await build("autonomous", publish=PUBLISH)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)

    async def broken() -> int:
        raise RuntimeError("database down")

    env.budgets.close_finished = broken
    assert await env.orch.tick() == 1
    assert (await env.store.get_cycle(cycle.cycle_id)).state == "completed"


@pytest.mark.asyncio
async def test_creative_starts_with_cycle_budget() -> None:
    env = await build("draft", max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET)
    cycle = await _run_cycle(env)
    assert cycle.state == "ended_at_ceiling"
    run = env.pipeline._creative_runs[cycle.data["creative_job_id"]]
    assert run.output["budget_id"] == cycle.data["cycle_budget_id"]
    assert run.output["budget_id"] != BUDGET
    assert run.dry_run is False


@pytest.mark.asyncio
async def test_dry_run_creative_keeps_the_goal_budget() -> None:
    env = await build("draft", creative_budget_id=BUDGET)
    cycle = await _run_cycle(env)
    assert cycle.state == "completed"
    run = env.pipeline._creative_runs[cycle.data["creative_job_id"]]
    assert (run.output["budget_id"], run.dry_run) == (BUDGET, True)
    assert "cycle_budget_id" not in cycle.data


@pytest.mark.asyncio
async def test_spending_creative_without_cycle_budget_does_not_start() -> None:
    env = await build("draft", max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    # A cycle that passed the create gate without a cycle budget (from before cycle budgets existed).
    cycle = await env.store.save_cycle(
        replace(cycle, stage="creative", data={"attempts": {}, "brief_id": "brief-1"}), []
    )
    cycle = await env.orch.advance(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "creative")
    assert "start_creative" not in env.methods()
    assert await env.last_summary(cycle.cycle_id) == (
        "The creative step could not start: this cycle has no spending allowance."
    )


@pytest.mark.asyncio
async def test_spend_rule_refuses_missing_allowance() -> None:
    spec = GoalSpec(
        workspace_id=WS, content_program_id=PROG, niche="n", max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET
    )
    subject = {"brief_id": "b", "dry_run": False, "max_cycle_spend_micros": 1_000_000}
    assert spend_rule(spec, subject) == NO_ALLOWANCE
    assert spend_rule(spec, {**subject, "cycle_limit_micros": 5}) == NO_ALLOWANCE
    assert spend_rule(spec, {**subject, "cycle_budget_id": BUDGET, "cycle_limit_micros": 0}) == NO_ALLOWANCE
    assert spend_rule(spec, {**subject, "cycle_budget_id": BUDGET, "cycle_limit_micros": 5}) is None
    dry = GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n")
    assert spend_rule(dry, {"brief_id": "b", "dry_run": True, "max_cycle_spend_micros": 0}) is None
    env = await build("autonomous", max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET)
    goal = await env.store.get_goal(env.goal_id)
    cycle = await env.store.create_cycle(env.goal_id, [])
    approval = await env.approvals.open(goal, cycle.cycle_id, "create", subject, "Allow the video to be made.")
    assert (approval.status, approval.decided_by, approval.reason) == ("rejected", "rule:spend_rule", NO_ALLOWANCE)


@pytest.mark.asyncio
async def test_spend_line_after_creative() -> None:
    env = await build("draft", max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET)
    env.pipeline.stall = {"creative"}
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("running", "creative")
    env.budgets.record_spend(cycle.cycle_id, 420_000)
    job_id = cycle.data["creative_job_id"]
    env.pipeline._creative_runs[job_id] = replace(env.pipeline._creative_runs[job_id], state="succeeded")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "ended_at_ceiling"
    last = (await env.store.list_events(cycle.cycle_id))[-1]
    assert last.summary == (
        "The video was made, and this goal's mode stops before publishing. Spent $0.42 of $1.00."
    )
    assert (last.detail["spent_micros"], last.detail["limit_micros"]) == (420_000, 1_000_000)
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_spend_line_when_the_video_is_ready_to_publish() -> None:
    env = await build("approval", publish=PUBLISH, max_cycle_spend_micros=2_000_000, creative_budget_id=BUDGET)
    cycle = await _waiting_create(env)
    await approve_pending(env, cycle.cycle_id, "create")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate")
    ready = next(e for e in await env.store.list_events(cycle.cycle_id) if e.summary.startswith("The video is ready."))
    assert ready.summary == "The video is ready. Spent $0.00 of $2.00."


INTENT = VideoIntent(
    objective="Show a craft technique", visual_style="documentary", audience="beginners",
    language="en", region="IE", duration_seconds=60, required_actions=("Show the artisan working",),
    requires_subject_motion=True, allow_still_fallback=False,
)


VIDEO_PLAN_READY = (
    "The production plan is ready; this stack cannot yet check rendered shots against the video's intent, "
    "so it made no video."
)


@pytest.mark.asyncio
async def test_creative_refusal_of_a_video_intent_says_the_plan_is_ready() -> None:
    env = await build("draft", video_intent=INTENT)
    env.pipeline.creative_state = "denied"
    env.pipeline.creative_denial = "video_intent_production_unavailable"
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("held", "creative")
    events = await env.store.list_events(cycle.cycle_id)
    assert events[-1].summary == VIDEO_PLAN_READY
    assert cycle.data["held_reason"] == VIDEO_PLAN_READY
    assert events[-1].detail["reason"] == "video_intent_production_unavailable"
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_max_cycles_refuses_extra_cycle() -> None:
    env = await build("research_only", max_cycles=1)
    await env.orch.start_cycle(env.goal_id, OWNER)
    with pytest.raises(CycleLimitReached, match="^This goal has used all its cycles\\.$"):
        await env.orch.start_cycle(env.goal_id, OWNER)
    assert len(await env.store.list_cycles(env.goal_id)) == 1


@pytest.mark.asyncio
async def test_research_passes_video_intent() -> None:
    env = await build("research_only", video_intent=INTENT)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    await env.orch.run_until_blocked(cycle.cycle_id)
    assert env.pipeline.video_intents == [INTENT.model_dump(mode="json")]


@pytest.mark.asyncio
async def test_checked_brief_keeps_the_research_runs_video_intent() -> None:
    # No second run: the checked brief is the research run's brief, so it keeps the intent research used.
    env = await build("draft", video_intent=INTENT)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert env.pipeline.video_intents == [INTENT.model_dump(mode="json")]
    assert env.pipeline.brief_video_intents == []
    brief = await env.pipeline.get_content_brief(cycle.data["brief_id"])
    assert brief is not None and brief.content["video_intent"] == INTENT.model_dump(mode="json")


@pytest.mark.asyncio
async def test_checked_brief_without_video_intent_has_none() -> None:
    env = await build("draft")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert env.pipeline.brief_video_intents == []
    brief = await env.pipeline.get_content_brief(cycle.data["brief_id"])
    assert brief is not None and "video_intent" not in brief.content


def _checked_briefs(env: Env) -> list[str]:
    """The research run ids the brief step asked a checked brief for, in order."""
    return [key for method, key in env.pipeline.calls if method == "issue_checked_brief"]


async def _research_stalled(env: Env) -> tuple[Cycle, str]:
    """A cycle whose research run is still going; returns the cycle and the run's id."""
    env.pipeline.stall = {"research"}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("running", "research")
    return cycle, cycle.data["research_job_id"]


def _finish_research(
    env: Env, job_id: str, *, drop: str | None = None, state: str = "succeeded", **output_changes: object
) -> None:
    run = env.pipeline._intelligence_runs[job_id]
    output = {key: value for key, value in run.output.items() if key != drop} | output_changes
    env.pipeline._intelligence_runs[job_id] = replace(run, state=state, output=output)


# The ways a research run's output can fail to list its claim ids; the gate and the brief step read them alike.
UNLISTED_CLAIMS = pytest.mark.parametrize(
    "unlisted",
    [{"drop": "claim_ids"}, {"claim_ids": None}, {"claim_ids": "c1"}, {"claim_ids": [1]}],
    ids=["missing", "none", "text", "ints"],
)


@pytest.mark.asyncio
async def test_brief_stage_never_starts_a_second_research_run() -> None:
    env = await build("draft")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    assert "start_content_brief" not in env.methods()
    assert env.methods().count("start_intelligence") == 1
    assert _checked_briefs(env) == [cycle.data["research_job_id"]]
    assert "brief_job_id" not in cycle.data
    brief = await env.pipeline.get_content_brief(cycle.data["brief_id"])
    assert brief is not None and brief.claim_ids == sorted(env.evidence.verified)
    events = await env.store.list_events(cycle.cycle_id)
    written = [e for e in events if e.summary == BRIEF_WRITTEN]
    assert len(written) == 1 and written[0].detail["stage"] == "create_gate"
    assert "The brief is written." not in [e.summary for e in events]
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_brief_uses_research_claims_as_checked() -> None:
    env = await build("approval", claims=2)
    cycle, approval = await _waiting_evidence(env)
    turned_down, kept = [c["claim_id"] for c in approval.subject["claims"]]
    await _decide(env, approval, "approve", [turned_down])
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "create_gate")
    research = await env.pipeline.get_intelligence(cycle.data["research_job_id"])
    assert research is not None and set(research.output["claim_ids"]) == {turned_down, kept}
    assert _checked_briefs(env) == [research.job_id]
    brief = await env.pipeline.get_content_brief(cycle.data["brief_id"])
    assert brief is not None and brief.claim_ids == [kept]
    create = await env.store.get_approval(cycle.pending_approval_id)
    assert create.subject["brief_id"] == brief.brief_id
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["approval", "autonomous"])
@UNLISTED_CLAIMS
async def test_pre_update_research_run_holds_at_the_evidence_gate(mode: str, unlisted: dict[str, object]) -> None:
    env = await build(mode)
    cycle, job_id = await _research_stalled(env)
    # A run recorded before research runs listed their claim ids.
    _finish_research(env, job_id, **unlisted)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "evidence_gate")
    assert await env.last_summary(cycle.cycle_id) == PRE_UPDATE
    assert cycle.data["held_reason"] == PRE_UPDATE
    # Nothing is asked about claims the gate cannot tie to this cycle's research, and no brief is written.
    assert await env.store.list_approvals() == []
    assert cycle.pending_approval_id is None
    assert _checked_briefs(env) == []
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_research_run_gone_at_the_evidence_gate_holds_without_a_request() -> None:
    env = await build("approval")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.advance(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("running", "evidence_gate")
    del env.pipeline._intelligence_runs[cycle.data["research_job_id"]]
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "evidence_gate")
    assert await env.last_summary(cycle.cycle_id) == "The research step could not be found."
    assert await env.store.list_approvals() == []
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
@UNLISTED_CLAIMS
async def test_pre_update_research_run_holds_at_the_brief_stage(unlisted: dict[str, object]) -> None:
    # A cycle that passed the evidence gate before the update reaches the brief stage with such a run.
    env = await build("autonomous")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    for _ in range(2):
        cycle = await env.orch.advance(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("running", "brief")
    job_id = cycle.data["research_job_id"]
    _finish_research(env, job_id, **unlisted)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "brief")
    assert await env.last_summary(cycle.cycle_id) == PRE_UPDATE
    assert _checked_briefs(env) == [job_id]
    assert "brief_id" not in cycle.data
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_empty_claim_list_holds_at_the_gate_saying_why() -> None:
    # Research that proposed no claims, as offline video research does.
    env = await build("autonomous", claims=0)
    cycle, job_id = await _research_stalled(env)
    assert env.pipeline._intelligence_runs[job_id].output["claim_ids"] == []
    # The program has a checked claim this run did not propose; it never enters this run's brief.
    earlier = env.evidence.add(WS, PROG, "an earlier claim")
    await env.evidence.verify_claims(WS, PROG, [earlier], "owner")
    _finish_research(env, job_id)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")
    assert await env.last_summary(cycle.cycle_id) == NO_NEW_CLAIMS
    assert _checked_briefs(env) == []
    assert "brief_id" not in cycle.data
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_brief_without_a_verified_claim_holds_as_a_backstop() -> None:
    # The gate passed a verified claim, which was then turned down before the brief was written.
    env = await build("autonomous")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    for _ in range(2):
        cycle = await env.orch.advance(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("running", "brief")
    await env.evidence.reject_claims(WS, PROG, list(env.evidence.verified))
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("ended_empty", "brief")
    assert await env.last_summary(cycle.cycle_id) == NO_VERIFIED
    assert "brief_id" not in cycle.data


@pytest.mark.asyncio
async def test_resume_cannot_clear_research_that_proposed_no_claims() -> None:
    # Research is never repeated within a cycle, so only a new cycle can find claims.
    env = await build("autonomous", claims=0)
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")
    with pytest.raises(ValueError, match="only a held cycle"):
        await env.orch.resume(cycle.cycle_id, OWNER)
    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")
    assert await env.last_summary(cycle.cycle_id) == NO_NEW_CLAIMS
    assert env.methods().count("start_intelligence") == 1
    assert _checked_briefs(env) == []


# The evidence gate checks only the claims this cycle's research run proposed, the same claims its brief uses.


async def _other_goal_cycle(env: Env, mode: str) -> Cycle:
    """A cycle of another goal on the same program, run until it blocks; its research run proposes the claims
    added since the previous research run."""
    goal = await env.store.create_goal(GoalSpec(workspace_id=WS, content_program_id=PROG, niche="other", mode=mode))
    cycle = await env.orch.start_cycle(goal.goal_id, OWNER)
    return await env.orch.run_until_blocked(cycle.cycle_id)


@pytest.mark.asyncio
async def test_gate_does_not_credit_a_checked_claim_this_run_did_not_propose() -> None:
    # Offline video research proposes no claims; the owner checked another claim of the program earlier.
    env = await build("autonomous", claims=0)
    earlier = env.evidence.add(WS, PROG, "an earlier claim")
    await env.evidence.verify_claims(WS, PROG, [earlier], "owner")
    env.pipeline.propose_next()
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")
    summaries = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert not [s for s in summaries if "already checked" in s]
    assert summaries[-1] == NO_NEW_CLAIMS
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_person_gate_asks_only_about_this_runs_claims() -> None:
    env = await build("approval", claims=0)
    other = env.evidence.add(WS, PROG, "a claim another run found")
    assert (await _other_goal_cycle(env, "research_only")).state == "ended_at_ceiling"
    mine = env.evidence.add(WS, PROG, "this run's claim")
    cycle, approval = await _waiting_evidence(env)
    assert [c["claim_id"] for c in approval.subject["claims"]] == [mine]
    assert approval.summary == "Check the 1 claims research found before a brief is written."
    # The other run's claim cannot be turned down here, so it cannot turn this cycle down either.
    with pytest.raises(ValueError, match="not part of this request"):
        await _decide(env, approval, "reject", [other])
    await _decide(env, approval, "approve")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "create_gate")
    assert (env.evidence.verified, env.evidence.rejected) == ({mine}, set())
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_person_gate_does_not_recheck_another_goals_ai_approved_claim() -> None:
    env = await build("approval", claims=0)
    theirs = env.evidence.add(WS, PROG, "a claim another goal's AI approved")
    assert (await _other_goal_cycle(env, "autonomous")).state == "completed"
    assert env.evidence.reviewed_by == {theirs: "ai:no-checks"}
    mine = env.evidence.add(WS, PROG, "this run's claim")
    cycle, approval = await _waiting_evidence(env)
    assert approval.summary == "Check the 1 claims research found before a brief is written."
    assert approval.subject == {"claims": [{"claim_id": mine, "text": "this run's claim", "supporting": 1, "contradicting": 0}]}
    await _decide(env, approval, "approve")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "create_gate")
    assert env.evidence.reviewed_by == {theirs: "ai:no-checks", mine: "owner"}
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_unrelated_unsupported_claim_does_not_turn_down_every_cycle() -> None:
    env = await build("autonomous", claims=0)
    # Another goal's research found a claim with no supporting source; nobody checked it.
    env.evidence.add(WS, PROG, "a claim with no source", supporting=0)
    assert (await _other_goal_cycle(env, "research_only")).state == "ended_at_ceiling"
    mine = env.evidence.add(WS, PROG, "a supported claim", supporting=1)
    env.pipeline.stable_claims.add(mine)
    for _ in range(2):
        cycle = await _run_cycle(env)
        assert cycle.state == "completed", await env.last_summary(cycle.cycle_id)
        await env.assert_clean_summaries(cycle.cycle_id)
    evidence = [a for a in await env.store.list_approvals() if a.gate == "evidence"]
    assert [(a.status, [c["claim_id"] for c in a.subject["claims"]]) for a in evidence] == [("approved", [mine])]


@pytest.mark.asyncio
async def test_every_claim_this_run_found_turned_down_holds_at_the_gate() -> None:
    env = await build("approval", claims=0)
    # A claim of the program that is still unchecked does not keep this cycle going.
    env.evidence.add(WS, PROG, "a claim another run found")
    assert (await _other_goal_cycle(env, "research_only")).state == "ended_at_ceiling"
    mine = env.evidence.add(WS, PROG, "this run's claim")
    await env.evidence.reject_claims(WS, PROG, [mine])
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")
    assert await env.last_summary(cycle.cycle_id) == EVERY_CLAIM_TURNED_DOWN
    assert await env.store.list_approvals(cycle_id=cycle.cycle_id) == []
    await env.assert_clean_summaries(cycle.cycle_id)


async def _mark(env: Env, claim_id: str, status: str) -> None:
    if status == "rejected":
        await env.evidence.reject_claims(WS, PROG, [claim_id])
    else:
        await env.evidence.contradict_claims(WS, PROG, [claim_id])


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["approval", "autonomous"])
@pytest.mark.parametrize(
    ("statuses", "summary"),
    [
        (("rejected",), EVERY_CLAIM_TURNED_DOWN),
        (("contradicted",), EVERY_CLAIM_CONTRADICTED),
        (("contradicted", "contradicted"), EVERY_CLAIM_CONTRADICTED),
        (("rejected", "contradicted"), EVERY_CLAIM_TURNED_DOWN_OR_CONTRADICTED),
    ],
)
async def test_research_claims_none_usable_hold_at_the_gate(mode: str, statuses: tuple[str, ...], summary: str) -> None:
    env = await build(mode, claims=0)
    for index, status in enumerate(statuses):
        await _mark(env, env.evidence.add(WS, PROG, f"claim {index}"), status)
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")
    assert await env.last_summary(cycle.cycle_id) == summary
    # Nothing is asked and no brief is written.
    assert await env.store.list_approvals(cycle_id=cycle.cycle_id) == []
    assert _checked_briefs(env) == []
    assert NO_NEW_CLAIMS not in [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_contradicted_claim_is_not_asked_about_next_to_a_pending_one() -> None:
    env = await build("approval", claims=0)
    await _mark(env, env.evidence.add(WS, PROG, "a contradicted claim"), "contradicted")
    pending = env.evidence.add(WS, PROG, "an unchecked claim")
    cycle, approval = await _waiting_evidence(env)
    assert [c["claim_id"] for c in approval.subject["claims"]] == [pending]
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["approval", "autonomous"])
async def test_research_claims_missing_from_the_program_hold_at_the_gate(mode: str) -> None:
    env = await build(mode, claims=0)
    env.pipeline.propose_next(RECORD)
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("held", "evidence_gate")
    assert await env.last_summary(cycle.cycle_id) == RESEARCH_CLAIMS_MISSING
    assert cycle.data["held_reason"] == RESEARCH_CLAIMS_MISSING
    assert await env.store.list_approvals(cycle_id=cycle.cycle_id) == []
    assert _checked_briefs(env) == []
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["approval", "autonomous"])
@pytest.mark.parametrize("missing", ["unknown", "other-program"])
async def test_research_claims_partly_missing_hold_at_the_gate(mode: str, missing: str) -> None:
    # The brief step would refuse such a run, so nobody is asked about the claims that are there.
    env = await build(mode, claims=0)
    mine = env.evidence.add(WS, PROG, "this run's claim")
    gone = RECORD if missing == "unknown" else env.evidence.add(WS, "another program", "another program's claim")
    env.pipeline.propose_next(mine, gone)
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("held", "evidence_gate")
    assert await env.last_summary(cycle.cycle_id) == SOME_RESEARCH_CLAIMS_MISSING
    assert cycle.data["held_reason"] == SOME_RESEARCH_CLAIMS_MISSING
    assert await env.store.list_approvals(cycle_id=cycle.cycle_id) == []
    assert _checked_briefs(env) == []
    assert (env.evidence.verified, env.evidence.rejected) == (set(), set())
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_no_new_claims_sentence_only_for_research_that_proposed_none() -> None:
    env = await build("autonomous", claims=0)
    env.pipeline.propose_next()
    cycle = await _run_cycle(env)
    summaries = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert NO_NEW_CLAIMS in summaries
    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")


# When research proposed no claims, the gate holds saying why, from the research plan status a video run records.
@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["approval", "autonomous"])
@pytest.mark.parametrize(
    ("plan_status", "sentence"),
    [
        ({"research_plan_status": "topic_only"}, TOPIC_ONLY),
        ({"research_plan_status": "no_findings"}, NO_FINDINGS),
        ({"research_plan_status": "findings_unreviewed"}, FINDINGS_UNREVIEWED),
        # A standard run, or one recorded before runs carried the status.
        ({"drop": "research_plan_status"}, NO_NEW_CLAIMS),
        ({"research_plan_status": "other"}, NO_NEW_CLAIMS),
        ({"research_plan_status": 3}, NO_NEW_CLAIMS),
        ({"research_plan_status": None}, NO_NEW_CLAIMS),
    ],
    ids=["topic-only", "no-findings", "findings-unreviewed", "absent", "other", "number", "none"],
)
async def test_research_without_claims_says_why(mode: str, plan_status: dict[str, object], sentence: str) -> None:
    env = await build(mode, claims=0)
    cycle, job_id = await _research_stalled(env)
    _finish_research(env, job_id, claim_ids=[], **plan_status)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held" if sentence == TOPIC_ONLY else "ended_empty", "evidence_gate")
    summaries = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert [s for s in summaries if s in NO_CLAIMS_SENTENCES] == [sentence]
    assert summaries[-1] == sentence
    # Nothing is asked and no brief is requested.
    assert await env.store.list_approvals(cycle_id=cycle.cycle_id) == []
    assert _checked_briefs(env) == []
    await env.assert_clean_summaries(cycle.cycle_id)


# The workflow refuses video research that found nothing; the hold says so instead of the refusal code.
@pytest.mark.asyncio
async def test_refused_video_research_that_found_nothing_is_held_saying_so() -> None:
    env = await build("autonomous", claims=0)
    cycle, job_id = await _research_stalled(env)
    _finish_research(
        env,
        job_id,
        state="denied",
        denial_reason="video_research_no_findings",
        research_plan_status="no_findings",
        claim_ids=[],
    )
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("ended_empty", "research")
    events = await env.store.list_events(cycle.cycle_id)
    assert events[-1].summary == NO_FINDINGS
    assert events[-1].detail["reason"] == "video_research_no_findings"
    await env.assert_clean_summaries(cycle.cycle_id)


# Which of the research run's sources were about the goal's topic. The titles and subjects are outside text.
OUTSIDE_TITLE = "The new hiring edge"
OUTSIDE_SUBJECT = "job skills"
TOPIC_MEANING = "Running AI models on devices near where data is made."
LEFT_OUT = {
    "title": OUTSIDE_TITLE,
    "source_uri": "https://news.example/hiring",
    "verdict": "not_about",
    "subject": OUTSIDE_SUBJECT,
}
UNREADABLE = "Research could not use any of its sources, and the record of why could not be read."
TIMED_OUT = "The research step did not finish: it took too long."


def _relevance(
    outcome: str, *, about: int = 0, not_about: int = 0, unchecked: int = 0, not_considered: int = 0
) -> dict[str, object]:
    return {
        "outcome": outcome,
        "judge_id": "test-judge",
        "topic_meaning": TOPIC_MEANING,
        "found": about + not_about + unchecked + not_considered,
        "about": about,
        "not_about": not_about,
        "unchecked": unchecked,
        "not_considered": not_considered,
        "left_out": [LEFT_OUT],
    }


async def _assert_no_outside_text(env: Env, cycle_id: str) -> None:
    """Outside text is only in the event detail, never in a line a person is told as the base's own words."""
    told = [e.summary for e in await env.store.list_events(cycle_id)]
    told += [n.summary for n in await env.store.list_notifications()]
    for summary in told:
        assert OUTSIDE_TITLE not in summary and OUTSIDE_SUBJECT not in summary and TOPIC_MEANING not in summary
    await env.assert_clean_summaries(cycle_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("about", "not_about", "unchecked", "not_considered", "sentence"),
    [
        (5, 0, 0, 0, "Research finished. All 5 sources it found were about the topic."),
        (1, 0, 0, 0, "Research finished. The one source it found was about the topic."),
        (
            5, 13, 2, 40,
            "Research finished. It used 5 of the 60 sources it found: 13 were about something else, "
            "2 could not be checked and 40 were not looked at.",
        ),
        (
            1, 1, 1, 1,
            "Research finished. It used 1 of the 4 sources it found: 1 was about something else, "
            "1 could not be checked and 1 was not looked at.",
        ),
        (5, 7, 0, 0, "Research finished. It used 5 of the 12 sources it found: 7 were about something else."),
        (
            5, 0, 2, 3,
            "Research finished. It used 5 of the 10 sources it found: 2 could not be checked and "
            "3 were not looked at.",
        ),
        # Every source that was read is about the topic, but not every source was read.
        (20, 0, 0, 40, "Research finished. It used 20 of the 60 sources it found: 40 were not looked at."),
    ],
)
async def test_finished_research_says_how_many_sources_it_used_and_why_not_the_others(
    about: int, not_about: int, unchecked: int, not_considered: int, sentence: str
) -> None:
    env = await build("approval")
    env.pipeline.research_relevance = relevance = _relevance(
        "kept", about=about, not_about=not_about, unchecked=unchecked, not_considered=not_considered
    )
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("waiting", "evidence_gate")
    finished, = [e for e in await env.store.list_events(cycle.cycle_id) if e.kind == "stage_finished"]
    assert finished.summary == sentence
    # The whole record: the counts, the outcome, what the topic was taken to mean and what was left out.
    assert finished.detail == {"stage": "evidence_gate", "state": "running", **relevance}
    await _assert_no_outside_text(env, cycle.cycle_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("video_intent", [None, INTENT], ids=["standard", "video"])
@pytest.mark.parametrize(
    ("relevance", "sentence"),
    [
        (
            _relevance("none_about_topic", not_about=8, unchecked=3),
            "Research found 11 sources but could use none of them: 8 were about something else and "
            "3 could not be checked.",
        ),
        (
            _relevance("none_about_topic", not_about=20, not_considered=40),
            "Research found 60 sources but could use none of them: 20 were about something else and "
            "40 were not looked at.",
        ),
        (
            _relevance("none_about_topic", not_about=1, unchecked=19, not_considered=1),
            "Research found 21 sources but could use none of them: 1 was about something else, "
            "19 could not be checked and 1 was not looked at.",
        ),
        (
            _relevance("none_about_topic", not_about=1),
            "Research found one source but could not use it: it was about something else.",
        ),
        (
            _relevance("undecided", unchecked=3),
            "Research found 3 sources but could not tell whether any was about the topic, so it used none of them.",
        ),
        (
            _relevance("undecided", unchecked=20, not_considered=40),
            "Research found 60 sources but could not tell whether any was about the topic, so it used none of them. "
            "40 were not looked at.",
        ),
        (
            _relevance("undecided", unchecked=20, not_considered=1),
            "Research found 21 sources but could not tell whether any was about the topic, so it used none of them. "
            "1 was not looked at.",
        ),
        (
            _relevance("undecided", unchecked=1),
            "Research found one source but could not tell whether it was about the topic, so it was not used.",
        ),
        (
            _relevance("check_unavailable", unchecked=12),
            "Research found 12 sources, but the check that they are about the topic failed, so it used none of them.",
        ),
        (
            _relevance("check_unavailable", unchecked=20, not_considered=40),
            "Research found 60 sources, but the check that they are about the topic failed, so it used none of them.",
        ),
        (
            _relevance("check_unavailable", unchecked=1),
            "Research found one source, but the check that it is about the topic failed, so it was not used.",
        ),
        (
            _relevance("no_judge", unchecked=20, not_considered=40),
            "Research found 60 sources, but no program is set to check that they are about the topic, "
            "so it used none of them.",
        ),
        (
            _relevance("no_judge", unchecked=1),
            "Research found one source, but no program is set to check that it is about the topic, "
            "so it was not used.",
        ),
        (
            _relevance("no_text", unchecked=3),
            "Research found 3 sources, but none had text to check, so it used none of them.",
        ),
        (
            _relevance("no_text", unchecked=1),
            "Research found one source, but it had no text to check, so it was not used.",
        ),
    ],
)
async def test_research_that_could_use_no_source_is_held_saying_why(
    relevance: dict[str, object], sentence: str, video_intent: VideoIntent | None
) -> None:
    env = await build("autonomous", video_intent=video_intent)
    env.pipeline.research_relevance = relevance
    cycle = await _run_cycle(env)
    # A check that failed may work later, and a missing one has to be set up. Otherwise there is nothing to work with.
    state = "held" if relevance["outcome"] in ("no_judge", "check_unavailable") else "ended_empty"
    assert (cycle.state, cycle.stage) == (state, "research")
    held = next(e for e in await env.store.list_events(cycle.cycle_id) if e.kind == state)
    assert held.summary == sentence
    none_about = relevance["outcome"] == "none_about_topic"
    code = "research_none_about_topic" if none_about else "research_relevance_not_checked"
    assert held.detail == {"stage": "research", "state": state, "reason": code, **relevance}
    assert await env.store.list_approvals(cycle_id=cycle.cycle_id) == []
    assert _checked_briefs(env) == []
    await _assert_no_outside_text(env, cycle.cycle_id)


@pytest.mark.asyncio
async def test_goal_that_ends_after_research_keeps_its_sentence_and_lists_what_was_left_out() -> None:
    env = await build("research_only")
    env.pipeline.research_relevance = relevance = _relevance("kept", about=5, not_about=7)
    cycle = await _run_cycle(env)
    assert cycle.state == "ended_at_ceiling"
    ended = (await env.store.list_events(cycle.cycle_id))[-1]
    assert ended.summary == "Research finished, and this goal's mode stops after research."
    assert ended.detail == {"stage": "research", "state": "ended_at_ceiling", **relevance}
    await _assert_no_outside_text(env, cycle.cycle_id)


@pytest.mark.asyncio
async def test_the_gate_reads_the_relevance_record_before_the_plan_status() -> None:
    # The workflow refuses a run that used no source, so the gate should not see one. If it does, it must not say
    # that nothing was found.
    env = await build("autonomous", claims=0)
    cycle, job_id = await _research_stalled(env)
    _finish_research(
        env,
        job_id,
        claim_ids=[],
        research_plan_status="no_findings",
        research_relevance=_relevance("none_about_topic", not_about=11),
    )
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("ended_empty", "evidence_gate")
    *_, finished, held = await env.store.list_events(cycle.cycle_id)
    assert (finished.summary, finished.detail["left_out"]) == ("Research finished.", [LEFT_OUT])
    assert held.summary == "Research found 11 sources but could use none of them: 11 were about something else."
    await _assert_no_outside_text(env, cycle.cycle_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changes", "summary", "reason"),
    [
        (
            {"state": "denied", "denial_reason": "video_research_no_supporting_observations"},
            "The research step was refused: video_research_no_supporting_observations.",
            {"reason": "video_research_no_supporting_observations"},
        ),
        ({"opportunity_ids": []}, "Research found nothing worth making.", {}),
    ],
    ids=["refused-later", "nothing-worth-making"],
)
async def test_a_later_hold_at_research_still_lists_what_was_left_out(
    changes: dict[str, object], summary: str, reason: dict[str, object]
) -> None:
    env = await build("autonomous", claims=0)
    cycle, job_id = await _research_stalled(env)
    relevance = _relevance("kept", about=1, not_about=11)
    _finish_research(env, job_id, claim_ids=[], research_relevance=relevance, **changes)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    held = (await env.store.list_events(cycle.cycle_id))[-1]
    assert held.summary == summary
    assert held.detail == {"stage": "research", "state": "ended_empty", **reason, **relevance}
    await _assert_no_outside_text(env, cycle.cycle_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("relevance", [{"drop": "research_relevance"}, {"research_relevance": {"outcome": "kept"}}])
async def test_finished_research_without_a_readable_relevance_record_says_only_that(
    relevance: dict[str, object],
) -> None:
    # A run recorded before sources were checked, or one whose record cannot be read.
    env = await build("approval")
    cycle, job_id = await _research_stalled(env)
    _finish_research(env, job_id, **relevance)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    finished, = [e for e in await env.store.list_events(cycle.cycle_id) if e.kind == "stage_finished"]
    assert finished.summary == "Research finished."
    assert finished.detail == {"stage": "evidence_gate", "state": "running"}


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["research_none_about_topic", "research_relevance_not_checked"])
@pytest.mark.parametrize(
    "relevance",
    [
        {"drop": "research_relevance"},
        {"research_relevance": {"outcome": "none_about_topic"}},
        # Counts that do not add up.
        {"research_relevance": {**_relevance("none_about_topic", not_about=8), "found": 9}},
        # A record that says a source was used explains no refusal.
        {"research_relevance": _relevance("kept", about=1)},
    ],
    ids=["missing", "incomplete", "wrong-total", "contradicts"],
)
async def test_a_refusal_whose_record_cannot_be_read_says_so(reason: str, relevance: dict[str, object]) -> None:
    env = await build("autonomous", claims=0)
    cycle, job_id = await _research_stalled(env)
    _finish_research(
        env, job_id, state="denied", denial_reason=reason, claim_ids=[], research_plan_status="no_findings",
        **relevance,
    )
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    # The code alone says that nothing was about the topic, or leaves open why the check was not made.
    state = "ended_empty" if reason == "research_none_about_topic" else "held"
    assert (cycle.state, cycle.stage) == (state, "research")
    held = (await env.store.list_events(cycle.cycle_id))[-1]
    assert held.summary == UNREADABLE
    assert held.detail["reason"] == reason
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_research_that_ran_out_of_time_is_held_saying_so_in_plain_words() -> None:
    env = await build("autonomous", claims=0)
    cycle, job_id = await _research_stalled(env)
    _finish_research(env, job_id, state="failed", denial_reason=TOOK_TOO_LONG)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.data["held_reason"]) == ("held", TIMED_OUT)
    assert await env.last_summary(cycle.cycle_id) == "Trying again at 00:01 UTC (1 of 3)."


# A research run whose stage failed (a feed refused, unreachable, or off the host list) is recorded failed with
# the failure's own words.
FETCH_REFUSED = "The research step did not finish: source request failed with HTTP 403."


@pytest.mark.asyncio
async def test_failed_research_is_held_at_once_with_its_cause() -> None:
    env = await build("autonomous", claims=0)
    cycle, job_id = await _research_stalled(env)
    _finish_research(env, job_id, state="failed", denial_reason="source request failed with HTTP 403")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "research")
    events = await env.store.list_events(cycle.cycle_id)
    assert events[-1].summary == FETCH_REFUSED
    assert cycle.data["held_reason"] == FETCH_REFUSED
    assert events[-1].detail["reason"] == "source request failed with HTTP 403"
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_resume_after_failed_research_starts_a_new_attempt() -> None:
    env = await build("autonomous", claims=0)
    cycle, job_id = await _research_stalled(env)
    _finish_research(env, job_id, state="failed", denial_reason="source request failed with HTTP 403")
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "held"
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    keys = [key for method, key in env.pipeline.calls if method == "start_intelligence"]
    assert keys == [f"base:{cycle.cycle_id}:research:0", f"base:{cycle.cycle_id}:research:1"]
    assert cycle.data["research_job_id"] != job_id
    assert cycle.data["attempts"]["research"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reason", "plan_status"),
    [
        # A refused run recorded before runs carried the status.
        ("video_research_no_findings", {"drop": "research_plan_status"}),
        ("video_research_no_supporting_observations", {"research_plan_status": "findings_unreviewed"}),
        ("policy", {"research_plan_status": "topic_only"}),
    ],
    ids=["no-status", "findings-unreviewed", "topic-only"],
)
async def test_other_refused_research_keeps_its_refusal_sentence(reason: str, plan_status: dict[str, object]) -> None:
    env = await build("autonomous", claims=0)
    cycle, job_id = await _research_stalled(env)
    _finish_research(env, job_id, state="denied", denial_reason=reason, claim_ids=[], **plan_status)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held" if reason == "policy" else "ended_empty", "research")
    events = await env.store.list_events(cycle.cycle_id)
    assert events[-1].summary == f"The research step was refused: {reason}."
    assert events[-1].detail["reason"] == reason


@pytest.mark.asyncio
async def test_video_research_that_found_no_source_says_so() -> None:
    # Like the workflow, the fake refuses a video run that found no source; the cycle ends at research.
    env = await build("autonomous", claims=0, video_intent=INTENT)
    cycle = await _run_cycle(env)
    assert (cycle.state, cycle.stage) == ("ended_empty", "research")
    events = await env.store.list_events(cycle.cycle_id)
    assert events[-1].summary == NO_FINDINGS
    assert events[-1].detail["reason"] == "video_research_no_findings"
    assert _checked_briefs(env) == []
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_lost_save_at_the_gate_reuses_the_request_for_this_runs_claims() -> None:
    env = await build("approval", claims=0, store_cls=LosingStore)
    env.evidence.add(WS, PROG, "a claim another run found")
    await _other_goal_cycle(env, "research_only")
    mine = env.evidence.add(WS, PROG, "this run's claim")
    env.store.lose_when = lambda c: c.state == "waiting"
    cycle = await _run_cycle(env)
    assert env.store.lost == 1
    for _ in range(3):
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    (request,) = [a for a in await env.store.list_approvals(cycle_id=cycle.cycle_id) if a.gate == "evidence"]
    assert (cycle.state, cycle.stage, cycle.pending_approval_id) == ("waiting", "evidence_gate", request.approval_id)
    assert [c["claim_id"] for c in request.subject["claims"]] == [mine]


@pytest.mark.asyncio
async def test_lost_save_reissues_the_same_brief() -> None:
    env = await build("draft", store_cls=LosingStore)
    env.store.lose_when = lambda c: "brief_id" in c.data
    issued: list[str] = []
    rows: list[int] = []
    issue = env.pipeline.issue_checked_brief

    async def spy(*, research_job_id: str):
        brief = await issue(research_job_id=research_job_id)
        issued.append(brief.brief_id)
        rows.append(env.pipeline.checked_brief_rows[research_job_id])
        return brief

    env.pipeline.issue_checked_brief = spy
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    for _ in range(3):
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert env.store.lost == 1
    assert cycle.state == "completed"
    assert len(issued) == 2 and len(set(issued)) == 1
    assert cycle.data["brief_id"] == issued[0]
    research = await env.pipeline.get_intelligence(cycle.data["research_job_id"])
    assert research is not None
    # No second brief row: the brief step recorded one for this research run, and the re-run recorded none.
    assert rows == [1, 1]
    assert env.pipeline.checked_brief_rows == {research.job_id: 1}
    assert set(env.pipeline._briefs) == {research.output["content_brief_id"], issued[0]}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("how", "held"),
    # A stopped goal stops its running cycles; a held one is ended by the owner or by stop-all.
    [("end", False), ("end", True), ("stop_goal", False), ("stop_all", False), ("stop_all", True)],
)
async def test_stop_at_brief_stage_has_nothing_to_cancel(how: str, held: bool) -> None:
    env = await build("autonomous", publish=PUBLISH)
    panic = PanicService(
        store=env.store, orchestrator=env.orch, control=env.pipeline, budgets=env.budgets, clock=env.clock
    )
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    if held:
        env.pipeline.start_errors = {"issue_checked_brief": CheckedBriefUnavailable(BRIEF_NOT_FOUND)}
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
        assert (cycle.state, cycle.stage) == ("held", "brief")
    else:
        for _ in range(2):
            cycle = await env.orch.advance(cycle.cycle_id)
        assert (cycle.state, cycle.stage) == ("running", "brief")
    (working,) = (await panic.status(WS)).working
    assert working.stage == "brief"
    before = list(env.pipeline.calls)
    if how == "end":
        cycle = await env.orch.end(cycle.cycle_id, OWNER)
    elif how == "stop_goal":
        await env.orch.stop_goal(env.goal_id, OWNER)
        await env.orch.tick()
        cycle = await env.store.get_cycle(cycle.cycle_id)
    else:
        result = await panic.stop_all(WS, OWNER, "checking what runs")
        assert (result.cycles_stopped, result.failures) == (1, [])
        cycle = await env.store.get_cycle(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("stopped", "brief")
    assert env.pipeline.calls == before
    assert not {"halt_requested_at", "halted_stage", "halt_failed"} & set(cycle.data)
    kinds = [e.kind for e in await env.store.list_events(cycle.cycle_id)]
    assert "stop_requested" not in kinds and "stop_failed" not in kinds
    assert (await panic.status(WS)).all_quiet
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_resume_at_brief_stage_reissues() -> None:
    env = await build("draft")
    env.pipeline.start_errors = {"issue_checked_brief": CheckedBriefUnavailable(BRIEF_NOT_FOUND)}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("held", "brief")
    env.pipeline.start_errors = {}
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    assert (cycle.state, cycle.stage) == ("running", "brief")
    assert cycle.data["attempts"] == {"brief": 1}
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "completed"
    research_job_id = cycle.data["research_job_id"]
    assert _checked_briefs(env) == [research_job_id, research_job_id]
    assert env.methods().count("start_intelligence") == 1
    assert "start_content_brief" not in env.methods()
    await env.assert_clean_summaries(cycle.cycle_id)


@pytest.mark.asyncio
async def test_resume_at_brief_stage_is_capped() -> None:
    env = await build("draft")
    env.pipeline.start_errors = {"issue_checked_brief": CheckedBriefUnavailable(BRIEF_NOT_FOUND)}
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    for _ in range(3):
        cycle = await env.orch.resume(cycle.cycle_id, OWNER)
        cycle = await env.orch.run_until_blocked(cycle.cycle_id)
        assert (cycle.state, cycle.stage) == ("held", "brief")
    with pytest.raises(ValueError, match="resumed too many times"):
        await env.orch.resume(cycle.cycle_id, OWNER)
    assert len(_checked_briefs(env)) == 4


@pytest.mark.asyncio
async def test_research_without_video_intent_passes_none() -> None:
    env = await build("research_only")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    await env.orch.run_until_blocked(cycle.cycle_id)
    assert env.pipeline.video_intents == [None]


@pytest.mark.asyncio
async def test_a_conflict_names_no_id() -> None:
    env = await build("approval", publish=PUBLISH)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    await env.store.save_cycle(cycle, [])
    with pytest.raises(Conflict) as moved:
        await env.store.save_cycle(cycle, [])
    assert str(moved.value) == "This cycle has moved on meanwhile. Look at it again, then try once more."
