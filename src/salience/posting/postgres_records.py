"""What is remembered about posts, in PostgreSQL."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from psycopg.types.json import Jsonb

from salience.base import postgres as base
from salience.base.postgres import Conn, _lookup, _Postgres, _required, _uuid_or_none
from salience.base.store import NotFound
from salience.intelligence.claims import CONTRADICTED, DISPUTED, TURNED_DOWN
from salience.posting.contracts import Numbers
from salience.posting.ledger import PUBLISHING, Row, State
from salience.posting.postgres import _COLUMNS, _row
from salience.posting.records import TAKE_DOWN, WAS_THERE, Choose, KeptChoice, Reading, Tries

_CHOICE = """
    cycle_id::text AS cycle_id, number, opening, pace, why, made_at, post_id::text AS post_id, standing, standing_at
"""


def _utc(moment: datetime | None) -> datetime | None:
    # The database gives times in its session's zone, where adding hours goes wrong when the clocks change.
    return None if moment is None else moment.astimezone(UTC)


def _choice(found: base.Row) -> KeptChoice:
    return KeptChoice(**{**found, "made_at": _utc(found["made_at"]), "standing_at": _utc(found["standing_at"])})


def _reading(found: base.Row) -> Reading:
    numbers = Numbers.model_validate(found["numbers"]) if found["numbers"] is not None else None
    return Reading(
        found["age_hours"], _utc(found["read_at"]), numbers, found["failures"], _utc(found["last_failed_at"])
    )


class PostgresPostRecords(_Postgres):
    async def _posts(self, rest: str, values: dict[str, object]) -> list[Row]:
        def work(connection: Conn) -> list[Row]:
            rows = connection.execute(f"SELECT {_COLUMNS} FROM base_posts p {rest}", values).fetchall()
            return [_row(found) for found in rows]

        return await self._run(work)

    async def of_goal(self, goal_id: str) -> list[Row]:
        return await self._posts(
            "WHERE p.goal_id = %(goal)s ORDER BY p.seq DESC", {"goal": _uuid_or_none(goal_id)}
        )

    async def of_workspace(self, workspace_id: str, states: Sequence[State]) -> list[Row]:
        return await self._posts(
            """
            JOIN base_goals g ON g.id = p.goal_id
            WHERE g.workspace_id = %(workspace)s AND p.state = ANY(%(states)s) ORDER BY p.seq DESC
            """,
            {"workspace": _uuid_or_none(workspace_id), "states": list(states)},
        )

    async def held_cycles(self) -> list[str]:
        def work(connection: Conn) -> list[str]:
            rows = connection.execute(
                """
                SELECT c.id::text AS id FROM base_cycles c
                WHERE c.state = 'held' AND c.stage = %s AND EXISTS (SELECT 1 FROM base_posts p WHERE p.cycle_id = c.id)
                ORDER BY c.created_at, c.id
                """,
                (PUBLISHING,),
            ).fetchall()
            return [found["id"] for found in rows]

        return await self._run(work)

    async def live_since(self, since: datetime) -> list[Row]:
        return await self._posts(
            "WHERE p.state = 'live' AND p.live_at > %(since)s ORDER BY p.live_at, p.id", {"since": since}
        )

    async def between(self, start: datetime, end: datetime) -> list[Row]:
        return await self._posts(
            """
            WHERE (p.state = 'planned' AND p.send_at >= %(start)s AND p.send_at < %(end)s)
               OR (p.state = 'live' AND p.live_at >= %(start)s AND p.live_at < %(end)s)
            """,
            {"start": start, "end": end},
        )

    async def newest(self, most: int) -> list[Row]:
        return await self._posts("ORDER BY p.seq DESC LIMIT %(most)s", {"most": most})

    async def live_with_fallen_claims(self) -> list[Row]:
        # It starts from the claims that fell, which are few, and reads no video that says none of them.
        return await self._posts(
            """
            JOIN base_cycles c ON c.id = p.cycle_id
            JOIN base_productions v ON v.id = (c.data->>'production_id')::uuid
            WHERE p.state = 'live' AND position(%(take_down)s || p.id::text IN COALESCE(p.told, '')) = 0
              AND v.id IN (
                  SELECT said.id FROM claims fell
                  JOIN base_productions said
                    ON said.content_program_id = fell.content_program_id AND said.workspace_id = fell.workspace_id
                  CROSS JOIN LATERAL jsonb_array_elements(said.document->'lines') AS line
                  WHERE (fell.verification_status = ANY(%(statuses)s) OR fell.provenance->'proof'->>'label' = %(label)s)
                    AND line->'claim_ids' ? fell.id::text
              )
            ORDER BY p.live_at, p.id
            """,
            {"take_down": TAKE_DOWN, "statuses": [TURNED_DOWN, CONTRADICTED], "label": DISPUTED},
        )

    async def readings(self, post_id: str) -> list[Reading]:
        def work(connection: Conn) -> list[Reading]:
            rows = connection.execute(
                """
                SELECT age_hours, read_at, numbers, failures, last_failed_at FROM base_post_numbers
                WHERE post_id = %s ORDER BY age_hours
                """,
                (_uuid_or_none(post_id),),
            ).fetchall()
            return [_reading(found) for found in rows]

        return await self._run(work)

    async def keep(
        self, post_id: str, age_hours: int, read_at: datetime, numbers: Numbers, standing: float | None = None
    ) -> None:
        def work(connection: Conn) -> None:
            kept = connection.execute(
                """
                INSERT INTO base_post_numbers AS n (post_id, age_hours, read_at, numbers) VALUES (%s, %s, %s, %s)
                ON CONFLICT (post_id, age_hours) DO UPDATE SET read_at = excluded.read_at, numbers = excluded.numbers
                WHERE n.numbers IS NULL
                RETURNING 1 AS one
                """,
                (post_id, age_hours, read_at, Jsonb(numbers.model_dump(mode="json"))),
            ).fetchone()
            if kept is not None and standing is not None:
                connection.execute(
                    """
                    UPDATE base_choices SET standing = %s, standing_at = %s
                    WHERE post_id = %s AND standing_at IS NULL
                    """,
                    (standing, read_at, post_id),
                )

        await self._run(work)

    async def failed(self, post_id: str, age_hours: int, at: datetime) -> None:
        def work(connection: Conn) -> None:
            connection.execute(
                """
                INSERT INTO base_post_numbers AS n (post_id, age_hours, failures, last_failed_at) VALUES (%s, %s, 1, %s)
                ON CONFLICT (post_id, age_hours) DO UPDATE
                SET failures = n.failures + 1, last_failed_at = excluded.last_failed_at
                WHERE n.numbers IS NULL
                """,
                (post_id, age_hours, at),
            )

        await self._run(work)

    async def earlier(self, row: Row, age_hours: int) -> list[Numbers]:
        def work(connection: Conn) -> list[Numbers]:
            rows = connection.execute(
                """
                SELECT n.numbers FROM base_posts p
                JOIN base_post_numbers n ON n.post_id = p.id AND n.age_hours = %s AND n.numbers IS NOT NULL
                WHERE p.goal_id = %s AND p.place_id = %s AND p.live_at < %s AND p.state = ANY(%s)
                  AND COALESCE(p.who_can_see, p.post->>'who_can_see') <> 'only_me'
                ORDER BY p.live_at, p.id
                """,
                (age_hours, row.goal_id, row.place_id, row.live_at, list(WAS_THERE)),
            ).fetchall()
            return [Numbers.model_validate(found["numbers"]) for found in rows]

        return await self._run(work)

    async def choose(
        self, goal_id: str, cycle_id: str, choose: Choose, now: datetime, *, tries: Tries = ("opening", "pace")
    ) -> KeptChoice:
        def work(connection: Conn) -> KeptChoice:
            # Holding the goal makes two cycles of it choose one after the other, so each knows what the other tries.
            goal = _lookup(
                connection, goal_id, "SELECT 1 FROM base_goals WHERE id = %s FOR NO KEY UPDATE", (goal_id,)
            ).fetchone()
            if goal is None:
                raise NotFound(goal_id)
            history = self._of_goal(connection, goal_id)
            there = next((choice for choice in history if choice.cycle_id == cycle_id), None)
            if there is not None:
                return there
            number = history[-1].number + 1 if history else 1
            made = choose(history, number)
            found = connection.execute(
                f"""
                INSERT INTO base_choices (goal_id, cycle_id, number, opening, pace, why, made_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING {_CHOICE}
                """,
                (
                    goal_id,
                    cycle_id,
                    number,
                    made.opening if "opening" in tries else None,
                    made.pace if "pace" in tries else None,
                    made.why,
                    now,
                ),
            ).fetchone()
            return _choice(_required(found))

        return await self._run(work)

    @staticmethod
    def _of_goal(connection: Conn, goal_id: str | None) -> list[KeptChoice]:
        rows = connection.execute(
            f"SELECT {_CHOICE} FROM base_choices WHERE goal_id = %s ORDER BY number", (goal_id,)
        ).fetchall()
        return [_choice(found) for found in rows]

    async def choices(self, goal_id: str) -> list[KeptChoice]:
        return await self._run(lambda connection: self._of_goal(connection, _uuid_or_none(goal_id)))

    async def choice_of(self, cycle_id: str) -> KeptChoice | None:
        def work(connection: Conn) -> KeptChoice | None:
            found = connection.execute(
                f"SELECT {_CHOICE} FROM base_choices WHERE cycle_id = %s", (_uuid_or_none(cycle_id),)
            ).fetchone()
            return None if found is None else _choice(found)

        return await self._run(work)

    async def decided_by(self, cycle_id: str, post_id: str | None) -> None:
        def work(connection: Conn) -> None:
            connection.execute(
                "UPDATE base_choices SET post_id = %s WHERE cycle_id = %s AND standing_at IS NULL", (post_id, cycle_id)
            )

        await self._run(work)
