"""The list of ideas, in memory and in PostgreSQL."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio

from salience.base.contracts import GoalSpec
from salience.base.ideas import Ideas, InMemoryIdeas, PostgresIdeas
from salience.base.postgres import PostgresBaseStore
from salience.shared.clock import utcnow
from salience.told import Conflict
from salience.workflows.persistence import CanonicalJobStore

pytestmark = pytest.mark.asyncio
DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")


def database_is_there() -> bool:
    try:
        with psycopg.connect(DATABASE_URL, connect_timeout=2):
            return True
    except psycopg.Error:
        return False


@dataclass
class World:
    ideas: Ideas
    channel: str
    other: str
    cycle: str


@pytest_asyncio.fixture(params=["memory", "postgres"])
async def world(request: pytest.FixtureRequest) -> AsyncIterator[World]:
    if request.param == "memory":
        yield World(InMemoryIdeas(), str(uuid4()), str(uuid4()), str(uuid4()))
        return
    if not database_is_there():
        pytest.skip("needs PostgreSQL")
    jobs, store = CanonicalJobStore(DATABASE_URL), PostgresBaseStore(DATABASE_URL)
    made = await jobs.create_workspace(slug=f"ideas-{uuid4().hex}", display_name="Ideas")
    program = await jobs.create_content_program(workspace_id=made.workspace_id, slug="l", name="L", niche="Bees")
    spec = GoalSpec(workspace_id=str(made.workspace_id), content_program_id=str(program.content_program_id), niche="Bees")
    goals = [(await store.create_goal(spec)).goal_id for _ in range(2)]
    cycle = await store.create_cycle(goals[0], [])
    yield World(PostgresIdeas(DATABASE_URL), goals[0], goals[1], cycle.cycle_id)


async def test_a_channel_has_its_own_ideas(world: World) -> None:
    ideas = world.ideas
    mine = await ideas.add(" Bees  in towns ", note="", heard_id=None, who="owner", goal_id=world.channel)
    news = await ideas.add("Bees sleep", note="", heard_id=None, who="salience", goal_id=world.channel, source="news", seen=2)
    await ideas.add("Bees dance", note="", heard_id=None, who="owner", goal_id=world.other)
    assert (mine.text, mine.source, mine.seen, mine.goal_id) == ("Bees in towns", "person", 1, world.channel)
    assert await ideas.all("open", goal_id=world.channel) == [news, mine]
    assert await ideas.all(goal_id=world.channel, most=1) == [news]
    for seen in (4, 3):
        await ideas.seen_by(news.idea_id, seen)
    assert (await ideas.get(news.idea_id)).seen == 4
    await ideas.settle(mine.idea_id, "used", world.cycle)
    assert [one.idea_id for one in await ideas.all("open", goal_id=world.channel)] == [news.idea_id]


async def test_old_news_is_let_go_of_and_nothing_else(world: World) -> None:
    ideas = world.ideas
    given = [
        await ideas.add(source, note="", heard_id=None, who="x", goal_id=world.channel, source=source)  # type: ignore[arg-type]
        for source in ("person", "news", "question")
    ]
    await ideas.let_go(world.channel, utcnow() - timedelta(hours=1))
    assert len(await ideas.all("open", goal_id=world.channel)) == 3
    await ideas.let_go(world.channel, utcnow() + timedelta(hours=1))
    assert [one.source for one in await ideas.all("past", goal_id=world.channel)] == ["news"]
    with pytest.raises(Conflict, match="it is old"):
        await ideas.claim(given[1].idea_id)
    await ideas.let_go(world.channel, utcnow() + timedelta(hours=1), ("news", "question"))
    assert [one.source for one in await ideas.all("open", goal_id=world.channel)] == ["person"]
    assert [one.idea_id for one in await ideas.all(goal_id=world.channel, source="question")] == [given[2].idea_id]
