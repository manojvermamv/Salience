"""The base's tables as the migrations make them, in a schema of a test's own."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from importlib import import_module
from types import SimpleNamespace
from typing import Any, Literal
from unittest.mock import patch
from uuid import uuid4

import psycopg

from salience.db.base_only_migrations import BASE_ONLY_PARENTS, FROZEN_HEAD


REVISIONS = (FROZEN_HEAD, *BASE_ONLY_PARENTS)


def migrate(connection: Any, revision: str, step: Literal["upgrade", "downgrade"] = "upgrade") -> None:
    migration = import_module(f"migrations.versions.{revision}")
    with patch.object(migration, "op", SimpleNamespace(execute=connection.execute)):
        getattr(migration, step)()


def make_tables(connection: Any, revisions: Sequence[str] = REVISIONS) -> None:
    """Run each migration of the base, oldest first, in the first schema of the connection's search path."""
    for revision in revisions:
        migrate(connection, revision)


def new_schema(database_url: str, name: str) -> str:
    schema = f"{name}_{uuid4().hex}"
    with psycopg.connect(database_url) as connection:
        connection.execute(f"CREATE SCHEMA {schema}")
        connection.execute(f"SET search_path TO {schema}, public")
        make_tables(connection)
    return schema


@contextmanager
def schema_url(database_url: str, name: str) -> Iterator[str]:
    schema = new_schema(database_url, name)
    try:
        yield f"{database_url}?options=-c%20search_path%3D{schema},public"
    finally:
        with psycopg.connect(database_url) as connection:
            connection.execute(f"DROP SCHEMA {schema} CASCADE")
