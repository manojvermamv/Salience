"""The posting ledger in PostgreSQL."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, get_args

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from salience.base import postgres as base
from salience.base.contracts import TERMINAL_STATES, GoalSpec, read_spec
from salience.base.postgres import Conn, _lookup, _Postgres, _required, _uuid_or_none
from salience.base.postgres_append import note
from salience.base.record import Note
from salience.base.store import NotFound
from salience.posting.contracts import Post
from salience.posting.digests import post_digest
from salience.posting.ledger import (
    ACTIVE,
    AT_WORK,
    LENT_FOR,
    PUBLISHING,
    REPLACED,
    STOPPED,
    Allows,
    InTheWay,
    Leave,
    LoanLost,
    Notice,
    Purpose,
    Row,
    State,
    cancelled,
    first_look,
    in_utc,
    is_replaced,
    leave_to_send,
    new_key,
    newest_yes,
    not_begun,
    planned_anew,
)


def _sql_list(values: Collection[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


CONNECT_SECONDS = 10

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
        again TEXT,
        remark TEXT,
        told TEXT,
        planned_at TIMESTAMPTZ NOT NULL,
        send_at TIMESTAMPTZ,
        tries INTEGER NOT NULL DEFAULT 0 CHECK (tries >= 0),
        looks INTEGER NOT NULL DEFAULT 0 CHECK (looks >= 0),
        faults INTEGER NOT NULL DEFAULT 0 CHECK (faults >= 0),
        next_look_at TIMESTAMPTZ,
        loan BIGINT NOT NULL DEFAULT 0,
        taken_until TIMESTAMPTZ,
        under_way BOOLEAN NOT NULL DEFAULT false,
        key_since TIMESTAMPTZ,
        sent_at TIMESTAMPTZ,
        delivered_at TIMESTAMPTZ,
        not_yet_at TIMESTAMPTZ,
        live_at TIMESTAMPTZ,
        seq BIGINT GENERATED ALWAYS AS IDENTITY,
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
    p.id::text AS row_id, p.goal_id::text AS goal_id, p.cycle_id::text AS cycle_id, p.place_id, p.post_sha256, p.post,
    p.account, p.key, p.state, p.planned_at, p.handle, p.address, p.who_can_see, p.reason, p.again, p.remark, p.told,
    p.send_at, p.tries, p.looks, p.faults, p.next_look_at, p.loan, p.taken_until, p.under_way, p.key_since, p.sent_at,
    p.delivered_at, p.not_yet_at, p.live_at, p.notes
"""
# What a worker or a command may change. Notes go with their key, so a new key starts without any.
_CHANGED = (
    "account", "key", "state", "planned_at", "handle", "address", "who_can_see", "reason", "again", "remark", "told",
    "send_at", "tries", "looks", "faults", "next_look_at", "loan", "taken_until", "under_way", "key_since", "sent_at",
    "delivered_at", "not_yet_at", "live_at",
)
_CHANGES = (
    ", ".join(f"{name} = %({name})s" for name in _CHANGED)
    + ", notes = CASE WHEN p.key = %(key)s THEN p.notes ELSE '{}'::jsonb END"
)
_TIMES = (
    "planned_at", "send_at", "next_look_at", "taken_until", "key_since", "sent_at", "delivered_at", "not_yet_at",
    "live_at",
)
# Whether a cycle's posts may be sent, as `leave_to_send` says it for one cycle.
_OVER = "(g.stopped OR c.state = ANY(%(ended)s))"
_OPEN = "(NOT g.stopped AND c.stage = %(publishing)s AND c.state = ANY(%(at_work)s))"
_LEAVE = {"ended": sorted(TERMINAL_STATES), "publishing": PUBLISHING, "at_work": list(AT_WORK)}


def _row(found: base.Row) -> Row:
    # The database gives times in its session's zone, where adding hours goes wrong when the clocks change.
    times = {name: found[name].astimezone(UTC) if found[name] is not None else None for name in _TIMES}
    return Row(**{**found, **times, "post": Post.model_validate(found["post"])})


def _write(connection: Conn, row: Row) -> Row:
    """Write a row that this transaction has locked."""
    values: dict[str, Any] = {name: getattr(row, name) for name in ("row_id", *_CHANGED)}
    written = connection.execute(
        f"UPDATE base_posts p SET {_CHANGES} WHERE p.id = %(row_id)s RETURNING {_COLUMNS}",
        values,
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
    """The row as stored and locked, if nobody else had it since it was lent to the holder of `row`."""
    stored = _locked(connection, row.row_id)
    if stored.loan != row.loan or stored.taken_until is None:
        raise LoanLost
    return stored


def _leave(connection: Conn, goal_id: str, cycle_id: str, *, wait: bool = False) -> Leave:
    """With `wait`, a stop that is being written is waited for, and none can be written until this step is done."""
    lock = " FOR SHARE" if wait else ""
    # The goal, then its cycle, then the post: every step locks in this order, so none waits for another in a circle.
    goal = connection.execute(f"SELECT stopped FROM base_goals WHERE id = %s{lock}", (goal_id,)).fetchone()
    cycle = connection.execute(f"SELECT state, stage FROM base_cycles WHERE id = %s{lock}", (cycle_id,)).fetchone()
    if goal is None or cycle is None:
        return "over"
    return leave_to_send(goal["stopped"], cycle["state"], cycle["stage"])


# Whether what a video says may still be said, by its id, in the transaction that asks.
StandsIn = Callable[[Conn, GoalSpec, str], bool]


def _leave_for(connection: Conn, row: Row, allows: Allows | None, stands: StandsIn | None) -> Leave:
    """As `_leave` with `wait`, and whether the yes covers this post now and all that its video says may still be said. Whoever changes the goal's mode waits until
    this step is done, or was there first and is seen."""
    leave = _leave(connection, row.goal_id, row.cycle_id, wait=True)
    if leave != "open" or allows is None:
        return leave
    goal = _required(connection.execute("SELECT spec FROM base_goals WHERE id = %s", (row.goal_id,)).fetchone())
    cycle = _required(
        connection.execute(
            """
            SELECT data->>'publish_approval_id' AS approval_id, data->>'production_id' AS production_id
            FROM base_cycles WHERE id = %s
            """,
            (row.cycle_id,),
        ).fetchone()
    )
    approval = None
    if cycle["approval_id"]:
        approval = base.PostgresBaseStore._load_approval(connection, cycle["approval_id"])
    spec = read_spec(goal["spec"])
    if not allows(spec, approval, row):
        return "not_yet"
    is_unfit = stands is not None and cycle["production_id"] and not stands(connection, spec, cycle["production_id"])
    return "not_yet" if is_unfit else "open"


def _tell_the_record(connection: Conn, row: Row, who: str, kind: str = "public_outcome") -> None:
    """Write that a send begins, or what became of a post, into the record. The post is named by its id, since addresses
    lose their query there. It is the last thing in its step: others who write for this workspace wait from here on."""
    owner = connection.execute(
        "SELECT workspace_id::text AS workspace_id FROM base_goals WHERE id = %s", (row.goal_id,)
    ).fetchone()
    says = f"“{row.post.title}” for {row.place_id} is {row.state} now."
    if kind == "public_start":
        says = f"“{row.post.title}” is being sent to {row.place_id} as {row.account}."
    detail = {
        "post_id": row.row_id, "cycle_id": row.cycle_id, "place_id": row.place_id, "account": row.account,
        "state": row.state, "post_sha256": row.post_sha256, "video_sha256": row.post.video_sha256,
        "handle": row.handle,
    }
    note(connection, _required(owner)["workspace_id"], Note(kind, who, says, detail))


class PostgresLedger(_Postgres):
    """`clock` is only for tests. Without one, loans are timed by the database's clock, which all workers share."""

    def __init__(
        self,
        database_url: str,
        clock: Callable[[], datetime] | None = None,
        *,
        allows: Allows | None = None,
        stands: StandsIn | None = None,
    ) -> None:
        super().__init__(database_url)
        self._clock = clock
        self._allows = allows
        self._stands = stands

    def _connect(self) -> Conn:
        # A database that takes the call and says nothing would otherwise be waited for without end.
        connection: Conn = psycopg.connect(
            self._database_url, row_factory=dict_row, connect_timeout=CONNECT_SECONDS
        )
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

    def _held_in_time(self, connection: Conn, row: Row) -> Row:
        """As `_held_by`, for a loan whose time is not over either."""
        stored = _held_by(connection, row)
        if stored.taken_until is None or stored.taken_until <= self._now(connection):
            raise LoanLost
        return stored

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
            there = _row(existing) if existing is not None else None
            if there is None or is_replaced(there):
                in_the_way = connection.execute(
                    "SELECT 1 FROM base_posts WHERE place_id = %s AND video_sha256 = %s AND state = ANY(%s)",
                    (place_id, post.video_sha256, list(ACTIVE)),
                ).fetchone()
                if in_the_way is not None:
                    raise InTheWay
            connection.execute(
                """
                UPDATE base_posts
                SET state = 'cancelled', reason = %s, next_look_at = NULL, loan = loan + 1, taken_until = NULL
                WHERE cycle_id = %s AND place_id = %s AND state = 'planned' AND post_sha256 <> %s
                """,
                (REPLACED, cycle_id, place_id, digest),
            )
            if there is not None:
                row = planned_anew(there, now) if is_replaced(there) else there
                followed = newest_yes(row, account, send_at, now)
                return there if followed is there else _write(connection, followed)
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
                f"SELECT {_COLUMNS} FROM base_posts p WHERE p.cycle_id = %s ORDER BY p.seq", (cycle,)
            ).fetchall()
            return [_row(found) for found in rows]

        return await self._run(work)

    async def due(self, purpose: Purpose, now: datetime) -> list[str]:
        def work(connection: Conn) -> list[str]:
            come = "p.next_look_at <= %(now)s"
            to_send = f"({come} AND {_OPEN}) OR (p.state = 'planned' AND {_OVER})"
            to_look = f"{come} AND (p.state <> 'sending' OR NOT {_OPEN})"
            rows = connection.execute(
                f"""
                SELECT p.id::text AS id FROM base_posts p
                JOIN base_goals g ON g.id = p.goal_id
                JOIN base_cycles c ON c.id = p.cycle_id
                WHERE p.state = ANY(%(states)s) AND (p.taken_until IS NULL OR p.taken_until <= %(lent_at)s)
                  AND ({to_send if purpose == "send" else to_look})
                ORDER BY COALESCE(p.next_look_at, p.planned_at), p.id
                """,
                {**_LEAVE, "now": now, "lent_at": self._now(connection), "states": list(LENT_FOR[purpose])},
            ).fetchall()
            return [found["id"] for found in rows]

        return await self._run(work)

    async def stopped(self, goal_id: str, cycle_id: str) -> bool:
        goal, cycle = _uuid_or_none(goal_id), _uuid_or_none(cycle_id)
        if goal is None or cycle is None:
            return True
        return await self._run(lambda connection: _leave(connection, goal, cycle)) == "over"

    async def may_be_sent(self, row: Row) -> bool:
        return await self._run(lambda connection: _leave_for(connection, row, self._allows, self._stands)) == "open"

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
            leave = _leave(connection, owner["goal_id"], owner["cycle_id"], wait=True) if to == "send" else "open"
            row = _locked(connection, row_id)
            if to == "send" and row.state == "planned":
                # What was begun already may be looked for, whatever is allowed now. `start` asks before it is sent.
                leave = _leave_for(connection, row, self._allows, self._stands)
            now = self._now(connection)
            if row.state not in LENT_FOR[to] or (row.taken_until is not None and row.taken_until > now):
                return None
            if leave != "open":
                if leave == "over" and row.state == "planned":
                    _write(connection, replace(cancelled(row, STOPPED), taken_until=None))
                return None
            return _write(connection, replace(row, loan=row.loan + 1, taken_until=now + timedelta(seconds=seconds)))

        return await self._run(work)

    async def renew(self, row: Row, seconds: float) -> None:
        def work(connection: Conn) -> None:
            self._held_in_time(connection, row)
            connection.execute(
                "UPDATE base_posts SET taken_until = %s WHERE id = %s",
                (self._now(connection) + timedelta(seconds=seconds), row.row_id),
            )

        await self._run(work)

    async def start(self, row: Row, seconds: float) -> Row | None:
        def work(connection: Conn) -> Row | None:
            leave = _leave_for(connection, row, self._allows, self._stands)
            stored = self._held_in_time(connection, row)
            if leave != "open":
                left = _write(connection, replace(not_begun(stored, row, leave, self._now(connection)), taken_until=None))
                if left.state != stored.state:
                    _tell_the_record(connection, left, "posting")
                return None
            until = self._now(connection) + timedelta(seconds=seconds)
            try:
                begun = _write(connection, replace(row, state="sending", under_way=True, taken_until=until))
            except psycopg.errors.UniqueViolation:
                raise InTheWay from None
            _tell_the_record(connection, begun, "posting", "public_start")
            return begun

        return await self._run(work)

    async def may_go_on(self, row: Row) -> Leave:
        def work(connection: Conn) -> Leave:
            leave = _leave_for(connection, row, self._allows, self._stands)
            self._held_in_time(connection, row)
            return leave

        return await self._run(work)

    async def note(self, row: Row, name: str, value: str) -> None:
        def work(connection: Conn) -> None:
            self._held_in_time(connection, row)
            connection.execute(
                "UPDATE base_posts SET notes = notes || %s WHERE id = %s", (Jsonb({name: value}), row.row_id)
            )

        await self._run(work)

    async def save(self, row: Row, notice: Notice | None = None) -> Row:
        def work(connection: Conn) -> Row:
            stored = _held_by(connection, row)
            saved = _write(connection, replace(row, under_way=False, taken_until=None))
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
            if saved.state != stored.state:
                _tell_the_record(connection, saved, "posting")
            return saved

        return await self._run(work)

    async def change(
        self,
        row_id: str,
        states: tuple[State, ...],
        change: Callable[[Row], Row],
        *,
        only_version: bool = False,
    ) -> Row | None:
        def work(connection: Conn) -> Row | None:
            if only_version:
                # As in `plan`: whoever holds the cycle is the only one to plan or bring back a version.
                _lookup(
                    connection,
                    row_id,
                    """
                    SELECT 1 FROM base_cycles WHERE id = (SELECT cycle_id FROM base_posts WHERE id = %s)
                    FOR NO KEY UPDATE
                    """,
                    (row_id,),
                )
            row = _locked(connection, row_id)
            if row.state not in states:
                return None
            if only_version:
                other = connection.execute(
                    """
                    SELECT 1 FROM base_posts
                    WHERE cycle_id = %s AND place_id = %s AND id <> %s AND state = ANY(%s)
                    """,
                    (row.cycle_id, row.place_id, row_id, ["planned", *ACTIVE]),
                ).fetchone()
                if other is not None:
                    raise InTheWay
            changed = _write(connection, replace(change(row), under_way=False, loan=row.loan + 1, taken_until=None))
            if changed.state != row.state:
                _tell_the_record(connection, changed, "owner")
            return changed

        return await self._run(work)

    async def sent_since(self, place_id: str, since: datetime) -> list[datetime]:
        def work(connection: Conn) -> list[datetime]:
            rows = connection.execute(
                "SELECT sent_at FROM base_posts WHERE place_id = %s AND sent_at >= %s ORDER BY sent_at",
                (place_id, since),
            ).fetchall()
            return [found["sent_at"].astimezone(UTC) for found in rows]

        return await self._run(work)

    async def there_in(self, place_id: str) -> list[Row]:
        def work(connection: Conn) -> list[Row]:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM base_posts p WHERE p.place_id = %s AND p.state = ANY(%s)",
                (place_id, list(ACTIVE)),
            ).fetchall()
            return [_row(found) for found in rows]

        return await self._run(work)
