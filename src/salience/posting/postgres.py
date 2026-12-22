"""The posting ledger in PostgreSQL."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, get_args

import psycopg
from psycopg.types.json import Jsonb

from salience.base import postgres as base
from salience.base.postgres import Conn, _lookup, _Postgres, _required, _uuid_or_none
from salience.base.store import NotFound
from salience.posting.contracts import Post
from salience.posting.ledger import (
    ACTIVE,
    LENT_FOR,
    REPLACED,
    STOPPED,
    InTheWay,
    LoanLost,
    Notice,
    Purpose,
    Row,
    State,
    cancelled,
    first_look,
    in_utc,
    new_key,
    newest_yes,
    post_digest,
)


def _sql_list(values: Collection[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


TABLES: tuple[str, ...] = (
    f"""
    CREATE TABLE base_posts (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        goal_id UUID NOT NULL REFERENCES base_goals(id) ON DELETE RESTRICT,
        cycle_id UUID NOT NULL REFERENCES base_cycles(id) ON DELETE RESTRICT,
        place_id TEXT NOT NULL,
        account TEXT NOT NULL,
        post_sha256 TEXT NOT NULL,
        video_sha256 TEXT NOT NULL,
        key TEXT NOT NULL UNIQUE,
        post JSONB NOT NULL,
        state TEXT NOT NULL CHECK (state IN ({_sql_list(get_args(State))})),
        handle TEXT,
        address TEXT,
        who_can_see TEXT,
        reason TEXT,
        planned_at TIMESTAMPTZ NOT NULL,
        send_at TIMESTAMPTZ,
        tries INTEGER NOT NULL DEFAULT 0 CHECK (tries >= 0),
        looks INTEGER NOT NULL DEFAULT 0 CHECK (looks >= 0),
        next_look_at TIMESTAMPTZ,
        taken_until TIMESTAMPTZ,
        sent_at TIMESTAMPTZ,
        delivered_at TIMESTAMPTZ,
        live_at TIMESTAMPTZ,
        notes JSONB NOT NULL DEFAULT '{{}}'::jsonb,
        CONSTRAINT uq_base_posts_post UNIQUE (cycle_id, place_id, post_sha256)
    )
    """,
    # The promise of one post for each video and place, kept by the database itself.
    f"""
    CREATE UNIQUE INDEX uq_base_posts_active ON base_posts (place_id, video_sha256)
    WHERE state IN ({_sql_list(ACTIVE)})
    """,
    "CREATE INDEX ix_base_posts_due ON base_posts (next_look_at) WHERE next_look_at IS NOT NULL",
    "CREATE INDEX ix_base_posts_sent ON base_posts (place_id, sent_at)",
)

_COLUMNS = """
    p.id::text AS row_id, p.goal_id::text AS goal_id, p.cycle_id::text AS cycle_id, p.place_id, p.account,
    p.post_sha256, p.key, p.post, p.state, p.handle, p.address, p.who_can_see, p.reason, p.planned_at, p.send_at,
    p.tries, p.looks, p.next_look_at, p.taken_until, p.sent_at, p.delivered_at, p.live_at, p.notes
"""
# What a worker or a command may change. Notes go with their key, so a new key starts without any.
_CHANGES = """
    planned_at = %(planned_at)s, account = %(account)s, state = %(state)s, handle = %(handle)s, address = %(address)s,
    who_can_see = %(who_can_see)s, reason = %(reason)s, send_at = %(send_at)s, tries = %(tries)s, looks = %(looks)s,
    next_look_at = %(next_look_at)s, taken_until = %(taken_until)s, sent_at = %(sent_at)s,
    delivered_at = %(delivered_at)s, live_at = %(live_at)s, key = %(key)s,
    notes = CASE WHEN p.key = %(key)s THEN p.notes ELSE '{}'::jsonb END
"""
_TIMES = ("planned_at", "send_at", "next_look_at", "taken_until", "sent_at", "delivered_at", "live_at")


def _row(found: base.Row) -> Row:
    # The database gives times in its session's zone, where adding hours goes wrong when the clocks change.
    times = {name: found[name].astimezone(UTC) if found[name] is not None else None for name in _TIMES}
    return Row(**{**found, **times, "post": Post.model_validate(found["post"])})


def _write(connection: Conn, row: Row) -> Row:
    """Write a row that this transaction has locked."""
    values: dict[str, Any] = {name: getattr(row, name) for name in Row.__dataclass_fields__ if name != "post"}
    written = connection.execute(
        f"UPDATE base_posts p SET {_CHANGES} WHERE p.id = %(row_id)s RETURNING {_COLUMNS}",
        {**values, "notes": None},
    ).fetchone()
    return _row(_required(written))


def _locked(connection: Conn, row_id: str) -> Row:
    found = _lookup(
        connection, row_id, f"SELECT {_COLUMNS} FROM base_posts p WHERE p.id = %s FOR UPDATE", (row_id,)
    ).fetchone()
    if found is None:
        raise NotFound(row_id)
    return _row(found)


def _held_by(connection: Conn, row: Row) -> Row:
    """The row as stored and locked, if `row` still shows a loan that is in force."""
    stored = _locked(connection, row.row_id)
    if row.taken_until is None or stored.taken_until != row.taken_until:
        raise LoanLost
    return stored


def _stopped(connection: Conn, goal_id: str, cycle_id: str, *, wait: bool = False) -> bool:
    """With `wait`, a stop that is being written is waited for, and none can be written until this step is done."""
    lock = " FOR SHARE" if wait else ""
    # The goal, then its cycle, then the post: every step locks in this order, so none waits for another in a circle.
    goal = connection.execute(f"SELECT stopped FROM base_goals WHERE id = %s{lock}", (goal_id,)).fetchone()
    cycle = connection.execute(f"SELECT state FROM base_cycles WHERE id = %s{lock}", (cycle_id,)).fetchone()
    return goal is None or cycle is None or goal["stopped"] or cycle["state"] == "stopped"


class PostgresLedger(_Postgres):
    """`clock` is only for tests. Without one, loans are timed by the database's clock, which all workers share."""

    def __init__(self, database_url: str, clock: Callable[[], datetime] | None = None) -> None:
        super().__init__(database_url)
        self._clock = clock

    def _connect(self) -> Conn:
        connection = super()._connect()
        # Every step here locks first and then reads what the lock protects. That is only right under READ COMMITTED:
        # at a stricter level, what is read after waiting for a lock is as old as the start of the wait, and a stop or
        # a loan written meanwhile would be missed. So the level is set here and not left to the database's default.
        connection.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
        return connection

    def _now(self, connection: Conn) -> datetime:
        if self._clock is not None:
            return self._clock()
        now: datetime = _required(connection.execute("SELECT clock_timestamp() AS now").fetchone())["now"]
        return now.astimezone(UTC)

    async def plan(
        self,
        *,
        goal_id: str,
        cycle_id: str,
        place_id: str,
        account: str,
        post: Post,
        send_at: datetime | None = None,
    ) -> Row:
        send_at = in_utc(send_at)
        digest = await asyncio.to_thread(post_digest, post)

        def work(connection: Conn) -> Row:
            # Holding the cycle makes calls for one cycle follow each other, so two versions planned together do not
            # miss one another.
            cycle = _lookup(
                connection,
                cycle_id,
                "SELECT 1 FROM base_cycles WHERE id = %s AND goal_id = %s FOR NO KEY UPDATE",
                (cycle_id, goal_id),
            ).fetchone()
            if cycle is None:
                raise NotFound(cycle_id)
            now = self._now(connection)
            existing = connection.execute(
                f"""
                SELECT {_COLUMNS} FROM base_posts p
                WHERE p.cycle_id = %s AND p.place_id = %s AND p.post_sha256 = %s FOR UPDATE
                """,
                (cycle_id, place_id, digest),
            ).fetchone()
            if existing is not None:
                row = _row(existing)
                followed = newest_yes(row, account, send_at, now)
                return row if followed is row else _write(connection, followed)
            in_the_way = connection.execute(
                "SELECT 1 FROM base_posts WHERE place_id = %s AND video_sha256 = %s AND state = ANY(%s)",
                (place_id, post.video_sha256, list(ACTIVE)),
            ).fetchone()
            if in_the_way is not None:
                raise InTheWay
            connection.execute(
                """
                UPDATE base_posts SET state = 'cancelled', reason = %s, next_look_at = NULL, taken_until = NULL
                WHERE cycle_id = %s AND place_id = %s AND state = 'planned'
                """,
                (REPLACED, cycle_id, place_id),
            )
            made = connection.execute(
                f"""
                INSERT INTO base_posts AS p (goal_id, cycle_id, place_id, account, post_sha256, video_sha256, key,
                                             post, state, planned_at, send_at, next_look_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'planned', %s, %s, %s)
                RETURNING {_COLUMNS}
                """,
                (
                    goal_id,
                    cycle_id,
                    place_id,
                    account,
                    digest,
                    post.video_sha256,
                    new_key(),
                    Jsonb(post.model_dump(mode="json")),
                    now,
                    send_at,
                    first_look(now, send_at),
                ),
            ).fetchone()
            return _row(_required(made))

        return await self._run(work)

    async def get(self, row_id: str) -> Row:
        def work(connection: Conn) -> Row:
            found = _lookup(
                connection, row_id, f"SELECT {_COLUMNS} FROM base_posts p WHERE p.id = %s", (row_id,)
            ).fetchone()
            if found is None:
                raise NotFound(row_id)
            return _row(found)

        return await self._run(work)

    async def of_cycle(self, cycle_id: str) -> list[Row]:
        cycle = _uuid_or_none(cycle_id)

        def work(connection: Conn) -> list[Row]:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM base_posts p WHERE p.cycle_id = %s ORDER BY p.planned_at, p.id", (cycle,)
            ).fetchall()
            return [_row(found) for found in rows]

        return await self._run(work)

    async def due(self, purpose: Purpose, now: datetime) -> list[str]:
        def work(connection: Conn) -> list[str]:
            rows = connection.execute(
                """
                SELECT p.id::text AS id FROM base_posts p
                JOIN base_goals g ON g.id = p.goal_id
                JOIN base_cycles c ON c.id = p.cycle_id
                WHERE p.next_look_at <= %(now)s
                  AND (p.taken_until IS NULL OR p.taken_until <= %(lent_at)s)
                  AND p.state = ANY(%(states)s)
                  AND (p.state <> 'sending' OR (g.stopped OR c.state = 'stopped') = %(to_look)s)
                ORDER BY p.next_look_at, p.id
                """,
                {
                    "now": now,
                    "lent_at": self._now(connection),
                    "states": list(LENT_FOR[purpose]),
                    "to_look": purpose == "look",
                },
            ).fetchall()
            return [found["id"] for found in rows]

        return await self._run(work)

    async def stopped(self, goal_id: str, cycle_id: str) -> bool:
        goal, cycle = _uuid_or_none(goal_id), _uuid_or_none(cycle_id)
        if goal is None or cycle is None:
            return True
        return await self._run(lambda connection: _stopped(connection, goal, cycle))

    async def take(self, row_id: str, seconds: float, *, to: Purpose = "send") -> Row | None:
        def work(connection: Conn) -> Row | None:
            owner = _lookup(
                connection,
                row_id,
                "SELECT goal_id::text AS goal_id, cycle_id::text AS cycle_id FROM base_posts WHERE id = %s",
                (row_id,),
            ).fetchone()
            if owner is None:
                raise NotFound(row_id)
            stopped = to == "send" and _stopped(connection, owner["goal_id"], owner["cycle_id"], wait=True)
            row = _locked(connection, row_id)
            now = self._now(connection)
            if row.state not in LENT_FOR[to] or (row.taken_until is not None and row.taken_until > now):
                return None
            if stopped:
                if row.state == "planned":
                    _write(connection, replace(cancelled(row, STOPPED), taken_until=None))
                return None
            return _write(connection, replace(row, taken_until=now + timedelta(seconds=seconds)))

        return await self._run(work)

    async def start(self, row: Row, seconds: float) -> Row | None:
        def work(connection: Conn) -> Row | None:
            stopped = _stopped(connection, row.goal_id, row.cycle_id, wait=True)
            stored = _held_by(connection, row)
            if stopped:
                # `row` says what is known now: after a look that found nothing there it is only planned again.
                after = cancelled(stored, STOPPED) if row.state == "planned" else stored
                _write(connection, replace(after, taken_until=None))
                return None
            until = self._now(connection) + timedelta(seconds=seconds)
            try:
                return _write(connection, replace(row, state="sending", taken_until=until))
            except psycopg.errors.UniqueViolation:
                raise InTheWay from None

        return await self._run(work)

    async def note(self, row: Row, name: str, value: str) -> None:
        def work(connection: Conn) -> None:
            _held_by(connection, row)
            connection.execute(
                "UPDATE base_posts SET notes = notes || %s WHERE id = %s", (Jsonb({name: value}), row.row_id)
            )

        await self._run(work)

    async def save(self, row: Row, notice: Notice | None = None) -> Row:
        def work(connection: Conn) -> Row:
            _held_by(connection, row)
            saved = _write(connection, replace(row, taken_until=None))
            if notice is not None:
                connection.execute(
                    """
                    INSERT INTO base_notifications (workspace_id, cycle_id, kind, summary, detail)
                    SELECT workspace_id, %s, %s, %s, %s FROM base_goals WHERE id = %s
                    """,
                    (
                        row.cycle_id,
                        notice.kind,
                        notice.sentence,
                        Jsonb({"post": row.row_id, "addresses": list(notice.addresses)}),
                        row.goal_id,
                    ),
                )
            return saved

        return await self._run(work)

    async def change(self, row_id: str, states: tuple[State, ...], change: Callable[[Row], Row]) -> Row | None:
        def work(connection: Conn) -> Row | None:
            row = _locked(connection, row_id)
            if row.state not in states:
                return None
            return _write(connection, replace(change(row), taken_until=None))

        return await self._run(work)

    async def sent_since(self, place_id: str, since: datetime) -> list[datetime]:
        def work(connection: Conn) -> list[datetime]:
            rows = connection.execute(
                "SELECT sent_at FROM base_posts WHERE place_id = %s AND sent_at >= %s ORDER BY sent_at",
                (place_id, since),
            ).fetchall()
            return [found["sent_at"].astimezone(UTC) for found in rows]

        return await self._run(work)
