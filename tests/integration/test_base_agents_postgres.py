"""Who did it, in the chained record of PostgreSQL: an agent is never written down as the owner."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from integration.test_base_posting_cycle import Installation
from salience.base.contracts import Actor, GoalSpec
from salience.base.permissions import goal_digest
from salience.base.postgres import PostgresBaseStore
from salience.base.postgres_permissions import PostgresPermissions
from salience.base.postgres_record import PostgresRecord
from salience.shared.clock import utcnow
from salience.shared.record import check_all
from salience.told import NotAllowed
from integration.test_base_home_postgres import a_place
from datetime import timedelta
from uuid import uuid4

URL = os.environ.get("TEST_DATABASE_URL", "")
SCOUT = Actor("owner", agent="scout").label
pytestmark = pytest.mark.asyncio


async def test_the_chain_names_the_agent() -> None:
    here = await a_place(f"who-{uuid4()}")
    store, permissions, record = PostgresBaseStore(URL), PostgresPermissions(URL), PostgresRecord(URL)
    goal = await store.create_goal(GoalSpec(**here, niche="Bees", every="1d", month_limit_micros=5), who=SCOUT)  # type: ignore[arg-type]
    await store.set_timetable(goal.goal_id, {"every": "2d"}, who=SCOUT)
    with pytest.raises(NotAllowed):
        await store.set_timetable(goal.goal_id, {"month_limit_micros": None}, who=SCOUT)
    await store.pause_timetable(goal.goal_id, "An agent (scout) paused it.", who=SCOUT)
    await store.unpause_timetable(goal.goal_id, who=SCOUT)
    given = await permissions.give(
        goal_id=goal.goal_id, gate="create", most_micros=1, uses=1, until=utcnow() + timedelta(days=1), places=(),
        goal_sha256=goal_digest(goal.spec), given_by="owner",
    )
    await permissions.take_back(given.permission_id, who=SCOUT)
    await store.stop_goal(goal.goal_id, who=SCOUT)
    with pytest.raises(NotAllowed):
        await store.reactivate_goal(goal.goal_id, who=SCOUT)
    await store.reactivate_goal(goal.goal_id)
    entries = await record.entries(here["workspace_id"])
    assert [(one.kind, one.who) for one in entries] == [
        ("start", SCOUT), ("timetable", SCOUT), ("timetable", SCOUT), ("timetable", SCOUT), ("permission", "owner"),
        ("permission", SCOUT), ("stop", SCOUT), ("start", "owner"),
    ]
    assert await check_all(record, here["workspace_id"]) is None


async def test_a_permission_that_an_agents_stop_ends_names_the_agent() -> None:
    here = await a_place(f"who-{uuid4()}")
    store, permissions = PostgresBaseStore(URL), PostgresPermissions(URL)
    goal = await store.create_goal(GoalSpec(**here, niche="Bees"))  # type: ignore[arg-type]
    await permissions.give(
        goal_id=goal.goal_id, gate="create", most_micros=1, uses=1, until=utcnow() + timedelta(days=1), places=(),
        goal_sha256=goal_digest(goal.spec), given_by="owner",
    )
    await store.stop_goal(goal.goal_id, who=SCOUT)
    entries = await PostgresRecord(URL).entries(here["workspace_id"])
    assert [(one.kind, one.who) for one in entries] == [("permission", "owner"), ("stop", SCOUT), ("permission", SCOUT)]


async def test_taking_a_post_down_names_who_did_it(tmp_path: Path) -> None:
    here = await a_place(f"who-{uuid4()}")
    installation = Installation(tmp_path, here["workspace_id"], here["content_program_id"])
    runtime = installation.program_starts()
    assert runtime.posting is not None
    cycle = await installation.start(runtime)
    await runtime.posting.sender.send_due()
    (row,) = await runtime.posting.ledger.of_cycle(cycle.cycle_id)
    assert row.state == "live"
    await runtime.posting.sender.take_down(row.row_id, by=SCOUT)
    told = [one for one in await PostgresRecord(URL).entries(here["workspace_id"]) if one.who == SCOUT]
    assert [(one.kind, one.says) for one in told] == [
        ("public_outcome", f"“{row.post.title}” for own-page is removing now.")
    ]
