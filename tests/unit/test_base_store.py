from datetime import UTC, datetime

import pytest

from salience.base.contracts import GoalSpec
from salience.base.payloads import proof_of
from salience.base.store import NewEvent
from salience.base.store_memory import InMemoryBaseStore, InMemoryEvidence
from salience.told import Conflict

WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"


async def make():
    store = InMemoryBaseStore()
    goal = await store.create_goal(GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n"))
    cycle = await store.create_cycle(goal.goal_id, [])
    return store, goal, cycle


@pytest.mark.asyncio
async def test_save_cycle_stale_revision_conflicts() -> None:
    store, _, cycle = await make()
    saved = await store.save_cycle(cycle, [NewEvent("a", "One.")])
    assert saved.revision == cycle.revision + 1
    with pytest.raises(Conflict):
        await store.save_cycle(cycle, [NewEvent("b", "Two.")])
    assert len(await store.list_events(cycle.cycle_id)) == 1


@pytest.mark.asyncio
async def test_members() -> None:
    store, _, _ = await make()
    assert (await store.add_member("ann", "h1")).name == "ann"
    with pytest.raises(Conflict):
        await store.add_member("ann", "h2")
    found = await store.find_member("h1")
    assert found is not None and (found.name, found.may_spend, found.may_publish) == ("ann", False, False)
    assert await store.find_member("nope") is None


@pytest.mark.asyncio
async def test_resolve_non_pending_conflicts_and_subject_is_copied() -> None:
    store, goal, cycle = await make()
    subject = {"claims": [1]}
    a = await store.create_approval(
        workspace_id=WS, cycle_id=cycle.cycle_id, gate="evidence", approver_kind="person",
        subject=subject, summary="s", expires_at=datetime(2030, 1, 1, tzinfo=UTC),
    )
    subject["claims"].append(2)
    a.subject["claims"].append(3)
    assert (await store.get_approval(a.approval_id)).subject == {"claims": [1]}
    (await store.get_approval(a.approval_id)).subject["x"] = 1
    assert (await store.list_approvals())[0].subject == {"claims": [1]}
    await store.resolve_approval(a.approval_id, status="approved", decided_by="owner", reason="ok")
    with pytest.raises(Conflict):
        await store.resolve_approval(a.approval_id, status="rejected", decided_by="owner", reason="no")


@pytest.mark.asyncio
async def test_stop_goal_twice_is_harmless() -> None:
    store, goal, _ = await make()
    first = await store.stop_goal(goal.goal_id)
    second = await store.stop_goal(goal.goal_id)
    assert first.stopped and second == first


@pytest.mark.asyncio
async def test_list_approvals_filters_by_cycle() -> None:
    store, goal, cycle = await make()
    other = await store.create_cycle(goal.goal_id, [])
    expires = datetime(2030, 1, 1, tzinfo=UTC)
    mine = await store.create_approval(
        workspace_id=WS, cycle_id=cycle.cycle_id, gate="evidence", approver_kind="person",
        subject={}, summary="s", expires_at=expires,
    )
    await store.create_approval(
        workspace_id=WS, cycle_id=other.cycle_id, gate="evidence", approver_kind="person",
        subject={}, summary="s", expires_at=expires,
    )
    assert [a.approval_id for a in await store.list_approvals(cycle_id=cycle.cycle_id)] == [mine.approval_id]
    assert [a.approval_id for a in await store.list_approvals("pending", cycle_id=cycle.cycle_id)] == [mine.approval_id]
    assert await store.list_approvals("approved", cycle_id=cycle.cycle_id) == []
    assert len(await store.list_approvals()) == 2


async def make_pending(store, cycle):
    return await store.create_approval(
        workspace_id=WS, cycle_id=cycle.cycle_id, gate="evidence", approver_kind="person",
        subject={}, summary="s", expires_at=datetime(2030, 1, 1, tzinfo=UTC),
    )


@pytest.mark.asyncio
async def test_resolve_with_rejected_claims_records_them() -> None:
    store, _, cycle = await make()
    approval = await make_pending(store, cycle)
    resolved = await store.resolve_approval(
        approval.approval_id, status="approved", decided_by="owner", reason="ok",
        rejected_claim_ids=["b", "a", "b"],
    )
    assert resolved.status == "approved"
    assert await store.rejected_claim_ids(approval.approval_id) == ["a", "b"]
    # A conflicting second resolution records nothing more.
    with pytest.raises(Conflict):
        await store.resolve_approval(
            approval.approval_id, status="rejected", decided_by="owner", reason="no", rejected_claim_ids=["z"]
        )
    assert await store.rejected_claim_ids(approval.approval_id) == ["a", "b"]


@pytest.mark.asyncio
async def test_rejected_claim_ids_empty_when_none() -> None:
    store, _, cycle = await make()
    approval = await make_pending(store, cycle)
    await store.resolve_approval(approval.approval_id, status="approved", decided_by="owner", reason="ok")
    assert await store.rejected_claim_ids(approval.approval_id) == []
    assert await store.rejected_claim_ids("unknown") == []


async def statuses(evidence: InMemoryEvidence, *claim_ids: str) -> dict[str, str]:
    return {c["claim_id"]: c["verification_status"] for c in await evidence.claims_for(WS, PROG, claim_ids)}


@pytest.mark.asyncio
async def test_reject_claims_is_idempotent_and_final() -> None:
    evidence = InMemoryEvidence()
    keep = evidence.add(WS, PROG, "keep")
    drop = evidence.add(WS, PROG, "drop")
    assert await evidence.reject_claims(WS, PROG, [drop, "unknown"]) == 1
    assert await evidence.reject_claims(WS, PROG, [drop]) == 0
    assert await evidence.reject_claims("other", PROG, [keep]) == 0
    assert await statuses(evidence, keep, drop) == {keep: "unverified", drop: "rejected"}


@pytest.mark.asyncio
async def test_verify_never_overrides_rejected() -> None:
    evidence = InMemoryEvidence()
    keep = evidence.add(WS, PROG, "keep")
    drop = evidence.add(WS, PROG, "drop")
    await evidence.reject_claims(WS, PROG, [drop])
    assert await evidence.verify_claims(WS, PROG, [keep, drop], "owner") == 1
    assert await statuses(evidence, keep, drop) == {keep: "verified", drop: "rejected"}
    # Rejecting a verified claim removes it from the verified set.
    assert await evidence.reject_claims(WS, PROG, [keep]) == 1
    assert await statuses(evidence, keep, drop) == {keep: "rejected", drop: "rejected"}


@pytest.mark.asyncio
async def test_unverify_returns_verified_to_pending_only() -> None:
    evidence = InMemoryEvidence()
    a = evidence.add(WS, PROG, "a")
    b = evidence.add(WS, PROG, "b")
    c = evidence.add(WS, PROG, "c")
    await evidence.verify_claims(WS, PROG, [a, b], "owner")
    await evidence.reject_claims(WS, PROG, [b])
    assert await evidence.unverify_claims(WS, PROG, [a, b, c]) == 1
    assert await statuses(evidence, a, b, c) == {a: "unverified", b: "rejected", c: "unverified"}
    assert (await evidence.claims_for(WS, PROG, [a]))[0]["reviewed_by"] is None


@pytest.mark.asyncio
async def test_claims_for_reads_only_the_named_claims_of_the_program() -> None:
    evidence = InMemoryEvidence()
    a = evidence.add(WS, PROG, "a", supporting=2, contradicting=1)
    b = evidence.add(WS, PROG, "b", supporting=0)
    c = evidence.add(WS, PROG, "c")
    evidence.add(WS, PROG, "not named")
    elsewhere = evidence.add(WS, "other", "another program's claim")
    await evidence.verify_claims(WS, PROG, [b], "ai:no-checks")
    await evidence.reject_claims(WS, PROG, [c])
    # In the order the program's claims were added, whatever order the ids come in; unknown and foreign ids drop.
    assert await evidence.claims_for(WS, PROG, [c, "unknown", elsewhere, b, a, a]) == [
        {"claim_id": a, "text": "a", "verification_status": "unverified", "reviewed_by": None,
         "supporting": 2, "contradicting": 1},
        {"claim_id": b, "text": "b", "verification_status": "verified", "reviewed_by": "ai:no-checks",
         "supporting": 0, "contradicting": 0},
        {"claim_id": c, "text": "c", "verification_status": "rejected", "reviewed_by": None,
         "supporting": 1, "contradicting": 0},
    ]
    assert await evidence.claims_for(WS, PROG, []) == []
    assert await evidence.claims_for("other", PROG, [a]) == []


@pytest.mark.asyncio
async def test_video_intent_round_trips() -> None:
    from salience.intelligence.video_intent import VideoIntent

    intent = VideoIntent(
        objective="Show a craft technique", visual_style="documentary", audience="beginners",
        language="en", region="IE", duration_seconds=60, required_actions=("Show the artisan working",),
        requires_subject_motion=True, allow_still_fallback=False,
    )
    store = InMemoryBaseStore()
    goal = await store.create_goal(
        GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n", max_cycles=2, video_intent=intent)
    )
    loaded = await store.get_goal(goal.goal_id)
    assert loaded.spec.video_intent == intent and loaded.spec.max_cycles == 2


PROOF = {
    "label": "one_source", "quote": "Acme\u00a0opened a plant.", "said_by": "The Verge",
    "published_at": "2026-12-21T09:00:00+00:00", "address": "https://verge.example/a",
    "sources": [{"publisher": "The Verge", "address": "https://verge.example/a", "state": "read", "verdict": "supports"}],
    "judge_id": "j",
}


@pytest.mark.asyncio
async def test_a_claims_proof_is_read_with_it() -> None:
    evidence = InMemoryEvidence()
    unasked = {"publisher": "Wired", "address": "https://wired.example/b", "state": "read", "verdict": "unchecked"}
    proven = evidence.add(WS, PROG, "Acme opened a plant.", proof=PROOF)
    alone = evidence.add(WS, PROG, "Birch.", proof={**PROOF, "sources": [*PROOF["sources"], unasked]})
    plain = evidence.add(WS, PROG, "From before.")

    records = {c["claim_id"]: c for c in await evidence.claims_for(WS, PROG, [proven, alone, plain])}
    assert {key: records[proven][key] for key in ("label", "quote", "said_by", "published", "address", "compared")} == {
        "label": "one_source", "quote": "Acme\u00a0opened a plant.", "said_by": "The Verge",
        "published": "2026-12-21T09:00:00+00:00", "address": "https://verge.example/a", "compared": True,
    }
    assert records[proven]["blames"] is False
    # Another source was there, and nobody could tell what it says.
    assert records[alone]["compared"] is False
    assert "label" not in records[plain]


@pytest.mark.parametrize("stored", [{}, [], "x", {**PROOF, "label": "sure"}, {**PROOF, "sources": None, "quote": 3}])
def test_a_proof_that_cannot_be_read_counts_as_not_checked(stored: object) -> None:
    assert proof_of(stored)["label"] == "not_checked"


def test_a_claim_from_before_proofs_has_none() -> None:
    assert proof_of(None) == {}
