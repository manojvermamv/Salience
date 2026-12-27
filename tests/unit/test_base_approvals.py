from datetime import UTC, datetime, timedelta

import pytest

from salience.base.approvals import AIVerdict, ApprovalService, NoChecksReviewer
from salience.base.contracts import Actor, GoalSpec
from salience.base.store_memory import InMemoryBaseStore, InMemoryEvidence
from salience.told import Conflict

WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 21, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class SpyAI:
    reviewer_id = "spy"

    def __init__(self, verdict: str = "approve", fail: bool = False) -> None:
        self.calls = 0
        self.verdict = verdict
        self.fail = fail

    async def review(self, gate, subject, summary):
        self.calls += 1
        if self.fail:
            raise RuntimeError("model down")
        return AIVerdict(self.verdict, "spy says so")


GOOD = {"claims": [{"claim_id": "c1", "text": "t", "supporting": 1, "contradicting": 0}]}
BAD = {"claims": [{"claim_id": "c1", "text": "t", "supporting": 1, "contradicting": 1}]}


async def setup(mode="autonomous", ai=None, **spec_kwargs):
    clock = Clock()
    store = InMemoryBaseStore(clock=clock)
    spec = GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n", mode=mode, **spec_kwargs)
    goal = await store.create_goal(spec)
    cycle = await store.create_cycle(goal.goal_id, [])
    ai = ai or NoChecksReviewer()
    return clock, store, goal, cycle, ai, ApprovalService(store, ai=ai, evidence=InMemoryEvidence(), clock=clock)


@pytest.mark.asyncio
async def test_autonomous_supported_claim_is_approved_by_ai() -> None:
    _, _, goal, cycle, _, svc = await setup()
    a = await svc.open(goal, cycle.cycle_id, "evidence", GOOD, "Check claims")
    assert a.status == "approved"
    assert a.decided_by == "ai:no-checks"


@pytest.mark.asyncio
async def test_contradicted_claim_rejected_by_rule_without_calling_ai() -> None:
    spy = SpyAI()
    _, _, goal, cycle, _, svc = await setup(ai=spy)
    a = await svc.open(goal, cycle.cycle_id, "evidence", BAD, "Check claims")
    assert a.status == "rejected"
    assert a.decided_by == "rule:evidence_rule"
    assert spy.calls == 0


@pytest.mark.asyncio
async def test_empty_claims_rejected() -> None:
    _, _, goal, cycle, _, svc = await setup()
    a = await svc.open(goal, cycle.cycle_id, "evidence", {"claims": []}, "Check claims")
    assert a.status == "rejected"


@pytest.mark.asyncio
@pytest.mark.parametrize("spy", [SpyAI("escalate"), SpyAI(fail=True)])
async def test_ai_escalation_or_failure_goes_to_person(spy) -> None:
    _, _, goal, cycle, _, svc = await setup(ai=spy)
    a = await svc.open(goal, cycle.cycle_id, "evidence", GOOD, "Check claims")
    assert a.status == "pending"
    assert a.approver_kind == "person"


@pytest.mark.asyncio
async def test_approval_mode_waits_for_person_but_rules_still_reject() -> None:
    _, _, goal, cycle, _, svc = await setup(mode="approval")
    a = await svc.open(goal, cycle.cycle_id, "evidence", GOOD, "Check claims")
    assert (a.status, a.approver_kind) == ("pending", "person")
    b = await svc.open(goal, cycle.cycle_id, "evidence", BAD, "Check claims")
    assert (b.status, b.decided_by) == ("rejected", "rule:evidence_rule")


@pytest.mark.asyncio
async def test_research_only_has_no_gates() -> None:
    _, _, goal, cycle, _, svc = await setup(mode="research_only")
    with pytest.raises(ValueError):
        await svc.open(goal, cycle.cycle_id, "evidence", GOOD, "x")


@pytest.mark.asyncio
async def test_decide_flow() -> None:
    _, store, goal, cycle, _, svc = await setup(mode="approval")
    a = await svc.open(goal, cycle.cycle_id, "evidence", GOOD, "Check claims")
    with pytest.raises(Conflict):
        await svc.decide(a.approval_id, actor=Actor("owner"), action="approve", reason="ok", subject_sha256="bad")
    assert (await store.get_approval(a.approval_id)).status == "pending"
    with pytest.raises(PermissionError):
        await svc.decide(a.approval_id, actor=Actor("ai", "x"), action="approve", reason="ok", subject_sha256=a.subject_sha256)
    with pytest.raises(ValueError):
        await svc.decide(a.approval_id, actor=Actor("owner"), action="approve", reason="  ", subject_sha256=a.subject_sha256)
    done = await svc.decide(a.approval_id, actor=Actor("owner"), action="approve", reason="ok", subject_sha256=a.subject_sha256)
    assert (done.status, done.decided_by) == ("approved", "owner")
    with pytest.raises(Conflict):
        await svc.decide(a.approval_id, actor=Actor("owner"), action="reject", reason="no", subject_sha256=a.subject_sha256)
    assert (await store.get_approval(a.approval_id)).status == "approved"


@pytest.mark.asyncio
async def test_expiry_never_approves() -> None:
    clock, store, goal, cycle, _, svc = await setup(mode="approval")
    a = await svc.open(goal, cycle.cycle_id, "evidence", GOOD, "Check claims")
    clock.now += timedelta(seconds=goal.spec.approval_ttl_seconds + 1)
    with pytest.raises(Conflict):
        await svc.decide(a.approval_id, actor=Actor("owner"), action="approve", reason="ok", subject_sha256=a.subject_sha256)
    assert (await store.get_approval(a.approval_id)).status == "expired"


@pytest.mark.asyncio
async def test_expire_due_returns_request_once() -> None:
    clock, _, goal, cycle, _, svc = await setup(mode="approval")
    a = await svc.open(goal, cycle.cycle_id, "evidence", GOOD, "Check claims")
    assert await svc.expire_due() == []
    clock.now += timedelta(seconds=goal.spec.approval_ttl_seconds + 1)
    assert [x.approval_id for x in await svc.expire_due()] == [a.approval_id]
    assert await svc.expire_due() == []


@pytest.mark.asyncio
async def test_cancel_is_noop_when_not_pending() -> None:
    _, _, goal, cycle, _, svc = await setup(mode="approval")
    a = await svc.open(goal, cycle.cycle_id, "evidence", GOOD, "Check claims")
    assert (await svc.cancel(a.approval_id, "stopped")).status == "cancelled"
    assert (await svc.cancel(a.approval_id, "again")).status == "cancelled"


@pytest.mark.asyncio
async def test_raising_rule_fails_closed() -> None:
    def broken_rule(spec, subject):
        raise RuntimeError("boom")

    clock = Clock()
    store = InMemoryBaseStore(clock=clock)
    goal = await store.create_goal(GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n", mode="autonomous"))
    cycle = await store.create_cycle(goal.goal_id, [])
    spy = SpyAI()
    svc = ApprovalService(store, ai=spy, evidence=InMemoryEvidence(), rules={"evidence": (broken_rule,)}, clock=clock)
    a = await svc.open(goal, cycle.cycle_id, "evidence", GOOD, "x")
    assert (a.status, a.decided_by, a.reason) == ("rejected", "rule:broken_rule", "A safety rule could not be checked.")
    assert spy.calls == 0


TWO = {
    "claims": [
        {"claim_id": "c1", "text": "t", "supporting": 1, "contradicting": 0},
        {"claim_id": "c2", "text": "u", "supporting": 1, "contradicting": 0},
    ]
}


@pytest.mark.asyncio
async def test_unknown_rejected_claim_id_is_refused() -> None:
    _, store, goal, cycle, _, svc = await setup(mode="approval")
    a = await svc.open(goal, cycle.cycle_id, "evidence", TWO, "Check claims")
    with pytest.raises(ValueError, match="not part of this request"):
        await svc.decide(
            a.approval_id, actor=Actor("owner"), action="reject", reason="no",
            subject_sha256=a.subject_sha256, rejected_claim_ids=["zzz"],
        )
    assert (await store.get_approval(a.approval_id)).status == "pending"


@pytest.mark.asyncio
async def test_approve_with_every_claim_rejected_is_refused() -> None:
    _, store, goal, cycle, _, svc = await setup(mode="approval")
    a = await svc.open(goal, cycle.cycle_id, "evidence", TWO, "Check claims")
    with pytest.raises(ValueError, match="Approve at least one claim"):
        await svc.decide(
            a.approval_id, actor=Actor("owner"), action="approve", reason="ok",
            subject_sha256=a.subject_sha256, rejected_claim_ids=["c1", "c2", "c1"],
        )
    done = await svc.decide(
        a.approval_id, actor=Actor("owner"), action="approve", reason="ok",
        subject_sha256=a.subject_sha256, rejected_claim_ids=["c1", "c1"],
    )
    assert done.status == "approved"
    assert await store.rejected_claim_ids(a.approval_id) == ["c1"]


@pytest.mark.asyncio
async def test_rejected_ids_on_create_gate_are_refused() -> None:
    _, _, goal, cycle, _, svc = await setup(mode="approval")
    a = await svc.open(goal, cycle.cycle_id, "create", {"brief_id": "b", "dry_run": True}, "Allow")
    with pytest.raises(ValueError, match="Only an evidence request"):
        await svc.decide(
            a.approval_id, actor=Actor("owner"), action="reject", reason="no",
            subject_sha256=a.subject_sha256, rejected_claim_ids=["c1"],
        )


async def _orphan(store, goal, cycle, subject=GOOD):
    return await store.create_approval(
        workspace_id=WS, cycle_id=cycle.cycle_id, gate="evidence", approver_kind="auto",
        subject=subject, summary="Check claims", expires_at=datetime(2027, 1, 1, tzinfo=UTC),
    )


@pytest.mark.asyncio
async def test_review_pending_resolves_the_same_row() -> None:
    _, store, goal, cycle, _, svc = await setup()
    orphan = await _orphan(store, goal, cycle)
    done = await svc.review_pending(orphan, goal)
    assert (done.approval_id, done.status, done.decided_by) == (orphan.approval_id, "approved", "ai:no-checks")
    assert len(await store.list_approvals()) == 1


@pytest.mark.asyncio
async def test_review_pending_rejects_by_rule_and_escalates() -> None:
    _, store, goal, cycle, _, svc = await setup()
    bad = await svc.review_pending(await _orphan(store, goal, cycle, BAD), goal)
    assert (bad.status, bad.decided_by) == ("rejected", "rule:evidence_rule")
    _, store, goal, cycle, _, svc = await setup(ai=SpyAI("escalate"))
    esc = await svc.review_pending(await _orphan(store, goal, cycle), goal)
    assert (esc.status, esc.approver_kind) == ("pending", "person")


@pytest.mark.asyncio
async def test_review_pending_leaves_other_approvals_alone() -> None:
    spy = SpyAI()
    _, store, goal, cycle, _, svc = await setup(ai=spy)
    orphan = await _orphan(store, goal, cycle)
    done = await svc.review_pending(orphan, goal)
    again = await svc.review_pending(done, goal)
    assert again == done and spy.calls == 1
