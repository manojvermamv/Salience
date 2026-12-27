"""PostgreSQL: which tools are resting."""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime, timedelta

from salience.shared.clock import utcnow
from salience.shared.postgres import Conn, Row, required
from salience.studio.postgres import _OneByOne
from salience.studio.router import _LONGEST_WAIT_SECONDS, rest_after


class PostgresRests(_OneByOne):
    """`ToolRests` that every worker shares. The rules are those of `InMemoryRests`."""

    def __init__(self, database_url: str, clock: Callable[[], datetime] = utcnow) -> None:
        super().__init__(database_url)
        self._clock = clock

    async def resting_until(self, tool_id: str) -> datetime | None:
        def work(connection: Conn) -> datetime | None:
            row = connection.execute(
                "SELECT resting_until, asked_until FROM base_tool_rests WHERE tool_id = %s", (tool_id,)
            ).fetchone()
            return None if row is None else self._until(row)

        return await self._run(work)

    def _until(self, row: Row) -> datetime | None:
        now = self._clock()
        both: tuple[datetime | None, ...] = (row["resting_until"], row["asked_until"])
        return max((until for until in both if until is not None and until > now), default=None)

    async def worked(self, tool_id: str) -> None:
        def work(connection: Conn) -> None:
            connection.execute(
                "UPDATE base_tool_rests SET failures = 0, resting_until = NULL WHERE tool_id = %s", (tool_id,)
            )

        await self._run(work)

    async def failed(self, tool_id: str, wait_seconds: float | None) -> None:
        def work(connection: Conn) -> None:
            connection.execute("INSERT INTO base_tool_rests (tool_id) VALUES (%s) ON CONFLICT DO NOTHING", (tool_id,))
            row = required(
                connection.execute(
                    """
                    SELECT failures, resting_until, asked_until FROM base_tool_rests WHERE tool_id = %s FOR UPDATE
                    """,
                    (tool_id,),
                ).fetchone()
            )
            now = self._clock()
            failures, resting, asked = row["failures"], row["resting_until"], row["asked_until"]
            if wait_seconds and not math.isnan(wait_seconds):
                until = now + timedelta(seconds=min(wait_seconds, _LONGEST_WAIT_SECONDS))
                asked = max(asked or until, until)
            if self._until(row) is None:
                # During a rest it says nothing new: it was started before the rest.
                failures += 1
                rest = rest_after(failures)
                resting = now + rest if rest else None
            connection.execute(
                "UPDATE base_tool_rests SET failures = %s, resting_until = %s, asked_until = %s WHERE tool_id = %s",
                (failures, resting, asked, tool_id),
            )

        await self._run(work)
