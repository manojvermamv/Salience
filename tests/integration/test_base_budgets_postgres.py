import asyncio
import os
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio

from salience.base.approvals import ApprovalService, NoChecksReviewer
from salience.base.budgets import CycleBudget, GoalBudgetSetAside, GoalBudgetUnavailable, GoalBudgetUsedUp, Spend
from salience.base.contracts import Actor, Goal, GoalSpec
from salience.base.orchestrator import Orchestrator
from salience.base.postgres import PostgresBaseStore
from salience.base.postgres_budgets import PostgresBudgets
from salience.base.store import InMemoryEvidence
from salience.governance.cost_repository import CostReservationRepository
from salience.governance.costs import BudgetExceeded
from salience.workflows.persistence import CanonicalJobStore
from support.base_fakes import FakePipeline

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")


@pytest_asyncio.fixture
async def seeded() -> tuple[str, str]:
    jobs = CanonicalJobStore(DATABASE_URL)
    workspace = await jobs.create_workspace(slug=f"base-budget-{uuid4().hex}", display_name="Base budgets")
    program = await jobs.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="n"
    )
    return workspace.workspace_id, program.content_program_id


def sql(statement: str, values: tuple = ()):
    with psycopg.connect(DATABASE_URL) as connection:
        cursor = connection.execute(statement, values)
        return cursor.fetchall() if cursor.description else None


def goal_budget(workspace_id: str, program_id: str, limit: str, status: str = "active") -> str:
    ((budget_id,),) = sql(
        """
        INSERT INTO budgets (workspace_id, content_program_id, name, scope, limit_amount, status)
        VALUES (%s, %s, %s, 'creative', %s, %s) RETURNING id::text
        """,
        (workspace_id, program_id, f"goal-{uuid4()}", Decimal(limit), status),
    )
    return budget_id


def reserve_directly(budget_id: str, micros: int) -> None:
    amount = Decimal(micros) / Decimal(1_000_000)
    sql(
        """
        INSERT INTO budget_reservations (budget_id, reservation_key, estimated_amount, reserved_amount, status)
        VALUES (%s, %s, %s, %s, 'reserved')
        """,
        (budget_id, f"test-{uuid4()}", amount, amount),
    )


async def spending_goal(store: PostgresBaseStore, seeded: tuple[str, str], budget_id: str, ceiling: int) -> Goal:
    workspace_id, program_id = seeded
    return await store.create_goal(
        GoalSpec(
            workspace_id=workspace_id,
            content_program_id=program_id,
            niche="n",
            max_cycle_spend_micros=ceiling,
            creative_budget_id=budget_id,
        )
    )


async def set_state(store: PostgresBaseStore, cycle_id: str, state: str) -> None:
    cycle = await store.get_cycle(cycle_id)
    await store.save_cycle(replace(cycle, state=state), [])


def budget_status(budget_id: str) -> str:
    return sql("SELECT status FROM budgets WHERE id = %s", (budget_id,))[0][0]


@pytest.mark.asyncio
async def test_an_allowance_that_is_opened_for_a_goal_pays_for_its_cycles_and_no_more(seeded: tuple[str, str]) -> None:
    store, budgets = PostgresBaseStore(DATABASE_URL), PostgresBudgets(DATABASE_URL)
    workspace_id, program_id = seeded
    first = await budgets.open_goal_budget(workspace_id=workspace_id, program_id=program_id, limit_micros=2_500_000)
    second = await budgets.open_goal_budget(workspace_id=workspace_id, program_id=program_id, limit_micros=2_500_000)
    assert first != second
    goal = await spending_goal(store, seeded, first, 2_000_000)
    one = await store.create_cycle(goal.goal_id, [])
    other = await store.create_cycle(goal.goal_id, [])
    assert (await budgets.open_cycle_budget(goal=goal, cycle_id=one.cycle_id)).limit_micros == 2_000_000
    assert (await budgets.open_cycle_budget(goal=goal, cycle_id=other.cycle_id)).limit_micros == 500_000


@pytest.mark.asyncio
async def test_postgres_cycle_budget_limits_and_idempotency(seeded) -> None:
    workspace_id, program_id = seeded
    store = PostgresBaseStore(DATABASE_URL)
    budgets = PostgresBudgets(DATABASE_URL)
    parent = goal_budget(workspace_id, program_id, "2.500000")
    goal = await spending_goal(store, seeded, parent, 1_000_000)
    (since,) = sql("SELECT now()")[0]
    cycles = [await store.create_cycle(goal.goal_id, []) for _ in range(4)]

    first = await budgets.open_cycle_budget(goal=goal, cycle_id=cycles[0].cycle_id)
    assert first == CycleBudget(cycle_id=cycles[0].cycle_id, budget_id=first.budget_id, limit_micros=1_000_000)
    assert await budgets.open_cycle_budget(goal=goal, cycle_id=cycles[0].cycle_id) == first
    row = sql(
        """
        SELECT workspace_id::text, content_program_id::text, name, scope, currency, limit_amount, status
        FROM budgets WHERE id = %s
        """,
        (first.budget_id,),
    )
    assert row == [
        (workspace_id, program_id, f"base-cycle:{cycles[0].cycle_id}", "base_cycle", "USD", Decimal("1.000000"), "active")
    ]
    assert sql(
        "SELECT goal_id::text, budget_id::text, limit_micros FROM base_cycle_budgets WHERE cycle_id = %s",
        (cycles[0].cycle_id,),
    ) == [(goal.goal_id, first.budget_id, 1_000_000)]

    second = await budgets.open_cycle_budget(goal=goal, cycle_id=cycles[1].cycle_id)
    third = await budgets.open_cycle_budget(goal=goal, cycle_id=cycles[2].cycle_id)
    assert (second.limit_micros, third.limit_micros) == (1_000_000, 500_000)
    with pytest.raises(GoalBudgetUsedUp) as raised:
        await budgets.open_cycle_budget(goal=goal, cycle_id=cycles[3].cycle_id)
    assert not isinstance(raised.value, GoalBudgetUnavailable)
    assert sql("SELECT 1 FROM base_cycle_budgets WHERE cycle_id = %s", (cycles[3].cycle_id,)) == []

    reserve_directly(first.budget_id, 300_000)
    assert await budgets.cycle_spend(cycles[0].cycle_id) == Spend(limit_micros=1_000_000, committed_micros=300_000)
    assert await budgets.cycle_spend(cycles[3].cycle_id) is None
    assert await budgets.cycle_spend(str(uuid4())) is None
    assert await budgets.cycle_spend("not-a-uuid") is None

    # The first cycle finishes: its budget closes and only what it committed still counts.
    await set_state(store, cycles[0].cycle_id, "completed")
    await set_state(store, cycles[1].cycle_id, "held")
    assert await budgets.close_finished() >= 1
    assert (budget_status(first.budget_id), budget_status(second.budget_id)) == ("closed", "active")
    assert await budgets.close_finished() == 0
    # Spend against the goal budget itself also counts: 2.5 - 0.2 - 0.3 - 1.0 - 0.5 = 0.5.
    reserve_directly(parent, 200_000)
    fourth = await budgets.open_cycle_budget(goal=goal, cycle_id=cycles[3].cycle_id)
    assert fourth.limit_micros == 500_000

    assert await budgets.workspace_spend(workspace_id, since) == 300_000
    assert await budgets.workspace_spend(workspace_id, since + timedelta(days=1)) == 0
    assert await budgets.workspace_spend("not-a-uuid", since) == 0


@pytest.mark.asyncio
async def test_postgres_budget_held_by_open_cycles_is_set_aside_not_used_up(seeded) -> None:
    workspace_id, program_id = seeded
    store = PostgresBaseStore(DATABASE_URL)
    budgets = PostgresBudgets(DATABASE_URL)
    goal = await spending_goal(store, seeded, goal_budget(workspace_id, program_id, "2.000000"), 1_000_000)
    first, second, third = [await store.create_cycle(goal.goal_id, []) for _ in range(3)]
    opened = [await budgets.open_cycle_budget(goal=goal, cycle_id=c.cycle_id) for c in (first, second)]
    # Nothing was spent: the two unfinished cycles only hold the budget.
    with pytest.raises(GoalBudgetSetAside):
        await budgets.open_cycle_budget(goal=goal, cycle_id=third.cycle_id)
    reserve_directly(opened[0].budget_id, 1_000_000)
    with pytest.raises(GoalBudgetSetAside):
        await budgets.open_cycle_budget(goal=goal, cycle_id=third.cycle_id)
    reserve_directly(opened[1].budget_id, 1_000_000)
    with pytest.raises(GoalBudgetUsedUp) as raised:
        await budgets.open_cycle_budget(goal=goal, cycle_id=third.cycle_id)
    assert not isinstance(raised.value, (GoalBudgetSetAside, GoalBudgetUnavailable))
    assert sql("SELECT 1 FROM base_cycle_budgets WHERE cycle_id = %s", (third.cycle_id,)) == []


@pytest.mark.asyncio
async def test_concurrent_cycle_budgets_never_exceed_goal_budget(seeded) -> None:
    workspace_id, program_id = seeded
    store = PostgresBaseStore(DATABASE_URL)
    budgets = PostgresBudgets(DATABASE_URL)
    for _ in range(3):
        parent = goal_budget(workspace_id, program_id, "1.000000")
        goal = await spending_goal(store, seeded, parent, 1_000_000)
        cycles = [await store.create_cycle(goal.goal_id, []) for _ in range(4)]
        results = await asyncio.gather(
            *(budgets.open_cycle_budget(goal=goal, cycle_id=c.cycle_id) for c in cycles), return_exceptions=True
        )
        opened = [r for r in results if isinstance(r, CycleBudget)]
        refused = [r for r in results if isinstance(r, GoalBudgetUsedUp)]
        assert (len(opened), len(refused)) == (1, 3), results
        assert opened[0].limit_micros == 1_000_000
        ((total,),) = sql(
            "SELECT COALESCE(sum(limit_micros), 0) FROM base_cycle_budgets WHERE goal_id = %s", (goal.goal_id,)
        )
        assert total == 1_000_000


@pytest.mark.asyncio
async def test_concurrent_cycle_budgets_hold_under_a_stricter_default_isolation(seeded, monkeypatch) -> None:
    # A database whose default is REPEATABLE READ would read a stale snapshot after waiting for the
    # goal budget's lock; opening a cycle budget sets READ COMMITTED itself.
    monkeypatch.setenv("PGOPTIONS", r"-c default_transaction_isolation=repeatable\ read")
    workspace_id, program_id = seeded
    store = PostgresBaseStore(DATABASE_URL)
    budgets = PostgresBudgets(DATABASE_URL)
    for _ in range(3):
        goal = await spending_goal(store, seeded, goal_budget(workspace_id, program_id, "1.000000"), 1_000_000)
        cycles = [await store.create_cycle(goal.goal_id, []) for _ in range(4)]
        results = await asyncio.gather(
            *(budgets.open_cycle_budget(goal=goal, cycle_id=c.cycle_id) for c in cycles), return_exceptions=True
        )
        assert len([r for r in results if isinstance(r, CycleBudget)]) == 1, results
        ((total,),) = sql(
            "SELECT COALESCE(sum(limit_micros), 0) FROM base_cycle_budgets WHERE goal_id = %s", (goal.goal_id,)
        )
        assert total == 1_000_000


@pytest.mark.asyncio
async def test_goals_sharing_a_budget_never_exceed_it(seeded) -> None:
    workspace_id, program_id = seeded
    store = PostgresBaseStore(DATABASE_URL)
    budgets = PostgresBudgets(DATABASE_URL)
    parent = goal_budget(workspace_id, program_id, "1.000000")
    one = await spending_goal(store, seeded, parent, 1_000_000)
    two = await spending_goal(store, seeded, parent, 1_000_000)
    await budgets.open_cycle_budget(goal=one, cycle_id=(await store.create_cycle(one.goal_id, [])).cycle_id)
    with pytest.raises(GoalBudgetUsedUp):
        await budgets.open_cycle_budget(goal=two, cycle_id=(await store.create_cycle(two.goal_id, [])).cycle_id)


@pytest.mark.asyncio
async def test_missing_inactive_or_foreign_goal_budget_is_unavailable(seeded) -> None:
    workspace_id, program_id = seeded
    store = PostgresBaseStore(DATABASE_URL)
    budgets = PostgresBudgets(DATABASE_URL)
    jobs = CanonicalJobStore(DATABASE_URL)
    other = await jobs.create_workspace(slug=f"base-budget-{uuid4().hex}", display_name="Other")
    sibling = await jobs.create_content_program(workspace_id=workspace_id, slug="sibling", name="Sibling", niche="n")
    candidates = [
        str(uuid4()),
        goal_budget(workspace_id, program_id, "5.000000", status="closed"),
        goal_budget(other.workspace_id, None, "5.000000"),
        goal_budget(workspace_id, sibling.content_program_id, "5.000000"),
    ]
    for parent in candidates:
        goal = await spending_goal(store, seeded, parent, 1_000_000)
        cycle = await store.create_cycle(goal.goal_id, [])
        with pytest.raises(GoalBudgetUnavailable):
            await budgets.open_cycle_budget(goal=goal, cycle_id=cycle.cycle_id)


@pytest.mark.asyncio
async def test_closed_budget_refuses_reservation(seeded) -> None:
    workspace_id, program_id = seeded
    store = PostgresBaseStore(DATABASE_URL)
    budgets = PostgresBudgets(DATABASE_URL)
    goal = await spending_goal(store, seeded, goal_budget(workspace_id, program_id, "5.000000"), 1_000_000)
    cycle = await store.create_cycle(goal.goal_id, [])
    opened = await budgets.open_cycle_budget(goal=goal, cycle_id=cycle.cycle_id)
    await set_state(store, cycle.cycle_id, "stopped")
    assert await budgets.close_finished() >= 1
    assert budget_status(opened.budget_id) == "closed"
    # The ledger checks the budget's status before anything else, so placeholder effect ids are enough.
    with pytest.raises(BudgetExceeded, match="budget is not active"):
        await CostReservationRepository(DATABASE_URL).reserve_for_effect(
            budget_id=opened.budget_id,
            reservation_key=f"after-close-{uuid4()}",
            job_id=str(uuid4()),
            external_effect_id=str(uuid4()),
            creative_job_id=str(uuid4()),
            estimated_micros=1,
        )


@pytest.mark.asyncio
async def test_ledger_holds_a_cycle_to_its_ceiling() -> None:
    from test_creative_cost_lifecycle import _creative_effect

    effect = await _creative_effect()
    ((workspace_id, program_id),) = sql(
        "SELECT workspace_id::text, content_program_id::text FROM budgets WHERE id = %s", (effect["budget_id"],)
    )
    store = PostgresBaseStore(DATABASE_URL)
    budgets = PostgresBudgets(DATABASE_URL)
    goal = await spending_goal(
        store, (workspace_id, program_id), goal_budget(workspace_id, program_id, "1.000000"), 100
    )
    cycle = await store.create_cycle(goal.goal_id, [])
    opened = await budgets.open_cycle_budget(goal=goal, cycle_id=cycle.cycle_id)
    ledger = CostReservationRepository(DATABASE_URL)
    on_cycle = {**effect, "budget_id": opened.budget_id}
    with pytest.raises(BudgetExceeded, match="exceed"):
        await ledger.reserve_for_effect(**{**on_cycle, "reservation_key": f"over-{uuid4()}"}, estimated_micros=101)
    await ledger.reserve_for_effect(**on_cycle, estimated_micros=100)
    assert await budgets.cycle_spend(cycle.cycle_id) == Spend(limit_micros=100, committed_micros=100)
    with pytest.raises(BudgetExceeded, match="exceed"):
        await ledger.reserve_for_effect(**{**on_cycle, "reservation_key": f"more-{uuid4()}"}, estimated_micros=1)


@pytest.mark.asyncio
async def test_missing_or_inactive_goal_budget_holds_with_its_own_sentence(seeded) -> None:
    workspace_id, program_id = seeded
    store = PostgresBaseStore(DATABASE_URL)
    evidence = InMemoryEvidence()
    pipeline = FakePipeline(evidence)
    # An ordinary topic: both goals' research runs propose this claim.
    pipeline.stable_claims.add(evidence.add(workspace_id, program_id, "claim 0", supporting=1))
    pipeline.register(workspace_id, program_id, "n")
    orch = Orchestrator(
        store=store,
        control=pipeline,
        approvals=ApprovalService(store, ai=NoChecksReviewer(), evidence=evidence),
        evidence=evidence,
        budgets=PostgresBudgets(DATABASE_URL),
    )
    for parent in (str(uuid4()), goal_budget(workspace_id, program_id, "5.000000", status="closed")):
        goal = await store.create_goal(
            GoalSpec(
                workspace_id=workspace_id,
                content_program_id=program_id,
                niche="n",
                mode="draft",
                max_cycle_spend_micros=1_000_000,
                creative_budget_id=parent,
            )
        )
        cycle = await orch.start_cycle(goal.goal_id, Actor("owner"))
        cycle = await orch.run_until_blocked(cycle.cycle_id)
        assert (cycle.state, cycle.stage) == ("held", "create_gate")
        assert (await store.list_events(cycle.cycle_id))[-1].summary == "This goal's budget is missing or closed."
        assert sql("SELECT 1 FROM base_cycle_budgets WHERE cycle_id = %s", (cycle.cycle_id,)) == []


@pytest.mark.asyncio
async def test_the_budget_of_a_cycle_that_goes_on_again_is_opened_as_far_as_the_goal_allows(seeded) -> None:
    workspace_id, program_id = seeded
    store = PostgresBaseStore(DATABASE_URL)
    budgets = PostgresBudgets(DATABASE_URL)
    goal = await spending_goal(store, seeded, goal_budget(workspace_id, program_id, "3.000000"), 2_000_000)
    first, second = [await store.create_cycle(goal.goal_id, []) for _ in range(2)]
    own = await budgets.open_cycle_budget(goal=goal, cycle_id=first.cycle_id)
    reserve_directly(own.budget_id, 500_000)
    await set_state(store, first.cycle_id, "ended_at_ceiling")
    await budgets.close_finished()
    # It is over, so what it did not spend went back to the goal, and the next cycle has taken some of it.
    other = await budgets.open_cycle_budget(goal=goal, cycle_id=second.cycle_id)
    assert other.limit_micros == 2_000_000

    await set_state(store, first.cycle_id, "running")
    again = await budgets.open_cycle_budget(goal=goal, cycle_id=first.cycle_id)
    # 3 dollars, less the 2 that are set aside: this cycle may have 1 in all, half of it spent already.
    assert again == CycleBudget(first.cycle_id, own.budget_id, 1_000_000)
    assert budget_status(own.budget_id) == "active"
    assert await budgets.cycle_spend(first.cycle_id) == Spend(limit_micros=1_000_000, committed_micros=500_000)
    assert sql("SELECT limit_amount FROM budgets WHERE id = %s", (own.budget_id,)) == [(Decimal("1.000000"),)]
    # Asking again changes nothing while it is open, and a cycle that goes on is not closed.
    assert await budgets.open_cycle_budget(goal=goal, cycle_id=first.cycle_id) == again
    await budgets.close_finished()
    assert budget_status(own.budget_id) == "active"


@pytest.mark.asyncio
async def test_a_cycle_that_spent_nothing_gets_nothing_when_the_goal_has_nothing_left(seeded) -> None:
    workspace_id, program_id = seeded
    store = PostgresBaseStore(DATABASE_URL)
    budgets = PostgresBudgets(DATABASE_URL)
    goal = await spending_goal(store, seeded, goal_budget(workspace_id, program_id, "1.000000"), 1_000_000)
    first, second = [await store.create_cycle(goal.goal_id, []) for _ in range(2)]
    own = await budgets.open_cycle_budget(goal=goal, cycle_id=first.cycle_id)
    await set_state(store, first.cycle_id, "completed")
    await budgets.close_finished()
    await budgets.open_cycle_budget(goal=goal, cycle_id=second.cycle_id)
    await set_state(store, first.cycle_id, "running")
    with pytest.raises(GoalBudgetSetAside):
        await budgets.open_cycle_budget(goal=goal, cycle_id=first.cycle_id)
    assert budget_status(own.budget_id) == "closed"
