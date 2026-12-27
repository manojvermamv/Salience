"""What the base decides, pays, posts and stops is in the record, in the transaction that saves it."""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio

pytest.register_assert_rewrite("support.studio_store_cases")

from salience.base.contracts import Actor, GoalSpec  # noqa: E402
from salience.base.permissions import goal_digest  # noqa: E402
from salience.base.postgres import PostgresBaseStore  # noqa: E402
from salience.base.postgres_permissions import PostgresPermissions  # noqa: E402
from salience.base.postgres_record import PostgresRecord  # noqa: E402
from salience.base.store import CycleLimitReached, NewEvent  # noqa: E402
from salience.posting.ledger import Notice  # noqa: E402
from salience.posting.postgres import PostgresLedger  # noqa: E402
from salience.shared.clock import utcnow  # noqa: E402
from salience.shared.record import Entry, Head, Note, check_all  # noqa: E402
from salience.studio.money import NotEnoughLeft  # noqa: E402
from salience.studio.production import SettleUnknown  # noqa: E402
from salience.told import Conflict  # noqa: E402
from salience.workflows.persistence import CanonicalJobStore  # noqa: E402
from support.places import make_post  # noqa: E402
from support.studio_postgres import PostgresWorld  # noqa: E402
from support.studio_productions import DOLLAR  # noqa: E402
from support.studio_store_cases import ARM, CHECK, claim, end, ready  # noqa: E402

URL = os.environ.get("TEST_DATABASE_URL", "")
OWNER = Actor("owner")


@pytest_asyncio.fixture
async def spec() -> GoalSpec:
    jobs = CanonicalJobStore(URL)
    workspace = await jobs.create_workspace(slug=f"record-{uuid4().hex}", display_name="Record")
    program = await jobs.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="n"
    )
    return GoalSpec(workspace_id=workspace.workspace_id, content_program_id=program.content_program_id, niche="n")


async def entries(workspace_id: str) -> list[Entry]:
    assert await check_all(PostgresRecord(URL), workspace_id) is None
    return await PostgresRecord(URL).entries(workspace_id)


def told(found: list[Entry]) -> list[tuple[str, str]]:
    return [(entry.kind, entry.who) for entry in found]


@pytest.mark.asyncio
async def test_decisions_and_stops_are_recorded_and_the_log_names_the_newest(spec: GoalSpec, caplog: Any) -> None:
    store = PostgresBaseStore(URL)
    goal = await store.create_goal(spec)
    cycle = await store.create_cycle(goal.goal_id, [])

    async def ask() -> str:
        asked = await store.create_approval(
            workspace_id=spec.workspace_id, cycle_id=cycle.cycle_id, gate="create", approver_kind="auto",
            subject={"brief_id": "b", "dry_run": True, "max_cycle_spend_micros": 0}, summary="Allow it.",
            expires_at=utcnow() + timedelta(hours=1),
        )
        return asked.approval_id

    first = await ask()
    with caplog.at_level(logging.INFO, logger="salience.base.record"):
        await store.resolve_approval(first, status="approved", decided_by="checks", reason="All passed.")
    with pytest.raises(Conflict):  # what was not saved is not told either
        await store.resolve_approval(first, status="rejected", decided_by="owner", reason="No")
    await store.stop_goal(goal.goal_id, who="owner")
    await store.stop_goal(goal.goal_id, who="owner")  # nothing changed
    found = await entries(spec.workspace_id)
    assert told(found) == [("decision", "checks"), ("stop", "owner")]
    assert found[0].detail["status"] == "approved" and found[0].detail["approval_id"] == first
    assert [record.getMessage() for record in caplog.records] == [
        f"Record of workspace {spec.workspace_id}: entry 1 is {found[0].sha256}."
    ]


@pytest.mark.asyncio
async def test_who_started_a_cycle_is_recorded_with_it_and_not_when_it_was_not_started(spec: GoalSpec) -> None:
    store = PostgresBaseStore(URL)
    goal = await store.create_goal(spec.model_copy(update={"max_cycles": 1}))
    started = NewEvent("cycle_started", "Started.", recorded=(Note("start", "ai:scout", "Started."),))
    await store.create_cycle(goal.goal_id, [started])
    with pytest.raises(CycleLimitReached):
        await store.create_cycle(goal.goal_id, [started])
    assert told(await entries(spec.workspace_id)) == [("start", "ai:scout")]


@pytest.mark.asyncio
async def test_a_save_that_is_lost_leaves_no_entry(spec: GoalSpec) -> None:
    store = PostgresBaseStore(URL)
    cycle = await store.create_cycle((await store.create_goal(spec)).goal_id, [])
    stopped = NewEvent("stopped", "Stopped.", recorded=(Note("stop", "owner", "Stopped."),))
    await store.save_cycle(replace(cycle, state="stopped"), [stopped])
    with pytest.raises(Conflict):
        await store.save_cycle(replace(cycle, state="stopped"), [stopped])
    assert told(await entries(spec.workspace_id)) == [("stop", "owner")]


@pytest.mark.asyncio
async def test_a_paid_take_is_recorded_when_it_starts_and_with_what_it_cost() -> None:
    world = await PostgresWorld.make()
    video = await world.video(limit_micros=DOLLAR)
    take, _ = await claim(world, video, micros=300_000)
    await world.store.job_started(take.take_id, "job-1")
    lost, _ = await claim(world, video, CHECK, micros=200_000)
    await world.store.take_outcome_unknown(lost.take_id, "The service forgot it.")
    await world.store.take_ended(take.take_id, ready(120_000), job_id="job-1")
    with pytest.raises(NotEnoughLeft):
        await claim(world, await world.video(limit_micros=1), micros=9 * DOLLAR)
    found = await entries(world.workspace_id)
    assert told(found) == [("paid_start", "studio")] * 2 + [("paid_outcome", "studio")] * 2
    assert [one.detail["charged_micros"] for one in found] == [None, None, None, 120_000]
    assert found[0].detail["price_micros"] == 300_000 and found[0].detail["take_id"] == take.take_id
    assert "may cost $0.20" in found[2].says and found[3].says.endswith("cost $0.12.")


@pytest.mark.asyncio
async def test_free_takes_are_not_in_it_and_many_at_once_do_not_block_each_other() -> None:
    world = await PostgresWorld.make()
    video = await world.video(limit_micros=9 * DOLLAR)
    parts = (ARM, CHECK)
    takes = await asyncio.gather(*(claim(world, video, part, micros=100_000) for part in parts))
    await asyncio.gather(*(end(world, take, ready(50_000)) for take, _ in takes))
    assert len(await entries(world.workspace_id)) == 4


@pytest.mark.asyncio
async def test_a_send_and_what_became_of_it_are_recorded(spec: GoalSpec, tmp_path: Path) -> None:
    store, ledger = PostgresBaseStore(URL), PostgresLedger(URL)
    goal = await store.create_goal(spec)
    cycle = await store.create_cycle(goal.goal_id, [])
    await store.save_cycle(replace(cycle, stage="publication"), [])
    post = make_post(tmp_path)
    row = await ledger.plan(
        goal_id=goal.goal_id, cycle_id=cycle.cycle_id, place_id="paper", account="Bee Channel", post=post
    )
    assert await entries(spec.workspace_id) == []  # nothing public has happened yet
    taken = await ledger.take(row.row_id, 60)
    assert taken is not None
    begun = await ledger.start(taken, 60)
    assert begun is not None
    live = await ledger.save(
        replace(begun, state="live", handle="h1", address="https://paper.example/watch?v=1"), Notice("post", "It is there.")
    )
    looked = await ledger.take(row.row_id, 60, to="look")
    assert looked is not None
    await ledger.save(looked)  # nothing new
    await ledger.change(row.row_id, ("live",), lambda one: replace(one, state="removing"))
    found = await entries(spec.workspace_id)
    assert told(found) == [("public_start", "posting"), ("public_outcome", "posting"), ("public_outcome", "owner")]
    assert [one.detail["state"] for one in found] == ["sending", "live", "removing"]
    assert found[1].detail["post_id"] == live.row_id and found[1].detail["handle"] == "h1"


@pytest.mark.asyncio
async def test_a_cut_off_send_that_ends_as_cancelled_has_an_end_in_the_record(spec: GoalSpec, tmp_path: Path) -> None:
    store, ledger = PostgresBaseStore(URL), PostgresLedger(URL)
    goal = await store.create_goal(spec)
    cycle = await store.create_cycle(goal.goal_id, [])
    await store.save_cycle(replace(cycle, stage="publication"), [])
    row = await ledger.plan(
        goal_id=goal.goal_id, cycle_id=cycle.cycle_id, place_id="paper", account="Bee Channel", post=make_post(tmp_path)
    )
    taken = await ledger.take(row.row_id, 60)
    assert taken is not None
    begun = await ledger.start(taken, 60)
    assert begun is not None
    await store.stop_goal(goal.goal_id)
    # The place said that nothing is there, so it would be sent again, but the goal is stopped.
    assert await ledger.start(replace(begun, state="planned"), 60) is None
    assert (await ledger.get(row.row_id)).state == "cancelled"
    found = await entries(spec.workspace_id)
    assert [one.kind for one in found] == ["public_start", "stop", "public_outcome"]
    assert found[-1].detail["state"] == "cancelled"


@pytest.mark.asyncio
async def test_what_the_owner_says_about_a_lost_job_is_recorded_as_theirs() -> None:
    world = await PostgresWorld.make()
    video = await world.video(limit_micros=DOLLAR)
    lost, _ = await claim(world, video, CHECK, micros=200_000)
    await world.store.take_outcome_unknown(lost.take_id, "The service forgot it.")
    video = await world.store.get(video.production_id)
    await world.store.change(
        video.production_id, expected_revision=video.revision, changed_by="owner",
        changes=[SettleUnknown(take_id=lost.take_id, charged_micros=100_000)],
    )
    assert told(await entries(world.workspace_id))[-1] == ("paid_outcome", "owner")


@pytest.mark.asyncio
async def test_a_record_that_is_gone_as_a_whole_is_noticed_by_the_decisions(spec: GoalSpec) -> None:
    store = PostgresBaseStore(URL)
    cycle = await store.create_cycle((await store.create_goal(spec)).goal_id, [])
    assert await store.was_recorded(spec.workspace_id) is False
    asked = await store.create_approval(
        workspace_id=spec.workspace_id, cycle_id=cycle.cycle_id, gate="create", approver_kind="auto",
        subject={"brief_id": "b", "dry_run": True, "max_cycle_spend_micros": 0}, summary="Allow it.",
        expires_at=utcnow() + timedelta(hours=1),
    )
    await store.resolve_approval(asked.approval_id, status="approved", decided_by="checks", reason="All passed.")
    assert await store.was_recorded(spec.workspace_id) is True


@pytest.mark.asyncio
async def test_what_is_allowed_ahead_and_taken_back_is_recorded(spec: GoalSpec) -> None:
    goal = await PostgresBaseStore(URL).create_goal(spec)
    permissions = PostgresPermissions(URL)
    given = await permissions.give(
        goal_id=goal.goal_id, gate="create", most_micros=500_000, uses=2, until=utcnow() + timedelta(days=1), places=(),
        goal_sha256=goal_digest(spec), given_by="owner",
    )
    for _ in range(2):
        await permissions.take_back(given.permission_id)
    found = await entries(spec.workspace_id)
    assert told(found) == [("permission", "owner")] * 2
    assert "at most 2 times, for up to $0.50 each time" in found[0].says and "taken back" in found[1].says


@pytest.mark.asyncio
async def test_one_changed_decision_is_found_and_so_is_a_chain_that_was_written_anew(spec: GoalSpec) -> None:
    store = PostgresBaseStore(URL)
    for _ in range(3):
        goal = await store.create_goal(spec)
        await store.stop_goal(goal.goal_id)
    record = PostgresRecord(URL)
    noted = await record.latest(spec.workspace_id)
    assert noted is not None and noted.seq == 3
    with psycopg.connect(URL) as connection:
        connection.execute(
            "UPDATE base_record SET who = 'checks' WHERE workspace_id = %s AND seq = 2", (spec.workspace_id,)
        )
    broken = await check_all(record, spec.workspace_id)
    assert broken is not None and (broken.seq, broken.what) == (2, "changed")
    with psycopg.connect(URL) as connection:
        connection.execute("DELETE FROM base_record WHERE workspace_id = %s", (spec.workspace_id,))
        connection.execute("DELETE FROM base_record_heads WHERE workspace_id = %s", (spec.workspace_id,))
    assert await check_all(record, spec.workspace_id) is None  # nothing in the database shows that
    broken = await check_all(record, spec.workspace_id, outside=Head(noted.seq, noted.sha256))
    assert broken is not None and broken.what == "missing"
