from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from salience.base.budgets import (
    GoalBudgetSetAside,
    GoalBudgetUnavailable,
    GoalBudgetUsedUp,
    InMemoryBudgets,
    Spend,
)
from salience.base.contracts import Goal, GoalSpec
from salience.base.store_memory import InMemoryBaseStore

WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"
BUDGET = "00000000-0000-4000-8000-000000000003"
OTHER_WS = "00000000-0000-4000-8000-000000000009"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 22, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


async def spending_goal(store: InMemoryBaseStore, ceiling: int, *, workspace_id: str = WS) -> Goal:
    spec = GoalSpec(
        workspace_id=workspace_id,
        content_program_id=PROG,
        niche="n",
        max_cycle_spend_micros=ceiling,
        creative_budget_id=BUDGET,
    )
    return await store.create_goal(spec)


async def finish(store: InMemoryBaseStore, cycle_id: str, state: str) -> None:
    cycle = await store.get_cycle(cycle_id)
    await store.save_cycle(replace(cycle, state=state), [])


@pytest.mark.asyncio
async def test_open_cycle_budget_is_idempotent() -> None:
    store = InMemoryBaseStore()
    budgets = InMemoryBudgets({BUDGET: 5_000_000}, store=store)
    goal = await spending_goal(store, 1_000_000)
    cycle = await store.create_cycle(goal.goal_id, [])
    first = await budgets.open_cycle_budget(goal=goal, cycle_id=cycle.cycle_id)
    again = await budgets.open_cycle_budget(goal=goal, cycle_id=cycle.cycle_id)
    assert again == first
    assert (first.cycle_id, first.limit_micros) == (cycle.cycle_id, 1_000_000)
    assert first.budget_id != BUDGET
    assert await budgets.cycle_spend(cycle.cycle_id) == Spend(limit_micros=1_000_000, committed_micros=0)
    other = await store.create_cycle(goal.goal_id, [])
    second = await budgets.open_cycle_budget(goal=goal, cycle_id=other.cycle_id)
    assert second.budget_id != first.budget_id
    assert await budgets.cycle_spend("no-such-cycle") is None


@pytest.mark.asyncio
async def test_cycle_limit_is_capped_by_goal_remaining() -> None:
    store = InMemoryBaseStore()
    budgets = InMemoryBudgets({BUDGET: 2_500_000}, store=store)
    goal = await spending_goal(store, 1_000_000)
    limits = []
    for _ in range(3):
        cycle = await store.create_cycle(goal.goal_id, [])
        limits.append((await budgets.open_cycle_budget(goal=goal, cycle_id=cycle.cycle_id)).limit_micros)
    assert limits == [1_000_000, 1_000_000, 500_000]


@pytest.mark.asyncio
async def test_overspent_open_cycle_counts_what_it_committed() -> None:
    store = InMemoryBaseStore()
    budgets = InMemoryBudgets({BUDGET: 3_000_000}, store=store)
    goal = await spending_goal(store, 1_000_000)
    first = await store.create_cycle(goal.goal_id, [])
    await budgets.open_cycle_budget(goal=goal, cycle_id=first.cycle_id)
    # A provider settled above its reservation: the open cycle counts its larger committed amount.
    budgets.record_spend(first.cycle_id, 1_600_000)
    second = await store.create_cycle(goal.goal_id, [])
    opened = await budgets.open_cycle_budget(goal=goal, cycle_id=second.cycle_id)
    assert opened.limit_micros == 1_000_000
    third = await store.create_cycle(goal.goal_id, [])
    assert (await budgets.open_cycle_budget(goal=goal, cycle_id=third.cycle_id)).limit_micros == 400_000


@pytest.mark.asyncio
async def test_used_up_goal_budget_raises() -> None:
    store = InMemoryBaseStore()
    budgets = InMemoryBudgets({BUDGET: 1_000_000}, store=store)
    goal = await spending_goal(store, 1_000_000)
    first = await store.create_cycle(goal.goal_id, [])
    await budgets.open_cycle_budget(goal=goal, cycle_id=first.cycle_id)
    budgets.record_spend(first.cycle_id, 1_000_000)
    second = await store.create_cycle(goal.goal_id, [])
    with pytest.raises(GoalBudgetUsedUp) as raised:
        await budgets.open_cycle_budget(goal=goal, cycle_id=second.cycle_id)
    assert not isinstance(raised.value, (GoalBudgetUnavailable, GoalBudgetSetAside))
    assert await budgets.cycle_spend(second.cycle_id) is None


@pytest.mark.asyncio
async def test_budget_held_by_open_cycles_is_set_aside_not_used_up() -> None:
    store = InMemoryBaseStore()
    budgets = InMemoryBudgets({BUDGET: 2_000_000}, store=store)
    goal = await spending_goal(store, 1_000_000)
    first, second, third = [await store.create_cycle(goal.goal_id, []) for _ in range(3)]
    await budgets.open_cycle_budget(goal=goal, cycle_id=first.cycle_id)
    await budgets.open_cycle_budget(goal=goal, cycle_id=second.cycle_id)
    # Nothing was spent: the two unfinished cycles only hold the budget.
    with pytest.raises(GoalBudgetSetAside):
        await budgets.open_cycle_budget(goal=goal, cycle_id=third.cycle_id)
    # Callers that only know "used up" still refuse to spend.
    assert issubclass(GoalBudgetSetAside, GoalBudgetUsedUp)
    budgets.record_spend(first.cycle_id, 1_000_000)
    with pytest.raises(GoalBudgetSetAside):
        await budgets.open_cycle_budget(goal=goal, cycle_id=third.cycle_id)
    budgets.record_spend(second.cycle_id, 1_000_000)
    with pytest.raises(GoalBudgetUsedUp) as raised:
        await budgets.open_cycle_budget(goal=goal, cycle_id=third.cycle_id)
    assert not isinstance(raised.value, GoalBudgetSetAside)
    assert await budgets.cycle_spend(third.cycle_id) is None


@pytest.mark.asyncio
async def test_unknown_goal_budget_is_unavailable() -> None:
    store = InMemoryBaseStore()
    goal = await spending_goal(store, 1_000_000)
    cycle = await store.create_cycle(goal.goal_id, [])
    with pytest.raises(GoalBudgetUnavailable):
        await InMemoryBudgets({}, store=store).open_cycle_budget(goal=goal, cycle_id=cycle.cycle_id)
    # Callers that only know "used up" still catch it.
    assert issubclass(GoalBudgetUnavailable, GoalBudgetUsedUp)


@pytest.mark.asyncio
async def test_goals_sharing_one_budget_draw_from_the_same_remainder() -> None:
    store = InMemoryBaseStore()
    budgets = InMemoryBudgets({BUDGET: 1_000_000}, store=store)
    one = await spending_goal(store, 1_000_000)
    two = await spending_goal(store, 1_000_000)
    await budgets.open_cycle_budget(goal=one, cycle_id=(await store.create_cycle(one.goal_id, [])).cycle_id)
    with pytest.raises(GoalBudgetUsedUp):
        await budgets.open_cycle_budget(goal=two, cycle_id=(await store.create_cycle(two.goal_id, [])).cycle_id)


@pytest.mark.asyncio
async def test_dry_run_goal_cannot_open_a_cycle_budget() -> None:
    store = InMemoryBaseStore()
    goal = await store.create_goal(GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n"))
    cycle = await store.create_cycle(goal.goal_id, [])
    with pytest.raises(ValueError):
        await InMemoryBudgets({BUDGET: 1}, store=store).open_cycle_budget(goal=goal, cycle_id=cycle.cycle_id)


@pytest.mark.asyncio
async def test_close_finished_closes_only_final_cycles() -> None:
    clock = Clock()
    store = InMemoryBaseStore(clock=clock)
    budgets = InMemoryBudgets({BUDGET: 2_000_000}, store=store, clock=clock)
    goal = await spending_goal(store, 1_000_000)
    done = await store.create_cycle(goal.goal_id, [])
    held = await store.create_cycle(goal.goal_id, [])
    await budgets.open_cycle_budget(goal=goal, cycle_id=done.cycle_id)
    await budgets.open_cycle_budget(goal=goal, cycle_id=held.cycle_id)
    budgets.record_spend(done.cycle_id, 300_000)
    await finish(store, done.cycle_id, "completed")
    await finish(store, held.cycle_id, "held")
    assert await budgets.close_finished() == 1
    assert await budgets.close_finished() == 0
    # The finished cycle now counts only what it spent; the held one still holds its whole limit.
    third = await store.create_cycle(goal.goal_id, [])
    assert (await budgets.open_cycle_budget(goal=goal, cycle_id=third.cycle_id)).limit_micros == 700_000
    assert await budgets.cycle_spend(done.cycle_id) == Spend(limit_micros=1_000_000, committed_micros=300_000)


@pytest.mark.asyncio
async def test_workspace_spend_sums_cycle_budgets_created_since() -> None:
    clock = Clock()
    store = InMemoryBaseStore(clock=clock)
    budgets = InMemoryBudgets({BUDGET: 10_000_000}, store=store, clock=clock)
    goal = await spending_goal(store, 1_000_000)
    elsewhere = await spending_goal(store, 1_000_000, workspace_id=OTHER_WS)
    old = await store.create_cycle(goal.goal_id, [])
    await budgets.open_cycle_budget(goal=goal, cycle_id=old.cycle_id)
    budgets.record_spend(old.cycle_id, 100_000)
    clock.now += timedelta(days=1)
    today = clock.now
    new = await store.create_cycle(goal.goal_id, [])
    await budgets.open_cycle_budget(goal=goal, cycle_id=new.cycle_id)
    budgets.record_spend(new.cycle_id, 250_000)
    budgets.record_spend(new.cycle_id, 50_000)
    foreign = await store.create_cycle(elsewhere.goal_id, [])
    await budgets.open_cycle_budget(goal=elsewhere, cycle_id=foreign.cycle_id)
    budgets.record_spend(foreign.cycle_id, 900_000)
    assert await budgets.workspace_spend(WS, today) == 300_000
    assert await budgets.workspace_spend(WS, today - timedelta(days=2)) == 400_000
