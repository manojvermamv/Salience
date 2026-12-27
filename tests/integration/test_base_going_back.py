"""The newest migrations with rows from before them, and a request that going back below the base has left behind."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio

from salience.base.approvals import ApprovalService, NoChecksReviewer
from salience.base.contracts import GoalSpec
from salience.base.postgres import PostgresBaseStore
from salience.base.store_memory import InMemoryEvidence
from salience.shared.clock import utcnow
from salience.workflows.persistence import CanonicalJobStore
from support.migrated import REVISIONS, make_tables, migrate

URL = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.asyncio


DELIVERY, TALK = "0072_base_delivery", "0073_base_talk"


@pytest_asyncio.fixture
async def before(request: pytest.FixtureRequest) -> AsyncIterator[tuple[Any, str]]:
    """The base as it was before a migration, in a schema of its own. Nothing of it is kept."""
    made = await CanonicalJobStore(URL).create_workspace(slug=f"back-{uuid4().hex}", display_name="Back")
    with psycopg.connect(URL) as connection:
        connection.execute("CREATE SCHEMA going_back")
        connection.execute("SET search_path TO going_back, public")
        make_tables(connection, REVISIONS[: REVISIONS.index(request.param)])
        yield connection, str(made.workspace_id)
        connection.rollback()


@pytest.mark.parametrize("before", [DELIVERY], indirect=True)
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
        migrate(connection, DELIVERY)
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
        migrate(connection, DELIVERY, "downgrade")


@pytest.mark.parametrize("before", [TALK], indirect=True)
async def test_what_was_allowed_before_replies_could_be_stays(before: Any) -> None:
    connection, workspace = before
    goal = connection.execute("INSERT INTO base_goals (workspace_id, spec) VALUES (%s, '{}') RETURNING id", (workspace,)).fetchone()[0]
    allow = """
        INSERT INTO base_permissions (goal_id, gate, most_micros, uses, until, places, goal_sha256, given_by, given_at)
        VALUES (%s, %s, 0, 1, now() + interval '1 day', %s, 'x', 'owner', now()) RETURNING id
    """
    connection.execute(allow, (goal, "create", []))
    connection.execute(allow, (goal, "publish", ["own-page"]))
    for _ in range(2):  # up, down and up again
        migrate(connection, TALK)
        reply = connection.execute(allow, (goal, "reply", ["mastodon"])).fetchone()[0]
        connection.execute("INSERT INTO base_permission_uses (permission_id, request_id) VALUES (%s, 'one')", (reply,))
        connection.execute("SAVEPOINT nowhere")
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute(allow.replace("'x'", "'y'"), (goal, "reply", []))
        connection.execute("ROLLBACK TO nowhere")
        migrate(connection, TALK, "downgrade")
        assert connection.execute("SELECT gate FROM base_permissions ORDER BY 1").fetchall() == [("create",), ("publish",)]


async def test_an_open_request_whose_cycle_was_forgotten_ends_at_once() -> None:
    """As after going back below the base and forward again: the request is there, and its cycle is not."""
    store = PostgresBaseStore(URL)
    jobs = CanonicalJobStore(URL)
    made = await jobs.create_workspace(slug=f"back-{uuid4().hex}", display_name="Back")
    program = await jobs.create_content_program(workspace_id=made.workspace_id, slug="l", name="L", niche="n")
    workspace = str(made.workspace_id)
    goal = await store.create_goal(
        GoalSpec(workspace_id=workspace, content_program_id=str(program.content_program_id), niche="n")
    )
    kept = await store.create_cycle(goal.goal_id, [])

    async def ask(cycle_id: str) -> str:
        asked = await store.create_approval(
            workspace_id=workspace, cycle_id=cycle_id, gate="evidence", approver_kind="person", subject={"claims": []},
            summary="Check.", expires_at=utcnow() + timedelta(days=1),
        )
        return asked.approval_id

    forgotten, waits = await ask(str(uuid4())), await ask(kept.cycle_id)
    service = ApprovalService(store, ai=NoChecksReviewer(), evidence=InMemoryEvidence())
    assert [one.approval_id for one in await service.expire_due() if one.workspace_id == workspace] == [forgotten]
    assert (await store.get_approval(waits)).status == "pending"
