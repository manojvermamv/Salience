"""What a video or a text could be about: a few words, whose they are, and what became of them.

An idea with a goal belongs to that channel, which takes it up by itself."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import uuid4

from salience.shared.clock import utcnow
from salience.shared.postgres import Conn, Postgres, Row, required, utc, uuid_or_none
from salience.told import Conflict, NotFound, Refused

IdeaState = Literal["open", "being_made", "used", "dropped", "past"]  # `past`: news that nobody took up in time
Source = Literal["person", "news", "question"]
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
    goal_id: str | None = None  # the channel that it is for
    source: Source = "person"  # a person or an agent added it, or a channel found it in the news or in a question
    seen: int = 1  # how many publishers write about it, or people asked it


class Ideas(Protocol):
    async def add(
        self, text: str, *, note: str, heard_id: str | None, who: str, goal_id: str | None = None,
        source: Source = "person", seen: int = 1,
    ) -> Idea: ...

    async def all(
        self, state: IdeaState | None = None, *, goal_id: str | None = None, source: Source | None = None, most: int = 1000
    ) -> list[Idea]:
        """Newest first, of all or of one channel."""
        ...

    async def seen_by(self, idea_id: str, seen: int) -> None:
        """It was found again, from this many by now."""
        ...

    async def let_go(self, goal_id: str, before: datetime, sources: Sequence[Source] = ("news",)) -> None:
        """Set aside a channel's open ideas from these sources that were added before this moment."""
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
        "used": "This idea was taken up already.",
        "dropped": "This idea was dropped.",
        "past": "This was set aside, since it is old. Add it anew to have it made.",
    }
    return Conflict(says.get(idea.state, "This idea is open."))


class InMemoryIdeas:
    def __init__(self, clock: Callable[[], datetime] = utcnow) -> None:
        self._clock = clock
        self._ideas: dict[str, Idea] = {}

    async def add(
        self, text: str, *, note: str, heard_id: str | None, who: str, goal_id: str | None = None,
        source: Source = "person", seen: int = 1,
    ) -> Idea:
        text, note = as_written(text, note)
        idea = Idea(
            str(uuid4()), text, note, heard_id, who, self._clock(), goal_id=goal_id, source=source, seen=seen
        )
        self._ideas[idea.idea_id] = idea
        return idea

    async def all(
        self, state: IdeaState | None = None, *, goal_id: str | None = None, source: Source | None = None, most: int = 1000
    ) -> list[Idea]:
        found = [
            idea
            for idea in reversed(self._ideas.values())
            if state in (None, idea.state) and goal_id in (None, idea.goal_id) and source in (None, idea.source)
        ]
        return found[:most]

    async def seen_by(self, idea_id: str, seen: int) -> None:
        idea = await self.get(idea_id)
        self._ideas[idea_id] = replace(idea, seen=max(seen, idea.seen))

    async def let_go(self, goal_id: str, before: datetime, sources: Sequence[Source] = ("news",)) -> None:
        for idea in await self.all("open", goal_id=goal_id):
            if idea.source in sources and idea.added_at < before:
                self._ideas[idea.idea_id] = replace(idea, state="past")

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
    id::text AS idea_id, text, note, heard_id::text AS heard_id, added_by, added_at, state, cycle_id::text AS cycle_id,
    goal_id::text AS goal_id, source, seen
"""


def _idea(row: Row) -> Idea:
    return Idea(**{**row, "added_at": utc(row["added_at"])})


class PostgresIdeas(Postgres):
    async def add(
        self, text: str, *, note: str, heard_id: str | None, who: str, goal_id: str | None = None,
        source: Source = "person", seen: int = 1,
    ) -> Idea:
        text, note = as_written(text.replace("\0", ""), note.replace("\0", ""))

        def work(connection: Conn) -> Idea:
            row = connection.execute(
                "INSERT INTO base_ideas (text, note, heard_id, added_by, goal_id, source, seen) "
                f"VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING {_COLUMNS}",
                (text, note, heard_id, who, goal_id, source, seen),
            ).fetchone()
            return _idea(required(row))

        return await self._run(work)

    async def all(
        self, state: IdeaState | None = None, *, goal_id: str | None = None, source: Source | None = None, most: int = 1000
    ) -> list[Idea]:
        def work(connection: Conn) -> list[Idea]:
            rows = connection.execute(
                f"""
                SELECT {_COLUMNS} FROM base_ideas
                WHERE (%(state)s::text IS NULL OR state = %(state)s) AND (%(goal)s::uuid IS NULL OR goal_id = %(goal)s)
                  AND (%(source)s::text IS NULL OR source = %(source)s)
                ORDER BY added_at DESC, id LIMIT %(most)s
                """,
                {"state": state, "goal": goal_id, "source": source, "most": most},
            ).fetchall()
            return [_idea(row) for row in rows]

        return await self._run(work)

    async def seen_by(self, idea_id: str, seen: int) -> None:
        def work(connection: Conn) -> None:
            connection.execute("UPDATE base_ideas SET seen = greatest(seen, %s) WHERE id = %s", (seen, idea_id))

        await self._run(work)

    async def let_go(self, goal_id: str, before: datetime, sources: Sequence[Source] = ("news",)) -> None:
        def work(connection: Conn) -> None:
            connection.execute(
                """
                UPDATE base_ideas SET state = 'past'
                WHERE goal_id = %s AND source = ANY(%s) AND state = 'open' AND added_at < %s
                """,
                (goal_id, list(sources), before),
            )

        await self._run(work)

    async def get(self, idea_id: str) -> Idea:
        def work(connection: Conn) -> Idea:
            row = connection.execute(
                f"SELECT {_COLUMNS} FROM base_ideas WHERE id = %s", (uuid_or_none(idea_id),)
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
                (state, cycle_id, uuid_or_none(idea_id), list(before)),
            ).fetchone()

        row = await self._run(work)
        if row is None:
            raise _settled(await self.get(idea_id))
        return _idea(row)
