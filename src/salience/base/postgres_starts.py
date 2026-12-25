"""Starting the cycles of goals with a timetable, in PostgreSQL."""

from __future__ import annotations

import logging
from collections.abc import Collection
from datetime import datetime
from functools import partial

import psycopg
from psycopg.types.json import Jsonb

from salience.base.contracts import CycleState, Goal
from salience.base.postgres import _GOAL_COLUMNS, PostgresBaseStore, _goal, _new_cycle
from salience.base.postgres_budgets import held_or_spent
from salience.base.starts import STARTED, _month, decide, has_nothing_new, started_as, stored_starts, unsettled
from salience.shared.postgres import Conn, Postgres

logger = logging.getLogger("salience.base.starts")


class PostgresStarts(Postgres):
    def _connect(self) -> Conn:
        connection = super()._connect()
        # What is read after waiting for the goal has to be as the last one left it, or two would start a cycle.
        connection.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
        return connection

    async def start_due(self, now: datetime) -> int:
        started = 0
        for goal in await self._run(self._with_a_timetable):
            try:
                if has_nothing_new(goal, now, await self._run(partial(self._states, of=unsettled(goal)))):
                    continue  # in nearly every round, so nothing is locked and no old cycle is read
                started += await self._run(partial(self._one, goal_id=goal.goal_id, now=now))
            except psycopg.OperationalError:
                raise  # the database is away, for the others too
            except Exception:
                logger.exception("Looking at the timetable of goal %s failed", goal.goal_id)
        return started

    @staticmethod
    def _with_a_timetable(connection: Conn) -> list[Goal]:
        rows = connection.execute(
            f"SELECT {_GOAL_COLUMNS} FROM base_goals WHERE NOT stopped AND timetable_paused_reason IS NULL "
            "AND spec->>'every' IS NOT NULL ORDER BY created_at, id"
        )
        return [_goal(row) for row in rows]

    @staticmethod
    def _states(connection: Conn, of: Collection[str]) -> dict[str, CycleState]:
        if not of:
            return {}
        rows = connection.execute(
            "SELECT id::text AS id, state FROM base_cycles WHERE id = ANY(%s::uuid[])", (list(of),)
        )
        return {row["id"]: row["state"] for row in rows}

    @staticmethod
    def _one(connection: Conn, goal_id: str, now: datetime) -> int:
        """One goal, held from the first look to the last change. Whoever stops it waits, or was there first."""
        before = _goal(PostgresBaseStore._load_goal(connection, goal_id, lock=True))
        rows = connection.execute("SELECT id::text AS id, state FROM base_cycles WHERE goal_id = %s", (goal_id,))
        cycles = {row["id"]: row["state"] for row in rows}
        decision = decide(before, now, cycles, held_or_spent(connection, cycles, _month(before, now)))
        goal = decision.goal
        if decision.start:
            goal = started_as(goal, _new_cycle(connection, goal, [STARTED]))
        if goal == before:
            return 0
        connection.execute(
            """
            UPDATE base_goals SET next_start_at = %s, timetable_paused_reason = %s, last_starts = %s WHERE id = %s
            """,
            (goal.next_start_at, goal.timetable_paused_reason, Jsonb(stored_starts(goal.last_starts)), goal_id),
        )
        for kind, says in decision.notices:
            connection.execute(
                "INSERT INTO base_notifications (workspace_id, cycle_id, kind, summary) VALUES (%s, NULL, %s, %s)",
                (goal.spec.workspace_id, kind, says),
            )
        return int(decision.start)
