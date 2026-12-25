"""What a video could be about: a few words, whose they are, and what became of them."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import uuid4

from salience.base.postgres import Conn, Row, _Postgres, _required, _uuid_or_none, _utc
from salience.base.store import Conflict, NotFound, utcnow
from salience.told import Refused

IdeaState = Literal["open", "being_made", "used", "dropped"]
LONGEST_IDEA, LONGEST_NOTE = 160, 1000  # an idea is ordered as it is, and a video's subject has no more letters


@dataclass(frozen=True)
class Idea:
    idea_id: str
    text: str
    note: str
    heard_id: str | None  # the comment that it came from
    added_by: str
    added_at: datetime
    state: IdeaState = "open"
    cycle_id: str | None = None  # the video that was made of it


class Ideas(Protocol):
    async def add(self, text: str, *, note: str, heard_id: str | None, who: str) -> Idea: ...

    async def all(self, state: IdeaState | None = None) -> list[Idea]:
        """Newest first."""
        ...

    async def get(self, idea_id: str) -> Idea: ...

    async def claim(self, idea_id: str) -> Idea:
        """Say that a video of it is being ordered, in one step, so that no second one is. Raises Conflict when it is not
        open."""
        ...

    async def settle(self, idea_id: str, state: Literal["open", "used", "dropped"], cycle_id: str | None = None) -> Idea:
        """What came of it: a video, nothing, or with `open` that the order did not work. Raises Conflict when that is
        settled already."""
        ...


def as_written(text: str, note: str) -> tuple[str, str]:
    text, note = " ".join(text.split()), note.strip()
    if not text:
        raise Refused("Say the idea in a few words.")
    if len(text) > LONGEST_IDEA:
        raise Refused(f"Say it in {LONGEST_IDEA} letters at most. Yours has {len(text)}. More can be said in the note.")
    if len(note) > LONGEST_NOTE:
        raise Refused(f"The note can have {LONGEST_NOTE:,} letters at most.")
    return text, note


def _settled(idea: Idea) -> Conflict:
    says = {
        "being_made": "A video of this idea is being ordered. Look whether it is there; if not, drop the idea and add it anew.",
        "used": "A video was made of this idea already.",
        "dropped": "This idea was dropped.",
    }
    return Conflict(says.get(idea.state, "This idea is open."))


class InMemoryIdeas:
    def __init__(self, clock: Callable[[], datetime] = utcnow) -> None:
        self._clock = clock
        self._ideas: dict[str, Idea] = {}

    async def add(self, text: str, *, note: str, heard_id: str | None, who: str) -> Idea:
        text, note = as_written(text, note)
        idea = Idea(str(uuid4()), text, note, heard_id, who, self._clock())
        self._ideas[idea.idea_id] = idea
        return idea

    async def all(self, state: IdeaState | None = None) -> list[Idea]:
        return [idea for idea in reversed(self._ideas.values()) if state in (None, idea.state)]

    async def get(self, idea_id: str) -> Idea:
        if idea_id not in self._ideas:
            raise NotFound(idea_id)
        return self._ideas[idea_id]

    async def claim(self, idea_id: str) -> Idea:
        idea = await self.get(idea_id)
        if idea.state != "open":
            raise _settled(idea)
        self._ideas[idea_id] = replace(idea, state="being_made")
        return self._ideas[idea_id]

    async def settle(self, idea_id: str, state: Literal["open", "used", "dropped"], cycle_id: str | None = None) -> Idea:
        idea = await self.get(idea_id)
        if idea.state not in ("open", "being_made"):
            raise _settled(idea)
        self._ideas[idea_id] = replace(idea, state=state, cycle_id=cycle_id)
        return self._ideas[idea_id]


_COLUMNS = """
    id::text AS idea_id, text, note, heard_id::text AS heard_id, added_by, added_at, state, cycle_id::text AS cycle_id
"""


def _idea(row: Row) -> Idea:
    return Idea(**{**row, "added_at": _utc(row["added_at"])})


class PostgresIdeas(_Postgres):
    async def add(self, text: str, *, note: str, heard_id: str | None, who: str) -> Idea:
        text, note = as_written(text.replace("\0", ""), note.replace("\0", ""))

        def work(connection: Conn) -> Idea:
            row = connection.execute(
                f"INSERT INTO base_ideas (text, note, heard_id, added_by) VALUES (%s, %s, %s, %s) RETURNING {_COLUMNS}",
                (text, note, heard_id, who),
            ).fetchone()
            return _idea(_required(row))

        return await self._run(work)

    async def all(self, state: IdeaState | None = None) -> list[Idea]:
        def work(connection: Conn) -> list[Idea]:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM base_ideas WHERE %(state)s::text IS NULL OR state = %(state)s "
                "ORDER BY added_at DESC, id",
                {"state": state},
            ).fetchall()
            return [_idea(row) for row in rows]

        return await self._run(work)

    async def get(self, idea_id: str) -> Idea:
        def work(connection: Conn) -> Idea:
            row = connection.execute(
                f"SELECT {_COLUMNS} FROM base_ideas WHERE id = %s", (_uuid_or_none(idea_id),)
            ).fetchone()
            if row is None:
                raise NotFound(idea_id)
            return _idea(row)

        return await self._run(work)

    async def claim(self, idea_id: str) -> Idea:
        return await self._change(idea_id, "being_made", None, ("open",))

    async def settle(self, idea_id: str, state: Literal["open", "used", "dropped"], cycle_id: str | None = None) -> Idea:
        return await self._change(idea_id, state, cycle_id, ("open", "being_made"))

    async def _change(self, idea_id: str, state: IdeaState, cycle_id: str | None, before: tuple[IdeaState, ...]) -> Idea:
        def work(connection: Conn) -> Row | None:
            return connection.execute(
                f"UPDATE base_ideas SET state = %s, cycle_id = %s WHERE id = %s AND state = ANY(%s) RETURNING {_COLUMNS}",
                (state, cycle_id, _uuid_or_none(idea_id), list(before)),
            ).fetchone()

        row = await self._run(work)
        if row is None:
            raise _settled(await self.get(idea_id))
        return _idea(row)
