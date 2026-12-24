"""A person's yes to a kind of step ahead of time: for one goal as it is now, within limits, until a date.

It can be taken back at any moment. For each goal and gate the newest one counts, and a new one ends the one before.

Whoever changes a goal's settings takes its permissions back in the same transaction. The digest only catches what was
missed: a goal that is changed and changed back has its old digest again.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal, Protocol
from uuid import uuid4

from salience.base.contracts import Goal, GoalSpec
from salience.base.record import Note
from salience.base.store import InMemoryBaseStore, NotFound, utcnow
from salience.base.timetable import dollars, in_utc
from salience.told import Refused

PermittedGate = Literal["create", "publish"]
BY_PERMISSION = "allowed ahead by owner"  # who decided a request that a permission answered
LONGEST = timedelta(days=90)
_CLOCKS_DIFFER = timedelta(minutes=5)
_MOST_USES, _MOST_MICROS = 2**31 - 1, 2**63 - 1  # what the columns hold

_STEP: dict[PermittedGate, str] = {"create": "making a video", "publish": "publishing"}
# When a goal starts, and how much all its starts may cost, says nothing about what one start does.
_TIMETABLE = frozenset({"every", "at", "time_zone", "month_limit_micros"})

# Text for the migration. The limits are written here once more, so that no program can go past them.
TABLES: tuple[str, ...] = (
    """
    CREATE TABLE base_permissions (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        goal_id UUID NOT NULL REFERENCES base_goals(id) ON DELETE RESTRICT,
        gate TEXT NOT NULL CHECK (gate IN ('create', 'publish')),
        most_micros BIGINT NOT NULL CHECK (most_micros >= 0),
        uses INTEGER NOT NULL CHECK (uses >= 1),
        used INTEGER NOT NULL DEFAULT 0,
        until TIMESTAMPTZ NOT NULL,
        places TEXT[] NOT NULL,
        goal_sha256 TEXT NOT NULL,
        given_by TEXT NOT NULL,
        given_at TIMESTAMPTZ NOT NULL,
        taken_back_at TIMESTAMPTZ,
        CONSTRAINT ck_base_permissions_used CHECK (used BETWEEN 0 AND uses),
        -- 90 days in hours, because a day in a zone where the clocks change can be longer or shorter.
        CONSTRAINT ck_base_permissions_until
            CHECK (until > given_at AND until <= given_at + interval '2160 hours'),
        CONSTRAINT ck_base_permissions_places CHECK ((gate = 'publish') = (cardinality(places) > 0))
    )
    """,
    # One at a time for each goal and gate, also when two are given at the same moment.
    """
    CREATE UNIQUE INDEX uq_base_permissions_standing ON base_permissions (goal_id, gate)
    WHERE taken_back_at IS NULL
    """,
    "CREATE INDEX ix_base_permissions_goal ON base_permissions (goal_id, given_at)",
    # A request is counted once, however often it comes. `used` is how many there are.
    """
    CREATE TABLE base_permission_uses (
        permission_id UUID NOT NULL REFERENCES base_permissions(id) ON DELETE RESTRICT,
        request_id TEXT NOT NULL,
        used_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (permission_id, request_id)
    )
    """,
)


@dataclass(frozen=True)
class Permission:
    permission_id: str
    goal_id: str
    gate: PermittedGate
    most_micros: int  # for one cycle
    uses: int  # how often it may be used, and how often it was
    used: int
    until: datetime
    places: tuple[str, ...]  # where may be published; empty for the create gate
    goal_sha256: str  # the goal as it was then, see `goal_digest`
    given_by: str
    given_at: datetime
    taken_back_at: datetime | None

    def stands(self, now: datetime) -> bool:
        """Whether it was not taken back and this is its time. No stored date makes it last longer than 90 days."""
        if self.taken_back_at is not None or now < self.given_at - _CLOCKS_DIFFER:
            return False
        return now < min(self.until, self.given_at + LONGEST)

    def was_of_use(self) -> bool:
        """Whether one more request could have used it until it was taken back."""
        ended = self.taken_back_at
        return ended is not None and self.used < self.uses and replace(self, taken_back_at=None).stands(ended)


def goal_digest(spec: GoalSpec) -> str:
    """Every setting of the goal but its timetable.

    Settings that are as they always are by themselves are left out. So a kind of setting that is added to all goals
    later does not end a permission until somebody uses it.
    """
    settings = spec.model_dump(mode="json", exclude=set(_TIMETABLE), exclude_defaults=True)
    return hashlib.sha256(json.dumps(settings, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def refusal(
    permission: Permission,
    *,
    gate: PermittedGate,
    price_micros: int | None,
    places: Sequence[str],
    goal_sha256: str,
    now: datetime,
    counted: bool = False,
) -> str | None:
    """Why the permission does not cover a step, or None when it does. Ask this first, and `use` it only then.

    `counted` is the store's answer for the request that asks. When a request was counted but its save was lost, it
    comes again, and may find that it took the last use itself.
    """
    if permission.taken_back_at is not None:
        return "This permission was taken back."
    if permission.gate != gate:
        return f"This was allowed for {_STEP[permission.gate]}, not for {_STEP[gate]}."
    if permission.goal_sha256 != goal_sha256:
        return "The goal was changed after this was allowed."
    if now < permission.given_at - _CLOCKS_DIFFER:
        return "This was allowed at a later time than the clock shows now."
    if not permission.stands(now):
        return "The time for which this was allowed is over."
    if permission.used >= permission.uses and not counted:
        times = "once" if permission.uses == 1 else f"{permission.uses} times"
        return f"This was allowed {times}, and that is used up."
    if price_micros is None:
        return "What this would cost is not known."
    if price_micros > permission.most_micros:
        most = dollars(permission.most_micros)
        return f"This may cost up to {dollars(price_micros)}, and at most {most} was allowed."
    if gate == "publish" and not places:
        return "It is not known where this would be published."
    if gate == "publish" and not set(places) <= set(permission.places):
        return "This would go to a place that was not allowed ahead of time."
    return None


@dataclass(frozen=True)
class Ahead:
    """The permission that a request was answered with, as it is at this moment. A yes that rests on one counts only while
    this does: it is asked for anew each time, and never kept."""

    permission: Permission
    goal_sha256: str  # of the goal as it is now
    now: datetime

    def covers(self, gate: PermittedGate, price_micros: int, places: Sequence[str] = ()) -> bool:
        why_not = refusal(
            self.permission,
            gate=gate,
            price_micros=price_micros,
            places=places,
            goal_sha256=self.goal_sha256,
            now=self.now,
            counted=True,
        )
        return why_not is None


def new_permission(
    *,
    goal_id: str,
    gate: PermittedGate,
    most_micros: int,
    uses: int,
    until: datetime,
    places: Sequence[str],
    goal_sha256: str,
    given_by: str,
    given_at: datetime,
) -> Permission:
    """A permission as it may be given, whatever it is kept in. Raises ValueError with a sentence."""
    until, given_at = in_utc(until), in_utc(given_at)
    if gate not in _STEP:
        raise Refused("Only making a video and publishing can be allowed ahead of time.")
    if uses < 1:
        raise Refused("Say how many times this is allowed, at least once.")
    if uses > _MOST_USES:
        raise Refused(f"This can be allowed {_MOST_USES:,} times at most.")
    if most_micros < 0:
        raise Refused("The most that this may cost cannot be below zero.")
    if most_micros > _MOST_MICROS:
        raise Refused("The most that this may cost is more than can be kept.")
    if until <= given_at:
        raise Refused("The end of the time for which this is allowed has to lie ahead.")
    if until > given_at + LONGEST:
        raise Refused(f"This can be allowed for {LONGEST.days} days at most.")
    if gate == "publish" and (not places or not all(place.strip() for place in places)):
        raise Refused("Name the places where may be published.")
    if gate == "create" and places:
        raise Refused("Places are only named for publishing.")
    return Permission(
        permission_id=str(uuid4()),
        goal_id=goal_id,
        gate=gate,
        most_micros=most_micros,
        uses=uses,
        used=0,
        until=until,
        places=tuple(dict.fromkeys(places)),
        goal_sha256=goal_sha256,
        given_by=given_by,
        given_at=given_at,
        taken_back_at=None,
    )


class PermissionStore(Protocol):
    async def give(
        self,
        *,
        goal_id: str,
        gate: PermittedGate,
        most_micros: int,
        uses: int,
        until: datetime,
        places: Sequence[str],
        goal_sha256: str,
        given_by: str,
    ) -> Permission:
        """Keep a new permission. The goal's earlier one for the same gate counts as taken back from now on."""
        ...

    async def counted(self, permission_id: str, request_id: str) -> bool:
        """Whether this request was counted as one of the uses."""
        ...

    async def use(self, permission_id: str, request_id: str) -> bool:
        """Count one use for this request, or say no. The same request counts once, however often it comes.

        Atomic: requests that come at the same moment never use it more often than was allowed. It says no once the
        permission was taken back or its time is over, also to a request that was counted before.

        It does not look at the goal. In a database, read the goal under a lock, ask `refusal` and use the permission
        in one transaction, so that the goal cannot change in between.
        """
        ...

    async def use_on(
        self, goal: Goal, gate: PermittedGate, request_id: str, *, price_micros: int, places: Sequence[str]
    ) -> Permission | str | None:
        """Answer one request with the permission that the goal has for this gate now, counting it as one use.

        None: it has none. A sentence: it does not cover this, and nothing was counted. In one step with a look at the
        goal as it is stored, so that neither a change of the goal nor another request comes in between.
        """
        ...

    async def behind(self, request_id: str) -> Permission | None:
        """The permission that this request was counted for, as it is now."""
        ...

    async def take_back(self, permission_id: str) -> Permission:
        """End it now. Doing it again changes nothing. Raises NotFound when there is none."""
        ...

    async def of_goal(self, goal_id: str) -> list[Permission]:
        """All that the goal ever had, oldest first."""
        ...


def require_started(goal: Goal) -> None:
    if goal.stopped:
        raise Refused("This goal is stopped. Start it again before you allow something ahead of time.")


def ended_sentence(gates: Sequence[str]) -> str:
    """What the answer of a stop says about permissions; empty when it ended none."""
    if not gates:
        return ""
    steps = [words for gate, words in _STEP.items() if gate in gates]
    ended = f"What was allowed ahead of time for {' and '.join(steps)} was taken back."
    return f"{ended} Starting a goal again does not bring it back."


def of_permission(permission: Permission, who: str) -> Note:
    """What the record says when one is given or taken back."""
    step = _STEP[permission.gate]
    if permission.taken_back_at is not None:
        says = f"What was allowed ahead of time for {step} was taken back."
    else:
        says = (
            f"Allowed ahead of time: {step}, at most {permission.uses} times, for up to "
            f"{dollars(permission.most_micros)} in one cycle, until {permission.until:%Y-%m-%d %H:%M} UTC."
        )
    detail = {
        "permission_id": permission.permission_id, "goal_id": permission.goal_id, "gate": permission.gate,
        "most_micros": permission.most_micros, "uses": permission.uses, "used": permission.used,
        "until": permission.until.isoformat(), "places": list(permission.places),
    }
    return Note("permission", who, says, detail)


class InMemoryPermissions:
    """No method gives way to another between reading and writing, so concurrent callers cannot both succeed."""

    def __init__(self, clock: Callable[[], datetime] = utcnow, store: InMemoryBaseStore | None = None) -> None:
        """`store` has the record that each one is written into."""
        self._clock = clock
        self._store = store
        self._kept: dict[str, Permission] = {}
        self._requests: dict[str, set[str]] = {}

    async def give(
        self,
        *,
        goal_id: str,
        gate: PermittedGate,
        most_micros: int,
        uses: int,
        until: datetime,
        places: Sequence[str],
        goal_sha256: str,
        given_by: str,
    ) -> Permission:
        if self._store is not None:
            require_started(await self._store.get_goal(goal_id))
        given = new_permission(
            goal_id=goal_id,
            gate=gate,
            most_micros=most_micros,
            uses=uses,
            until=until,
            places=places,
            goal_sha256=goal_sha256,
            given_by=given_by,
            given_at=self._clock(),
        )
        for earlier in list(self._kept.values()):
            if (earlier.goal_id, earlier.gate, earlier.taken_back_at) == (goal_id, gate, None):
                self._put(replace(earlier, taken_back_at=given.given_at))
        self._requests[given.permission_id] = set()
        await self._tell(given, given_by)
        return self._put(given)

    async def _tell(self, permission: Permission, who: str) -> None:
        if self._store is not None:
            goal = await self._store.get_goal(permission.goal_id)
            self._store.record.add(goal.spec.workspace_id, of_permission(permission, who))
            if permission.gate == "create":
                self._store.terms_change(permission.goal_id)

    def _put(self, permission: Permission) -> Permission:
        self._kept[permission.permission_id] = permission
        return permission

    async def counted(self, permission_id: str, request_id: str) -> bool:
        return request_id in self._requests.get(permission_id, ())

    async def use(self, permission_id: str, request_id: str) -> bool:
        permission = self._kept.get(permission_id)
        if permission is None or not permission.stands(self._clock()):
            return False
        requests = self._requests[permission_id]
        if request_id in requests:
            return True
        if permission.used >= permission.uses:
            return False
        requests.add(request_id)
        self._put(replace(permission, used=len(requests)))
        return True

    async def use_on(
        self, goal: Goal, gate: PermittedGate, request_id: str, *, price_micros: int, places: Sequence[str]
    ) -> Permission | str | None:
        standing = next(
            (one for one in self._kept.values() if (one.goal_id, one.gate, one.taken_back_at) == (goal.goal_id, gate, None)),
            None,
        )
        if standing is None:
            return None
        why_not = refusal(
            standing,
            gate=gate,
            price_micros=price_micros,
            places=places,
            goal_sha256=goal_digest(goal.spec),
            now=self._clock(),
            counted=request_id in self._requests[standing.permission_id],
        )
        if why_not is not None:
            return why_not
        await self.use(standing.permission_id, request_id)  # it gives way to nothing
        return self._kept[standing.permission_id]

    async def behind(self, request_id: str) -> Permission | None:
        return self.behind_now(request_id)

    def behind_now(self, request_id: str) -> Permission | None:
        used = (one for one, requests in self._requests.items() if request_id in requests)
        return next((self._kept[one] for one in used), None)

    def end_all(self, goal_id: str) -> tuple[str, ...]:
        """End every permission of a goal that is changed or stopped, and give the gates of those that were still of
        use. Only these are told. The others end too, since a request that they answered may not have begun yet."""
        now = in_utc(self._clock())
        open_ones = [one for one in self._kept.values() if one.goal_id == goal_id and one.taken_back_at is None]
        ended = [self._put(replace(one, taken_back_at=now)) for one in open_ones]
        told = [one for one in ended if one.was_of_use()]
        for one in told:
            if self._store is not None:
                self._store.note(goal_id, of_permission(one, "owner"))
        return tuple(one.gate for one in told)

    async def take_back(self, permission_id: str) -> Permission:
        permission = self._kept.get(permission_id)
        if permission is None:
            raise NotFound(permission_id)
        if permission.taken_back_at is not None:
            return permission
        taken_back = self._put(replace(permission, taken_back_at=in_utc(self._clock())))
        await self._tell(taken_back, "owner")
        return taken_back

    async def of_goal(self, goal_id: str) -> list[Permission]:
        return [permission for permission in self._kept.values() if permission.goal_id == goal_id]
