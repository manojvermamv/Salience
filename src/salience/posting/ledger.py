"""The record of every video in every place: one row each, what was sent and what came back.

A row is lent to one worker at a time, for a limited time. The loan's end is also its proof: whoever writes with an
older one is refused, so a worker that was away for too long cannot overwrite what another has found out since.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol
from uuid import uuid4

from salience.base.store import BaseStore, NotFound, utcnow
from salience.posting.contracts import Post, WhoCanSee

State = Literal[
    "planned", "sending", "delivered", "live", "refused", "unknown", "removing", "removed", "cancelled"
]
# The video may be there, or be about to be. For each video and place, one row at most is in one of these.
ACTIVE: tuple[State, ...] = ("sending", "delivered", "live", "unknown", "removing")
Purpose = Literal["send", "look"]
# `live` has no time of its own to be looked at, but a look may be asked for.
LENT_FOR: dict[Purpose, tuple[State, ...]] = {"send": ("planned", "sending"), "look": ACTIVE}
CHECK_BEFORE = timedelta(hours=1)  # before a planned time
LATEST = timedelta(hours=2)  # after a planned time; later, a post is held and not sent

STOPPED = "This was stopped, so the video was not sent."
REPLACED = "A newer version took its place."


@dataclass(frozen=True)
class Row:
    row_id: str
    goal_id: str
    cycle_id: str
    place_id: str
    account: str  # the one the yes was for
    post_sha256: str
    key: str = field(repr=False)
    post: Post
    state: State
    planned_at: datetime
    handle: str | None = None
    address: str | None = None
    who_can_see: WhoCanSee | None = None  # as the place has it; what was asked for is in `post`
    reason: str | None = None  # a sentence for the owner
    send_at: datetime | None = None  # None: at once
    # A send that is cut off and goes on is still the same try.
    tries: int = 0
    # Looks in a row that changed nothing; the wait before the next one grows with it.
    looks: int = 0
    # When something is next to be done, whatever the state. None: nothing, until somebody asks.
    next_look_at: datetime | None = None
    taken_until: datetime | None = None
    sent_at: datetime | None = None  # the start of the newest try
    delivered_at: datetime | None = None
    live_at: datetime | None = None
    notes: Mapping[str, str] = field(default_factory=dict[str, str], repr=False)

    @property
    def held(self) -> bool:
        """Not sent, and not going to be unless it is given a new time."""
        return self.state == "planned" and self.next_look_at is None


@dataclass(frozen=True)
class Notice:
    """Something the owner is told, once."""

    kind: str
    sentence: str
    addresses: tuple[str, ...] = ()


class LoanLost(RuntimeError):
    """The row is no longer lent to this worker. What it found out is dropped; the next one finds out again."""


class InTheWay(RuntimeError):
    """The same video may already be in that place. `str()` is a sentence for a person."""

    def __init__(self) -> None:
        super().__init__("This video is already in this place, or on its way there, so it is not put there again.")


class Ledger(Protocol):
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
        """The row for this cycle, place and exact post, made on the first call.

        While it is only planned it takes the time and account of the newest call, and replaces what the cycle had
        planned for this place before. Raises InTheWay when another row's video may be in that place already.
        """
        ...

    async def get(self, row_id: str) -> Row: ...

    async def of_cycle(self, cycle_id: str) -> list[Row]:
        """The cycle's rows, oldest first."""
        ...

    async def due(self, purpose: Purpose, now: datetime) -> list[str]:
        """Rows that nobody has and whose time has come, longest waiting first.

        A cut-off send is due to be sent, which starts with a look; when its goal was stopped, only to be looked at.
        """
        ...

    async def stopped(self, goal_id: str, cycle_id: str) -> bool:
        """Whether the goal or the cycle was stopped, or is not there any more."""
        ...

    async def take(self, row_id: str, seconds: float, *, to: Purpose = "send") -> Row | None:
        """Lend the row to the caller, or None when another has it or there is nothing to do.

        To send, a stop is checked in the same step: it gives None, and what was only planned is cancelled. To look or
        to take down, a stop does not matter.
        """
        ...

    async def start(self, row: Row, seconds: float) -> Row | None:
        """Put on record that the row is now being sent, and lend it anew for `seconds`.

        The last step before the place is asked to send. It checks the stop again: None means that nothing may be
        sent, and the loan is over. Raises InTheWay when another row of the same video got there first.
        """
        ...

    async def note(self, row: Row, name: str, value: str) -> None:
        """Keep a place's note, safe as soon as this returns."""
        ...

    async def save(self, row: Row, notice: Notice | None = None) -> Row:
        """Write what the holder found out, tell the owner in the same step, and give the row back.

        Notes are not taken from `row`: they belong to its key, stay as `note` wrote them and go when the key changes.
        """
        ...

    async def change(self, row_id: str, states: tuple[State, ...], change: Callable[[Row], Row]) -> Row | None:
        """Carry out somebody's command, whoever has the row, if it is in one of `states`; else None.

        A loan ends with it, so what a worker was about to write about the row as it was is dropped.
        """
        ...

    async def sent_since(self, place_id: str, since: datetime) -> list[datetime]:
        """When posts were sent to a place, oldest first."""
        ...


def new_key() -> str:
    return uuid4().hex


def post_digest(post: Post) -> str:
    """What makes two posts the same: every word and the content of every file, wherever the files are kept."""
    content = post.model_dump(mode="json", exclude={"video", "captions", "picture"})
    content["captions"] = file_digest(post.captions, "captions")
    content["picture"] = file_digest(post.picture, "picture")
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def file_digest(path: Path | None, what: str) -> str | None:
    if path is None:
        return None
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError:
        raise ValueError(f"The {what} file is missing or cannot be read.") from None


def first_look(now: datetime, send_at: datetime | None) -> datetime:
    """When a planned row is first dealt with: an hour before its time, to check it while there is time to act."""
    return now if send_at is None else max(now, send_at - CHECK_BEFORE)


def in_utc(moment: datetime | None) -> datetime | None:
    """The same moment in UTC, because hours added in a local time are wrong on days when the clocks change."""
    if moment is None:
        return None
    if moment.utcoffset() is None:
        raise ValueError("A planned time needs a time zone.")
    return moment.astimezone(UTC)


def newest_yes(row: Row, account: str, send_at: datetime | None, now: datetime) -> Row:
    """An existing row after the same post was planned again: unsent, it follows a new time or account.

    A time that is long over is not a new one. It comes from a step that runs again, perhaps after the owner has said
    that an unknown post is to be sent anew, at once.
    """
    if send_at is not None and send_at + LATEST < now:
        send_at = row.send_at
    if row.state != "planned" or (row.account, row.send_at) == (account, send_at):
        return row
    return replace(
        row,
        account=account,
        send_at=send_at,
        next_look_at=first_look(now, send_at),
        reason=None,
        looks=0,
        taken_until=None,
    )


def cancelled(row: Row, reason: str) -> Row:
    return replace(row, state="cancelled", reason=reason, next_look_at=None)


class InMemoryLedger:
    """The ledger in memory, over an in-memory base store that knows the goals and cycles.

    No step gives way to another between reading a row and writing it, so concurrent callers cannot both succeed.
    """

    def __init__(self, store: BaseStore, clock: Callable[[], datetime] = utcnow) -> None:
        self._store = store
        self._clock = clock
        self._rows: dict[str, Row] = {}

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
        digest = post_digest(post)
        if (await self._store.get_cycle(cycle_id)).goal_id != goal_id:
            raise NotFound(cycle_id)
        now = self._clock()
        planned_before: list[Row] = []
        for row in self._rows.values():
            if (row.cycle_id, row.place_id) == (cycle_id, place_id):
                if row.post_sha256 == digest:
                    return self._put(newest_yes(row, account, send_at, now))
                if row.state == "planned":
                    planned_before.append(row)
        if self._in_the_way(place_id, post.video_sha256):
            raise InTheWay
        for row in planned_before:
            self._put(replace(cancelled(row, REPLACED), taken_until=None))
        return self._put(
            Row(
                row_id=str(uuid4()),
                goal_id=goal_id,
                cycle_id=cycle_id,
                place_id=place_id,
                account=account,
                post_sha256=digest,
                key=new_key(),
                post=post,
                state="planned",
                planned_at=now,
                send_at=send_at,
                next_look_at=first_look(now, send_at),
            )
        )

    def _in_the_way(self, place_id: str, video_sha256: str) -> bool:
        return any(
            row.state in ACTIVE and row.place_id == place_id and row.post.video_sha256 == video_sha256
            for row in self._rows.values()
        )

    def _put(self, row: Row) -> Row:
        self._rows[row.row_id] = row
        return row

    async def get(self, row_id: str) -> Row:
        try:
            return self._rows[row_id]
        except KeyError:
            raise NotFound(row_id) from None

    async def of_cycle(self, cycle_id: str) -> list[Row]:
        return [row for row in self._rows.values() if row.cycle_id == cycle_id]

    async def due(self, purpose: Purpose, now: datetime) -> list[str]:
        waiting: list[tuple[datetime, str]] = []
        for row in list(self._rows.values()):
            if row.next_look_at is None or row.next_look_at > now or self._lent(row):
                continue
            wanted: Purpose = "send" if row.state in LENT_FOR["send"] else "look"
            if row.state == "sending" and await self.stopped(row.goal_id, row.cycle_id):
                wanted = "look"
            if wanted == purpose:
                waiting.append((row.next_look_at, row.row_id))
        return [row_id for _, row_id in sorted(waiting)]

    def _lent(self, row: Row) -> bool:
        return row.taken_until is not None and row.taken_until > self._clock()

    async def stopped(self, goal_id: str, cycle_id: str) -> bool:
        try:
            goal = await self._store.get_goal(goal_id)
            cycle = await self._store.get_cycle(cycle_id)
        except NotFound:
            return True
        return goal.stopped or cycle.state == "stopped"

    async def take(self, row_id: str, seconds: float, *, to: Purpose = "send") -> Row | None:
        row = await self.get(row_id)
        stopped = to == "send" and await self.stopped(row.goal_id, row.cycle_id)
        row = self._rows[row_id]
        if row.state not in LENT_FOR[to] or self._lent(row):
            return None
        if stopped:
            if row.state == "planned":
                self._put(replace(cancelled(row, STOPPED), taken_until=None))
            return None
        return self._put(replace(row, taken_until=self._clock() + timedelta(seconds=seconds)))

    def _held_by(self, row: Row) -> Row:
        """The row as stored, if `row` still shows a loan that is in force."""
        stored = self._rows.get(row.row_id)
        if stored is None or row.taken_until is None or stored.taken_until != row.taken_until:
            raise LoanLost
        return stored

    async def start(self, row: Row, seconds: float) -> Row | None:
        stopped = await self.stopped(row.goal_id, row.cycle_id)
        stored = self._held_by(row)
        if stopped:
            # `row` says what is known now: after a look that found nothing there it is only planned again.
            after = cancelled(stored, STOPPED) if row.state == "planned" else stored
            self._put(replace(after, taken_until=None))
            return None
        if stored.state not in ACTIVE and self._in_the_way(row.place_id, row.post.video_sha256):
            raise InTheWay
        return self._put(
            replace(
                row,
                state="sending",
                notes=stored.notes,
                taken_until=self._clock() + timedelta(seconds=seconds),
            )
        )

    async def note(self, row: Row, name: str, value: str) -> None:
        stored = self._held_by(row)
        self._put(replace(stored, notes={**stored.notes, name: value}))

    async def save(self, row: Row, notice: Notice | None = None) -> Row:
        stored = self._held_by(row)
        notes = stored.notes if stored.key == row.key else {}
        saved = self._put(replace(row, notes=notes, taken_until=None))
        if notice is not None:
            goal = await self._store.get_goal(row.goal_id)
            await self._store.add_notification(goal.spec.workspace_id, notice.kind, notice.sentence)
        return saved

    async def change(self, row_id: str, states: tuple[State, ...], change: Callable[[Row], Row]) -> Row | None:
        row = await self.get(row_id)
        if row.state not in states:
            return None
        changed = change(row)
        notes = row.notes if changed.key == row.key else {}
        return self._put(replace(changed, notes=notes, taken_until=None))

    async def sent_since(self, place_id: str, since: datetime) -> list[datetime]:
        return sorted(
            row.sent_at
            for row in self._rows.values()
            if row.place_id == place_id and row.sent_at is not None and row.sent_at >= since
        )
