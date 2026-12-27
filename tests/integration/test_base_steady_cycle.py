"""Goals that go on by themselves, on PostgreSQL: times that a restart keeps, two programs at once, and outages that only
the test's own objects see."""

from __future__ import annotations

import asyncio
import os
from datetime import timedelta
from typing import Any
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio

from salience.base.contracts import Actor, Cycle, GoalSpec
from salience.base.postgres import PostgresBaseStore
from salience.base.postgres_starts import PostgresStarts
from salience.base.runtime import BaseRuntime, postgres_runtime
from salience.base.store_memory import InMemoryEvidence
from salience.shared.clock import utcnow
from salience.workflows.persistence import CanonicalJobStore
from support.steady import FEED_DOWN, Away, Pipeline

URL = os.environ.get("TEST_DATABASE_URL", "")
OWNER = Actor("owner")


@pytest_asyncio.fixture
async def seeded() -> tuple[str, str]:
    jobs = CanonicalJobStore(URL)
    workspace = await jobs.create_workspace(slug=f"steady-{uuid4().hex}", display_name="Steady")
    program = await jobs.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="n"
    )
    return str(workspace.workspace_id), str(program.content_program_id)


def sql(statement: str, values: Any = ()) -> list[Any]:
    with psycopg.connect(URL) as connection:
        cursor = connection.execute(statement, values)
        return cursor.fetchall() if cursor.description else []


class Two:
    """Two programs over one database, with one stand-in for the runs."""

    def __init__(self, seeded: tuple[str, str]) -> None:
        self.workspace, self.program = seeded
        self.pipeline = Pipeline(InMemoryEvidence())
        self.pipeline.register(*seeded, "n")
        self.one: BaseRuntime = postgres_runtime(self.pipeline, URL)
        self.other: BaseRuntime = postgres_runtime(self.pipeline, URL)
        self.store = self.one.store

    async def goal(self, mode: Any = "research_only", **fields: Any) -> str:
        spec = GoalSpec(workspace_id=self.workspace, content_program_id=self.program, niche="n", mode=mode, **fields)
        return (await self.store.create_goal(spec)).goal_id

    async def start(self, goal_id: str) -> Cycle:
        cycle = await self.one.orchestrator.start_cycle(goal_id, OWNER)
        return await self.one.orchestrator.run_until_blocked(cycle.cycle_id)


# --- Trying again


@pytest.mark.asyncio
async def test_the_time_of_the_next_try_outlives_every_program_and_two_begin_one_run(seeded: Any) -> None:
    here = Two(seeded)
    here.pipeline.research = [FEED_DOWN]
    cycle = await here.start(await here.goal())
    again = postgres_runtime(here.pipeline, URL)  # after a restart
    stored = await again.store.get_cycle(cycle.cycle_id)
    assert (stored.hold_cause, stored.retry_at) == ("passing", cycle.retry_at) and cycle.retry_at is not None
    assert cycle.cycle_id not in [one.cycle_id for one in await again.store.list_due_cycles(utcnow())]
    later = cycle.retry_at + timedelta(seconds=1)
    assert cycle.cycle_id in [one.cycle_id for one in await again.store.list_due_cycles(later)]
    # From a clock that was set back since, it has come as well.
    early = cycle.retry_at - timedelta(hours=7)
    assert cycle.cycle_id in [one.cycle_id for one in await again.store.list_due_cycles(early)]

    for runtime in (here.one, here.other):
        runtime.orchestrator._clock = lambda: later
    begun = await asyncio.gather(
        *(runtime.orchestrator._try_again(cycle.cycle_id) for runtime in (here.one, here.other))
    )
    assert sorted(begun) == [0, 1]
    cycle = await here.one.orchestrator.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.retry_at, len(here.pipeline.research_keys)) == ("ended_at_ceiling", None, 2)


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["approve", "reject", None])
async def test_the_database_was_away_while_a_person_was_asked(seeded: Any, monkeypatch: Any, answer: Any) -> None:
    here = Two(seeded)
    evidence = here.one.orchestrator._evidence
    assert evidence is not None
    goal_id = await here.goal("approval")
    cycle = await here.store.create_cycle(goal_id, [])
    request = await here.store.create_approval(
        workspace_id=here.workspace, cycle_id=cycle.cycle_id, gate="create", approver_kind="person",
        subject={"brief_id": "b", "dry_run": True, "max_cycle_spend_micros": 0}, summary="Allow it.",
        expires_at=utcnow() + timedelta(hours=1),
    )
    from dataclasses import replace

    data: Any = {"attempts": {}, "brief_id": str(uuid4())}
    cycle = await here.store.save_cycle(
        replace(cycle, state="waiting", stage="create_gate", data=data, pending_approval_id=request.approval_id), []
    )
    away = Away(monkeypatch)
    away.begin(here.store, "get_approval")
    error = psycopg.OperationalError("connection refused")
    for _ in range(3):
        await here.one.orchestrator._count_failure(cycle.cycle_id, error)
    away.end()
    held = await here.store.get_cycle(cycle.cycle_id)
    assert (held.state, held.hold_cause, held.pending_approval_id) == ("held", "passing", request.approval_id)
    if answer is not None:
        await here.one.approvals.decide(
            request.approval_id, actor=OWNER, action=answer, reason="Looked", subject_sha256=request.subject_sha256
        )
        after = await here.other.orchestrator.advance(cycle.cycle_id)
        assert (after.state, after.stage) == (
            ("running", "creative") if answer == "approve" else ("rejected", "create_gate")
        )
    else:
        here.one.orchestrator._clock = lambda: utcnow() + timedelta(minutes=2)
        await here.one.orchestrator._try_again(cycle.cycle_id)
        after = await here.store.get_cycle(cycle.cycle_id)
        assert (after.state, after.pending_approval_id) == ("waiting", request.approval_id)
    assert len(await here.store.list_approvals(cycle_id=cycle.cycle_id)) == 1


# --- The timetable


@pytest.mark.asyncio
async def test_two_programs_that_see_the_same_time_start_one_cycle(seeded: Any) -> None:
    here = Two(seeded)
    goal_id = await here.goal(every="1h")
    now = utcnow()
    both = [PostgresStarts(URL), PostgresStarts(URL)]
    await both[0].start_due(now)
    first = (await here.store.get_goal(goal_id)).next_start_at
    assert first == now + timedelta(hours=1)
    due = first + timedelta(seconds=1)
    await asyncio.gather(*(starts.start_due(due) for starts in both * 4))
    (cycle,) = await here.store.list_cycles(goal_id)
    goal = await here.store.get_goal(goal_id)
    assert goal.next_start_at == first + timedelta(hours=1)
    assert [(one.due_at, one.result, one.cycle_id) for one in goal.last_starts] == [(first, "unfinished", cycle.cycle_id)]
    # The next one would overlap.
    await both[1].start_due(due + timedelta(hours=1))
    assert [one.result for one in (await here.store.get_goal(goal_id)).last_starts] == ["unfinished", "skipped"]
    await here.store.stop_goal(goal_id)


@pytest.mark.asyncio
async def test_a_round_in_which_nothing_is_due_waits_for_no_lock(seeded: Any) -> None:
    here = Two(seeded)
    goal_id = await here.goal(every="1h")
    starts, now = PostgresStarts(URL), utcnow()
    await starts.start_due(now)
    with psycopg.connect(URL) as busy:
        busy.execute("SELECT 1 FROM base_goals WHERE id = %s FOR UPDATE", (goal_id,))
        await asyncio.wait_for(starts.start_due(now + timedelta(minutes=1)), 5)
    await here.store.stop_goal(goal_id)


@pytest.mark.asyncio
async def test_a_stop_between_the_time_and_the_start_wins(seeded: Any) -> None:
    here = Two(seeded)
    goal_id = await here.goal(every="1h")
    starts, now = PostgresStarts(URL), utcnow()
    await starts.start_due(now)
    with psycopg.connect(URL) as stopping:
        stopping.execute("UPDATE base_goals SET stopped = true, next_start_at = NULL WHERE id = %s", (goal_id,))
        starting = asyncio.create_task(starts.start_due(now + timedelta(hours=1, seconds=1)))
        await asyncio.sleep(0.4)
        assert not starting.done()  # it waits for the stop that is being written
    await starting
    assert await here.store.list_cycles(goal_id) == []
    assert (await here.store.get_goal(goal_id)).next_start_at is None


@pytest.mark.asyncio
async def test_changing_and_pausing_a_timetable_is_kept(seeded: Any) -> None:
    store: Any = PostgresBaseStore(URL)
    goal_id = await Two(seeded).goal()
    with pytest.raises(ValueError, match="has no timetable"):
        await store.pause_timetable(goal_id, "x")
    goal = await store.set_timetable(
        goal_id, {"every": "2d", "at": "09:00", "time_zone": "Asia/Kolkata", "month_limit_micros": 5}
    )
    assert (goal.spec.every, goal.spec.month_limit_micros, goal.next_start_at) == ("2d", 5, None)
    assert (await store.pause_timetable(goal_id, "The owner paused it.")).timetable_paused_reason
    assert await store.get_goal(goal_id) == await store.get_goal(goal_id)
    assert (await store.unpause_timetable(goal_id)).timetable_paused_reason is None
    # What is not said stays, and a time of day goes when hours are given.
    spec = (await store.set_timetable(goal_id, {"every": "1h"})).spec
    assert (spec.every, spec.at, spec.time_zone, spec.month_limit_micros) == ("1h", None, "Asia/Kolkata", 5)
    assert (await store.set_timetable(goal_id, {"month_limit_micros": None})).spec.month_limit_micros is None
    # A goal from before this has none of it.
    sql("UPDATE base_goals SET spec = spec - 'every' - 'at' - 'time_zone' - 'month_limit_micros' WHERE id = %s", (goal_id,))
    assert (await store.get_goal(goal_id)).spec.every is None
