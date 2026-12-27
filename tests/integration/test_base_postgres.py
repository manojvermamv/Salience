import asyncio
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest
import pytest_asyncio

from salience.base.approvals import ApprovalService, NoChecksReviewer
from salience.base.channel import Channel, cycle_plan, for_cycle
from salience.base.contracts import Actor, ChannelSettings, GoalSpec, PublishTarget, subject_digest
from salience.base.ideas import PostgresIdeas
from salience.base.orchestrator import Orchestrator
from salience.base.postgres import PostgresBaseStore
from salience.base.postgres_budgets import PostgresBudgets
from salience.base.postgres_evidence import PostgresEvidence
from salience.base.runtime import postgres_runtime
from salience.base.store import CycleLimitReached, NewEvent
from salience.base.store_memory import InMemoryEvidence
from salience.intelligence.contracts import ClaimInput, FetchInput, SourceInput
from salience.intelligence.repository import IntelligenceRepository
from salience.posting.postgres_records import PostgresPostRecords
from salience.told import Conflict, NotFound
from salience.workflows.persistence import CanonicalJobStore
from support.base_fakes import FakePipeline

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")


@pytest_asyncio.fixture
async def seeded():
    store = CanonicalJobStore(DATABASE_URL)
    workspace = await store.create_workspace(slug=f"base-{uuid4().hex}", display_name="Base postgres")
    program = await store.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="Urban gardening"
    )
    return workspace.workspace_id, program.content_program_id


def spec_for(seeded, **kwargs) -> GoalSpec:
    workspace_id, program_id = seeded
    return GoalSpec(workspace_id=workspace_id, content_program_id=program_id, niche="gardens", **kwargs)


def sql(statement: str, values: tuple = ()):
    with psycopg.connect(DATABASE_URL) as connection:
        cursor = connection.execute(statement, values)
        return cursor.fetchall() if cursor.description else None


@pytest.mark.asyncio
async def test_goal_round_trip_and_mode_and_stop(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    spec = spec_for(seeded, mode="approval", overrides={"publish": "person"})
    goal = await store.create_goal(spec)
    assert (await store.get_goal(goal.goal_id)) == goal
    assert goal.spec == spec and goal.revision == 1 and not goal.stopped
    changed = await store.set_mode(goal.goal_id, "autonomous", {})
    assert changed.spec.mode == "autonomous" and changed.revision == 2
    stopped = await store.stop_goal(goal.goal_id)
    assert stopped.stopped and stopped.revision == 3
    assert (await store.stop_goal(goal.goal_id)).revision == 3
    with pytest.raises(NotFound):
        await store.get_goal(str(uuid4()))


@pytest.mark.asyncio
async def test_save_cycle_with_stale_revision_conflicts(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    goal = await store.create_goal(spec_for(seeded))
    cycle = await store.create_cycle(goal.goal_id, [])
    assert (cycle.state, cycle.stage, cycle.revision) == ("running", "research", 1)
    from dataclasses import replace

    saved = await store.save_cycle(replace(cycle, stage="brief", data={"a": 1}), [])
    assert saved.revision == 2
    with pytest.raises(Conflict):
        await store.save_cycle(replace(cycle, stage="creative"), [])
    stored = await store.get_cycle(cycle.cycle_id)
    assert (stored.stage, stored.data) == ("brief", {"a": 1})
    assert [c.cycle_id for c in await store.list_cycles(goal.goal_id)] == [cycle.cycle_id]
    assert cycle.cycle_id in [c.cycle_id for c in await store.list_active_cycles()]


@pytest.mark.asyncio
async def test_events_are_ordered_append_only_and_notify(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    goal = await store.create_goal(spec_for(seeded))
    cycle = await store.create_cycle(goal.goal_id, [NewEvent("started", "The cycle started.")])
    await store.save_cycle(
        cycle,
        [
            NewEvent("one", "First thing happened.", {"x": 1}),
            NewEvent("approval_requested", "Your approval is needed.", {"gate": "evidence"}, notify=True),
        ],
    )
    events = await store.list_events(cycle.cycle_id)
    assert [e.seq for e in events] == [1, 2, 3]
    assert [e.kind for e in events] == ["started", "one", "approval_requested"]
    assert events[1].detail == {"x": 1}
    with pytest.raises(psycopg.Error):
        sql("UPDATE base_cycle_events SET summary = 'x' WHERE cycle_id = %s", (cycle.cycle_id,))
    with pytest.raises(psycopg.Error):
        sql("DELETE FROM base_cycle_events WHERE cycle_id = %s", (cycle.cycle_id,))
    mine = [n for n in await store.list_notifications() if n.cycle_id == cycle.cycle_id]
    assert len(mine) == 1
    note = mine[0]
    assert (note.kind, note.workspace_id, note.attempts, note.delivered_at) == (
        "approval_requested",
        seeded[0],
        0,
        None,
    )
    assert note.detail == {"gate": "evidence"}
    assert note.next_try_at is not None
    later = datetime.now(UTC) + timedelta(minutes=10)
    await store.mark_notification(note.notification_id, delivered=False, next_try_at=later)
    again = [n for n in await store.list_notifications() if n.notification_id == note.notification_id][0]
    assert again.next_try_at == later
    await store.mark_notification(note.notification_id, delivered=True)
    again = [n for n in await store.list_notifications() if n.notification_id == note.notification_id][0]
    assert again.attempts == 2 and again.next_try_at is None and again.delivered_at is not None
    assert note.notification_id not in [n.notification_id for n in await store.list_notifications(True)]
    with pytest.raises(NotFound):
        await store.mark_notification(str(uuid4()), delivered=True)


async def make_approval(store, seeded, cycle_id, gate="evidence", subject=None, expires=None, kind="auto"):
    return await store.create_approval(
        workspace_id=seeded[0],
        cycle_id=cycle_id,
        gate=gate,
        approver_kind=kind,
        subject=subject or {"claims": ["c1"]},
        summary="Review this.",
        expires_at=expires or datetime.now(UTC) + timedelta(hours=1),
    )


@pytest.mark.asyncio
async def test_approval_create_resolve_and_second_resolve_conflicts(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    goal = await store.create_goal(spec_for(seeded))
    cycle = await store.create_cycle(goal.goal_id, [])
    subject = {"claims": ["c1"], "nested": {"k": [1, 2]}}
    approval = await make_approval(store, seeded, cycle.cycle_id, subject=subject)
    assert approval.status == "pending" and approval.subject == subject
    assert approval.subject_sha256 == subject_digest(subject)
    assert (await store.get_approval(approval.approval_id)) == approval
    assert approval.approval_id in [a.approval_id for a in await store.list_approvals("pending")]
    resolved = await store.resolve_approval(
        approval.approval_id, status="approved", decided_by="owner", reason="ok"
    )
    assert (resolved.status, resolved.decided_by, resolved.reason) == ("approved", "owner", "ok")
    assert resolved.decided_at is not None
    row = sql(
        "SELECT status, decided_by, decision_reason, request_context->>'schema_version' "
        "FROM approval_requests WHERE id = %s",
        (approval.approval_id,),
    )[0]
    assert row == ("approved", "owner", "ok", "salience.base-approval.v1")
    with pytest.raises(Conflict):
        await store.resolve_approval(approval.approval_id, status="rejected", decided_by="owner", reason="no")
    assert (await store.get_approval(approval.approval_id)).status == "approved"
    assert approval.approval_id not in [a.approval_id for a in await store.list_approvals("pending")]
    with pytest.raises(NotFound):
        await store.get_approval(str(uuid4()))


@pytest.mark.asyncio
async def test_publish_approval_maps_to_publication_effect(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    goal = await store.create_goal(spec_for(seeded))
    cycle = await store.create_cycle(goal.goal_id, [])
    package_id = str(uuid4())
    publish = await make_approval(store, seeded, cycle.cycle_id, "publish", {"ready_package_id": package_id})
    evidence = await make_approval(store, seeded, cycle.cycle_id, "evidence")
    effect = lambda a: sql("SELECT effect_type FROM approval_requests WHERE id = %s", (a.approval_id,))[0][0]
    assert effect(publish) == "publication"
    assert effect(evidence) == "base.evidence"
    assert sql(
        "SELECT request_context @> %s::jsonb FROM approval_requests WHERE id = %s",
        ('{"ready_package_id": "%s"}' % package_id, publish.approval_id),
    )[0][0]
    assert (await store.get_approval(publish.approval_id)).subject == {"ready_package_id": package_id}
    assert (await store.get_approval(publish.approval_id)).gate == "publish"


@pytest.mark.asyncio
async def test_escalate_and_list_due_approvals(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    goal = await store.create_goal(spec_for(seeded))
    cycle = await store.create_cycle(goal.goal_id, [])
    now = datetime.now(UTC)
    due = await make_approval(store, seeded, cycle.cycle_id, expires=now - timedelta(minutes=1))
    later = await make_approval(store, seeded, cycle.cycle_id, expires=now + timedelta(hours=2))
    done = await make_approval(store, seeded, cycle.cycle_id, expires=now - timedelta(minutes=1))
    await store.resolve_approval(done.approval_id, status="rejected", decided_by="owner", reason="no")
    ids = [a.approval_id for a in await store.list_due_approvals(now)]
    assert due.approval_id in ids and later.approval_id not in ids and done.approval_id not in ids
    escalated = await store.escalate_approval(later.approval_id)
    assert escalated.approver_kind == "person"
    assert (await store.get_approval(later.approval_id)).approver_kind == "person"
    with pytest.raises(Conflict):
        await store.escalate_approval(done.approval_id)


@pytest.mark.asyncio
async def test_list_approvals_ignores_other_approval_rows(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    sql(
        "INSERT INTO approval_requests (workspace_id, effect_type, request_context, requested_by) "
        "VALUES (%s, 'other', '{}'::jsonb, 'someone')",
        (seeded[0],),
    )
    assert all(a.gate in ("evidence", "create", "publish") for a in await store.list_approvals())


@pytest.mark.asyncio
async def test_members(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    await store.create_goal(spec_for(seeded))
    name = f"reviewer-{uuid4().hex[:8]}"
    token = uuid4().hex
    invited = await store.add_member(name, token, may_spend=True)
    assert (invited.name, invited.may_spend, invited.may_publish) == (name, True, False)
    assert await store.find_member(token) == invited and invited in await store.list_members()
    assert await store.find_member("nope") is None
    with pytest.raises(Conflict):
        await store.add_member(name, uuid4().hex)
    with pytest.raises(Conflict):
        await store.add_member(f"other-{uuid4().hex[:8]}", token)
    await store.remove_member(name)
    assert await store.find_member(token) is None and invited not in await store.list_members()
    with pytest.raises(NotFound):
        await store.remove_member(name)
    assert await store.add_member(name, uuid4().hex)  # a lost token is replaced this way


@pytest.mark.asyncio
async def test_pending_and_verify_claims(seeded) -> None:
    workspace_id, program_id = seeded
    repository = IntelligenceRepository(DATABASE_URL)
    source_id = await repository.record_source(
        workspace_id=workspace_id,
        program_id=program_id,
        source=SourceInput(
            source_key="rss",
            version="v1",
            connector="rss_atom",
            trust_level="untrusted_external",
            configuration={"url": "https://feeds.example/x.xml"},
        ),
        trace_id="t1",
    )
    fetch_id = await repository.record_fetch(
        workspace_id=workspace_id,
        program_id=program_id,
        fetch=FetchInput(
            source_id=source_id,
            resource_identity="guid-1",
            window_key="w",
            request_fingerprint="fp",
            canonical_url="https://feeds.example/x/1",
            raw_hash="a" * 64,
        ),
        trace_id="t2",
    )
    evidence_id = await repository.record_evidence(
        workspace_id=workspace_id,
        program_id=program_id,
        source_id=source_id,
        fetch_id=fetch_id,
        source_uri="https://feeds.example/x/1",
        content={"title": "t"},
        content_hash="a" * 64,
        idempotency_key="ev-1",
        trace_id="t3",
        source_identity="guid-1",
        fetched_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    claim_id = await repository.record_claim(
        workspace_id=workspace_id,
        program_id=program_id,
        claim=ClaimInput(fingerprint="c-1", text="Seasonal checklists matter"),
        trace_id="t4",
    )
    await repository.link_claim_evidence(
        claim_id=claim_id, evidence_id=evidence_id, relation="supporting", trace_id="t5"
    )
    evidence = PostgresEvidence(DATABASE_URL)
    claim = {"claim_id": claim_id, "text": "Seasonal checklists matter", "supporting": 1, "contradicting": 0}
    assert await evidence.claims_for(workspace_id, program_id, [claim_id]) == [
        {**claim, "verification_status": "unverified", "reviewed_by": None}
    ]
    assert await evidence.claims_for(workspace_id, str(uuid4()), [claim_id]) == []
    # Wrong program or workspace verifies nothing.
    assert await evidence.verify_claims(workspace_id, str(uuid4()), [claim_id], "owner") == 0
    assert await evidence.verify_claims(str(uuid4()), program_id, [claim_id], "owner") == 0
    assert await evidence.verify_claims(workspace_id, program_id, [claim_id], "owner") == 1
    assert await repository.claim_status(claim_id) == ("verified", 0.8)
    provenance = sql("SELECT provenance FROM claims WHERE id = %s", (claim_id,))[0][0]
    assert provenance["reviewed_by"] == "owner" and "reviewed_at" in provenance
    assert await evidence.claims_for(workspace_id, program_id, [claim_id]) == [
        {**claim, "verification_status": "verified", "reviewed_by": "owner"}
    ]


@pytest.mark.asyncio
async def test_reverifying_a_claim_records_the_newer_reviewer(seeded) -> None:
    workspace_id, program_id = seeded
    repository = IntelligenceRepository(DATABASE_URL)
    evidence = PostgresEvidence(DATABASE_URL)
    by_ai = await repository.record_claim(
        workspace_id=workspace_id, program_id=program_id, claim=ClaimInput(fingerprint="a", text="AI checked"), trace_id="t"
    )
    by_pipeline = await repository.record_claim(
        workspace_id=workspace_id,
        program_id=program_id,
        claim=ClaimInput(fingerprint="b", text="Pipeline verified", verification_status="verified", confidence=0.9),
        trace_id="t",
    )
    contradicted = await repository.record_claim(
        workspace_id=workspace_id,
        program_id=program_id,
        claim=ClaimInput(fingerprint="c", text="Contradicted", verification_status="contradicted", confidence=0.0),
        trace_id="t",
    )
    assert await evidence.verify_claims(workspace_id, program_id, [by_ai], "ai:no-checks") == 1
    first_at = sql("SELECT provenance->>'reviewed_at' FROM claims WHERE id = %s", (by_ai,))[0][0]
    every = [by_ai, by_pipeline, contradicted]

    async def reviewed() -> dict[str, tuple[str, str | None]]:
        claims = await evidence.claims_for(workspace_id, program_id, every)
        return {c["claim_id"]: (c["verification_status"], c["reviewed_by"]) for c in claims}

    assert await reviewed() == {
        by_ai: ("verified", "ai:no-checks"),
        by_pipeline: ("verified", None),
        contradicted: ("contradicted", None),
    }
    assert await evidence.verify_claims(workspace_id, program_id, every, "owner") == 2
    assert await reviewed() == {
        by_ai: ("verified", "owner"),
        by_pipeline: ("verified", "owner"),
        contradicted: ("contradicted", None),
    }
    second_at = sql("SELECT provenance->>'reviewed_at' FROM claims WHERE id = %s", (by_ai,))[0][0]
    assert second_at != first_at
    assert await repository.claim_status(by_ai) == ("verified", 0.8)
    assert await repository.claim_status(by_pipeline) == ("verified", 0.9)
    assert await repository.claim_status(contradicted) == ("contradicted", 0.0)


@pytest.mark.asyncio
async def test_approval_mode_walks_to_completed_on_postgres(seeded) -> None:
    workspace_id, program_id = seeded
    store = PostgresBaseStore(DATABASE_URL)
    memory_evidence = InMemoryEvidence()
    memory_evidence.add(workspace_id, program_id, "claim 0", supporting=1)
    pipeline = FakePipeline(memory_evidence)
    pipeline.register(workspace_id, program_id, "n")
    approvals = ApprovalService(store, ai=NoChecksReviewer(), evidence=memory_evidence)
    orch = Orchestrator(
        store=store,
        control=pipeline,
        approvals=approvals,
        evidence=memory_evidence,
        budgets=PostgresBudgets(DATABASE_URL),
    )
    ((creative_budget_id,),) = sql(
        "INSERT INTO budgets (workspace_id, content_program_id, name, scope, limit_amount) "
        "VALUES (%s, %s, %s, 'creative', 1) RETURNING id::text",
        (workspace_id, program_id, f"goal-{uuid4()}"),
    )
    spec = GoalSpec(
        workspace_id=workspace_id,
        content_program_id=program_id,
        niche="n",
        mode="approval",
        publish=PublishTarget(publisher_account_id=str(uuid4()), budget_id=str(uuid4())),
        max_cycle_spend_micros=1,
        creative_budget_id=creative_budget_id,
    )
    goal = await store.create_goal(spec)
    owner = Actor("owner")
    cycle = await orch.start_cycle(goal.goal_id, owner)
    cycle = await orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "evidence_gate")
    for gate, next_stage in (("evidence", "create_gate"), ("create", "publish_gate")):
        cycle = await _approve(store, approvals, orch, cycle, gate)
        assert (cycle.state, cycle.stage) == ("waiting", next_stage)
    cycle = await _approve(store, approvals, orch, cycle, "publish")
    assert cycle.state == "completed"
    mine = [a for a in await store.list_approvals() if a.cycle_id == cycle.cycle_id]
    assert len(mine) == 3 and all(a.decided_by == "owner" for a in mine)
    notes = [n for n in await store.list_notifications() if n.cycle_id == cycle.cycle_id]
    assert len([n for n in notes if n.kind == "approval_requested"]) == 3
    events = await store.list_events(cycle.cycle_id)
    assert [e.seq for e in events] == list(range(1, len(events) + 1))


async def _approve(store, approvals, orch, cycle, gate):
    cycle = await store.get_cycle(cycle.cycle_id)
    assert cycle.state == "waiting"
    approval = await store.get_approval(cycle.pending_approval_id)
    assert approval.gate == gate
    await approvals.decide(
        approval.approval_id,
        actor=Actor("owner"),
        action="approve",
        reason="Looks right",
        subject_sha256=approval.subject_sha256,
    )
    return await orch.run_until_blocked(cycle.cycle_id)


@pytest.mark.asyncio
async def test_unreadable_ids_are_not_found_and_missing_workspace_is_a_value_error() -> None:
    store = PostgresBaseStore(DATABASE_URL)
    for lookup in (store.get_goal, store.get_cycle, store.get_approval, store.list_cycles, store.list_events):
        with pytest.raises(NotFound):
            await lookup("not-a-uuid")
    with pytest.raises(NotFound):
        await store.resolve_approval("not-a-uuid", status="approved", decided_by="owner", reason="ok")
    with pytest.raises(ValueError, match="workspace or program does not exist"):
        await store.create_goal(
            GoalSpec(workspace_id=str(uuid4()), content_program_id=str(uuid4()), niche="n")
        )


@pytest.mark.asyncio
async def test_list_approvals_filters_by_cycle(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    goal = await store.create_goal(spec_for(seeded))
    cycle = await store.create_cycle(goal.goal_id, [])
    other = await store.create_cycle(goal.goal_id, [])
    mine = await make_approval(store, seeded, cycle.cycle_id)
    theirs = await make_approval(store, seeded, other.cycle_id)
    assert [a.approval_id for a in await store.list_approvals(cycle_id=cycle.cycle_id)] == [mine.approval_id]
    assert [a.approval_id for a in await store.list_approvals("pending", cycle_id=other.cycle_id)] == [
        theirs.approval_id
    ]
    assert await store.list_approvals("approved", cycle_id=cycle.cycle_id) == []


async def make_claims(seeded, *texts, link=True):
    workspace_id, program_id = seeded
    repository = IntelligenceRepository(DATABASE_URL)
    source_id = await repository.record_source(
        workspace_id=workspace_id,
        program_id=program_id,
        source=SourceInput(
            source_key="rss", version="v1", connector="rss_atom", trust_level="untrusted_external",
            configuration={"url": "https://feeds.example/x.xml"},
        ),
        trace_id="t1",
    )
    fetch_id = await repository.record_fetch(
        workspace_id=workspace_id,
        program_id=program_id,
        fetch=FetchInput(
            source_id=source_id, resource_identity="guid-1", window_key="w", request_fingerprint="fp",
            canonical_url="https://feeds.example/x/1", raw_hash="a" * 64,
        ),
        trace_id="t2",
    )
    evidence_id = await repository.record_evidence(
        workspace_id=workspace_id, program_id=program_id, source_id=source_id, fetch_id=fetch_id,
        source_uri="https://feeds.example/x/1", content={"title": "t"}, content_hash="a" * 64,
        idempotency_key="ev-1", trace_id="t3", source_identity="guid-1",
        fetched_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    ids = []
    for index, text in enumerate(texts):
        claim_id = await repository.record_claim(
            workspace_id=workspace_id, program_id=program_id,
            claim=ClaimInput(fingerprint=f"c-{index}", text=text), trace_id="t4",
        )
        if link:
            await repository.link_claim_evidence(
                claim_id=claim_id, evidence_id=evidence_id, relation="supporting", trace_id="t5"
            )
        ids.append(claim_id)
    return repository, ids


async def statuses(seeded, *claim_ids: str) -> dict[str, str]:
    workspace_id, program_id = seeded
    claims = await PostgresEvidence(DATABASE_URL).claims_for(workspace_id, program_id, claim_ids)
    return {c["claim_id"]: c["verification_status"] for c in claims}


async def pending_approval(seeded):
    store = PostgresBaseStore(DATABASE_URL)
    goal = await store.create_goal(spec_for(seeded))
    cycle = await store.create_cycle(goal.goal_id, [])
    return store, await make_approval(store, seeded, cycle.cycle_id)


@pytest.mark.asyncio
async def test_resolve_with_rejected_claims_records_them(seeded) -> None:
    store, approval = await pending_approval(seeded)
    first, second = str(uuid4()), str(uuid4())
    resolved = await store.resolve_approval(
        approval.approval_id, status="approved", decided_by="owner", reason="ok",
        rejected_claim_ids=[second, first, second],
    )
    assert resolved.status == "approved"
    assert await store.rejected_claim_ids(approval.approval_id) == sorted([first, second])
    rows = sql(
        "SELECT decision, decided_by, reason FROM base_claim_decisions WHERE approval_id = %s",
        (approval.approval_id,),
    )
    assert sorted(rows) == [("rejected", "owner", "ok")] * 2
    # A conflicting second resolution writes nothing.
    with pytest.raises(Conflict):
        await store.resolve_approval(
            approval.approval_id, status="rejected", decided_by="owner", reason="no",
            rejected_claim_ids=[str(uuid4())],
        )
    assert await store.rejected_claim_ids(approval.approval_id) == sorted([first, second])


@pytest.mark.asyncio
async def test_rejected_claim_ids_empty_when_none(seeded) -> None:
    store, approval = await pending_approval(seeded)
    await store.resolve_approval(approval.approval_id, status="approved", decided_by="owner", reason="ok")
    assert await store.rejected_claim_ids(approval.approval_id) == []
    assert await store.rejected_claim_ids(str(uuid4())) == []
    assert await store.rejected_claim_ids("not-a-uuid") == []


@pytest.mark.asyncio
async def test_reject_claims_is_idempotent_and_final(seeded) -> None:
    workspace_id, program_id = seeded
    repository, (keep, drop) = await make_claims(seeded, "keep", "drop")
    evidence = PostgresEvidence(DATABASE_URL)
    assert await evidence.reject_claims(workspace_id, program_id, []) == 0
    assert await evidence.reject_claims(workspace_id, program_id, [drop, "not-a-uuid", str(uuid4())]) == 1
    assert await evidence.reject_claims(workspace_id, program_id, [drop]) == 0
    assert await evidence.reject_claims(workspace_id, str(uuid4()), [keep]) == 0
    assert await evidence.reject_claims(str(uuid4()), program_id, [keep]) == 0
    assert await statuses(seeded, keep, drop) == {keep: "unverified", drop: "rejected"}
    assert (await repository.claim_status(drop))[0] == "rejected"


@pytest.mark.asyncio
async def test_verify_never_overrides_rejected(seeded) -> None:
    workspace_id, program_id = seeded
    _, (keep, drop) = await make_claims(seeded, "keep", "drop")
    evidence = PostgresEvidence(DATABASE_URL)
    await evidence.reject_claims(workspace_id, program_id, [drop])
    assert await evidence.verify_claims(workspace_id, program_id, [keep, drop], "owner") == 1
    assert await statuses(seeded, keep, drop) == {keep: "verified", drop: "rejected"}
    assert await evidence.reject_claims(workspace_id, program_id, [keep]) == 1
    assert await statuses(seeded, keep, drop) == {keep: "rejected", drop: "rejected"}


@pytest.mark.asyncio
async def test_unverify_returns_verified_to_pending_only(seeded) -> None:
    workspace_id, program_id = seeded
    repository, (a, b, c) = await make_claims(seeded, "a", "b", "c")
    evidence = PostgresEvidence(DATABASE_URL)
    await evidence.verify_claims(workspace_id, program_id, [a, b], "owner")
    await evidence.reject_claims(workspace_id, program_id, [b])
    assert await evidence.unverify_claims(workspace_id, program_id, []) == 0
    assert await evidence.unverify_claims(workspace_id, program_id, [a, b, c, "not-a-uuid"]) == 1
    assert await evidence.unverify_claims(workspace_id, str(uuid4()), [a]) == 0
    assert await statuses(seeded, a, b, c) == {a: "unverified", b: "rejected", c: "unverified"}
    assert (await repository.claim_status(b))[0] == "rejected"


@pytest.mark.asyncio
async def test_claims_for_reads_only_the_named_claims_of_the_program(seeded) -> None:
    workspace_id, program_id = seeded
    repository, (a, b, c, _) = await make_claims(seeded, "a", "b", "c", "not named")
    other_program = await CanonicalJobStore(DATABASE_URL).create_content_program(
        workspace_id=workspace_id, slug=f"other-{uuid4().hex}", name="Other", niche="n"
    )
    elsewhere = await repository.record_claim(
        workspace_id=workspace_id, program_id=other_program.content_program_id,
        claim=ClaimInput(fingerprint="c-0", text="another program's claim"), trace_id="t",
    )
    evidence = PostgresEvidence(DATABASE_URL)
    await evidence.verify_claims(workspace_id, program_id, [b], "ai:no-checks")
    await evidence.reject_claims(workspace_id, program_id, [c])
    named = [c, "not-a-uuid", str(uuid4()), elsewhere, b, a, a]
    # Ordered by when the claims were recorded, whatever order the ids come in; unknown and foreign ids drop.
    assert await evidence.claims_for(workspace_id, program_id, named) == [
        {"claim_id": a, "text": "a", "verification_status": "unverified", "reviewed_by": None,
         "supporting": 1, "contradicting": 0},
        {"claim_id": b, "text": "b", "verification_status": "verified", "reviewed_by": "ai:no-checks",
         "supporting": 1, "contradicting": 0},
        {"claim_id": c, "text": "c", "verification_status": "rejected", "reviewed_by": None,
         "supporting": 1, "contradicting": 0},
    ]
    assert await evidence.claims_for(workspace_id, program_id, []) == []
    assert await evidence.claims_for(str(uuid4()), program_id, [a]) == []
    assert await evidence.claims_for(workspace_id, str(uuid4()), [a]) == []


@pytest.mark.asyncio
async def test_person_rejection_marks_the_claim_when_decided_on_postgres(seeded) -> None:
    workspace_id, program_id = seeded
    repository, (keep, drop) = await make_claims(seeded, "keep", "drop")
    runtime = postgres_runtime(FakePipeline(InMemoryEvidence()), DATABASE_URL)
    goal = await runtime.store.create_goal(spec_for(seeded, mode="approval"))
    cycle = await runtime.store.create_cycle(goal.goal_id, [])
    stored = await PostgresEvidence(DATABASE_URL).claims_for(workspace_id, program_id, [keep, drop])
    claims = [{key: c[key] for key in ("claim_id", "text", "supporting", "contradicting")} for c in stored]
    approval = await runtime.approvals.open(goal, cycle.cycle_id, "evidence", {"claims": claims}, "Check.")
    assert approval.status == "pending"

    await runtime.approvals.decide(
        approval.approval_id,
        actor=Actor("reviewer", "robin"),
        action="reject",
        reason="wrong",
        subject_sha256=approval.subject_sha256,
        rejected_claim_ids=[drop],
    )

    # No cycle step ran: the decision itself marked the claim.
    assert (await repository.claim_status(drop))[0] == "rejected"
    assert (await repository.claim_status(keep))[0] == "unverified"
    await runtime.orchestrator.end(cycle.cycle_id, Actor("owner"))
    assert (await repository.claim_status(drop))[0] == "rejected"


@pytest.mark.asyncio
async def test_claim_decisions_are_append_only(seeded) -> None:
    store, approval = await pending_approval(seeded)
    await store.resolve_approval(
        approval.approval_id, status="approved", decided_by="owner", reason="ok",
        rejected_claim_ids=[str(uuid4())],
    )
    with pytest.raises(psycopg.Error):
        sql("UPDATE base_claim_decisions SET reason = 'x' WHERE approval_id = %s", (approval.approval_id,))
    with pytest.raises(psycopg.Error):
        sql("DELETE FROM base_claim_decisions WHERE approval_id = %s", (approval.approval_id,))
    assert len(await store.rejected_claim_ids(approval.approval_id)) == 1


@pytest.mark.asyncio
async def test_concurrent_starts_respect_max_cycles(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    goal = await store.create_goal(spec_for(seeded, max_cycles=1))
    results = await asyncio.gather(
        store.create_cycle(goal.goal_id, []), store.create_cycle(goal.goal_id, []), return_exceptions=True
    )
    assert sum(isinstance(r, CycleLimitReached) for r in results) == 1
    assert len(await store.list_cycles(goal.goal_id)) == 1
    with pytest.raises(CycleLimitReached, match="This goal has made all that it was to make."):
        await store.create_cycle(goal.goal_id, [])


@pytest.mark.asyncio
async def test_goal_without_new_fields_loads(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    goal = await store.create_goal(spec_for(seeded))
    old = goal.spec.model_dump(mode="json")
    del old["max_cycles"], old["video_intent"]
    sql("UPDATE base_goals SET spec = %s WHERE id = %s", (Jsonb(old), goal.goal_id))
    loaded = await store.get_goal(goal.goal_id)
    assert loaded.spec.max_cycles is None and loaded.spec.video_intent is None
    assert (await store.create_cycle(goal.goal_id, [])).goal_id == goal.goal_id


@pytest.mark.asyncio
async def test_video_intent_round_trips(seeded) -> None:
    from salience.intelligence.video_intent import VideoIntent

    intent = VideoIntent(
        objective="Show a craft technique", visual_style="documentary", audience="beginners",
        language="en", region="IE", duration_seconds=60, required_actions=("Show the artisan working",),
        requires_subject_motion=True, allow_still_fallback=False,
    )
    store = PostgresBaseStore(DATABASE_URL)
    goal = await store.create_goal(spec_for(seeded, max_cycles=3, video_intent=intent))
    loaded = await store.get_goal(goal.goal_id)
    assert loaded.spec.video_intent == intent and loaded.spec.max_cycles == 3


@pytest.mark.asyncio
async def test_a_channel_is_kept_and_changed_and_its_cycle_keeps_its_plan(seeded) -> None:
    store = PostgresBaseStore(DATABASE_URL)
    goal = await store.create_goal(spec_for(seeded, channel={"forms": ["post"], "times": ["08:00"], "time_zone": "UTC"}))
    changed = await store.set_fields(goal.goal_id, {"channel": ChannelSettings(forms=("thread",)), "niche": "Bees"}, who="owner")
    assert changed.spec.channel == ChannelSettings(forms=("thread",)) and changed.spec.niche == "Bees"
    assert await store.get_goal(goal.goal_id) == changed and changed.terms > goal.terms
    records = PostgresPostRecords(DATABASE_URL)
    ideas = PostgresIdeas(DATABASE_URL)
    idea = await ideas.add("Bees dance", note="", heard_id=None, who="owner", goal_id=goal.goal_id)
    cycle = await store.create_cycle(goal.goal_id, [])
    kept = await Channel(ideas, records).plan(changed, cycle.cycle_id)
    assert (kept.plan.topic, kept.plan.form, kept.plan.idea_id) == ("Bees dance", "thread", idea.idea_id)
    assert await Channel(ideas, records).plan(changed, cycle.cycle_id) == kept
    saved = await store.save_cycle(replace(cycle, data={"plan": cycle_plan(kept)}), [])
    assert for_cycle(changed, saved).spec.niche == "Bees dance"
    await store.add_notification(seeded[0], f"report-{goal.goal_id}", "One.")
    await store.add_notification(seeded[0], f"report-{goal.goal_id}", "Two.")
    last = await store.last_notification(f"report-{goal.goal_id}")
    assert last is not None and last.summary == "Two." and await store.last_notification("nothing") is None
    kind, long_ago = f"weekly-{goal.goal_id}", datetime.now(UTC) - timedelta(days=7)
    told = await asyncio.gather(*(store.tell_once(seeded[0], kind, "How it goes.", long_ago) for _ in range(4)))
    assert sorted(told) == [False, False, False, True]
    assert not await store.tell_once(seeded[0], kind, "Again.", long_ago)
    assert await store.tell_once(seeded[0], kind, "Next week.", datetime.now(UTC))
    first = await store.told_since()
    assert first is not None and first <= last.created_at
