"""Writing an entry of the record in the PostgreSQL transaction that saves what it tells about."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID
from weakref import WeakKeyDictionary

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.types.json import Json

from salience.base.payloads import Detail
from salience.base.record import FIRST_FOLLOWS, Entry, Head, Note, following

logger = logging.getLogger("salience.base.record")
# The last entry that each open connection has written, until its transaction is over.
_written: WeakKeyDictionary[psycopg.Connection[Any], Entry] = WeakKeyDictionary()


def _now() -> datetime:
    return datetime.now(UTC)


def append(
    connection: psycopg.Connection[Any],
    workspace_id: str,
    kind: str,
    who: str,
    says: str,
    detail: Detail,
    clock: Callable[[], datetime] = _now,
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
    if found is None:
        raise RuntimeError("expected a row from the database")
    head = Head(**found)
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
    _written[connection] = entry
    return entry


def note(connection: psycopg.Connection[Any], workspace_id: str, told: Note) -> Entry:
    """As `append`: call it last."""
    return append(connection, workspace_id, told.kind, told.who, told.says, told.detail)


def tell_the_log(connection: psycopg.Connection[Any]) -> None:
    """Name the newest entry outside the database, where whoever rewrites the chain does not reach. Called once the
    transaction was kept: what was given up again was never the end of the chain."""
    entry = _written.pop(connection, None)
    if entry is not None:
        logger.info("Record of workspace %s: entry %d is %s.", entry.workspace_id, entry.seq, entry.sha256)
