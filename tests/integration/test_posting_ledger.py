"""What a ledger promises. The in-memory and the PostgreSQL ledger pass the same tests."""

import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_args
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg
import pytest
import pytest_asyncio

from salience.base.contracts import STAGES, Cycle, CycleState, Goal, GoalSpec
from salience.base.postgres import PostgresBaseStore
from salience.base.store import BaseStore
from salience.base.store_memory import InMemoryBaseStore
from salience.posting.contracts import PlaceBroken, Post
from salience.posting.ledger import InMemoryLedger, InTheWay, Ledger, LoanLost, Notice, Row
from salience.posting.postgres import PostgresLedger
from salience.posting.sender import Sender
from salience.told import NotFound
from salience.workflows.persistence import CanonicalJobStore
from support.migrated import new_schema
from support.places import DELIVERED, LIVE, NOT_THERE, UNKNOWN, Clock, ScriptedPlace, make_post, make_words

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
ACTIVE = ("sending", "delivered", "live", "unknown", "removing")


@dataclass
class Bench:
    store: BaseStore
    ledger: Ledger
    clock: Clock
    goal: Goal
    cycle: Cycle
    folder: Path
    database_url: str = ""

    async def plan(self, post: Post, **changes: Any) -> Row:
        fields: dict[str, Any] = {
            "goal_id": self.goal.goal_id,
            "cycle_id": self.cycle.cycle_id,
            "place_id": "paper",
            "account": "Bee Channel",
        }
        return await self.ledger.plan(**{**fields, **changes}, post=post)

    async def new_cycle(self) -> Cycle:
        """Another cycle of the goal, at the step in which posts are sent."""
        return await self.at(await self.store.create_cycle(self.goal.goal_id, []))

    async def at(self, cycle: Cycle, *, stage: Any = "publication", state: Any = "running") -> Cycle:
        now = await self.store.get_cycle(cycle.cycle_id)
        return await self.store.save_cycle(replace(now, stage=stage, state=state), [])

    async def put_in(self, row: Row, state: Any, **changes: Any) -> Row:
        """Bring a planned row to a state the way the sender does."""
        taken = await self.ledger.take(row.row_id, 60)
        assert taken is not None
        started = await self.ledger.start(taken, 60)
        assert started is not None
        return await self.ledger.save(replace(started, state=state, **changes))

    async def notifications(self) -> list[tuple[str, str]]:
        return [
            (n.kind, n.summary)
            for n in await self.store.list_notifications()
            if n.workspace_id == self.goal.spec.workspace_id
        ]


async def postgres_bench(folder: Path, options: str = "") -> tuple[Bench, str]:
    """A bench whose tables live in a schema of their own, so nothing is left in the shared database."""
    schema = new_schema(DATABASE_URL, "posting")
    url = f"{DATABASE_URL}?options=-c%20search_path%3D{schema},public{options}"
    jobs = CanonicalJobStore(DATABASE_URL)
    workspace = await jobs.create_workspace(slug=f"posting-{uuid4().hex}", display_name="Posting")
    program = await jobs.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="Bees"
    )
    clock = Clock()
    store = PostgresBaseStore(url)
    goal = await store.create_goal(
        GoalSpec(workspace_id=workspace.workspace_id, content_program_id=program.content_program_id, niche="Bees")
    )
    cycle = await store.create_cycle(goal.goal_id, [])
    bench = Bench(store, PostgresLedger(url, clock), clock, goal, cycle, folder, url)
    await bench.at(bench.cycle)
    return bench, schema


def drop(schema: str) -> None:
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(f"DROP SCHEMA {schema} CASCADE")


async def memory_bench(folder: Path) -> Bench:
    clock = Clock()
    store = InMemoryBaseStore(clock)
    goal = await store.create_goal(GoalSpec(workspace_id=str(uuid4()), content_program_id=str(uuid4()), niche="Bees"))
    bench = Bench(store, InMemoryLedger(store, clock), clock, goal, await store.create_cycle(goal.goal_id, []), folder)
    await bench.at(bench.cycle)
    return bench


@pytest_asyncio.fixture(params=["memory", "postgres"])
async def bench(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Bench]:
    if request.param == "memory":
        yield await memory_bench(tmp_path)
        return
    made, schema = await postgres_bench(tmp_path)
    yield made
    drop(schema)


@pytest_asyncio.fixture
async def database(tmp_path: Path) -> AsyncIterator[Bench]:
    made, schema = await postgres_bench(tmp_path)
    yield made
    drop(schema)


# --- Planning


@pytest.mark.asyncio
async def test_a_planned_row_holds_the_post_and_is_due_at_once(bench: Bench) -> None:
    post = make_post(bench.folder, tags=("bees",), credits="Sound by nobody.")
    row = await bench.plan(post)
    assert (row.state, row.post, row.account, row.tries, dict(row.notes)) == ("planned", post, "Bee Channel", 0, {})
    assert (row.handle, row.address, row.reason, row.sent_at, row.live_at, row.taken_until) == (None,) * 6
    assert len(row.key) >= 32
    assert await bench.ledger.get(row.row_id) == row
    assert await bench.ledger.due("send", bench.clock()) == [row.row_id]
    assert await bench.ledger.due("look", bench.clock()) == []


@pytest.mark.asyncio
async def test_planning_the_same_post_again_gives_the_same_row(bench: Bench) -> None:
    post = make_post(bench.folder)
    row = await bench.plan(post)
    assert await bench.plan(post) == row
    # The same video from another folder is still the same post.
    copy = bench.folder / "copy.mp4"
    copy.write_bytes(post.video.read_bytes())
    assert (await bench.plan(post.model_copy(update={"video": copy}))).row_id == row.row_id
    live = await bench.put_in(row, "live", handle="1")
    assert await bench.plan(post) == live
    assert await bench.ledger.of_cycle(bench.cycle.cycle_id) == [live]


@pytest.mark.asyncio
async def test_other_captions_or_another_picture_make_another_post(bench: Bench) -> None:
    captions = bench.folder / "captions.vtt"
    captions.write_text("WEBVTT\n\none")
    post = make_post(bench.folder, captions=captions)
    first = await bench.plan(post)
    captions.write_text("WEBVTT\n\ntwo")
    assert (await bench.plan(post)).row_id != first.row_id
    captions.unlink()
    with pytest.raises(ValueError, match="The captions file is missing"):
        await bench.plan(post)


@pytest.mark.asyncio
async def test_a_corrected_title_is_a_new_row_and_the_old_one_is_never_sent(bench: Bench) -> None:
    post = make_post(bench.folder)
    old = await bench.plan(post)
    new = await bench.plan(post.model_copy(update={"title": "How bees dance"}))
    assert new.row_id != old.row_id and new.key != old.key
    old = await bench.ledger.get(old.row_id)
    assert (old.state, old.reason) == ("cancelled", "A newer version took its place.")
    assert await bench.ledger.due("send", bench.clock()) == [new.row_id]


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ACTIVE)
async def test_a_video_that_may_be_there_is_not_planned_there_again(bench: Bench, state: str) -> None:
    post = make_post(bench.folder)
    await bench.put_in(await bench.plan(post), state, handle="1")
    corrected = post.model_copy(update={"title": "How bees dance"})
    with pytest.raises(InTheWay, match="already in this place"):
        await bench.plan(corrected)
    other_cycle = await bench.new_cycle()
    with pytest.raises(InTheWay):
        await bench.plan(corrected, cycle_id=other_cycle.cycle_id)
    assert (await bench.plan(corrected, place_id="other")).state == "planned"


@pytest.mark.asyncio
async def test_words_are_kept_as_they_are_and_are_in_a_place_only_once(bench: Bench) -> None:
    words = make_words("Bees “dance” 🐝", "They tell\nthe way.", made_with_ai=True)
    row = await bench.plan(words)
    assert (await bench.ledger.get(row.row_id)).post == words and row.post_sha256 != words.content_sha256
    assert (await bench.plan(words)).row_id == row.row_id
    await bench.put_in(row, "live", handle="1")
    for_fewer = words.model_copy(update={"who_can_see": "only_me"})
    with pytest.raises(InTheWay, match="This thread is already in this place"):
        await bench.plan(for_fewer)
    with pytest.raises(InTheWay):
        await bench.plan(for_fewer, cycle_id=(await bench.new_cycle()).cycle_id)
    assert (await bench.plan(make_words("Bees “dance” 🐝"))).state == "planned"


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["refused", "removed"])
async def test_a_video_that_is_not_there_can_be_planned_with_other_words(bench: Bench, state: str) -> None:
    post = make_post(bench.folder)
    await bench.put_in(await bench.plan(post), state, reason="No.")
    assert (await bench.plan(post.model_copy(update={"title": "How bees dance"}))).state == "planned"
    assert (await bench.plan(post)).state == state


@pytest.mark.asyncio
async def test_a_planned_time_is_one_moment_whatever_the_clocks_do(bench: Bench) -> None:
    """At 03:00 on 25 October 2026 the clocks in Berlin go back to 02:00."""
    bench.clock.now = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)
    berlin = ZoneInfo("Europe/Berlin")
    row = await bench.plan(make_post(bench.folder), send_at=datetime(2026, 10, 25, 3, 30, tzinfo=berlin))
    assert row.send_at == datetime(2026, 10, 25, 2, 30, tzinfo=UTC)
    assert row.send_at is not None and row.send_at.tzinfo is UTC
    # The check an hour before is a real hour before, not 02:30 on a clock that shows 02:30 twice.
    assert row.next_look_at == datetime(2026, 10, 25, 1, 30, tzinfo=UTC)
    assert (await bench.ledger.get(row.row_id)) == row
    assert await bench.ledger.due("send", datetime(2026, 10, 25, 1, 29, tzinfo=UTC)) == []
    assert await bench.ledger.due("send", datetime(2026, 10, 25, 1, 30, tzinfo=UTC)) == [row.row_id]


@pytest.mark.asyncio
async def test_a_planned_time_without_a_zone_is_refused(bench: Bench) -> None:
    with pytest.raises(ValueError, match="time zone"):
        await bench.plan(make_post(bench.folder), send_at=datetime(2026, 12, 24, 18, 0))


@pytest.mark.asyncio
async def test_a_newer_yes_for_the_same_post_changes_its_time_and_account_until_it_is_sent(bench: Bench) -> None:
    post = make_post(bench.folder)
    row = await bench.plan(post, send_at=bench.clock() + timedelta(days=1))
    sooner = bench.clock() + timedelta(hours=5)
    moved = await bench.plan(post, send_at=sooner, account="Other Channel")
    assert (moved.row_id, moved.send_at, moved.account) == (row.row_id, sooner, "Other Channel")
    assert moved.next_look_at == sooner - timedelta(hours=1)
    sent = await bench.put_in(moved, "live", handle="1")
    assert await bench.plan(post, send_at=None) == sent


@pytest.mark.asyncio
async def test_a_held_row_goes_on_when_it_is_given_a_new_time(bench: Bench) -> None:
    post = make_post(bench.folder)
    at = bench.clock() + timedelta(hours=1)
    row = await bench.plan(post, send_at=at)
    taken = await bench.ledger.take(row.row_id, 60)
    assert taken is not None and not taken.held
    held = await bench.ledger.save(replace(taken, next_look_at=None, reason="Too late."))
    assert held.held
    assert await bench.plan(post, send_at=at) == held  # The same step run again changes nothing.
    freed = await bench.plan(post, send_at=at + timedelta(days=1))
    assert (freed.row_id, freed.held, freed.reason) == (row.row_id, False, None)


@pytest.mark.asyncio
async def test_a_post_belongs_to_a_cycle_of_its_goal(bench: Bench) -> None:
    post = make_post(bench.folder)
    other = await bench.store.create_goal(bench.goal.spec)
    for wrong in ({"goal_id": other.goal_id}, {"cycle_id": str(uuid4())}, {"cycle_id": "no-id"}, {"goal_id": "no-id"}):
        with pytest.raises(NotFound):
            await bench.plan(post, **wrong)
    for missing in (str(uuid4()), "no-id"):
        with pytest.raises(NotFound):
            await bench.ledger.get(missing)
        with pytest.raises(NotFound):
            await bench.ledger.take(missing, 60)


# --- Lending


@pytest.mark.asyncio
async def test_a_row_is_lent_to_one_until_the_loan_ends_or_is_given_back(bench: Bench) -> None:
    row = await bench.plan(make_post(bench.folder))
    taken = await bench.ledger.take(row.row_id, 60)
    assert taken is not None and taken.taken_until == bench.clock() + timedelta(seconds=60)
    assert await bench.ledger.take(row.row_id, 60) is None
    assert await bench.ledger.due("send", bench.clock()) == []
    bench.clock.forward(seconds=59)
    assert await bench.ledger.take(row.row_id, 60) is None
    bench.clock.forward(seconds=1)
    assert await bench.ledger.due("send", bench.clock()) == [row.row_id]
    again = await bench.ledger.take(row.row_id, 60)
    assert again is not None
    await bench.ledger.save(again)
    assert await bench.ledger.take(row.row_id, 60) is not None


@pytest.mark.asyncio
async def test_what_a_worker_brings_back_after_its_loan_went_to_another_is_not_kept(bench: Bench) -> None:
    row = await bench.plan(make_post(bench.folder))
    slow = await bench.ledger.take(row.row_id, 60)
    bench.clock.forward(seconds=60)
    quick = await bench.ledger.take(row.row_id, 60)
    assert slow is not None and quick is not None and quick.loan == slow.loan + 1 == row.loan + 2
    for old in (slow, row):
        with pytest.raises(LoanLost):
            await bench.ledger.renew(old, 60)
        with pytest.raises(LoanLost):
            await bench.ledger.start(old, 60)
        with pytest.raises(LoanLost):
            await bench.ledger.note(old, "upload", "slow")
        with pytest.raises(LoanLost):
            await bench.ledger.save(replace(old, state="refused", reason="No."), Notice("post_unknown", "Hello."))
    assert await bench.ledger.get(row.row_id) == quick
    assert await bench.notifications() == []
    await bench.ledger.save(quick)
    for after in (bench.ledger.save(quick), bench.ledger.renew(quick, 60)):
        with pytest.raises(LoanLost):
            await after


@pytest.mark.asyncio
async def test_a_loan_can_be_renewed_while_it_lasts_and_nothing_is_begun_after_it(bench: Bench) -> None:
    taken = await bench.ledger.take((await bench.plan(make_post(bench.folder))).row_id, 60)
    assert taken is not None
    for _ in range(3):
        bench.clock.forward(seconds=59)
        await bench.ledger.renew(taken, 60)
    stored = await bench.ledger.get(taken.row_id)
    assert (stored.loan, stored.taken_until) == (taken.loan, bench.clock() + timedelta(seconds=60))
    # A loan that is over is over, even when nobody else took the row: the computer may have slept.
    bench.clock.forward(seconds=60)
    for late in (
        bench.ledger.renew(taken, 60),
        bench.ledger.start(taken, 60),
        bench.ledger.note(taken, "upload", "1"),
    ):
        with pytest.raises(LoanLost):
            await late
    # What it knows can still be written down, as long as nobody else has had the row since.
    assert (await bench.ledger.save(replace(taken, reason="Asleep."))).reason == "Asleep."


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["goal", "cycle"])
async def test_a_stop_cancels_what_was_not_sent(bench: Bench, what: str) -> None:
    row = await bench.plan(make_post(bench.folder))
    assert not await bench.ledger.stopped(bench.goal.goal_id, bench.cycle.cycle_id)
    await stop(bench, what)
    assert await bench.ledger.stopped(bench.goal.goal_id, bench.cycle.cycle_id)
    assert await bench.ledger.take(row.row_id, 60) is None
    after = await bench.ledger.get(row.row_id)
    assert (after.state, after.reason) == ("cancelled", "This was stopped or has ended, so the video was not sent.")
    assert await bench.ledger.due("send", bench.clock()) == []


@pytest.mark.asyncio
async def test_a_stop_also_cancels_what_is_held_or_planned_for_later(bench: Bench) -> None:
    later = await bench.plan(make_post(bench.folder), send_at=bench.clock() + timedelta(days=3))
    held = await bench.plan(make_post(bench.folder), place_id="other")
    taken = await bench.ledger.take(held.row_id, 60)
    assert taken is not None
    await bench.ledger.save(replace(taken, next_look_at=None, reason="Give it a new time."))
    assert await bench.ledger.due("send", bench.clock()) == []
    await stop(bench, "goal")
    assert sorted(await bench.ledger.due("send", bench.clock())) == sorted([later.row_id, held.row_id])
    for row in (later, held):
        assert await bench.ledger.take(row.row_id, 60) is None
        assert (await bench.ledger.get(row.row_id)).state == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("state", get_args(CycleState))
async def test_only_a_cycle_that_is_publishing_has_its_posts_sent(bench: Bench, state: Any) -> None:
    row = await bench.plan(make_post(bench.folder))
    await bench.at(bench.cycle, state=state)
    taken = await bench.ledger.take(row.row_id, 60)
    after = await bench.ledger.get(row.row_id)
    if state in ("running", "waiting", "held"):
        assert taken is not None and not await bench.ledger.stopped(bench.goal.goal_id, bench.cycle.cycle_id)
        return
    assert (taken, after.state) == (None, "cancelled")
    assert await bench.ledger.stopped(bench.goal.goal_id, bench.cycle.cycle_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", [stage for stage in STAGES if stage != "publication"])
async def test_nothing_is_sent_or_cancelled_before_the_cycle_comes_to_publishing(bench: Bench, stage: Any) -> None:
    row = await bench.plan(make_post(bench.folder))
    taken = await bench.ledger.take(row.row_id, 60)
    assert taken is not None
    await bench.at(bench.cycle, stage=stage)
    assert await bench.ledger.start(taken, 60) is None
    assert (await bench.ledger.get(row.row_id)).state == "planned"
    assert await bench.ledger.take(row.row_id, 60) is None
    assert await bench.ledger.due("send", bench.clock()) == []
    assert not await bench.ledger.stopped(bench.goal.goal_id, bench.cycle.cycle_id)
    await bench.at(bench.cycle)
    assert await bench.ledger.due("send", bench.clock()) == [row.row_id]


async def stop(bench: Bench, what: str) -> None:
    if what == "goal":
        await bench.store.stop_goal(bench.goal.goal_id)
    else:
        await bench.at(bench.cycle, state="stopped")


@pytest.mark.asyncio
async def test_an_unknown_goal_or_cycle_counts_as_stopped(bench: Bench) -> None:
    assert await bench.ledger.stopped(str(uuid4()), bench.cycle.cycle_id)
    assert await bench.ledger.stopped(bench.goal.goal_id, str(uuid4()))
    assert await bench.ledger.stopped("no-id", "no-id")


@pytest.mark.asyncio
async def test_a_cut_off_send_of_a_stopped_goal_is_only_lent_to_look(bench: Bench) -> None:
    row = await bench.put_in(await bench.plan(make_post(bench.folder)), "sending", next_look_at=bench.clock())
    assert await bench.ledger.due("send", bench.clock()) == [row.row_id]
    assert await bench.ledger.due("look", bench.clock()) == []
    await stop(bench, "goal")
    assert await bench.ledger.due("send", bench.clock()) == []
    assert await bench.ledger.due("look", bench.clock()) == [row.row_id]
    assert await bench.ledger.take(row.row_id, 60) is None
    assert (await bench.ledger.get(row.row_id)).state == "sending"
    assert await bench.ledger.take(row.row_id, 60, to="look") is not None


@pytest.mark.asyncio
async def test_only_rows_that_need_it_are_lent(bench: Bench) -> None:
    row = await bench.plan(make_post(bench.folder))
    assert await bench.ledger.take(row.row_id, 60, to="look") is None
    for state in ("delivered", "live", "unknown", "removing"):
        there = await bench.put_in(await bench.plan(make_post(bench.folder)), state, handle="1")
        assert await bench.ledger.take(there.row_id, 60) is None
        assert await bench.ledger.take(there.row_id, 60, to="look") is not None
    for state in ("refused", "removed", "cancelled"):
        done = await bench.put_in(await bench.plan(make_post(bench.folder)), state, reason="No.")
        assert await bench.ledger.take(done.row_id, 60) is None
        assert await bench.ledger.take(done.row_id, 60, to="look") is None


# --- Starting a send


@pytest.mark.asyncio
async def test_starting_a_send_is_on_record_before_it_happens_and_renews_the_loan(bench: Bench) -> None:
    taken = await bench.ledger.take((await bench.plan(make_post(bench.folder))).row_id, 60)
    assert taken is not None
    bench.clock.forward(seconds=50)
    started = await bench.ledger.start(replace(taken, tries=1, sent_at=bench.clock()), 1800)
    assert started is not None
    assert (started.state, started.tries, started.sent_at) == ("sending", 1, bench.clock())
    assert (started.loan, started.under_way) == (taken.loan, True)
    assert started.taken_until == bench.clock() + timedelta(seconds=1800)
    assert await bench.ledger.get(started.row_id) == started
    # The next worker sees that the end of this send was never written down; whoever writes says that it is over.
    bench.clock.forward(seconds=1800)
    found = await bench.ledger.take(started.row_id, 60)
    assert found is not None and found.under_way
    assert not (await bench.ledger.save(found)).under_way


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["goal", "cycle"])
async def test_a_stop_between_lending_and_sending_means_nothing_is_sent(bench: Bench, what: str) -> None:
    taken = await bench.ledger.take((await bench.plan(make_post(bench.folder))).row_id, 60)
    assert taken is not None
    await stop(bench, what)
    assert await bench.ledger.start(taken, 60) is None
    after = await bench.ledger.get(taken.row_id)
    assert (after.state, after.taken_until) == ("cancelled", None)


@pytest.mark.asyncio
async def test_a_stop_before_a_repeated_send_leaves_the_first_one_to_be_looked_at(bench: Bench) -> None:
    row = await bench.put_in(await bench.plan(make_post(bench.folder)), "sending", next_look_at=bench.clock())
    taken = await bench.ledger.take(row.row_id, 60)
    assert taken is not None
    await stop(bench, "goal")
    assert await bench.ledger.start(taken, 60) is None
    assert (await bench.ledger.get(row.row_id)).state == "sending"
    assert await bench.ledger.due("look", bench.clock()) == [row.row_id]


@pytest.mark.asyncio
async def test_two_rows_of_one_video_are_never_both_on_their_way_to_a_place(bench: Bench) -> None:
    post = make_post(bench.folder)
    other_cycle = await bench.new_cycle()
    first = await bench.plan(post)
    second = await bench.plan(post, cycle_id=other_cycle.cycle_id)
    await bench.put_in(first, "sending")
    taken = await bench.ledger.take(second.row_id, 60)
    assert taken is not None
    with pytest.raises(InTheWay):
        await bench.ledger.start(taken, 60)
    assert await bench.ledger.get(second.row_id) == taken


# --- Notes, notices and commands


@pytest.mark.asyncio
async def test_a_note_is_kept_at_once_and_belongs_to_the_key(bench: Bench) -> None:
    taken = await bench.ledger.take((await bench.plan(make_post(bench.folder))).row_id, 60)
    assert taken is not None
    await bench.ledger.note(taken, "upload", "https://example.org/1")
    await bench.ledger.note(taken, "part", "1")
    await bench.ledger.note(taken, "part", "2")
    notes = {"upload": "https://example.org/1", "part": "2"}
    assert dict((await bench.ledger.get(taken.row_id)).notes) == notes
    # `taken` was read before the notes were written; saving it does not lose them.
    saved = await bench.ledger.save(replace(taken, reason="Wait."))
    assert dict(saved.notes) == notes
    again = await bench.ledger.take(taken.row_id, 60)
    assert again is not None
    assert dict((await bench.ledger.save(replace(again, key="b" * 32))).notes) == {}
    taken = await bench.ledger.take(taken.row_id, 60)
    assert taken is not None
    await bench.ledger.note(taken, "upload", "https://example.org/2")
    started = await bench.ledger.start(replace(taken, key="c" * 32), 60)
    assert started is not None and dict(started.notes) == {}


@pytest.mark.asyncio
async def test_a_notice_goes_out_with_the_state_it_tells_of(bench: Bench) -> None:
    taken = await bench.ledger.take((await bench.plan(make_post(bench.folder))).row_id, 60)
    assert taken is not None
    await bench.ledger.save(replace(taken, state="refused", reason="No."), Notice("post_held", "Nothing was sent."))
    assert await bench.notifications() == [("post_held", "Nothing was sent.")]


@pytest.mark.asyncio
async def test_a_command_changes_a_row_only_from_the_states_it_names_and_ends_a_loan(bench: Bench) -> None:
    row = await bench.plan(make_post(bench.folder))
    taken = await bench.ledger.take(row.row_id, 60)
    assert taken is not None

    def cancel(before: Row) -> Row:
        return replace(before, state="cancelled", reason="Cancelled.")

    assert await bench.ledger.change(row.row_id, ("unknown",), cancel) is None
    assert await bench.ledger.get(row.row_id) == taken
    after = await bench.ledger.change(row.row_id, ("planned",), cancel)
    assert after is not None and (after.state, after.taken_until) == ("cancelled", None)
    assert await bench.ledger.get(row.row_id) == after
    with pytest.raises(LoanLost):
        await bench.ledger.start(taken, 60)


@pytest.mark.asyncio
async def test_everything_a_worker_or_a_command_changes_is_kept(bench: Bench) -> None:
    row = await bench.plan(make_post(bench.folder))
    moment = bench.clock() + timedelta(microseconds=1)
    changes: dict[str, Any] = {
        "account": "Other Channel",
        "state": "unknown",
        "handle": "1",
        "address": "https://paper.example/1",
        "who_can_see": "only_me",
        "reason": "Who knows?",
        "tries": 2,
        "looks": 3,
        "faults": 1,
        "again": "later",
        "told": "Told.",
        "remark": "No captions.",
        "moved": True,
        "key": "c" * 32,
        **{
            name: moment + timedelta(hours=number)
            for number, name in enumerate(
                ("planned_at", "send_at", "next_look_at", "key_since", "sent_at", "delivered_at", "not_yet_at", "live_at"),
                start=1
            )
        },
    }
    unchanged = {"row_id", "goal_id", "cycle_id", "place_id", "post_sha256", "post", "taken_until", "notes"}
    by_the_ledger = {"loan", "under_way"}
    assert set(changes) | unchanged | by_the_ledger == set(Row.__dataclass_fields__)
    changed = await bench.ledger.change(row.row_id, ("planned",), lambda before: replace(before, **changes))
    assert changed == replace(row, **changes, loan=row.loan + 1)
    assert await bench.ledger.get(row.row_id) == changed
    taken = await bench.ledger.take(row.row_id, 60, to="look")
    assert taken is not None
    back = {name: getattr(row, name) for name in changes}
    assert await bench.ledger.save(replace(taken, **back)) == replace(row, loan=row.loan + 2)


@pytest.mark.asyncio
async def test_a_send_that_was_cut_off_ends_in_one_post_whoever_goes_on(bench: Bench) -> None:
    """The sender's whole way over each ledger: cut off, unknown, asked about, sent anew and taken down."""
    place = ScriptedPlace(send=[PlaceBroken("Cut off.", may_have_sent=True), DELIVERED], look=UNKNOWN)
    senders = [Sender({"paper": place}, bench.ledger, bench.clock) for _ in range(2)]
    row = await bench.plan(make_post(bench.folder))

    async def all_work(**time: float) -> Row:
        bench.clock.forward(**time)
        await asyncio.gather(*(work() for sender in senders for work in (sender.send_due, sender.look_due)))
        return await bench.ledger.get(row.row_id)

    assert (await all_work()).state == "sending"
    unknown = await all_work(seconds=5)
    assert unknown.state == "unknown"
    assert await bench.notifications() == [("post_unknown", unknown.reason)]
    await senders[0].settle_unknown(row.row_id, address=None)
    delivered = await all_work()
    assert (delivered.state, dict(delivered.notes), delivered.planned_at) == ("delivered", {"try": "2"}, bench.clock())
    place.now_look([LIVE, LIVE, NOT_THERE])
    live = await all_work(seconds=5)
    assert (live.state, live.address, live.live_at) == ("live", LIVE.address, bench.clock())
    assert (await senders[1].take_down(row.row_id)).state == "removed"
    assert (place.count("send"), place.count("remove")) == (2, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["planned", *ACTIVE])
async def test_an_old_version_only_comes_back_when_no_newer_one_stands(bench: Bench, state: str) -> None:
    post = make_post(bench.folder)
    old = await bench.put_in(await bench.plan(post), "refused", reason="No.")
    newer = await bench.plan(post.model_copy(update={"title": "How bees dance"}))

    def again(row: Row) -> Row:
        return replace(row, state="planned")

    if state != "planned":
        newer = await bench.put_in(newer, state, handle="1")
    with pytest.raises(InTheWay):
        await bench.ledger.change(old.row_id, ("refused",), again, only_version=True)
    assert await bench.ledger.get(old.row_id) == old
    # What is not in a state to be changed is nobody's concern.
    assert await bench.ledger.change(old.row_id, ("live",), again, only_version=True) is None
    await bench.ledger.change(newer.row_id, (newer.state,), lambda row: replace(row, state="refused"))
    back = await bench.ledger.change(old.row_id, ("refused",), again, only_version=True)
    assert back is not None and back.state == "planned"


@pytest.mark.asyncio
async def test_sends_of_the_last_day_are_counted_for_each_place(bench: Bench) -> None:
    times = []
    for place in ("paper", "paper", "other"):
        bench.clock.forward(hours=1)
        await bench.put_in(await bench.plan(make_post(bench.folder), place_id=place), "live", sent_at=bench.clock())
        times.append(bench.clock())
    assert await bench.ledger.sent_since("paper", times[0]) == times[:2]
    assert await bench.ledger.sent_since("paper", times[0] + timedelta(seconds=1)) == times[1:2]


@pytest.mark.asyncio
async def test_what_is_due_comes_longest_waiting_first(bench: Bench) -> None:
    rows = [
        await bench.put_in(
            await bench.plan(make_post(bench.folder)), "delivered", handle="1", next_look_at=bench.clock() - wait
        )
        for wait in (timedelta(minutes=1), timedelta(minutes=3), timedelta(minutes=2), timedelta(minutes=-1))
    ]
    assert await bench.ledger.due("look", bench.clock()) == [rows[1].row_id, rows[2].row_id, rows[0].row_id]


@pytest.mark.asyncio
async def test_a_row_does_not_print_its_key_or_notes(bench: Bench) -> None:
    row = await bench.plan(make_post(bench.folder))
    assert row.key not in repr(row) and "notes" not in repr(row)


# --- What only a database has to prove


@pytest.mark.asyncio
async def test_of_many_workers_one_gets_the_row(database: Bench) -> None:
    row = await database.plan(make_post(database.folder))
    workers = [PostgresLedger(database.database_url) for _ in range(8)]
    taken = await asyncio.gather(*(worker.take(row.row_id, 60) for worker in workers))
    assert len([one for one in taken if one is not None]) == 1


@pytest.mark.asyncio
async def test_of_two_rows_of_one_video_started_together_one_gets_through(database: Bench) -> None:
    post = make_post(database.folder)
    taken = []
    for _ in range(5):
        cycle = await database.new_cycle()
        row = await database.plan(post, cycle_id=cycle.cycle_id)
        lent = await database.ledger.take(row.row_id, 60)
        assert lent is not None
        taken.append(lent)
    results = await asyncio.gather(*(database.ledger.start(row, 60) for row in taken), return_exceptions=True)
    assert sorted(type(result).__name__ for result in results) == ["InTheWay"] * 4 + ["Row"]


@pytest.mark.asyncio
async def test_the_same_step_run_many_times_at_once_plans_one_row(database: Bench) -> None:
    post = make_post(database.folder)
    rows = await asyncio.gather(*(database.plan(post) for _ in range(8)))
    assert len({row.row_id for row in rows}) == 1


@pytest.mark.asyncio
async def test_versions_planned_together_leave_one_to_send(database: Bench) -> None:
    post = make_post(database.folder)
    await asyncio.gather(*(database.plan(post.model_copy(update={"title": f"Title {n}"})) for n in range(6)))
    states = sorted(row.state for row in await database.ledger.of_cycle(database.cycle.cycle_id))
    assert states == ["cancelled"] * 5 + ["planned"]


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["take", "start"])
async def test_a_stop_being_written_is_waited_for(tmp_path: Path, step: str) -> None:
    """Also where the database's own default would let a waiting step read what was true before the wait."""
    bench, schema = await postgres_bench(tmp_path, r"%20-c%20default_transaction_isolation%3Drepeatable%5C%20read")
    try:
        row = await bench.plan(make_post(bench.folder))
        taken = await bench.ledger.take(row.row_id, 60) if step == "start" else None
        with psycopg.connect(bench.database_url) as stopping:
            stopping.execute("UPDATE base_goals SET stopped = true WHERE id = %s", (bench.goal.goal_id,))
            waiting = asyncio.create_task(
                bench.ledger.start(taken, 60) if taken is not None else bench.ledger.take(row.row_id, 60)
            )
            await asyncio.sleep(0.3)
            assert not waiting.done()
            stopping.commit()
        assert await waiting is None
        assert (await bench.ledger.get(row.row_id)).state == "cancelled"
    finally:
        drop(schema)


@pytest.mark.asyncio
async def test_a_version_being_planned_is_waited_for_before_an_old_one_comes_back(database: Bench) -> None:
    post = make_post(database.folder)
    old = await database.put_in(await database.plan(post), "refused", reason="No.")
    newer = await database.plan(post.model_copy(update={"title": "How bees dance"}))
    await database.ledger.change(newer.row_id, ("planned",), lambda row: replace(row, state="cancelled"))
    with psycopg.connect(database.database_url) as planning:
        planning.execute(
            "SELECT 1 FROM base_cycles WHERE id = %s FOR NO KEY UPDATE", (database.cycle.cycle_id,)
        )
        planning.execute("UPDATE base_posts SET state = 'planned' WHERE id = %s", (newer.row_id,))
        waiting = asyncio.create_task(
            database.ledger.change(
                old.row_id, ("refused",), lambda row: replace(row, state="planned"), only_version=True
            )
        )
        await asyncio.sleep(0.3)
        assert not waiting.done()
        planning.commit()
    with pytest.raises(InTheWay):
        await waiting


@pytest.mark.asyncio
async def test_a_database_that_does_not_answer_is_not_waited_for_without_end(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("salience.posting.postgres.CONNECT_SECONDS", 2)
    silent = await asyncio.start_server(lambda reader, writer: asyncio.sleep(60), "127.0.0.1", 0)
    port = silent.sockets[0].getsockname()[1]
    async with asyncio.timeout(10):
        with pytest.raises(psycopg.OperationalError):
            await PostgresLedger(f"postgresql://nobody@127.0.0.1:{port}/nothing").get(str(uuid4()))
    silent.close()


@pytest.mark.asyncio
async def test_loans_end_by_the_databases_own_clock(database: Bench) -> None:
    ledger = PostgresLedger(database.database_url)
    row = await database.plan(make_post(database.folder))
    first = await ledger.take(row.row_id, 0.4)
    assert first is not None and await ledger.take(row.row_id, 0.4) is None
    await asyncio.sleep(0.3)
    await ledger.renew(first, 0.4)
    await asyncio.sleep(0.2)
    assert await ledger.take(row.row_id, 0.4) is None
    await asyncio.sleep(0.25)
    with pytest.raises(LoanLost):
        await ledger.renew(first, 0.4)
    assert await ledger.take(row.row_id, 0.4) is not None


@pytest.mark.asyncio
async def test_a_notice_names_its_cycle_and_row(database: Bench) -> None:
    taken = await database.ledger.take((await database.plan(make_post(database.folder))).row_id, 60)
    assert taken is not None
    await database.ledger.save(taken, Notice("post_unknown", "Is it there?", ("https://example.org/1",)))
    (notification,) = [
        n for n in await database.store.list_notifications() if n.cycle_id == database.cycle.cycle_id
    ]
    assert notification.detail == {"post": taken.row_id, "addresses": ["https://example.org/1"]}


@pytest.mark.asyncio
async def test_a_text_that_changes_back_is_planned_again_and_replaces_the_other(bench: Bench) -> None:
    first = make_post(bench.folder)
    second = first.model_copy(update={"text": "Another text."})
    row = await bench.plan(first)
    other = await bench.plan(second)
    at = bench.clock() + timedelta(hours=3)
    again = await bench.plan(first, account="Other Channel", send_at=at)
    assert (again.row_id, again.state, again.reason) == (row.row_id, "planned", None)
    assert (again.account, again.send_at) == ("Other Channel", at)
    assert (await bench.ledger.get(other.row_id)).state == "cancelled"
    assert await bench.plan(first, account="Other Channel", send_at=at) == again
    # What somebody cancelled stays so.
    await Sender({}, bench.ledger, bench.clock).cancel(row.row_id)
    assert (await bench.plan(first)).state == "cancelled"
