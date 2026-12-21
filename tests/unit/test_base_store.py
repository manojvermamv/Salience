from datetime import UTC, datetime

import pytest

from salience.base.contracts import GoalSpec
from salience.base.store import Conflict, InMemoryBaseStore, NewEvent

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
    assert await store.add_member("ann", "h1") == "ann"
    with pytest.raises(Conflict):
        await store.add_member("ann", "h2")
    assert await store.find_member("h1") == "ann"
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
