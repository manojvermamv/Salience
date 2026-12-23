"""The record in PostgreSQL."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.types.json import Json

from salience.base.payloads import Detail
from salience.base.postgres import Conn, _Postgres, _required, _uuid_or_none
from salience.base.record import FIRST_FOLLOWS, Entry, Head, following
from salience.base.store import utcnow
from salience.base.timetable import in_utc

# Text for the migration.
TABLES: tuple[str, ...] = (
    # `detail` is JSON and not JSONB, which writes some numbers in another way than they were hashed.
    """
    CREATE TABLE base_record (
        workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
        seq BIGINT NOT NULL CHECK (seq >= 1),
        at TIMESTAMPTZ NOT NULL,
        kind TEXT NOT NULL,
        who TEXT NOT NULL,
        says TEXT NOT NULL,
        detail JSON NOT NULL,
        before_sha256 TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        PRIMARY KEY (workspace_id, seq)
    )
    """,
    # The newest entry of each chain. Writers take turns on this row, and it shows when the end of a chain was removed.
    """
    CREATE TABLE base_record_heads (
        workspace_id UUID PRIMARY KEY REFERENCES workspaces(id) ON DELETE RESTRICT,
        seq BIGINT NOT NULL,
        sha256 TEXT NOT NULL
    )
    """,
)

# A time that Python has no room for comes as NULL, and `detail` as the text that was written.
_COLUMNS = """
    workspace_id::text AS workspace_id, seq, kind, who, says, detail::text AS detail, before_sha256, sha256,
    CASE WHEN at BETWEEN '0002-01-01Z' AND '9998-12-31Z' THEN at END AS at
"""


def _entry(row: dict[str, Any]) -> Entry:
    """The entry of a row. One that `append` cannot have written is given so that its hash does not fit, whatever it
    is, and the check can name it.
    """
    at = datetime.max.replace(tzinfo=UTC) if row["at"] is None else in_utc(row["at"])
    return Entry(**{**row, "at": at, "detail": _detail(row["detail"])})


def _detail(written: str) -> Detail:
    try:
        detail: Detail = json.loads(written)
        # Written back it must be the same text. A name that is there twice, for one, is read as the last of the two.
        if json.dumps(detail) == written:
            return detail
    except (ValueError, RecursionError):
        pass
    return {"unreadable": hashlib.sha256(written.encode()).hexdigest()}


def append(
    connection: psycopg.Connection[Any],
    workspace_id: str,
    kind: str,
    who: str,
    says: str,
    detail: Detail,
    clock: Callable[[], datetime] = utcnow,
) -> Entry:
    """Write the next entry in the caller's transaction, so that it is kept or lost with what it tells about.

    From here until the transaction ends, everybody else who writes for this workspace waits. So call it last, after
    the rows that others may hold while they come here.
    """
    if connection.autocommit and connection.info.transaction_status == TransactionStatus.IDLE:
        raise RuntimeError("a record entry is written inside a transaction")
    cursor = connection.cursor(row_factory=dict_row)
    # An update that changes nothing, because it waits for the row, holds it, and gives it as the last writer left it.
    found = cursor.execute(
        """
        INSERT INTO base_record_heads AS head (workspace_id, seq, sha256) VALUES (%s, 0, %s)
        ON CONFLICT (workspace_id) DO UPDATE SET seq = head.seq RETURNING seq, sha256
        """,
        (workspace_id, FIRST_FOLLOWS),
    ).fetchone()
    head = Head(**_required(found))
    entry = following(head, str(UUID(workspace_id)), clock(), kind, who, says, detail)
    cursor.execute(
        """
        INSERT INTO base_record (workspace_id, seq, at, kind, who, says, detail, before_sha256, sha256)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            entry.workspace_id,
            entry.seq,
            entry.at,
            entry.kind,
            entry.who,
            entry.says,
            Json(entry.detail),
            entry.before_sha256,
            entry.sha256,
        ),
    )
    cursor.execute(
        "UPDATE base_record_heads SET seq = %s, sha256 = %s WHERE workspace_id = %s",
        (entry.seq, entry.sha256, workspace_id),
    )
    return entry


class PostgresRecord(_Postgres):
    def __init__(self, database_url: str, clock: Callable[[], datetime] = utcnow) -> None:
        super().__init__(database_url)
        self._clock = clock

    async def append(self, workspace_id: str, kind: str, who: str, says: str, detail: Detail) -> Entry:
        return await self._run(
            lambda connection: append(connection, workspace_id, kind, who, says, detail, self._clock)
        )

    async def entries(self, workspace_id: str, after: int = 0, limit: int = 500) -> list[Entry]:
        def work(connection: Conn) -> list[Entry]:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM base_record WHERE workspace_id = %s AND seq > %s ORDER BY seq LIMIT %s",
                (_uuid_or_none(workspace_id), after, limit),
            )
            return [_entry(row) for row in rows]

        return await self._run(work)

    async def latest(self, workspace_id: str) -> Head | None:
        def work(connection: Conn) -> Head | None:
            row = connection.execute(
                "SELECT seq, sha256 FROM base_record_heads WHERE workspace_id = %s AND seq > 0",
                (_uuid_or_none(workspace_id),),
            ).fetchone()
            return None if row is None else Head(**row)

        return await self._run(work)
