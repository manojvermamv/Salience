"""When a post's numbers are read, what is kept of them, and what they say of the video. The records pass the same
tests in memory and in PostgreSQL."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio

from salience.base.contracts import GoalSpec
from salience.base.postgres import PostgresBaseStore
from salience.base.store import BaseStore
from salience.base.store_memory import InMemoryBaseStore
from salience.posting.contracts import Numbers, PlaceBroken, Standing
from salience.posting.learning import Choice
from salience.posting.ledger import InMemoryLedger, Ledger, Row
from salience.posting.postgres import PostgresLedger
from salience.posting.postgres_records import PostgresPostRecords
from salience.posting.readings import Readings, due_age, left_out_ages
from salience.posting.records import InMemoryPostRecords, KeptChoice, KeptPlan, Planned, PostRecords, Reading
from salience.posting.sender import Sender
from salience.workflows.persistence import CanonicalJobStore
from support.places import DELIVERED, LIVE, NOT_THERE, Clock, ScriptedPlace, make_post, refused

pytestmark = pytest.mark.asyncio
DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")


def database_is_there() -> bool:
    try:
        with psycopg.connect(DATABASE_URL, connect_timeout=2):
            return True
    except psycopg.Error:
        return False


class CountingPlace(ScriptedPlace):
    """Says what a test tells it to of a post's numbers."""

    def __init__(self, **changes: Any) -> None:
        super().__init__(**{"judged_by": "views", **changes})
        self.said: Numbers | BaseException = PlaceBroken("Paper does not say.")
        self.asked = 0

    async def numbers(self, handle: str) -> Numbers:
        self.asked += 1
        if isinstance(self.said, BaseException):
            raise self.said
        return self.said

    def views(self, count: int | None) -> None:
        self.said = Numbers(read_at=datetime.fromisoformat("2020-01-01T00:00:00Z"), views=count)


class World:
    def __init__(
        self, folder: Path, store: BaseStore, ledger: Ledger, records: PostRecords, clock: Clock, workspace: str, program: str
    ) -> None:
        self.folder, self.store, self.ledger, self.records, self.clock = folder, store, ledger, records, clock
        self.workspace, self.program = workspace, program
        self.place = CountingPlace()
        self.place.views(100)
        self.sender = Sender({"paper": self.place}, ledger, clock)
        self.readings = Readings(ledger, {"paper": self.place}, records, clock, look=self.sender.look)
        self.goal_id = ""

    async def cycle(self, goal_id: str | None = None) -> str:
        if not self.goal_id:
            spec = GoalSpec(workspace_id=self.workspace, content_program_id=self.program, niche="Bees")
            self.goal_id = (await self.store.create_goal(spec)).goal_id
        cycle = await self.store.create_cycle(goal_id or self.goal_id, [])
        return (await self.store.save_cycle(replace(cycle, stage="publication"), [])).cycle_id

    async def post(self, cycle_id: str | None = None, **changes: Any) -> Row:
        """A post that is live from now on."""
        cycle_id = cycle_id or await self.cycle()
        self.place.now_look(LIVE)
        row = await self.ledger.plan(
            goal_id=self.goal_id, cycle_id=cycle_id, place_id="paper", account="Bee Channel",
            post=make_post(self.folder, **changes),
        )
        await self.sender.send_due()
        row = await self.ledger.get(row.row_id)
        assert row.state == "live"
        return row

    async def after(self, **time: float) -> int:
        self.clock.forward(**time)
        return await self.readings.read_due()


@pytest_asyncio.fixture(params=["memory", "postgres"])
async def world(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[World]:
    clock = Clock()
    if request.param == "memory":
        store = InMemoryBaseStore(clock)
        ledger = InMemoryLedger(store, clock)
        yield World(tmp_path, store, ledger, InMemoryPostRecords(store, ledger), clock, str(uuid4()), str(uuid4()))
        return
    if not database_is_there():
        pytest.skip("needs PostgreSQL")
    jobs = CanonicalJobStore(DATABASE_URL)
    workspace = await jobs.create_workspace(slug=f"readings-{uuid4().hex}", display_name="Readings")
    program = await jobs.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="Bees"
    )
    # The tables live in a schema of their own, since posts of other tests would be read too.
    schema = f"readings_{uuid4().hex}"
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(f"CREATE SCHEMA {schema}")
        for table in ("base_posts", "base_post_numbers", "base_choices", "base_plans"):
            connection.execute(f"CREATE TABLE {schema}.{table} (LIKE public.{table} INCLUDING ALL)")
    url = f"{DATABASE_URL}?options=-c%20search_path%3D{schema},public"
    yield World(
        tmp_path, PostgresBaseStore(url), PostgresLedger(url, clock), PostgresPostRecords(url), clock,
        workspace.workspace_id, program.content_program_id,
    )
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(f"DROP SCHEMA {schema} CASCADE")


# --- When


async def test_each_age_is_read_once_and_kept(world: World) -> None:
    row = await world.post()
    assert await world.after(minutes=59) == 0 and world.place.asked == 0
    assert await world.after(minutes=2) == 1
    assert await world.after(minutes=1) == 0
    world.place.views(250)
    assert await world.after(hours=5) == 1
    kept = await world.records.readings(row.row_id)
    assert [(one.age_hours, one.numbers.views if one.numbers else None) for one in kept] == [(1, 100), (6, 250)]
    # By our clock, whatever the place's says.
    assert [one.numbers.read_at for one in kept if one.numbers] == [one.read_at for one in kept]
    assert world.place.count("look") == 2  # it was asked for before each reading


async def test_a_reading_that_fails_at_6_hours_works_at_24(world: World) -> None:
    row = await world.post()
    await world.after(minutes=61)
    world.place.said = PlaceBroken("Paper is down.")
    assert await world.after(hours=5) == 0
    asked = world.place.asked
    assert await world.after(seconds=30) == 0 and world.place.asked == asked  # it waits a minute first
    for _ in range(40):
        await world.after(minutes=1)
    failed = (await world.records.readings(row.row_id))[-1]
    assert (failed.age_hours, failed.numbers, failed.read_at) == (6, None, None)
    assert failed.failures == world.place.asked - 1 >= 5 and failed.last_failed_at is not None
    # The next age begins without the failures of the one before, so it is read at once.
    world.place.views(900)
    world.clock.now = (row.live_at or world.clock.now) + timedelta(hours=24)
    assert await world.readings.read_due() == 1
    ages = [(one.age_hours, one.failures, one.numbers is not None) for one in await world.records.readings(row.row_id)]
    assert ages == [(1, 0, True), (6, failed.failures, False), (24, 0, True)]


async def test_a_failure_of_an_earlier_age_does_not_put_off_the_next(world: World) -> None:
    clock = world.clock
    live_at = clock.now
    failed = Reading(24, failures=8, last_failed_at=live_at + timedelta(hours=26, minutes=20))
    at = live_at + timedelta(hours=72)
    assert due_age(live_at, [failed], at) == 72
    assert due_age(live_at, [failed], at - timedelta(minutes=1)) is None
    assert due_age(live_at, [replace(failed, age_hours=72, last_failed_at=at)], at + timedelta(minutes=30)) is None
    assert due_age(live_at, [replace(failed, age_hours=72, last_failed_at=at)], at + timedelta(minutes=60)) == 72


async def test_a_place_that_says_nothing_is_not_taken_for_zero(world: World) -> None:
    row = await world.post()
    world.place.views(None)
    assert await world.after(minutes=61) == 0
    (kept,) = await world.records.readings(row.row_id)
    assert (kept.numbers, kept.failures) == (None, 1)


async def test_a_post_that_is_gone_is_not_read(world: World) -> None:
    row = await world.post()
    world.place.now_look(NOT_THERE)
    assert await world.after(minutes=61) == 0
    assert (await world.ledger.get(row.row_id)).state == "removed" and world.place.asked == 0


async def test_a_place_that_gives_no_numbers_is_not_asked(world: World) -> None:
    world.place.card = world.place.card.model_copy(update={"gives_numbers": False, "judged_by": None})
    await world.post()
    assert await world.after(minutes=61) == 0 and world.place.asked == 0


async def test_one_faulty_post_does_not_keep_the_others_from_being_read(world: World) -> None:
    first = await world.post()
    second = await world.post()
    good = world.readings._look

    async def look(row_id: str) -> Row:
        if row_id == first.row_id:
            raise RuntimeError("a fault of our own")
        return await good(row_id)

    world.readings._look = look
    assert await world.after(minutes=61) == 1
    assert len(await world.records.readings(second.row_id)) == 1


# --- What it says


async def chosen(world: World, cycle_id: str, opening: Any = "fact") -> KeptChoice:
    return await world.records.choose(
        world.goal_id, cycle_id, lambda history, number: Choice(opening=opening, pace="steady", why="Because."),
        world.clock(),
    )


async def result(world: World, views: int, **changes: Any) -> KeptChoice:
    """A video whose post has this many views at 72 hours."""
    cycle_id = await world.cycle()
    await chosen(world, cycle_id)
    row = await world.post(cycle_id, **changes)
    await world.records.decided_by(cycle_id, row.row_id)
    world.place.views(views)
    await world.after(hours=72)
    choice = await world.records.choice_of(cycle_id)
    assert choice is not None
    return choice


async def test_a_video_is_measured_against_the_goals_earlier_ones_once(world: World) -> None:
    first = [await result(world, views) for views in (100, 200, 300)]
    # Nothing to compare with yet, which is not the same as a bad result.
    assert [one.standing for one in first] == [None, None, None]
    fourth = await result(world, 400)
    assert (fourth.standing, fourth.standing_at) == (2.0, world.clock())
    # Nothing changes it any more.
    await world.records.keep(fourth.post_id or "", 72, world.clock(), Numbers(read_at=world.clock(), views=9), 9.0)
    await world.records.decided_by(fourth.cycle_id, None)
    assert await world.records.choice_of(fourth.cycle_id) == fourth
    assert [one.number for one in await world.records.choices(world.goal_id)] == [1, 2, 3, 4]


async def test_what_only_the_owner_sees_counts_for_nothing(world: World) -> None:
    for views in (100, 200, 300):
        await result(world, views)
    world.place.now_send(Standing(state="live", handle="1", who_can_see="only_me"))
    alone = Standing(state="live", handle="1", who_can_see="only_me")

    cycle_id = await world.cycle()
    await chosen(world, cycle_id)
    row = await world.post(cycle_id)
    await world.records.decided_by(cycle_id, row.row_id)
    world.place.now_look(alone)
    world.place.views(5000)
    await world.after(hours=72)
    hidden = await world.records.choice_of(cycle_id)
    assert hidden is not None and hidden.standing is None
    world.place.now_send(LIVE)
    # With the hidden one the usual would be 250.
    assert (await result(world, 400)).standing == 2.0


async def test_only_the_post_that_decides_says_how_a_video_did(world: World) -> None:
    for views in (100, 200, 300):
        await result(world, views)
    cycle_id = await world.cycle()
    await chosen(world, cycle_id)
    await world.post(cycle_id)
    world.place.views(400)
    await world.after(hours=72)
    choice = await world.records.choice_of(cycle_id)
    assert choice is not None and choice.standing is None


# --- The records


async def test_a_choice_is_made_once_for_each_cycle(world: World) -> None:
    first, second = await world.cycle(), await world.cycle()
    made = await chosen(world, first, "question")
    assert (made.number, made.opening, made.pace, made.why) == (1, "question", "steady", "Because.")
    assert await chosen(world, first, "scene") == made
    other = await world.records.choose(
        world.goal_id, second, lambda history, number: Choice(opening="scene", pace="calm", why=str(len(history))),
        world.clock(), tries=("opening",),
    )
    assert (other.number, other.opening, other.pace, other.why) == (2, "scene", None, "1")
    third = await world.records.choose(
        world.goal_id, await world.cycle(), lambda history, number: Choice(opening="fact", pace="calm", why="So."),
        world.clock(), tries=("pace",),
    )
    assert (third.number, third.opening, third.pace) == (3, None, "calm")
    assert await world.records.choices(world.goal_id) == [made, other, third]
    assert await world.records.choice_of(str(uuid4())) is None


async def plan(world: World, cycle_id: str, topic: str = "Bees", **more: Any) -> KeptPlan:
    def make(history: Any, number: int) -> Planned:
        why = f"{number} after {[one.plan.topic for one in history]}"
        return Planned("Bees", topic, True, None, "thread", "18:00", "UTC", why)

    return await world.records.plan(world.goal_id, cycle_id, make, world.clock(), **more)


async def test_a_plan_is_made_once_and_anew_only_for_another_topic(world: World) -> None:
    first, second = await world.cycle(), await world.cycle()
    made = await plan(world, first)
    assert (made.number, made.plan, made.topics_before) == (1, Planned("Bees", "Bees", True, None, "thread", "18:00", "UTC", "1 after []"), 0)
    assert await plan(world, first, "Wasps") == made
    other = await plan(world, second, "Wasps")
    assert (other.number, other.plan.why) == (2, "2 after ['Bees']")
    anew = await plan(world, first, "Ants", topics_before=1)
    assert (anew.number, anew.plan.topic, anew.plan.why) == (1, "Ants", "1 after ['Wasps']")
    assert await plan(world, first, "Late") == anew  # a slow process that still thinks of the first topic changes nothing
    assert await world.records.plans(world.goal_id) == [anew, other]
    assert await world.records.plans(str(uuid4())) == await world.records.plans("not-an-id") == []


async def test_a_plan_is_judged_also_when_the_video_did_not_turn_out_as_chosen(world: World) -> None:
    for views in (100, 100, 100):
        await result(world, views)
    cycle_id = await world.cycle()
    await plan(world, cycle_id)
    await chosen(world, cycle_id)
    row = await world.post(cycle_id)
    assert not await world.records.decides(row)
    await world.records.decided_by(cycle_id, row.row_id, is_as_chosen=False, made="post")
    assert await world.records.decides(row)
    world.place.views(250)
    await world.after(hours=72)
    (kept,) = await world.records.plans(world.goal_id)
    assert (kept.post_id, kept.standing, kept.made) == (row.row_id, 2.5, "post") and kept.standing_at is not None
    assert not kept.on_time  # it was to go out at 18:00, and went at once
    choice = await world.records.choice_of(cycle_id)
    assert choice is not None and (choice.post_id, choice.standing) == (None, None)
    await world.records.decided_by(cycle_id, None)  # what is known stays
    assert await world.records.plans(world.goal_id) == [kept]


async def test_posts_are_found_by_goal_and_workspace(world: World) -> None:
    first = await world.post()
    world.clock.forward(seconds=1)
    second = await world.post()
    assert [row.row_id for row in await world.records.of_goal(world.goal_id)] == [second.row_id, first.row_id]
    found = await world.records.of_workspace(world.workspace, ("live", "unknown"))
    assert [row.row_id for row in found] == [second.row_id, first.row_id]
    assert await world.records.of_workspace(world.workspace, ("unknown",)) == []
    assert await world.records.of_workspace(str(uuid4()), ("live",)) == []
    assert await world.records.of_goal("not-an-id") == []


async def test_a_held_cycle_with_posts_is_found(world: World) -> None:
    held, running = await world.post(), await world.post()
    cycle = await world.store.get_cycle(held.cycle_id)
    await world.store.save_cycle(replace(cycle, state="held"), [])
    found = await world.records.held_cycles()
    assert held.cycle_id in found and running.cycle_id not in found


# --- Since when a post is there


async def found_late(world: World, **time: float) -> Row:
    """The place took the video, and nobody could look for this long. Then it was there."""
    world.place.now_send(DELIVERED)
    world.place.now_look(LIVE)
    cycle_id = await world.cycle()
    await chosen(world, cycle_id)
    row = await world.ledger.plan(
        goal_id=world.goal_id, cycle_id=cycle_id, place_id="paper", account="Bee Channel", post=make_post(world.folder)
    )
    await world.sender.send_due()
    world.clock.forward(**time)
    await world.sender.look_due()
    await world.records.decided_by(cycle_id, row.row_id)
    world.place.now_send(LIVE)
    row = await world.ledger.get(row.row_id)
    assert row.state == "live"
    return row


async def test_an_age_that_nobody_knows_is_not_read(world: World) -> None:
    for views in (100, 200, 300):
        await result(world, views)
    row = await found_late(world, hours=30)
    assert left_out_ages(row) == (1, 6, 24, 72, 168)
    for hours in (1.02, 5, 18, 48, 96):
        await world.after(hours=hours)
    assert await world.records.readings(row.row_id) == []
    choice = await world.records.choice_of(row.cycle_id)
    assert choice is not None and choice.standing is None  # a doubtful age never decides
    await world.after(hours=28 * 24 - 168.02)
    assert [one.age_hours for one in await world.records.readings(row.row_id)] == [672]


async def test_a_reading_is_fair_for_the_longest_time_that_the_post_can_have_been_there(world: World) -> None:
    row = await found_late(world, minutes=4)
    assert left_out_ages(row) == ()
    # It was found 4 minutes ago at the latest, so after 62 minutes it can be 66 minutes old.
    assert due_age(row.live_at or world.clock(), [], world.clock() + timedelta(minutes=61), row.there_since_at_the_earliest) == 1
    late = world.clock() + timedelta(minutes=63)
    assert due_age(row.live_at or world.clock(), [], late, row.there_since_at_the_earliest) is None
    assert await world.after(minutes=61) == 1


async def test_the_places_own_word_is_taken_when_it_gives_one(world: World) -> None:
    row = await found_late(world, hours=30)
    since = world.clock() - timedelta(hours=29)
    asked = []

    async def there_since(handle: str) -> datetime:
        asked.append(handle)
        return since

    world.place.there_since = there_since  # type: ignore[attr-defined]
    assert await world.after(hours=1) == 0  # 30 hours old
    now = await world.ledger.get(row.row_id)
    assert (now.live_at, left_out_ages(now)) == (since, ())
    assert await world.after(hours=42.1) == 1
    assert [one.age_hours for one in await world.records.readings(row.row_id)] == [72]
    assert asked == ["1"]


async def test_a_post_that_the_owner_found_later_is_not_new(world: World) -> None:
    world.place.now_send(PlaceBroken("Paper stopped answering.", may_have_sent=True))
    world.place.now_look(Standing(state="unknown"))
    cycle_id = await world.cycle()
    row = await world.ledger.plan(
        goal_id=world.goal_id, cycle_id=cycle_id, place_id="paper", account="Bee Channel", post=make_post(world.folder)
    )
    await world.sender.send_due()
    world.clock.forward(minutes=6)
    await world.sender.send_due()
    world.clock.forward(hours=30)
    world.place.now_look(LIVE)
    row = await world.sender.settle_unknown(row.row_id, address="https://paper.example/1")
    assert row.state == "live" and 1 in left_out_ages(row)
    assert await world.after(minutes=61) == 0


async def test_a_look_that_takes_too_long_leaves_the_reading_out(world: World) -> None:
    row = await world.post()
    look = world.readings._look

    async def slow(row_id: str) -> Row:
        found = await look(row_id)
        world.clock.forward(minutes=5)
        return found

    world.readings._look = slow
    assert await world.after(minutes=65) == 0
    assert await world.records.readings(row.row_id) == []


async def test_numbers_that_come_too_late_are_left_out(world: World) -> None:
    row = await world.post()
    numbers = world.place.numbers

    async def slow(handle: str) -> Numbers:
        world.clock.forward(minutes=5)
        return await numbers(handle)

    world.place.numbers = slow  # type: ignore[method-assign]
    assert await world.after(minutes=65) == 0
    assert await world.records.readings(row.row_id) == []


async def test_a_goals_posts_keep_their_order_when_one_is_tried_again(world: World) -> None:
    world.place.now_send(refused())
    first = await world.ledger.plan(
        goal_id=await goal_of(world), cycle_id=await world.cycle(), place_id="paper", account="Bee Channel",
        post=make_post(world.folder),
    )
    await world.sender.send_due()
    world.place.now_send(LIVE)
    world.clock.forward(minutes=1)
    second = await world.post()
    world.clock.forward(minutes=1)
    await world.sender.try_again(first.row_id)
    assert [row.row_id for row in await world.records.of_goal(world.goal_id)] == [second.row_id, first.row_id]


async def goal_of(world: World) -> str:
    await world.cycle()
    return world.goal_id


async def test_an_address_that_another_post_has_is_refused(world: World) -> None:
    there = await world.post(title="The first one")
    world.place.now_send(PlaceBroken("Paper stopped answering.", may_have_sent=True))
    world.place.now_look(Standing(state="unknown"))
    row = await world.ledger.plan(
        goal_id=world.goal_id, cycle_id=await world.cycle(), place_id="paper", account="Bee Channel",
        post=make_post(world.folder),
    )
    await world.sender.send_due()
    world.clock.forward(minutes=6)
    await world.sender.send_due()
    world.place.now_look(LIVE)
    with pytest.raises(ValueError, match="address of another post of yours, “The first one”"):
        await world.sender.settle_unknown(row.row_id, address="https://paper.example/1")
    assert (await world.ledger.get(row.row_id)).state == "unknown"
    assert there.handle == "1"
    world.place.now_look(PlaceBroken("Paper is down."))  # then only the address can tell
    with pytest.raises(ValueError, match="address of another post of yours"):
        await world.sender.settle_unknown(row.row_id, address="https://paper.example/1")
    await world.sender.settle_unknown(row.row_id, address="https://paper.example/2")
    assert (await world.ledger.get(row.row_id)).handle == "2"


async def test_a_place_that_was_asked_all_the_while_leaves_no_doubt(world: World) -> None:
    world.place.now_send(DELIVERED)
    world.place.now_look(DELIVERED)
    row = await world.ledger.plan(
        goal_id=await goal_of(world), cycle_id=await world.cycle(), place_id="paper", account="Bee Channel",
        post=make_post(world.folder),
    )
    await world.sender.send_due()
    world.clock.forward(hours=30)
    await world.sender.look_due()
    world.place.now_look(LIVE)
    world.clock.forward(minutes=5)
    await world.sender.look_due()
    row = await world.ledger.get(row.row_id)
    assert row.state == "live" and left_out_ages(row) == ()


@pytest.mark.parametrize(
    ("said_hours_ago", "believed"),
    [(60, False), (31, False), (30 + 5 / 3600, True), (29, True), (0, True), (-1, False)],
)
async def test_a_places_word_counts_only_where_our_record_allows_it(
    world: World, said_hours_ago: float, believed: bool
) -> None:
    row = await found_late(world, hours=30)
    said = world.clock() - timedelta(hours=said_hours_ago)

    async def there_since(handle: str) -> datetime:
        return said

    world.place.there_since = there_since  # type: ignore[attr-defined]
    await world.after(minutes=1)
    now = await world.ledger.get(row.row_id)
    if believed:
        assert left_out_ages(now) == () and now.live_at == max(said, row.sent_at or said)
    else:
        assert now == row and left_out_ages(now) == (1, 6, 24, 72, 168)


async def test_a_word_from_before_we_saw_that_it_was_not_shown_decides_nothing(world: World) -> None:
    for views in (100, 200, 300):
        await result(world, views)
    world.place.now_send(DELIVERED)
    world.place.now_look(DELIVERED)
    cycle_id = await world.cycle()
    await chosen(world, cycle_id)
    row = await world.ledger.plan(
        goal_id=world.goal_id, cycle_id=cycle_id, place_id="paper", account="Bee Channel", post=make_post(world.folder)
    )
    await world.sender.send_due()
    sent = world.clock()
    world.clock.forward(hours=12)
    await world.sender.look_due()
    world.clock.forward(hours=48)
    world.place.now_look(LIVE)
    await world.sender.look_due()
    await world.records.decided_by(cycle_id, row.row_id)

    async def the_upload(handle: str) -> datetime:
        return sent

    world.place.there_since = the_upload  # type: ignore[attr-defined]
    for _ in range(100):
        await world.after(hours=1)
    choice = await world.records.choice_of(cycle_id)
    assert choice is not None and choice.standing is None
    assert await world.records.readings(row.row_id) == []
