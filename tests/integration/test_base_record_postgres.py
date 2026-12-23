"""The record in PostgreSQL: one unbroken chain whoever writes, and every change to it is found.

The tables live in a schema of their own, made from the text that the migration will use. The permissions' tables are
proven here too: they, and not the program, keep a permission from being used too often.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio
from psycopg.rows import dict_row

from salience.base.contracts import GoalSpec
from salience.base.permissions import TABLES as PERMISSION_TABLES
from salience.base.postgres import PostgresBaseStore
from salience.base.postgres_record import TABLES, PostgresRecord, append
from salience.base.record import START, Broken, InMemoryRecord, Record, check, check_all, digest, following
from salience.workflows.persistence import CanonicalJobStore
from support.places import Clock
from support.studio_postgres import wait_until_blocked

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


@pytest.fixture
def url() -> Iterator[str]:
    schema = f"steady_{uuid4().hex}"
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(f"CREATE SCHEMA {schema}")
        connection.execute(f"SET search_path TO {schema}, public")
        for statement in (*PERMISSION_TABLES, *TABLES):
            connection.execute(statement)
    yield f"{DATABASE_URL}?options=-c%20search_path%3D{schema},public"
    with psycopg.connect(DATABASE_URL) as connection:
        connection.execute(f"DROP SCHEMA {schema} CASCADE")


async def new_workspace() -> str:
    made = await CanonicalJobStore(DATABASE_URL).create_workspace(slug=f"steady-{uuid4().hex}", display_name="Steady")
    return str(made.workspace_id)


@pytest_asyncio.fixture
async def workspace() -> str:
    return await new_workspace()


@pytest.fixture
def clock() -> Clock:
    return Clock(NOW)


@pytest.fixture
def record(url: str, clock: Clock) -> PostgresRecord:
    return PostgresRecord(url, clock)


async def fill(record: Record, workspace: str, count: int) -> None:
    for n in range(count):
        await record.append(workspace, "decision", "checks", f"Decision {n}.", {"n": n})


def sql(url: str, statement: str, values: Any = ()) -> list[Any]:
    with psycopg.connect(url) as connection:
        cursor = connection.execute(statement, values)
        return cursor.fetchall() if cursor.description else []


# --- The same as in memory


@pytest.mark.asyncio
async def test_it_keeps_exactly_what_the_one_in_memory_keeps(
    record: PostgresRecord, clock: Clock, workspace: str
) -> None:
    """Also what a database likes to write in its own way: numbers, times, order, and odd characters."""
    twin = InMemoryRecord(clock)
    odd = {
        "z": 1e22, "a": -0.0, "tiny": 1e-7, "one": 1.0, "big": 2**80, "none": None, "yes": True,
        "text": "Zoë \u202e \0 \ud800 🐝", "in": {"b": [1, (2.50, "x")], "a": {}}, 5: "five",
    }  # fmt: skip
    for says, detail in (("A first one\0.", odd), ("Bienen 🐝\ud800.", {}), ("A third.", {"n": 3})):
        clock.forward(microseconds=1234567)
        assert await record.append(workspace, "decision", "owner", says, detail) == await twin.append(
            workspace, "decision", "owner", says, detail
        )
    assert await record.entries(workspace) == await twin.entries(workspace)
    assert await record.latest(workspace) == await twin.latest(workspace)
    assert await record.entries(workspace, after=1, limit=1) == (await twin.entries(workspace))[1:2]
    assert await check_all(record, workspace) is None


@pytest.mark.asyncio
async def test_times_read_the_same_whatever_zone_the_database_speaks(
    url: str, record: PostgresRecord, workspace: str
) -> None:
    await fill(record, workspace, 2)
    abroad = PostgresRecord(f"{url}%20-c%20timezone%3DAsia/Kolkata")
    assert (await abroad.entries(workspace))[0].at.tzinfo is UTC
    assert await check_all(abroad, workspace) is None


@pytest.mark.asyncio
async def test_a_workspace_without_entries_has_none(record: PostgresRecord, workspace: str) -> None:
    for id_ in (workspace, str(uuid4()), "not an id"):
        assert await record.entries(id_) == []
        assert await record.latest(id_) is None
        assert await check_all(record, id_) is None


@pytest.mark.asyncio
async def test_a_workspace_is_the_same_however_its_id_is_written(record: PostgresRecord, workspace: str) -> None:
    await record.append(workspace.upper(), "stop", "owner", "Stopped.", {})
    await record.append(workspace, "stop", "owner", "Stopped.", {})
    assert [entry.workspace_id for entry in await record.entries(workspace.upper())] == [workspace] * 2
    assert await check_all(record, workspace) is None


# --- Inside the caller's transaction


@pytest.mark.asyncio
async def test_an_entry_is_kept_or_lost_with_what_it_tells_about(
    url: str, record: PostgresRecord, workspace: str
) -> None:
    await fill(record, workspace, 1)
    with psycopg.connect(url) as connection:
        entry = append(connection, workspace, "start", "checks", "A video was started.", {})
        append(connection, workspace, "outcome", "checks", "It is done.", {})
        connection.rollback()
    assert entry.seq == 2
    assert (await record.latest(workspace) or START).seq == 1
    with psycopg.connect(url, row_factory=dict_row) as connection:  # any kind of rows does
        append(connection, workspace, "start", "checks", "A video was started.", {})
        append(connection, workspace, "outcome", "checks", "It is done.", {})
    assert [entry.says for entry in await record.entries(workspace, after=1)] == ["A video was started.", "It is done."]
    assert await check_all(record, workspace) is None


@pytest.mark.asyncio
async def test_a_secret_is_left_out_and_the_callers_save_goes_through(
    url: str, record: PostgresRecord, workspace: str
) -> None:
    with psycopg.connect(url) as connection:
        append(connection, workspace, "start", "checks", "Started.", {"tool": {"api_key": "hunter2"}, "n": 1})
    assert [entry.detail for entry in await record.entries(workspace)] == [{"tool": {"api_key": "[left out]"}, "n": 1}]
    assert await check_all(record, workspace) is None


@pytest.mark.asyncio
async def test_a_failed_first_entry_leaves_no_chain(url: str, record: PostgresRecord, workspace: str) -> None:
    with psycopg.connect(url) as connection:
        with pytest.raises(TypeError):
            append(connection, workspace, "start", "checks", "Started.", {"at": NOW})
        connection.commit()
        assert await record.latest(workspace) is None
        append(connection, workspace, "start", "checks", "Started.", {})
    assert await check_all(record, workspace) is None


def test_without_a_transaction_nothing_is_written(url: str) -> None:
    with (
        psycopg.connect(url, autocommit=True) as connection,
        pytest.raises(RuntimeError, match="inside a transaction"),
    ):
        append(connection, str(uuid4()), "stop", "owner", "Stopped.", {})


# --- Several writers


@pytest.mark.asyncio
async def test_twenty_writers_at_once_give_one_unbroken_chain(
    url: str, record: PostgresRecord, workspace: str
) -> None:
    together = threading.Barrier(20)

    def write(writer: int) -> None:
        with psycopg.connect(url) as connection:
            connection.execute("SELECT 1")
            together.wait(30)
            for n in range(5):
                append(connection, workspace, "decision", f"writer {writer}", f"Decision {n}.", {"n": n})
                connection.commit()

    with ThreadPoolExecutor(20) as pool:
        list(pool.map(write, range(20)))
    entries = await record.entries(workspace)
    assert [entry.seq for entry in entries] == list(range(1, 101))
    assert check(entries) is None
    assert await check_all(record, workspace) is None
    assert {entry.who for entry in entries} == {f"writer {n}" for n in range(20)}
    # They did take turns, so the test tried what it says.
    assert sum(a.who != b.who for a, b in zip(entries, entries[1:], strict=False)) >= 20


@pytest.mark.asyncio
async def test_writers_that_see_an_older_state_are_refused_and_never_break_the_chain(
    url: str, record: PostgresRecord, workspace: str
) -> None:
    """In a stricter transaction, what is read after waiting is as old as its first look."""
    together, refused = threading.Barrier(8), list[int]()

    def write(writer: int) -> None:
        with psycopg.connect(url) as connection:
            connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            for n in range(3):
                if n == 0:
                    connection.execute("SELECT count(*) FROM base_record")
                    together.wait(30)
                while True:
                    try:
                        append(connection, workspace, "decision", f"writer {writer}", f"Decision {n}.", {})
                        connection.commit()
                        break
                    except psycopg.errors.SerializationFailure:
                        connection.rollback()
                        refused.append(writer)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(write, range(8)))
    assert refused
    assert (await record.latest(workspace) or START).seq == 24
    assert await check_all(record, workspace) is None


@pytest.mark.parametrize("ends", ["commit", "rollback"])
@pytest.mark.parametrize("entries_before", [0, 2])
@pytest.mark.asyncio
async def test_an_entry_waits_for_the_one_that_is_being_written(
    url: str, record: PostgresRecord, workspace: str, ends: str, entries_before: int
) -> None:
    await fill(record, workspace, entries_before)
    with psycopg.connect(url) as first, ThreadPoolExecutor(1) as pool:
        append(first, workspace, "decision", "first", "Yes.", {})

        def second() -> int:
            with psycopg.connect(url) as connection:
                return append(connection, workspace, "decision", "second", "Yes.", {}).seq

        waiting = pool.submit(second)
        wait_until_blocked(1)
        getattr(first, ends)()
        assert waiting.result(10) == entries_before + (2 if ends == "commit" else 1)
    assert await check_all(record, workspace) is None


@pytest.mark.asyncio
async def test_workspaces_do_not_wait_for_each_other(url: str, record: PostgresRecord, workspace: str) -> None:
    other = await new_workspace()
    with psycopg.connect(url) as first:
        append(first, workspace, "decision", "first", "Yes.", {})
        with psycopg.connect(url) as second:
            second.execute("SET lock_timeout = '2s'")
            append(second, other, "decision", "second", "Yes.", {})
    assert await check_all(record, workspace) is None
    assert await check_all(record, other) is None


# --- Changed behind the program's back

THIS = "WHERE workspace_id = %(workspace)s AND seq = %(seq)s"
COLUMNS = {
    "seq": "seq + 100",
    "at": "at + interval '1 microsecond'",
    "kind": "'stop'",
    "who": "'owner'",
    "says": "says || ' '",
    "detail": "'{\"n\": 99}'",
    "before_sha256": "repeat('f', 64)",
    "sha256": "repeat('f', 64)",
}


@pytest.mark.asyncio
async def test_a_change_of_any_column_of_any_entry_is_found(url: str, record: PostgresRecord, workspace: str) -> None:
    await fill(record, workspace, 4)
    for seq in range(1, 5):
        for column, value in COLUMNS.items():
            ((kept,),) = sql(
                url, f"SELECT {column}::text FROM base_record {THIS}", {"workspace": workspace, "seq": seq}
            )
            sql(url, f"UPDATE base_record SET {column} = {value} {THIS}", {"workspace": workspace, "seq": seq})
            assert await check_all(record, workspace) is not None, (seq, column)
            back = {"workspace": workspace, "seq": seq + 100 if column == "seq" else seq, "kept": kept}
            kind = {"seq": "bigint", "at": "timestamptz", "detail": "json"}.get(column, "text")
            sql(url, f"UPDATE base_record SET {column} = %(kept)s::{kind} {THIS}", back)
            assert await check_all(record, workspace) is None, (seq, column)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("at", "'infinity'"),
        ("at", "'-infinity'"),
        ("at", "'0044-03-15 BC'"),
        ("at", "'20000-01-01'"),
        ("detail", "('{\"n\": ' || repeat('9', 5000) || '}')::json"),
        ("detail", "(repeat('[', 5000) || repeat(']', 5000))::json"),
        ("detail", "'{\"n\": 99, \"n\": 1}'"),
        ("detail", "'{\"n\": 1.00000000000000000001}'"),
        ("detail", "'[]'"),
        ("detail", "'null'"),
    ],
)
@pytest.mark.asyncio
async def test_an_entry_that_cannot_be_read_as_written_is_named(
    url: str, record: PostgresRecord, workspace: str, column: str, value: str
) -> None:
    await fill(record, workspace, 3)
    sql(url, f"UPDATE base_record SET {column} = {value} {THIS}", {"workspace": workspace, "seq": 2})
    assert await check_all(record, workspace) == Broken(2, "changed", "Entry 2 was changed after it was written.")


@pytest.mark.parametrize("seq", [1, 2, 4])
@pytest.mark.asyncio
async def test_a_removed_entry_is_found_also_the_last_one(
    url: str, record: PostgresRecord, workspace: str, seq: int
) -> None:
    await fill(record, workspace, 4)
    sql(url, f"DELETE FROM base_record {THIS}", {"workspace": workspace, "seq": seq})
    assert await check_all(record, workspace) == Broken(seq, "missing", f"Entry {seq} is missing.")


@pytest.mark.asyncio
async def test_swapped_and_added_entries_are_found(url: str, record: PostgresRecord, workspace: str) -> None:
    await fill(record, workspace, 4)
    move = "UPDATE base_record SET seq = %s WHERE workspace_id = %s AND seq = %s"
    for to, now in ((9, 2), (2, 3), (3, 9)):
        sql(url, move, (to, workspace, now))
    broken = await check_all(record, workspace)
    assert broken is not None
    assert (broken.seq, broken.what) == (2, "changed")
    for to, now in ((9, 2), (2, 3), (3, 9)):
        sql(url, move, (to, workspace, now))
    assert await check_all(record, workspace) is None
    added = following(await record.latest(workspace) or START, workspace, NOW, "decision", "owner", "Yes to all.", {})
    assert added.sha256 == digest(added)
    sql(
        url,
        "INSERT INTO base_record (seq, workspace_id, at, kind, who, says, detail, before_sha256, sha256) "
        "VALUES (%s, %s, %s, %s, %s, %s, '{}', %s, %s)",
        (added.seq, workspace, added.at, added.kind, added.who, added.says, added.before_sha256, added.sha256),
    )
    assert await check_all(record, workspace) == Broken(
        5, "out_of_place", "Entry 5 was added behind the program's back."
    )


# --- The permissions' tables


@pytest_asyncio.fixture
async def goal(workspace: str) -> str:
    program = await CanonicalJobStore(DATABASE_URL).create_content_program(
        workspace_id=workspace, slug="loop", name="Loop", niche="Bees"
    )
    spec = GoalSpec(workspace_id=workspace, content_program_id=program.content_program_id, niche="Bees")
    return (await PostgresBaseStore(DATABASE_URL).create_goal(spec)).goal_id


def give(url: str, goal: str, **changes: Any) -> str:
    fields: dict[str, Any] = {
        "goal_id": goal,
        "gate": "publish",
        "most_micros": 0,
        "uses": 3,
        "until": NOW + timedelta(days=90),
        "places": ["youtube"],
        "goal_sha256": "a" * 64,
        "given_by": "owner",
        "given_at": NOW,
        **changes,
    }
    names = ", ".join(fields)
    values = ", ".join(f"%({name})s" for name in fields)
    ((id_,),) = sql(url, f"INSERT INTO base_permissions ({names}) VALUES ({values}) RETURNING id::text", fields)
    return str(id_)


@pytest.mark.parametrize(
    "changes",
    [
        {"gate": "evidence"},
        {"uses": 0},
        {"most_micros": -1},
        {"until": NOW},
        {"until": NOW + timedelta(days=90, seconds=1)},
        {"used": 4},
        {"used": -1},
        {"places": []},
        {"gate": "create"},
    ],
)
@pytest.mark.asyncio
async def test_the_database_keeps_no_permission_that_could_not_be_given(
    url: str, goal: str, changes: dict[str, Any]
) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        give(url, goal, **changes)
    give(url, goal)


@pytest.mark.asyncio
async def test_one_permission_at_a_time_stands_for_a_goal_and_gate(url: str, goal: str) -> None:
    first = give(url, goal)
    give(url, goal, gate="create", places=[])
    with pytest.raises(psycopg.errors.UniqueViolation):
        give(url, goal)
    sql(url, "UPDATE base_permissions SET taken_back_at = now() WHERE id = %s", (first,))
    give(url, goal)


def _use(url: str, permission: str, request: str, ready: Callable[[], object], now: datetime = NOW) -> bool:
    """One way to use these tables, as two programs would at the same moment."""
    with psycopg.connect(url) as connection:
        connection.execute("SELECT 1")
        ready()
        # First the lock, then what it guards: in one statement the limits would be read before the wait.
        connection.execute("SELECT 1 FROM base_permissions WHERE id = %s FOR UPDATE", (permission,))
        stands = connection.execute(
            "SELECT 1 FROM base_permissions WHERE id = %(id)s AND taken_back_at IS NULL "
            "AND given_at <= %(now)s + interval '5 minutes' AND until > %(now)s",
            {"id": permission, "now": now},
        ).fetchone()
        if stands is None:
            return False
        counted = connection.execute(
            "INSERT INTO base_permission_uses (permission_id, request_id) "
            "SELECT id, %s FROM base_permissions WHERE id = %s AND used < uses ON CONFLICT DO NOTHING RETURNING 1",
            (request, permission),
        ).fetchone()
        if counted is not None:
            connection.execute("UPDATE base_permissions SET used = used + 1 WHERE id = %s", (permission,))
            return True
        known = connection.execute(
            "SELECT 1 FROM base_permission_uses WHERE permission_id = %s AND request_id = %s", (permission, request)
        ).fetchone()
        return known is not None


@pytest.mark.asyncio
async def test_twenty_requests_at_once_use_it_only_as_often_as_allowed(url: str, goal: str) -> None:
    permission, together = give(url, goal), threading.Barrier(20)

    def ask(n: int) -> tuple[str, bool]:
        request = f"request {n % 10}"  # each comes twice at the same moment
        return request, _use(url, permission, request, lambda: together.wait(30))

    with ThreadPoolExecutor(20) as pool:
        said = list(pool.map(ask, range(20)))
    allowed = [request for request, yes in said if yes]
    assert len(set(allowed)) == 3
    assert len(allowed) == 6
    assert sql(url, "SELECT used FROM base_permissions WHERE id = %s", (permission,)) == [(3,)]


@pytest.mark.asyncio
async def test_what_was_taken_back_or_has_run_out_is_not_used(url: str, goal: str) -> None:
    permission = give(url, goal)
    assert _use(url, permission, "a", lambda: None)
    for now in (NOW + timedelta(days=90), NOW - timedelta(minutes=6)):
        assert not _use(url, permission, "a", lambda: None, now)
        assert not _use(url, permission, "b", lambda: None, now)
    sql(url, "UPDATE base_permissions SET taken_back_at = %s WHERE id = %s", (NOW, permission))
    assert not _use(url, permission, "a", lambda: None)
    assert sql(url, "SELECT used FROM base_permissions WHERE id = %s", (permission,)) == [(1,)]
