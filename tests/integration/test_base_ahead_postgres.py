"""Permissions given ahead of time, in PostgreSQL: one use for each request, also when many come at once."""

from __future__ import annotations

import asyncio
import os
from datetime import timedelta
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio

from salience.base.contracts import Goal, GoalSpec
from salience.base.permissions import BY_PERMISSION, Permission, goal_digest
from salience.base.postgres import PostgresBaseStore
from salience.base.postgres_permissions import PostgresPermissions
from salience.shared.clock import utcnow
from salience.told import NotFound
from salience.workflows.persistence import CanonicalJobStore

URL = os.environ.get("TEST_DATABASE_URL", "")


@pytest_asyncio.fixture
async def goal() -> Goal:
    jobs = CanonicalJobStore(URL)
    workspace = await jobs.create_workspace(slug=f"ahead-{uuid4().hex}", display_name="Ahead")
    program = await jobs.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="n"
    )
    spec = GoalSpec(workspace_id=workspace.workspace_id, content_program_id=program.content_program_id, niche="n")
    return await PostgresBaseStore(URL).create_goal(spec)


async def give(goal: Goal, uses: int = 3) -> Permission:
    return await PostgresPermissions(URL).give(
        goal_id=goal.goal_id, gate="create", most_micros=100, uses=uses, until=utcnow() + timedelta(days=1), places=(),
        goal_sha256=goal_digest(goal.spec), given_by="owner",
    )


@pytest.mark.asyncio
async def test_many_requests_at_once_use_it_only_as_often_as_allowed(goal: Goal) -> None:
    permissions = PostgresPermissions(URL)
    given = await give(goal)
    said = await asyncio.gather(
        *(permissions.use_on(goal, "create", f"r{n % 6}", price_micros=100, places=()) for n in range(12))
    )
    assert sum(isinstance(one, Permission) for one in said) == 6  # three requests, each twice
    assert {one for one in said if isinstance(one, str)} == {"This was allowed 3 times, and that is used up."}
    (kept,) = await permissions.of_goal(goal.goal_id)
    assert (kept.used, kept.until, kept.places) == (3, given.until, ())


@pytest.mark.asyncio
async def test_what_it_does_not_cover_is_not_counted(goal: Goal) -> None:
    request = str(uuid4())  # what is counted stays in the database
    permissions = PostgresPermissions(URL)
    assert await permissions.use_on(goal, "create", request, price_micros=1, places=()) is None
    given = await give(goal)
    assert "may cost up to" in str(await permissions.use_on(goal, "create", request, price_micros=101, places=()))
    assert await permissions.use_on(goal, "publish", request, price_micros=0, places=("p",)) is None
    assert await permissions.behind(request) is None and not await permissions.use(str(uuid4()), request)
    assert await permissions.use(given.permission_id, request) and await permissions.counted(given.permission_id, request)
    assert (await permissions.behind(request)) == (await permissions.of_goal(goal.goal_id))[0]


@pytest.mark.asyncio
async def test_a_changed_goal_a_newer_one_and_taking_it_back_all_end_it(goal: Goal) -> None:
    permissions, store = PostgresPermissions(URL), PostgresBaseStore(URL)
    first, second = await give(goal), await give(goal)
    kept = await permissions.of_goal(goal.goal_id)
    assert [one.taken_back_at is None for one in kept] == [False, True] and kept[0].permission_id == first.permission_id
    # The digest is the same again, but the goal was changed in between.
    await store.set_mode(goal.goal_id, "autonomous", {})
    await store.set_mode(goal.goal_id, goal.spec.mode, {})
    assert await permissions.use_on(goal, "create", str(uuid4()), price_micros=1, places=()) is None
    third = await give(goal)
    taken = await permissions.take_back(third.permission_id)
    assert taken.taken_back_at is not None and await permissions.take_back(third.permission_id) == taken
    assert not await permissions.use(second.permission_id, str(uuid4()))
    with pytest.raises(NotFound):
        await permissions.take_back(str(uuid4()))


@pytest.mark.asyncio
async def test_taking_back_waits_for_a_step_that_holds_the_goal(goal: Goal) -> None:
    permissions, given = PostgresPermissions(URL), await give(goal)
    with psycopg.connect(URL) as sending:  # as the ledger does while a send begins
        sending.execute("SELECT 1 FROM base_goals WHERE id = %s FOR SHARE", (goal.goal_id,))
        taking = asyncio.create_task(permissions.take_back(given.permission_id))
        await asyncio.sleep(0.3)
        assert not taking.done()
        assert (await permissions.of_goal(goal.goal_id))[0].taken_back_at is None
    assert (await taking).taken_back_at is not None
    assert BY_PERMISSION == "allowed ahead by owner"
