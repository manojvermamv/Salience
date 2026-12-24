"""Starting the cycles of goals with a timetable, in PostgreSQL."""

from __future__ import annotations

import logging
from datetime import datetime
from functools import partial

import psycopg
from psycopg.types.json import Jsonb

from salience.base.postgres import Conn, PostgresBaseStore, _goal, _new_cycle, _Postgres
from salience.base.postgres_budgets import held_or_spent
from salience.base.starts import STARTED, _month, decide, started_as, stored_starts

logger = logging.getLogger("salience.base.starts")


class PostgresStarts(_Postgres):
    def _connect(self) -> Conn:
        connection = super()._connect()
        # What is read after waiting for the goal has to be as the last one left it, or two would start a cycle.
        connection.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
        return connection

    async def start_due(self, now: datetime) -> int:
        started = 0
        for goal_id in await self._run(self._with_a_timetable):
            try:
                started += await self._run(partial(self._one, goal_id=goal_id, now=now))
            except psycopg.OperationalError:
                raise  # the database is away, for the others too
            except Exception:
                logger.exception("Looking at the timetable of goal %s failed", goal_id)
        return started

    @staticmethod
    def _with_a_timetable(connection: Conn) -> list[str]:
        rows = connection.execute(
            "SELECT id::text AS id FROM base_goals WHERE NOT stopped AND timetable_paused_reason IS NULL "
            "AND spec->>'every' IS NOT NULL ORDER BY created_at, id"
        )
        return [row["id"] for row in rows]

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
