"""Comments and replies in PostgreSQL."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime

import psycopg
from psycopg.types.json import Jsonb

from salience.base import postgres as base
from salience.base.postgres import Conn, _Postgres, _uuid_or_none
from salience.base.store import NotFound
from salience.posting.contracts import Comment
from salience.posting.ledger import Row
from salience.posting.postgres import _COLUMNS, _row
from salience.posting.talk import ONE_AT_A_TIME, READ_FOR, STOPPED, Heard, Reply, ReplyState, Talked, talked_of
from salience.told import Refused

_HEARD = "h.id::text AS heard_id, h.post_id::text AS post_id, h.comment, h.seen_at, h.set_aside_by"
_REPLY = """
    r.id::text AS reply_id, r.heard_id::text AS heard_id, r.post_id::text AS post_id, r.text, r.written_by, r.state,
    r.made_at, r.yes_by, r.by_permission, r.reason, r.tries, r.next_try_at, r.sent_at, r.comment_id
"""
_CHANGED = ("state", "yes_by", "by_permission", "reason", "tries", "next_try_at", "sent_at", "comment_id")


def _utc(moment: datetime | None) -> datetime | None:
    # The database gives times in its session's zone, where adding hours goes wrong when the clocks change.
    return None if moment is None else moment.astimezone(UTC)


def _heard(found: base.Row) -> Heard:
    return Heard(**{**found, "comment": Comment.model_validate(found["comment"]), "seen_at": _utc(found["seen_at"])})


def _reply(found: base.Row) -> Reply:
    return Reply(**{**found, **{name: _utc(found[name]) for name in ("made_at", "next_try_at", "sent_at")}})


def _storable(comment: Comment) -> Comment:
    """Without the one character that the database cannot keep."""
    return comment.model_copy(
        update={"text": comment.text.replace("\0", ""), "author": comment.author.replace("\0", "")}
    )


class PostgresTalk(_Postgres):
    async def due_posts(self, places: Sequence[str], now: datetime) -> list[Row]:
        def work(connection: Conn) -> list[Row]:
            rows = connection.execute(
                f"""
                SELECT {_COLUMNS} FROM base_posts p LEFT JOIN base_comment_reads c ON c.post_id = p.id
                WHERE p.state = 'live' AND p.place_id = ANY(%(places)s) AND p.live_at > %(oldest)s
                  AND (c.next_at IS NULL OR c.next_at <= %(now)s)
                ORDER BY COALESCE(c.next_at, p.live_at), p.id
                """,
                {"places": list(places), "oldest": now - READ_FOR, "now": now},
            ).fetchall()
            return [_row(found) for found in rows]

        return await self._run(work)

    async def was_read(self, post_id: str, next_at: datetime, trouble: str | None) -> None:
        def work(connection: Conn) -> None:
            connection.execute(
                """
                INSERT INTO base_comment_reads (post_id, next_at, trouble) VALUES (%s, %s, %s)
                ON CONFLICT (post_id) DO UPDATE SET next_at = EXCLUDED.next_at, trouble = EXCLUDED.trouble
                """,
                (post_id, next_at, trouble),
            )

        await self._run(work)

    async def trouble(self) -> dict[str, str]:
        def work(connection: Conn) -> dict[str, str]:
            rows = connection.execute(
                """
                SELECT c.post_id::text AS post_id, c.trouble FROM base_comment_reads c JOIN base_posts p ON p.id = c.post_id
                WHERE c.trouble IS NOT NULL AND p.state = 'live'
                """
            ).fetchall()
            return {row["post_id"]: row["trouble"] for row in rows}

        return await self._run(work)

    async def keep(self, post_id: str, comments: Iterable[Comment], now: datetime) -> int:
        def work(connection: Conn) -> int:
            new = 0
            for comment in map(_storable, comments):
                row = connection.execute(
                    """
                    INSERT INTO base_comments (post_id, comment_id, comment, seen_at) VALUES (%s, %s, %s, %s)
                    ON CONFLICT (post_id, comment_id) DO UPDATE SET comment = EXCLUDED.comment
                    RETURNING (xmax = 0) AS is_new
                    """,
                    (post_id, comment.comment_id, Jsonb(comment.model_dump(mode="json")), now),
                ).fetchone()
                new += row is not None and row["is_new"] and not comment.is_ours
            return new

        return await self._run(work)

    async def talked(self, *, post_id: str | None = None, heard_id: str | None = None) -> list[Talked]:
        def work(connection: Conn) -> list[Talked]:
            of = post_id
            if heard_id is not None:
                one = connection.execute(
                    "SELECT post_id::text AS post_id FROM base_comments WHERE id = %s", (_uuid_or_none(heard_id),)
                ).fetchone()
                if one is None:
                    raise NotFound(heard_id)
                of = one["post_id"]
            only = "" if of is None else "WHERE {}.post_id = %(post)s"
            told = {"post": _uuid_or_none(of) if of is not None else None}
            heard = [_heard(row) for row in connection.execute(
                f"SELECT {_HEARD} FROM base_comments h {only.format('h')}", told
            ).fetchall()]
            replies = [_reply(row) for row in connection.execute(
                f"SELECT {_REPLY} FROM base_replies r {only.format('r')} ORDER BY r.made_at, r.id", told
            ).fetchall()]
            ids = list({one.post_id for one in heard})
            posts = [_row(row) for row in connection.execute(
                f"SELECT {_COLUMNS} FROM base_posts p WHERE p.id = ANY(%s)", (ids,)
            ).fetchall()]
            found = talked_of(heard, replies, {row.row_id: row for row in posts})
            return [one for one in found if heard_id in (None, one.heard.heard_id)]

        found = await self._run(work)
        if heard_id is not None and not found:
            raise NotFound(heard_id)  # it is one of our own
        return found

    async def set_aside(self, heard_id: str, who: str | None) -> None:
        def work(connection: Conn) -> None:
            done = connection.execute(
                "UPDATE base_comments SET set_aside_by = %s WHERE id = %s", (who, _uuid_or_none(heard_id))
            )
            if done.rowcount == 0:
                raise NotFound(heard_id)

        await self._run(work)

    async def write(self, reply: Reply) -> Reply:
        def work(connection: Conn) -> Reply:
            connection.execute(
                """
                INSERT INTO base_replies (id, heard_id, post_id, text, written_by, state, made_at, yes_by, by_permission,
                                          reason, tries, next_try_at, sent_at, comment_id)
                VALUES (%(reply_id)s, %(heard_id)s, %(post_id)s, %(text)s, %(written_by)s, %(state)s, %(made_at)s,
                        %(yes_by)s, %(by_permission)s, %(reason)s, %(tries)s, %(next_try_at)s, %(sent_at)s,
                        %(comment_id)s)
                """,
                reply.__dict__,
            )
            return reply

        try:
            return await self._run(work)
        except psycopg.errors.UniqueViolation:
            raise Refused(ONE_AT_A_TIME) from None

    @staticmethod
    def _load(connection: Conn, reply_id: str, lock: str = "") -> Reply:
        row = connection.execute(
            f"SELECT {_REPLY} FROM base_replies r WHERE r.id = %s {lock}", (_uuid_or_none(reply_id),)
        ).fetchone()
        if row is None:
            raise NotFound(reply_id)
        return _reply(row)

    async def get(self, reply_id: str) -> Reply:
        return await self._run(lambda connection: self._load(connection, reply_id))

    async def move(self, reply_id: str, states: tuple[ReplyState, ...], change: Callable[[Reply], Reply]) -> Reply | None:
        def work(connection: Conn) -> Reply | None:
            reply = self._load(connection, reply_id, "FOR UPDATE")
            if reply.state not in states:
                return None
            changed = change(reply)
            values = {name: getattr(changed, name) for name in _CHANGED}
            connection.execute(
                f"UPDATE base_replies SET {', '.join(f'{name} = %({name})s' for name in _CHANGED)} WHERE id = %(id)s",
                values | {"id": reply_id},
            )
            return changed

        try:
            return await self._run(work)
        except psycopg.errors.UniqueViolation:
            raise Refused(ONE_AT_A_TIME) from None

    async def in_state(self, state: ReplyState) -> list[Reply]:
        def work(connection: Conn) -> list[Reply]:
            rows = connection.execute(
                f"SELECT {_REPLY} FROM base_replies r WHERE r.state = %s ORDER BY r.made_at, r.id", (state,)
            ).fetchall()
            return [_reply(row) for row in rows]

        return await self._run(work)

    async def drop_unsent(self, workspace_id: str, goal_id: str | None = None, cycle_id: str | None = None) -> int:
        def work(connection: Conn) -> int:
            rows = connection.execute(
                """
                UPDATE base_replies r
                SET state = CASE r.state WHEN 'sending' THEN 'sending' ELSE 'dropped' END, reason = %(why)s,
                    next_try_at = NULL
                FROM base_posts p JOIN base_goals g ON g.id = p.goal_id
                WHERE p.id = r.post_id AND r.state IN ('proposed', 'approved', 'sending')
                  AND g.workspace_id = %(workspace)s
                  AND (%(goal)s::uuid IS NULL OR g.id = %(goal)s::uuid)
                  AND (%(cycle)s::uuid IS NULL OR p.cycle_id = %(cycle)s::uuid)
                RETURNING r.state
                """,
                {"why": STOPPED, "workspace": _uuid_or_none(workspace_id), "goal": goal_id, "cycle": cycle_id},
            ).fetchall()
            return sum(row["state"] == "sending" for row in rows)

        return await self._run(work)

    async def counts(self) -> dict[str, int]:
        def work(connection: Conn) -> dict[str, int]:
            # Counted by the database, since this is asked every few seconds.
            row = connection.execute(
                """
                SELECT
                    (SELECT count(*) FROM base_comments h
                     WHERE h.comment->>'is_ours' = 'false' AND h.set_aside_by IS NULL
                       AND NOT EXISTS (SELECT 1 FROM base_replies r
                                       WHERE r.heard_id = h.id AND r.state NOT IN ('refused', 'dropped'))
                       AND NOT EXISTS (SELECT 1 FROM base_comments o
                                       WHERE o.post_id = h.post_id AND o.comment->>'is_ours' = 'true'
                                         AND o.comment->>'answers' = h.comment_id)) AS new,
                    (SELECT count(*) FROM (SELECT DISTINCT ON (heard_id) state FROM base_replies
                                           ORDER BY heard_id, made_at DESC, id DESC) newest
                     WHERE newest.state IN ('proposed', 'unknown', 'refused')) AS waiting
                """
            ).fetchone()
            assert row is not None
            return {"new": row["new"], "waiting": row["waiting"]}

        return await self._run(work)
