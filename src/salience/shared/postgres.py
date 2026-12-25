"""How a store reaches PostgreSQL."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TypeVar
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from salience.shared.postgres_append import tell_the_log
from salience.told import NotFound

T = TypeVar("T")
Row = dict[str, Any]
Conn = psycopg.Connection[Row]
Cur = psycopg.Cursor[Row]


def required(row: Row | None) -> Row:
    """A row a statement is certain to return (INSERT/UPDATE ... RETURNING on a row just checked)."""
    if row is None:
        raise RuntimeError("expected a row from the database")
    return row


def sync_url(database_url: str) -> str:
    return database_url.replace("postgresql+asyncpg://", "postgresql://", 1)


def lookup(connection: Conn, record_id: str, statement: str, values: Any) -> Cur:
    """Run an id lookup; an id PostgreSQL cannot read (a DataError) is simply not found."""
    try:
        return connection.execute(statement, values)
    except psycopg.errors.DataError:
        raise NotFound(record_id) from None


def uuid_or_none(value: str) -> str | None:
    try:
        return str(UUID(value))
    except ValueError:
        return None


class Postgres:
    def __init__(self, database_url: str) -> None:
        self._database_url = sync_url(database_url)

    def _connect(self) -> Conn:
        return psycopg.connect(self._database_url, row_factory=dict_row)

    async def _run(self, work: Callable[[Conn], T]) -> T:
        def call() -> T:
            with self._connect() as connection:
                result = work(connection)
            tell_the_log(connection)
            return result

        return await asyncio.to_thread(call)


def utc(moment: datetime | None) -> datetime | None:
    """The database gives times in its session's zone, where adding hours goes wrong when the clocks change."""
    return None if moment is None else moment.astimezone(UTC)
