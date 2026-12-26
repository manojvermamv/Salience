"""PostgreSQL budget port: cycle budgets are rows in the existing `budgets` ledger table.

Spend is read with the ledger's own definition of committed money
(`CostReservationRepository._committed_micros`), so the base and the reservation path never disagree.
"""

from collections.abc import Collection
from datetime import datetime
from uuid import uuid4

import psycopg
from psycopg.rows import tuple_row

from salience.base.budgets import (
    CycleBudget,
    DrawnBudget,
    GoalBudgetUnavailable,
    Spend,
    available_micros,
    reopened_micros,
    require_spending,
)
from salience.base.contracts import TERMINAL_STATES, Goal
from salience.governance.cost_repository import CostReservationRepository, _to_amount, _to_micros
from salience.shared.postgres import Conn, Postgres, required, uuid_or_none

CYCLE_BUDGET_SCOPE = "base_cycle"
GOAL_BUDGET_SCOPE = "base_goal"


def _committed(connection: Conn, budget_id: str) -> int:
    """Reserved plus settled micros on one budget, exactly as the reservation path counts them."""
    with connection.cursor(row_factory=tuple_row) as cursor:
        return CostReservationRepository._committed_micros(cursor, budget_id)


def held_or_spent(connection: Conn, cycle_ids: Collection[str], since: datetime) -> int:
    """What these cycles have spent or may still spend, of those whose budget was opened at or after `since`."""
    rows = connection.execute(
        """
        SELECT cb.budget_id::text AS budget_id, cb.limit_micros, b.status
        FROM base_cycle_budgets cb JOIN budgets b ON b.id = cb.budget_id
        WHERE cb.cycle_id = ANY(%s::uuid[]) AND cb.created_at >= %s
        """,
        (list(cycle_ids), since),
    ).fetchall()
    total = 0
    for row in rows:
        committed = _committed(connection, row["budget_id"])
        total += max(row["limit_micros"], committed) if row["status"] == "active" else committed
    return total


class PostgresBudgets(Postgres):
    async def open_goal_budget(self, *, workspace_id: str, program_id: str, limit_micros: int) -> str:
        def work(connection: Conn) -> str:
            row = connection.execute(
                """
                INSERT INTO budgets (workspace_id, content_program_id, name, scope, currency, limit_amount, status)
                VALUES (%s, %s, %s, %s, 'USD', %s, 'active')
                RETURNING id::text AS id
                """,
                (workspace_id, program_id, f"base-goal:{uuid4()}", GOAL_BUDGET_SCOPE, _to_amount(limit_micros)),
            ).fetchone()
            return str(required(row)["id"])

        return await self._run(work)

    async def open_cycle_budget(self, *, goal: Goal, cycle_id: str) -> CycleBudget:
        goal_budget_id, ceiling = require_spending(goal)
        spec = goal.spec

        def work(connection: Conn) -> CycleBudget:
            # Locking the goal's budget row serialises every cycle budget drawn from it, across
            # processes, so two cycles can never both take the same remainder. That holds only under
            # READ COMMITTED, where each statement after the lock wait reads what the previous holder
            # committed. Under REPEATABLE READ or SERIALIZABLE the reads after the wait would use the
            # snapshot taken before it, and every waiter would take the same remainder again. So the
            # level is set here rather than left to the database default.
            connection.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
            parent = connection.execute(
                """
                SELECT limit_amount, status, currency, workspace_id::text AS workspace_id,
                       content_program_id::text AS content_program_id
                FROM budgets WHERE id = %s FOR UPDATE
                """,
                (goal_budget_id,),
            ).fetchone()
            existing = connection.execute(
                """
                SELECT cb.budget_id::text AS budget_id, cb.limit_micros, b.status
                FROM base_cycle_budgets cb JOIN budgets b ON b.id = cb.budget_id
                WHERE cb.cycle_id = %s
                """,
                (cycle_id,),
            ).fetchone()
            if existing is not None and existing["status"] == "active":
                return CycleBudget(cycle_id, existing["budget_id"], existing["limit_micros"])
            if (
                parent is None
                or parent["status"] != "active"
                or parent["workspace_id"] != spec.workspace_id
                or parent["content_program_id"] not in (None, spec.content_program_id)
            ):
                raise GoalBudgetUnavailable("the goal's budget is missing, not active, or belongs elsewhere")
            # Every cycle budget drawn from this goal budget, whichever goal opened it.
            drawn_rows = connection.execute(
                """
                SELECT cb.budget_id::text AS budget_id, cb.limit_micros, b.status
                FROM base_cycle_budgets cb
                JOIN budgets b ON b.id = cb.budget_id
                JOIN base_goals g ON g.id = cb.goal_id
                WHERE g.spec->>'creative_budget_id' = %s
                """,
                (goal_budget_id,),
            ).fetchall()
            goal_limit, goal_committed = _to_micros(parent["limit_amount"]), _committed(connection, goal_budget_id)
            drawn = [
                DrawnBudget(r["status"] == "active", r["limit_micros"], _committed(connection, r["budget_id"]))
                for r in drawn_rows
            ]
            if existing is not None:
                own = existing["budget_id"]
                limit = reopened_micros(ceiling, _committed(connection, own), goal_limit, goal_committed, drawn)
                connection.execute(
                    "UPDATE budgets SET status = 'active', limit_amount = %s, updated_at = now() WHERE id = %s",
                    (_to_amount(limit), own),
                )
                connection.execute(
                    "UPDATE base_cycle_budgets SET limit_micros = %s WHERE cycle_id = %s", (limit, cycle_id)
                )
                return CycleBudget(cycle_id, own, limit)
            limit = min(ceiling, available_micros(goal_limit, goal_committed, drawn))
            budget_id: str = required(
                connection.execute(
                    """
                    INSERT INTO budgets (workspace_id, content_program_id, name, scope, currency, limit_amount, status)
                    VALUES (%s, %s, %s, %s, %s, %s, 'active')
                    RETURNING id::text AS id
                    """,
                    (
                        spec.workspace_id,
                        spec.content_program_id,
                        f"base-cycle:{cycle_id}",
                        CYCLE_BUDGET_SCOPE,
                        parent["currency"],
                        _to_amount(limit),
                    ),
                ).fetchone()
            )["id"]
            connection.execute(
                "INSERT INTO base_cycle_budgets (cycle_id, goal_id, budget_id, limit_micros) VALUES (%s, %s, %s, %s)",
                (cycle_id, goal.goal_id, budget_id, limit),
            )
            return CycleBudget(cycle_id, budget_id, limit)

        return await self._run(work)

    async def cycle_spend(self, cycle_id: str) -> Spend | None:
        cycle = uuid_or_none(cycle_id)
        if cycle is None:
            return None

        def work(connection: Conn) -> Spend | None:
            row = connection.execute(
                "SELECT budget_id::text AS budget_id, limit_micros FROM base_cycle_budgets WHERE cycle_id = %s",
                (cycle,),
            ).fetchone()
            if row is None:
                return None
            return Spend(row["limit_micros"], _committed(connection, row["budget_id"]))

        return await self._run(work)

    async def close_finished(self) -> int:
        def work(connection: Conn) -> int:
            # The cycles are locked, so that one which goes on again in this moment is not closed by its old state.
            cursor = connection.execute(
                """
                WITH finished AS (
                    SELECT c.id FROM base_cycles c
                    JOIN base_cycle_budgets cb ON cb.cycle_id = c.id
                    JOIN budgets b ON b.id = cb.budget_id
                    WHERE b.status = 'active' AND c.state = ANY(%s)
                    FOR SHARE OF c
                )
                UPDATE budgets SET status = 'closed', updated_at = now()
                FROM base_cycle_budgets cb
                JOIN finished ON finished.id = cb.cycle_id
                WHERE budgets.id = cb.budget_id AND budgets.status = 'active'
                """,
                (sorted(TERMINAL_STATES),),
            )
            return cursor.rowcount

        return await self._run(work)

    async def held_or_spent(self, cycle_ids: Collection[str], since: datetime) -> int:
        return await self._run(lambda connection: held_or_spent(connection, cycle_ids, since))

    async def workspace_spend(self, workspace_id: str, since: datetime) -> int:
        workspace = uuid_or_none(workspace_id)
        if workspace is None:
            return 0

        def work(connection: Conn) -> int:
            rows = connection.execute(
                """
                SELECT cb.budget_id::text AS budget_id
                FROM base_cycle_budgets cb
                JOIN budgets b ON b.id = cb.budget_id
                WHERE b.workspace_id = %s AND cb.created_at >= %s
                """,
                (workspace, since),
            ).fetchall()
            return sum(_committed(connection, r["budget_id"]) for r in rows)

        return await self._run(work)
