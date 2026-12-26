"""Per-cycle spending budgets: the port the orchestrator uses, its value types and an in-memory version.

A spending goal's `creative_budget_id` is its total allowance. Each cycle that reaches the create gate
gets its own small budget, capped at the goal's per-cycle ceiling and at what the goal's budget has
left. The creative run reserves against the cycle budget, so the existing ledger enforces the ceiling.
"""

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple, Protocol
from uuid import uuid4

from salience.base.contracts import TERMINAL_STATES, Goal
from salience.base.store import BaseStore
from salience.shared.clock import utcnow
from salience.told import NotFound, Refused


@dataclass(frozen=True)
class CycleBudget:
    cycle_id: str
    budget_id: str
    limit_micros: int


@dataclass(frozen=True)
class Spend:
    limit_micros: int
    committed_micros: int


class GoalBudgetUsedUp(Exception):
    """The goal's budget has nothing left for another cycle."""


class GoalBudgetUnavailable(GoalBudgetUsedUp):
    """The goal's budget is missing, not active, or belongs to another workspace or program.

    A subclass so callers that only know "used up" still refuse to spend; waiting cannot fix it.
    """


class GoalBudgetSetAside(GoalBudgetUsedUp):
    """Nothing is left for another cycle, but not because it was spent: other unfinished cycles hold it.

    Ending one of them frees its share. A subclass so callers that only know "used up" still refuse to spend.
    """


class DrawnBudget(NamedTuple):
    """One cycle budget drawn from a goal budget: whether it can still take reservations, its limit, its spend."""

    open: bool
    limit_micros: int
    committed_micros: int


def remaining_micros(goal_limit_micros: int, goal_committed_micros: int, drawn: Iterable[DrawnBudget]) -> int:
    """What a goal budget has left for a new cycle budget, never below zero.

    An open cycle budget holds its whole limit (or more, after an overage); a closed one holds only
    what it committed, so its unspent limit returns to the goal.
    """
    held = sum(max(d.limit_micros, d.committed_micros) if d.open else d.committed_micros for d in drawn)
    return max(0, goal_limit_micros - goal_committed_micros - held)


def available_micros(goal_limit_micros: int, goal_committed_micros: int, drawn: Iterable[DrawnBudget]) -> int:
    """What a goal budget has left for a new cycle budget; raises when nothing is left.

    Raises GoalBudgetUsedUp when spending took it all, and GoalBudgetSetAside when part of it is
    only held, unspent, by open cycle budgets of unfinished cycles.
    """
    budgets = list(drawn)
    remaining = remaining_micros(goal_limit_micros, goal_committed_micros, budgets)
    if remaining > 0:
        return remaining
    spent = goal_committed_micros + sum(d.committed_micros for d in budgets)
    if spent >= goal_limit_micros:
        raise GoalBudgetUsedUp("the goal's budget is used up")
    raise GoalBudgetSetAside("the goal's budget is set aside for others that are not finished")


class BudgetPort(Protocol):
    async def open_goal_budget(self, *, workspace_id: str, program_id: str, limit_micros: int) -> str:
        """A new allowance for one goal, in US dollars. Gives its id, for the goal's `creative_budget_id`. Nothing is paid
        from it without a cycle that a person allowed."""
        ...

    async def open_cycle_budget(self, *, goal: Goal, cycle_id: str) -> CycleBudget:
        """The cycle's budget, created on first call with limit min(ceiling, remaining).

        Idempotent per cycle while it is open. The one of a cycle that had ended and goes on is opened again, with no
        more than the goal's budget still allows on top of what the cycle has spent. Raises GoalBudgetUsedUp when the
        goal's budget has nothing left.
        """
        ...

    async def cycle_spend(self, cycle_id: str) -> Spend | None:
        """The cycle budget's limit and committed spend, or None when the cycle has no budget."""
        ...

    async def close_finished(self) -> int:
        """Close the open budgets of cycles in a final state so they refuse reservations; returns how many."""
        ...

    async def held_or_spent(self, cycle_ids: Collection[str], since: datetime) -> int:
        """What these cycles have spent or may still spend, of those whose budget was opened at or after `since`."""
        ...

    async def workspace_spend(self, workspace_id: str, since: datetime) -> int:
        """Committed micros across the workspace's cycle budgets created at or after `since`."""
        ...


def reopened_micros(
    ceiling: int, spent: int, goal_limit_micros: int, goal_committed_micros: int, drawn: Iterable[DrawnBudget]
) -> int:
    """The limit of a closed cycle budget that is opened again: what the cycle has `spent` and what the goal's budget
    has left, but no more than its ceiling. `drawn` includes this one.

    With nothing left, work that costs nothing can still go on, but only in a cycle that has spent something: a budget
    of nothing at all is refused as it is for a new cycle.
    """
    budgets = list(drawn)
    if spent > 0:
        left = remaining_micros(goal_limit_micros, goal_committed_micros, budgets)
    else:
        left = available_micros(goal_limit_micros, goal_committed_micros, budgets)
    return max(spent, min(ceiling, spent + left))


def require_spending(goal: Goal) -> tuple[str, int]:
    """The goal's budget id and per-cycle ceiling; a dry-run goal has no cycle budget to open."""
    spec = goal.spec
    if spec.max_cycle_spend_micros <= 0 or spec.creative_budget_id is None:
        raise Refused("This goal does not allow spending.")
    return spec.creative_budget_id, spec.max_cycle_spend_micros


@dataclass
class _Record:
    cycle_id: str
    goal_budget_id: str
    workspace_id: str
    budget_id: str
    limit_micros: int
    created_at: datetime
    open: bool = True
    committed_micros: int = 0


class InMemoryBudgets:
    """In-memory budgets keyed by goal budget id. Spend is whatever `record_spend` recorded.

    `store` is read by `close_finished` to learn which cycles are final; without one nothing closes.
    """

    def __init__(
        self,
        goal_limits: Mapping[str, int],
        *,
        store: BaseStore | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._goal_limits = dict(goal_limits)
        self._store = store
        self._clock = clock
        self._cycles: dict[str, _Record] = {}

    async def open_goal_budget(self, *, workspace_id: str, program_id: str, limit_micros: int) -> str:
        budget_id = str(uuid4())
        self._goal_limits[budget_id] = limit_micros
        return budget_id

    async def open_cycle_budget(self, *, goal: Goal, cycle_id: str) -> CycleBudget:
        goal_budget_id, ceiling = require_spending(goal)
        existing = self._cycles.get(cycle_id)
        if existing is not None and existing.open:
            return CycleBudget(cycle_id, existing.budget_id, existing.limit_micros)
        goal_limit = self._goal_limits.get(goal_budget_id)
        if goal_limit is None:
            raise GoalBudgetUnavailable("the goal's budget does not exist")
        drawn = [
            DrawnBudget(r.open, r.limit_micros, r.committed_micros)
            for r in self._cycles.values()
            if r.goal_budget_id == goal_budget_id
        ]
        if existing is not None:
            existing.limit_micros = reopened_micros(ceiling, existing.committed_micros, goal_limit, 0, drawn)
            existing.open = True
            return CycleBudget(cycle_id, existing.budget_id, existing.limit_micros)
        # No await between reading what is left and recording the new budget, so concurrent opens cannot both take it.
        remaining = available_micros(goal_limit, 0, drawn)
        record = _Record(
            cycle_id=cycle_id,
            goal_budget_id=goal_budget_id,
            workspace_id=goal.spec.workspace_id,
            budget_id=str(uuid4()),
            limit_micros=min(ceiling, remaining),
            created_at=self._clock(),
        )
        self._cycles[cycle_id] = record
        return CycleBudget(cycle_id, record.budget_id, record.limit_micros)

    def record_spend(self, cycle_id: str, micros: int) -> None:
        """Test hook: add committed spend to a cycle's budget."""
        self._cycles[cycle_id].committed_micros += micros

    async def cycle_spend(self, cycle_id: str) -> Spend | None:
        record = self._cycles.get(cycle_id)
        if record is None:
            return None
        return Spend(record.limit_micros, record.committed_micros)

    async def close_finished(self) -> int:
        if self._store is None:
            return 0
        closed = 0
        # A copy: opens may add budgets while this awaits the store.
        for record in list(self._cycles.values()):
            if not record.open:
                continue
            try:
                cycle = await self._store.get_cycle(record.cycle_id)
            except NotFound:
                continue
            if cycle.state in TERMINAL_STATES:
                record.open = False
                closed += 1
        return closed

    async def held_or_spent(self, cycle_ids: Collection[str], since: datetime) -> int:
        return sum(
            max(r.limit_micros, r.committed_micros) if r.open else r.committed_micros
            for r in self._cycles.values()
            if r.cycle_id in cycle_ids and r.created_at >= since
        )

    async def workspace_spend(self, workspace_id: str, since: datetime) -> int:
        return sum(
            r.committed_micros
            for r in self._cycles.values()
            if r.workspace_id == workspace_id and r.created_at >= since
        )
