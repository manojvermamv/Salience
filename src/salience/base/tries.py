"""What a held cycle remembers of trying again by itself, and when that is.

There are two kinds, as `holds` tells them apart. Research costs nothing and has asked nobody, so a try is a new run of
it. At every other stage a try is only another look: the stage, its run, the key of the run and the open request stay, so
nothing that was paid for, posted or asked is done a second time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from temporalio.service import RPCError, RPCStatusCode

from salience.base.contracts import CycleState, Stage
from salience.base.holds import WAITS, Hold, gave_up, next_try, trying_again
from salience.base.payloads import CycleData, Parked

LOOK_AT_SETUP = timedelta(minutes=5)  # between two questions whether something is set up now
SETUP_UNSEEN = timedelta(hours=1)  # where nobody here can tell, so that the step itself has to be tried
_SAME_OUTAGE = timedelta(minutes=5)  # a look that fails this soon after the last one belongs to the same outage

_STOP_WAITS = tuple(timedelta(minutes=minutes) for minutes in (1, 4, 15, 40))  # an hour in all

OUT_OF_REACH = "The database or the program that runs the steps could not be reached."
# What Temporal answers while it is away or too busy. Everything else that it refuses is refused for good.
_AWAY = frozenset(
    {RPCStatusCode.UNAVAILABLE, RPCStatusCode.DEADLINE_EXCEEDED, RPCStatusCode.RESOURCE_EXHAUSTED}
)


@dataclass(frozen=True)
class Next:
    """What becomes of a hold: the hold as it is told, when it is tried again, and the timeline's line about that."""

    hold: Hold
    retry_at: datetime | None = None
    line: str | None = None


def after(data: CycleData, stage: Stage, hold: Hold, now: datetime, zone: str, *, can_look: bool) -> Next:
    """What comes after a step that cannot go on. Notes in `data` since when that is so.

    `can_look`: somebody here can tell when what has to be set up is there.
    """
    tries = data.get("auto_tries", {}).get(stage, 0)
    if hold.cause == "needs_setup":
        if tries >= len(WAITS):
            return Next(Hold("needs_owner", hold.sentence))
        return Next(hold, now + (LOOK_AT_SETUP if can_look else SETUP_UNSEEN))
    if hold.cause != "passing":
        return Next(hold)
    since = datetime.fromisoformat(data.setdefault("failing_since", now.isoformat()))
    return _waits(hold, tries, since, now, zone)


def out_of_reach(data: CycleData, state: CycleState, now: datetime, zone: str) -> Next:
    """As `after`, when only a look failed. What the cycle goes back to is noted in `data`, and nothing else changes."""
    before = data.get("parked")
    looked_at = before["looked_at"] if before is not None else None
    if before is None or looked_at is None or now - datetime.fromisoformat(looked_at) > _SAME_OUTAGE:
        park(data, state, now)
        before = data["parked"]
    return _waits(
        Hold("passing", OUT_OF_REACH), before["tries"], datetime.fromisoformat(before["since"]), now, zone
    )


def park(data: CycleData, state: CycleState, now: datetime) -> None:
    """Note what a cycle goes back to that was put aside for a fault of this program."""
    data["parked"] = Parked(
        state="waiting" if state == "waiting" else "running", tries=0, since=now.isoformat(), looked_at=None
    )


def _waits(hold: Hold, tries: int, since: datetime, now: datetime, zone: str) -> Next:
    at = next_try(hold, tries, now)
    if at is None:
        return Next(gave_up(hold, now - since))
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = "UTC"  # this computer does not know the goal's zone
    return Next(hold, at, trying_again(at, tries + 1, zone))


def is_outage(error: BaseException) -> bool:
    """Whether the database or Temporal could not be reached, so that nothing is known to be wrong with the cycle."""
    seen: set[int] = set()
    cause: BaseException | None = error
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, psycopg.errors.DiskFull):
            return False  # it answers, and somebody has to make room
        if isinstance(cause, psycopg.OperationalError | psycopg.InterfaceError | ConnectionError | TimeoutError):
            return True
        if isinstance(cause, RPCError) and cause.status in _AWAY:
            return True
        # Temporal's client raises nothing more special when it cannot connect.
        if type(cause) is RuntimeError and str(cause).startswith("Failed client connect"):
            return True
        cause = cause.__cause__
    return False


def count_try(data: CycleData, stage: Stage) -> None:
    tries = data.setdefault("auto_tries", {})
    tries[stage] = tries.get(stage, 0) + 1


def another_run(data: CycleData, stage: Stage) -> None:
    """The stage begins once more with something else, so its next run needs a key of its own."""
    before = data.setdefault("tries_before", {})
    before[stage] = before.get(stage, 0) + 1


def owner_goes_on(data: CycleData, stage: Stage) -> None:
    """The owner resumed. The automatic tries begin anew, and the keys of new runs stay different from all before."""
    made = data.get("auto_tries", {}).pop(stage, 0)
    if made:
        before = data.setdefault("tries_before", {})
        before[stage] = before.get(stage, 0) + made
    data.pop("failing_since", None)
    data.pop("told_setup", None)
    data.pop("stop_looks", None)


def tries_so_far(data: CycleData, stage: Stage) -> int:
    """How often this stage was begun anew, by the owner or by itself. It tells the keys of its runs apart."""
    counted = (data.get("attempts", {}), data.get("auto_tries", {}), data.get("tries_before", {}))
    return sum(tries.get(stage, 0) for tries in counted)


def next_look_at_a_stop(data: CycleData, now: datetime) -> datetime | None:
    """When it is looked at again whether an earlier run has stopped, a little later each time. None after the last."""
    looks = data.get("stop_looks", 0)
    if looks >= len(_STOP_WAITS):
        return None
    data["stop_looks"] = looks + 1
    return now + _STOP_WAITS[looks]


_OF_A_STAGE: tuple[Literal["auto_tries", "failing_since", "told_setup", "stop_looks", "parked"], ...] = (
    "auto_tries",
    "failing_since",
    "told_setup",
    "stop_looks",
    "parked",
)


def stage_is_left(data: CycleData) -> None:
    for key in _OF_A_STAGE:
        data.pop(key, None)
