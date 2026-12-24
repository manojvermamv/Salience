"""What still goes on after a cycle, what a stop takes back and which yes counts, on PostgreSQL."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

pytest.register_assert_rewrite("support.studio_store_cases")

from salience.api.dependencies import TemporalControlPlane  # noqa: E402
from salience.base.contracts import TERMINAL_STATES, Cycle, Goal, GoalSpec  # noqa: E402
from salience.base.open_work import PostgresOpenWork  # noqa: E402
from salience.base.permissions import goal_digest  # noqa: E402
from salience.base.postgres import PostgresBaseStore  # noqa: E402
from salience.base.postgres_permissions import PostgresPermissions  # noqa: E402
from salience.base.postgres_record import PostgresRecord  # noqa: E402
from salience.base.spending import yes_that_counts  # noqa: E402
from salience.base.store import utcnow  # noqa: E402
from support.studio_postgres import DATABASE_URL as URL  # noqa: E402
from support.studio_postgres import PostgresWorld, new_run, sql  # noqa: E402
from support.studio_productions import DOLLAR  # noqa: E402
from support.studio_store_cases import claim, ready  # noqa: E402

pytestmark = pytest.mark.asyncio
STORE = PostgresBaseStore(URL)


async def goal_in(world: PostgresWorld, **fields: Any) -> Goal:
    spec = GoalSpec(workspace_id=world.workspace_id, content_program_id=world.program_id, niche="n", **fields)
    return await STORE.create_goal(spec)


async def test_open_runs_and_paid_jobs_are_found_in_cycles_of_every_state() -> None:
    world, work = await PostgresWorld.make(), PostgresOpenWork(URL)
    goal = await goal_in(world)
    for state in sorted(TERMINAL_STATES):
        cycle = await STORE.create_cycle(goal.goal_id, [])
        job_id = new_run(world.workspace_id, world.program_id)
        data: Any = {**cycle.data, "research_job_id": job_id}
        assert await work.runs(world.workspace_id) == []
        await STORE.save_cycle(replace(cycle, state=state, data=data), [])  # type: ignore[arg-type]
        video = await world.video(cycle_id=cycle.cycle_id, limit_micros=DOLLAR)
        take, _ = await claim(world, video, micros=300_000)
        await world.store.job_started(take.take_id, "job-1")
        (run,), (open_take,) = await work.runs(world.workspace_id), await work.takes(world.workspace_id)
        assert (run.cycle_id, run.stage, run.job_id) == (cycle.cycle_id, "research", job_id)
        assert open_take.cycle_id == cycle.cycle_id
        assert (open_take.take.take_id, open_take.take.state, open_take.take.price_micros) == (take.take_id, "working", 300_000)
        await world.store.take_outcome_unknown(take.take_id, "The service forgot it.", job_id="job-1")
        assert [one.take.state for one in await work.takes(world.workspace_id)] == ["unknown"]
        await world.store.take_ended(take.take_id, ready(120_000), job_id="job-1")
        sql("UPDATE jobs SET state = 'cancelled' WHERE id = %s", (job_id,))
        assert await work.takes(world.workspace_id) == [] == await work.runs(world.workspace_id)
    # One of a video that belongs to no cycle is found as well, and nothing of another workspace.
    await claim(world, await world.video(limit_micros=DOLLAR), micros=1)
    assert [one.cycle_id for one in await work.takes(world.workspace_id)] == [None]
    assert await work.takes((await PostgresWorld.make()).workspace_id) == []


@pytest.mark.parametrize("kind", ["intelligence_research", "creative_production"])
async def test_a_run_that_temporal_does_not_know_is_ended_unless_it_was_booked_just_now(kind: str) -> None:
    world = await PostgresWorld.make()
    job_id = world.run_job_id
    sql("UPDATE jobs SET job_type = %s WHERE id = %s", (kind, job_id))
    control = TemporalControlPlane(
        database_url=URL, temporal_target=os.environ.get("TEST_TEMPORAL_TARGET", ""), task_queue=f"lost-{uuid4().hex}"
    )
    is_research = kind == "intelligence_research"
    cancel = control.cancel_intelligence if is_research else control.cancel_creative
    assert await cancel(job_id) is None
    assert sql("SELECT state FROM jobs WHERE id = %s", (job_id,)) == [("running",)]
    sql("UPDATE jobs SET created_at = created_at - interval '2 minutes' WHERE id = %s", (job_id,))
    ended = await cancel(job_id)
    assert ended is not None and (ended.state, ended.output["lost"]) == ("cancelled", True)
    assert sql("SELECT state FROM jobs WHERE id = %s", (job_id,)) == [("cancelled",)]
    again = await cancel(job_id)
    assert again is not None and "lost" not in again.output


async def allow(goal: Goal) -> str:
    given = await PostgresPermissions(URL).give(
        goal_id=goal.goal_id, gate="create", most_micros=100, uses=3, until=utcnow() + timedelta(days=1), places=(),
        goal_sha256=goal_digest(goal.spec), given_by="owner",
    )
    return given.permission_id


async def test_a_stop_takes_back_what_was_allowed_in_the_same_step_and_a_start_does_not_bring_it_back() -> None:
    goal = await goal_in(await PostgresWorld.make())
    await allow(goal)
    # The stop and what it takes back are saved together or not at all.
    sql("ALTER TABLE base_permissions ADD CONSTRAINT zz_no_end CHECK (taken_back_at IS NULL) NOT VALID")
    try:
        with pytest.raises(Exception, match="zz_no_end"):
            await STORE.stop_goal(goal.goal_id)
    finally:
        sql("ALTER TABLE base_permissions DROP CONSTRAINT zz_no_end")
    assert (await STORE.get_goal(goal.goal_id)).stopped is False
    stopped = await STORE.stop_goal(goal.goal_id)
    assert (stopped.stopped, stopped.ended_permissions) == (True, ("create",))
    assert (await STORE.stop_goal(goal.goal_id)).ended_permissions == ()
    with pytest.raises(ValueError, match="is stopped"):
        await allow(goal)
    await STORE.reactivate_goal(goal.goal_id)
    (kept,) = await PostgresPermissions(URL).of_goal(goal.goal_id)
    assert kept.taken_back_at is not None
    kinds = [entry.kind for entry in await PostgresRecord(URL).entries(goal.spec.workspace_id)]
    assert sorted(kinds) == ["permission", "permission", "stop"]


async def ask(goal: Goal, cycle: Cycle) -> str:
    asked = await STORE.create_approval(
        workspace_id=goal.spec.workspace_id, cycle_id=cycle.cycle_id, gate="create", approver_kind="person",
        subject={"brief_id": "b", "dry_run": False, "max_cycle_spend_micros": 5, "cycle_limit_micros": 5},
        summary="Allow it.", expires_at=utcnow() + timedelta(hours=1),
    )
    return asked.approval_id


BETWEEN = [
    "nothing", "another mode and back", "allowed ahead", "taken back", "stopped and started",
    "expired", "rejected", "cancelled",
]


@pytest.mark.parametrize("between", BETWEEN)
async def test_a_yes_counts_again_only_while_nothing_came_in_between(between: str) -> None:
    goal = await goal_in(await PostgresWorld.make(), mode="approval")
    cycle = await STORE.create_cycle(goal.goal_id, [])
    permission_id = await allow(goal) if between in ("taken back", "stopped and started") else ""
    first = await ask(goal, cycle)
    await STORE.resolve_approval(first, status="approved", decided_by="owner", reason="Looked")

    async def yes() -> str | None:
        goal_now = await STORE.get_goal(goal.goal_id)
        found = yes_that_counts(await STORE.list_approvals(cycle_id=cycle.cycle_id), goal_now.terms)
        return found.approval_id if found is not None else None

    assert await yes() == first
    if between == "another mode and back":
        await STORE.set_mode(goal.goal_id, "sandbox_publish", {})
        await STORE.set_mode(goal.goal_id, "approval", {})
    elif between == "allowed ahead":
        await allow(goal)
    elif between == "taken back":
        await PostgresPermissions(URL).take_back(permission_id)
    elif between == "stopped and started":
        await STORE.stop_goal(goal.goal_id)
        await STORE.reactivate_goal(goal.goal_id)
    elif between != "nothing":
        later: Any = between
        await STORE.resolve_approval(await ask(goal, cycle), status=later, decided_by="owner", reason="No")
    assert await yes() == (first if between == "nothing" else None)
