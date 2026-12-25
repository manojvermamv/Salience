"""The record of every video in every place: one row each, what was sent and what came back.

A row is lent to one worker at a time, for a limited time that the worker can renew. Each loan has a higher number than
the one before, and whoever writes with an old number is refused, so a worker that was away for too long cannot
overwrite what another has found out since.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol
from uuid import uuid4

from salience.base.contracts import TERMINAL_STATES, Approval, CycleState, GoalSpec, Stage
from salience.base.store import BaseStore, NotFound, utcnow
from salience.posting.contracts import Anything, WhoCanSee
from salience.posting.digests import post_digest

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

# A post is only sent while its cycle is at this step and in one of these states.
PUBLISHING: Stage = "publication"
AT_WORK: tuple[CycleState, ...] = ("running", "waiting", "held")
# `not_yet` also covers a state this code does not know: nothing is sent, and nothing is cancelled either.
Leave = Literal["open", "not_yet", "over"]

# A cut-off send that may not be repeated for now is looked at again after this.
NOT_ALLOWED_WAIT = timedelta(minutes=1)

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
    post: Anything
    state: State
    planned_at: datetime
    handle: str | None = None
    address: str | None = None
    who_can_see: WhoCanSee | None = None  # as the place has it; what was asked for is in `post`
    reason: str | None = None  # a sentence for the owner
    again: Literal["later", "never"] | None = None  # after a refusal: whether asking for another try makes sense
    remark: str | None = None  # what the place said beside the state, such as captions that it could not add
    told: str | None = None  # the last sentence the owner was sent, so that it is not sent again
    send_at: datetime | None = None  # None: at once
    # A send that is cut off and goes on is still the same try.
    tries: int = 0
    # Looks in a row that changed nothing; the wait before the next one grows with it.
    looks: int = 0
    faults: int = 0  # errors of our own in a row
    # When something is next to be done, whatever the state. None: nothing, until somebody asks.
    next_look_at: datetime | None = None
    loan: int = 0  # rises each time the row is lent, and with each command
    taken_until: datetime | None = None
    # A send was begun, and the worker that did it has not written down that its call is over.
    under_way: bool = False
    key_since: datetime | None = None  # when the key was first sent with
    sent_at: datetime | None = None  # the start of the newest try
    delivered_at: datetime | None = None
    not_yet_at: datetime | None = None  # when the place last said that it has the post and does not show it yet
    live_at: datetime | None = None
    moved: bool = False  # its time was given by the owner in person, so no step puts another in its place
    notes: Mapping[str, str] = field(default_factory=dict[str, str], repr=False)

    @property
    def held(self) -> bool:
        """Not sent, and not going to be unless it is given a new time."""
        return self.state == "planned" and self.next_look_at is None

    @property
    def there_since_at_the_earliest(self) -> datetime | None:
        """Before this moment the post was not to be seen. `live_at` is when it was found, which can be much later."""
        known = [at for at in (self.sent_at, self.not_yet_at) if at is not None]
        return min(max(known), self.live_at) if known and self.live_at is not None else self.live_at


# Whether the yes that a cycle has now covers this very post, as the goal is set now. Asked in the step that begins a
# send. Without a yes there is none to ask.
Allows = Callable[[GoalSpec, Approval | None, Row], bool]
# Whether what a video says may still be said, by its id. Asked in the same step.
Stands = Callable[[GoalSpec, str], Awaitable[bool]]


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

    def __init__(self, what: str = "video") -> None:
        super().__init__(f"This {what} is already in this place, or on its way there, so it is not put there again.")


class Ledger(Protocol):
    async def plan(
        self,
        *,
        goal_id: str,
        cycle_id: str,
        place_id: str,
        account: str,
        post: Anything,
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

        A cut-off send is due to be sent, which starts with a look. When its cycle may not send, it is only due to be
        looked at. A planned row of a cycle that is over is due at once, whatever its time, to be cancelled.
        """
        ...

    async def stopped(self, goal_id: str, cycle_id: str) -> bool:
        """Whether nothing may be sent any more: the goal or the cycle was stopped, has ended or is gone."""
        ...

    async def may_be_sent(self, row: Row) -> bool:
        """Whether a send of this post could begin now, as its cycle, its goal and its yes are."""
        ...

    async def take(self, row_id: str, seconds: float, *, to: Purpose = "send") -> Row | None:
        """Lend the row to the caller, or None when another has it or there is nothing to do.

        To send, the cycle is checked in the same step. It has to be publishing. If it is over, what was only planned
        is cancelled. To look or to take down, neither matters.
        """
        ...

    def renew(self, row: Row, seconds: float) -> Coroutine[Any, Any, None]:
        """Lend the row to its holder for `seconds` from now. Raises LoanLost when the loan is over."""
        ...

    async def start(self, row: Row, seconds: float) -> Row | None:
        """Put on record that the row is now being sent, and renew its loan.

        The last step before the place is asked to send. It checks the cycle again: None means that nothing may be
        sent, and the row was given back. Raises InTheWay when another row of the same video got there first, and
        LoanLost when the loan is over.
        """
        ...

    async def may_go_on(self, row: Row) -> Leave:
        """Whether the holder may still make the post that it is sending: all that `start` asks, asked once more. Raises
        LoanLost when the loan is over."""
        ...

    async def note(self, row: Row, name: str, value: str) -> None:
        """Keep a place's note, safe as soon as this returns. Raises LoanLost when the loan is over."""
        ...

    async def save(self, row: Row, notice: Notice | None = None) -> Row:
        """Write what the holder found out, tell the owner in the same step, and give the row back.

        This works after the loan's time as well, as long as nobody else had the row since; else it raises LoanLost.
        Notes are not taken from `row`: they belong to its key, stay as `note` wrote them and go when the key changes.
        """
        ...

    async def change(
        self,
        row_id: str,
        states: tuple[State, ...],
        change: Callable[[Row], Row],
        *,
        only_version: bool = False,
        by: str = "owner",
    ) -> Row | None:
        """Carry out somebody's command, whoever has the row, if it is in one of `states`; else None.

        A loan ends with it, so what a worker was about to write about the row as it was is dropped. With
        `only_version` it raises InTheWay, in the same step, when the cycle has another version for the same place that
        is planned, on its way or there. `by` is who gave the command, for the record.
        """
        ...

    async def sent_since(self, place_id: str, since: datetime) -> list[datetime]:
        """When posts were sent to a place, oldest first."""
        ...

    async def there_in(self, place_id: str) -> list[Row]:
        """The rows whose post is in this place, or may be."""
        ...


def new_key() -> str:
    return uuid4().hex


def with_new_key(row: Row) -> Row:
    """For a post that is known not to be there. Nobody has seen the new key, so its safe time starts anew."""
    return replace(row, key=new_key(), key_since=None)


def leave_to_send(
    goal_stopped: bool | None, state: CycleState | None, stage: Stage | None, allowed: bool = True
) -> Leave:
    """Whether a cycle's posts may be sent. None stands for a goal or a cycle that is gone. A post that is not allowed
    stays as it is, until its cycle has asked again."""
    if goal_stopped is None or goal_stopped or state is None or state in TERMINAL_STATES:
        return "over"
    return "open" if stage == PUBLISHING and state in AT_WORK and allowed else "not_yet"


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
    if row.moved or (send_at is not None and send_at + LATEST < now):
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
        loan=row.loan + 1,
        taken_until=None,
    )


def planned_anew(row: Row, now: datetime) -> Row:
    """A row that a newer version had replaced, when that version is taken back. It was not sent."""
    row = replace(with_new_key(row), state="planned", planned_at=now, reason=None, send_at=None, next_look_at=now)
    return replace(row, again=None, told=None, tries=0, looks=0, faults=0, loan=row.loan + 1, taken_until=None, moved=False)


def is_replaced(row: Row) -> bool:
    return row.state == "cancelled" and row.reason == REPLACED


def cancelled(row: Row, reason: str) -> Row:
    return replace(row, state="cancelled", reason=reason, next_look_at=None)


def stopped(row: Row) -> Row:
    return cancelled(row, f"This was stopped or has ended, so the {row.post.called} was not sent.")


def not_begun(stored: Row, row: Row, leave: Leave, now: datetime) -> Row:
    """What stays on record when a send may not begin.

    `row` says what its holder knows by now: after a look that found nothing there, it is only planned again.
    """
    if row.state != "planned":
        at = stored.next_look_at if leave == "over" else now + NOT_ALLOWED_WAIT
        return replace(stored, under_way=False, next_look_at=at)
    return stopped(stored) if leave == "over" else replace(stored, state="planned", under_way=False)


class InMemoryLedger:
    """The ledger in memory, over an in-memory base store that knows the goals and cycles.

    No step gives way to another between reading a row and writing it, so concurrent callers cannot both succeed.
    """

    def __init__(
        self,
        store: BaseStore,
        clock: Callable[[], datetime] = utcnow,
        *,
        allows: Allows | None = None,
        stands: Stands | None = None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._allows = allows
        self._stands = stands
        self._rows: dict[str, Row] = {}

    async def plan(
        self,
        *,
        goal_id: str,
        cycle_id: str,
        place_id: str,
        account: str,
        post: Anything,
        send_at: datetime | None = None,
    ) -> Row:
        send_at = in_utc(send_at)
        digest = post_digest(post)
        if (await self._store.get_cycle(cycle_id)).goal_id != goal_id:
            raise NotFound(cycle_id)
        now = self._clock()
        mine = [row for row in self._rows.values() if (row.cycle_id, row.place_id) == (cycle_id, place_id)]
        existing = next((row for row in mine if row.post_sha256 == digest), None)
        if (existing is None or is_replaced(existing)) and self._in_the_way(place_id, post.content_sha256):
            raise InTheWay(post.called)
        for row in mine:
            if row.state == "planned" and row is not existing:
                self._put(replace(cancelled(row, REPLACED), loan=row.loan + 1, taken_until=None))
        if existing is not None:
            if is_replaced(existing):
                existing = planned_anew(existing, now)
            return self._put(newest_yes(existing, account, send_at, now))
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

    def _in_the_way(self, place_id: str, content_sha256: str) -> bool:
        return any(
            row.state in ACTIVE and row.place_id == place_id and row.post.content_sha256 == content_sha256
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
            if row.state not in LENT_FOR[purpose] or self._lent(row):
                continue
            come = row.next_look_at is not None and row.next_look_at <= now
            if row.state in LENT_FOR["send"]:
                leave = await self._leave(row.goal_id, row.cycle_id)
                if row.state == "planned" and leave == "over":
                    come = True
                elif (leave == "open") != (purpose == "send"):
                    continue
            if come:
                waiting.append((row.next_look_at or row.planned_at, row.row_id))
        return [row_id for _, row_id in sorted(waiting)]

    def _lent(self, row: Row) -> bool:
        return row.taken_until is not None and row.taken_until > self._clock()

    async def _leave(self, goal_id: str, cycle_id: str) -> Leave:
        try:
            goal = await self._store.get_goal(goal_id)
            cycle = await self._store.get_cycle(cycle_id)
        except NotFound:
            return "over"
        return leave_to_send(goal.stopped, cycle.state, cycle.stage)

    async def _leave_for(self, row: Row) -> Leave:
        """As `_leave`, and whether the yes covers this post now and all that its video says may still be said."""
        leave = await self._leave(row.goal_id, row.cycle_id)
        if leave != "open" or self._allows is None:
            return leave
        goal, cycle = await self._store.get_goal(row.goal_id), await self._store.get_cycle(row.cycle_id)
        approval_id = cycle.data.get("publish_approval_id")
        approval = await self._store.get_approval(approval_id) if approval_id else None
        production_id = cycle.data.get("production_id")
        stands = production_id is None or self._stands is None or await self._stands(goal.spec, production_id)
        return "open" if stands and self._allows(goal.spec, approval, row) else "not_yet"

    async def may_be_sent(self, row: Row) -> bool:
        return await self._leave_for(row) == "open"

    async def stopped(self, goal_id: str, cycle_id: str) -> bool:
        return await self._leave(goal_id, cycle_id) == "over"

    async def take(self, row_id: str, seconds: float, *, to: Purpose = "send") -> Row | None:
        row = await self.get(row_id)
        leave: Leave = "open"
        if to == "send":
            # What was begun already may be looked for, whatever is allowed now. `start` asks before it is sent again.
            may_be_there = row.state != "planned"
            leave = await (self._leave(row.goal_id, row.cycle_id) if may_be_there else self._leave_for(row))
        row = self._rows[row_id]
        if row.state not in LENT_FOR[to] or self._lent(row):
            return None
        if leave != "open":
            if leave == "over" and row.state == "planned":
                self._put(replace(stopped(row), taken_until=None))
            return None
        return self._put(
            replace(row, loan=row.loan + 1, taken_until=self._clock() + timedelta(seconds=seconds))
        )

    def _held_by(self, row: Row, *, in_time: bool = True) -> Row:
        """The row as stored, if it is still lent to the holder of `row`."""
        stored = self._rows.get(row.row_id)
        if stored is None or stored.loan != row.loan or stored.taken_until is None:
            raise LoanLost
        if in_time and not self._lent(stored):
            raise LoanLost
        return stored

    async def renew(self, row: Row, seconds: float) -> None:
        stored = self._held_by(row)
        self._put(replace(stored, taken_until=self._clock() + timedelta(seconds=seconds)))

    async def start(self, row: Row, seconds: float) -> Row | None:
        leave = await self._leave_for(row)
        stored = self._held_by(row)
        if leave != "open":
            self._put(replace(not_begun(stored, row, leave, self._clock()), taken_until=None))
            return None
        if stored.state not in ACTIVE and self._in_the_way(row.place_id, row.post.content_sha256):
            raise InTheWay(row.post.called)
        return self._put(
            replace(
                row,
                state="sending",
                under_way=True,
                notes=stored.notes if stored.key == row.key else {},
                taken_until=self._clock() + timedelta(seconds=seconds),
            )
        )

    async def may_go_on(self, row: Row) -> Leave:
        leave = await self._leave_for(row)
        self._held_by(row)
        return leave

    async def note(self, row: Row, name: str, value: str) -> None:
        stored = self._held_by(row)
        self._put(replace(stored, notes={**stored.notes, name: value}))

    async def save(self, row: Row, notice: Notice | None = None) -> Row:
        stored = self._held_by(row, in_time=False)
        notes = stored.notes if stored.key == row.key else {}
        saved = self._put(replace(row, notes=notes, under_way=False, taken_until=None))
        if notice is not None:
            goal = await self._store.get_goal(row.goal_id)
            await self._store.add_notification(goal.spec.workspace_id, notice.kind, notice.sentence)
        return saved

    async def change(
        self,
        row_id: str,
        states: tuple[State, ...],
        change: Callable[[Row], Row],
        *,
        only_version: bool = False,
        by: str = "owner",
    ) -> Row | None:
        row = await self.get(row_id)
        if row.state not in states:
            return None
        if only_version and any(
            (other.cycle_id, other.place_id) == (row.cycle_id, row.place_id) and other.state in ("planned", *ACTIVE)
            for other in self._rows.values()
            if other is not row
        ):
            raise InTheWay(row.post.called)
        changed = change(row)
        notes = row.notes if changed.key == row.key else {}
        return self._put(replace(changed, notes=notes, under_way=False, loan=row.loan + 1, taken_until=None))

    async def sent_since(self, place_id: str, since: datetime) -> list[datetime]:
        return sorted(
            row.sent_at
            for row in self._rows.values()
            if row.place_id == place_id and row.sent_at is not None and row.sent_at >= since
        )

    async def there_in(self, place_id: str) -> list[Row]:
        return [row for row in self._rows.values() if row.place_id == place_id and row.state in ACTIVE]
