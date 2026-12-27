"""What is seen at a glance, read from PostgreSQL, is what the store in memory gives."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest

from salience.base.contracts import Actor, GoalSpec
from salience.base.postgres import PostgresBaseStore
from salience.base.store import BaseStore, NewEvent
from salience.base.store_memory import InMemoryBaseStore
from salience.workflows.persistence import CanonicalJobStore

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")


async def a_place(slug: str) -> dict[str, str]:
    jobs = CanonicalJobStore(DATABASE_URL)
    workspace = await jobs.create_workspace(slug=slug, display_name="Home")
    program = await jobs.create_content_program(workspace_id=workspace.workspace_id, slug="p", name="P", niche="n")
    return {"workspace_id": workspace.workspace_id, "content_program_id": program.content_program_id}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["memory", "postgres"])
async def test_cycles_are_seen_across_workspaces_newest_first(kind: str) -> None:
    store: BaseStore = InMemoryBaseStore() if kind == "memory" else PostgresBaseStore(DATABASE_URL)
    here, there = await a_place(f"home-{uuid4()}"), await a_place(f"home-{uuid4()}")
    mine: list[str] = []

    async def cycle(place: dict[str, str], state: str, **spec: Any) -> str:
        goal = await store.create_goal(GoalSpec(**place, niche=f"{state} thing", **spec))
        new = await store.create_cycle(goal.goal_id, [NewEvent("cycle_started", "It was started.")])
        await store.save_cycle(replace(new, state=state), [NewEvent("x", f"It is {state}.")])  # type: ignore[arg-type]
        mine.append(new.cycle_id)
        return new.cycle_id

    waits = await cycle(here, "waiting")
    old, held = await cycle(there, "completed"), await cycle(there, "held")
    new = await cycle(here, "stopped")

    seen = {one.cycle.cycle_id: one for one in await store.see_cycles(1)}
    assert [one for one in seen if one in mine] == [new, held, waits] and old not in seen
    assert seen[held].goal.spec.niche == "held thing" and seen[held].last_said == "It is held."
    assert seen[held].started_at <= seen[held].moved_at
    assert old in {one.cycle.cycle_id for one in await store.see_cycles(2)}
    assert new not in {one.cycle.cycle_id for one in await store.see_cycles(0)}

    regular = await store.create_goal(GoalSpec(**here, niche="daily", every="1d"))
    assert regular.goal_id in {goal.goal_id for goal in await store.goals_with_timetable()}
    assert not {seen[one].goal.goal_id for one in (waits, held, new)} & {goal.goal_id for goal in await store.goals_with_timetable()}
    assert {here["workspace_id"], there["workspace_id"]} <= set(await store.workspaces_with_goals())
    await store.stop_goal(regular.goal_id, who=Actor("owner").label)
    assert [goal.stopped for goal in await store.goals_with_timetable() if goal.goal_id == regular.goal_id] == [True]
