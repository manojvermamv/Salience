"""The newest migration with rows from before it, and what going back below the base leaves behind."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio

from salience.workflows.persistence import CanonicalJobStore
from support.migrated import REVISIONS, make_tables, migrate

URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def before() -> AsyncIterator[tuple[Any, str]]:
    """The base as it was at 0071, in a schema of its own. Nothing of it is kept."""
    made = await CanonicalJobStore(URL).create_workspace(slug=f"back-{uuid4().hex}", display_name="Back")
    with psycopg.connect(URL) as connection:
        connection.execute("CREATE SCHEMA going_back")
        connection.execute("SET search_path TO going_back, public")
        make_tables(connection, REVISIONS[:-1])
        yield connection, str(made.workspace_id)
        connection.rollback()


async def test_whoever_was_invited_keeps_their_rights_and_what_was_given_up_stays_so(before: Any) -> None:
    connection, workspace = before
    connection.execute(
        "INSERT INTO base_members (workspace_id, name, token_sha256) VALUES (%s, 'ann', 'h1')", (workspace,)
    )
    connection.execute(
        """
        INSERT INTO base_notifications (workspace_id, kind, summary, attempts, delivered_at)
        VALUES (%(w)s, 'k', 'new', 0, NULL), (%(w)s, 'k', 'tried', 2, NULL), (%(w)s, 'k', 'given up', 5, NULL),
               (%(w)s, 'k', 'arrived', 1, now())
        """,
        {"w": workspace},
    )
    for _ in range(2):  # up, down and up again
        migrate(connection, REVISIONS[-1])
        due = connection.execute("SELECT summary FROM base_notifications WHERE next_try_at IS NOT NULL ORDER BY 1").fetchall()
        assert due == [("new",), ("tried",)]
        assert connection.execute("SELECT may_spend, may_publish FROM base_members").fetchall() == [(True, True)]
        connection.execute("SAVEPOINT invited")
        connection.execute(
            "INSERT INTO base_members (workspace_id, name, token_sha256) VALUES (%s, 'bo', 'h2')", (workspace,)
        )
        rights = connection.execute("SELECT may_spend, may_publish FROM base_members WHERE name = 'bo'").fetchone()
        assert rights == (False, False)
        connection.execute("ROLLBACK TO invited")
        migrate(connection, REVISIONS[-1], "downgrade")


async def test_going_back_below_the_base_withdraws_its_open_requests_and_no_others(before: Any) -> None:
    connection, workspace = before
    migrate(connection, REVISIONS[-1])

    def ask(schema: str, status: str = "pending") -> str:
        ((request_id,),) = connection.execute(
            """
            INSERT INTO approval_requests (workspace_id, effect_type, request_context, requested_by, status)
            VALUES (%s, 'base.create', jsonb_build_object('schema_version', %s::text), 'test', %s) RETURNING id
            """,
            (workspace, schema, status),
        ).fetchall()
        return str(request_id)

    mine, answered, other = ask("salience.base-approval.v1"), ask("salience.base-approval.v1", "approved"), ask("other")
    for revision in reversed(REVISIONS):
        migrate(connection, revision, "downgrade")
    left = connection.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'going_back'"
    ).fetchone()
    assert left == (0,)
    found = {str(row[0]): row[1:] for row in connection.execute(
        "SELECT id, status, decided_by FROM approval_requests WHERE workspace_id = %s", (workspace,)
    )}
    assert found == {mine: ("cancelled", "system"), answered: ("approved", None), other: ("pending", None)}
