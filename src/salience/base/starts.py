"""Starts the cycles of goals that have a timetable. It runs in the base's loop, in every round.

What is decided about one goal is decided in one step: whether its time has come, whether it was stopped, whether a cycle
may start, and the next time. So of two programs that see the same time one starts the cycle, and a stop in between is
seen. Asked in every round and not only when a time has come, a time that a wrong clock wrote down is put right.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Protocol

from salience.base.budgets import BudgetPort
from salience.base.contracts import Cycle, CycleState, Goal, PastStart, timetable_of
from salience.base.store import CycleLimitReached, NewEvent
from salience.base.store_memory import InMemoryBaseStore
from salience.base.timetable import NOT_COUNTED, StartResult, may_start, month_start, next_start, should_pause

logger = logging.getLogger("salience.base.starts")

STARTED = NewEvent("cycle_started", "It was started by the goal's timetable.")
_UNFINISHED: frozenset[CycleState] = frozenset({"running", "waiting", "held"})
_RESULTS: Mapping[CycleState, StartResult] = {
    "completed": "result",
    "ended_at_ceiling": "result",
    "ended_empty": "nothing_new",
    "rejected": "no_result",
    "failed": "no_result",
    "stopped": "stopped",
}
MOST_AT_ONCE = 3  # unfinished cycles of a channel, before no new one is started
_KEPT = 10  # past starts that a goal shows. Those that count towards a pause are kept beyond that
Notice = tuple[Literal["timetable_paused", "month_limit"], str]


@dataclass(frozen=True)
class Decision:
    goal: Goal  # with the next time, why it is paused and its past starts
    start: bool = False  # a cycle starts now; it belongs to the last of the past starts
    notices: tuple[Notice, ...] = ()


def decide(goal: Goal, now: datetime, cycles: Mapping[str, CycleState], month_committed_micros: int) -> Decision:
    """What happens with a goal's timetable now. `cycles` are all that the goal ever had."""
    if goal.stopped or goal.timetable_paused_reason is not None or goal.spec.every is None:
        return Decision(goal)
    try:
        timetable = timetable_of(goal.spec)
    except ValueError:
        return _pause(goal, f"This computer does not know the time zone {goal.spec.time_zone}.")
    assert timetable is not None
    past = tuple(_settled(one, cycles) for one in goal.last_starts)
    goal = replace(goal, last_starts=past)
    if _led_to_nothing(goal):
        return _asks(goal)
    due = goal.next_start_at
    goal = replace(goal, next_start_at=next_start(timetable, now, None, stored=due))
    if due is None or due > now:
        return Decision(goal)
    most = goal.spec.max_cycles
    if most is not None and len(cycles) >= most:
        return _pause(goal, "The goal has made all that it was to make, so none starts any more.")
    unfinished = sum(state in _UNFINISHED for state in cycles.values())
    skipped = may_start(
        stopped=False,
        paused=False,
        # What a channel makes next is about something else, so a few may wait for their owner's yes together.
        unfinished=0 if goal.spec.channel is not None and unfinished < MOST_AT_ONCE else unfinished,
        month_committed_micros=month_committed_micros,
        month_limit_micros=goal.spec.month_limit_micros,
        cycle_limit_micros=goal.spec.max_cycle_spend_micros,
        late=now - due,
    )
    if skipped is None:
        return Decision(_with(goal, PastStart(due, "unfinished", "")), start=True)
    notices: tuple[Notice, ...] = ()
    if skipped.reason == "month_limit":
        month = month_start(now, timetable.time_zone)
        if not any(one.result == "month_limit" and one.due_at >= month for one in past):
            notices = (("month_limit", f"“{goal.spec.niche}”: {skipped.sentence}"),)
    goal = _with(goal, PastStart(due, skipped.result, skipped.sentence))
    if _led_to_nothing(goal):
        return _asks(goal)
    return Decision(goal, notices=notices)


def _led_to_nothing(goal: Goal) -> bool:
    """Whether the last starts call for the owner. A channel that waits for them, or whose computer slept, goes on by
    itself when that is over: they were asked already, by what waits."""
    results = [one.result for one in goal.last_starts]
    return should_pause([one for one in results if goal.spec.channel is None or one != "skipped"])


def unsettled(goal: Goal) -> list[str]:
    """The cycles of past starts of which it is not known yet what became of them."""
    return [one.cycle_id for one in goal.last_starts if one.result == "unfinished" and one.cycle_id is not None]


def has_nothing_new(goal: Goal, now: datetime, states: Mapping[str, CycleState]) -> bool:
    """Whether `decide` would change nothing, by the goal and the `states` of its unsettled cycles alone."""
    if goal.next_start_at is None or goal.next_start_at <= now:
        return False
    return decide(goal, now, states, 0) == Decision(goal)


def _settled(start: PastStart, cycles: Mapping[str, CycleState]) -> PastStart:
    """A past start with what became of its cycle by now. Once that is known it stays."""
    if start.result != "unfinished" or start.cycle_id is None:
        return start
    return replace(start, result=_RESULTS.get(cycles.get(start.cycle_id, "failed"), "unfinished"))


def _with(goal: Goal, start: PastStart) -> Goal:
    every = (*goal.last_starts, start)
    counted = [one for one in every if one.result not in NOT_COUNTED][-3:]
    return replace(
        goal, last_starts=tuple(one for at, one in enumerate(every) if at >= len(every) - _KEPT or one in counted)
    )


def _asks(goal: Goal) -> Decision:
    last = goal.last_starts[-1]
    why = last.says or "The last one ended without a result."
    return _pause(goal, f"Its last three starts led to nothing. {why}", "its last three starts led to nothing", why)


def _pause(goal: Goal, reason: str, because: str | None = None, why: str = "") -> Decision:
    what = f"The timetable of “{goal.spec.niche}” is paused"
    says = f"{what}, because {because}. {why}" if because else f"{what}. {reason}"
    says = f"{says} Look at what it made last, then let it go on with `content base goal unpause`."
    return Decision(
        replace(goal, next_start_at=None, timetable_paused_reason=says), notices=(("timetable_paused", says),)
    )


class Starts(Protocol):
    async def start_due(self, now: datetime) -> int:
        """Start a cycle for each goal whose time has come and note when the next one is due; returns how many."""
        ...


class InMemoryStarts:
    def __init__(self, store: InMemoryBaseStore, budgets: BudgetPort) -> None:
        self._store = store
        self._budgets = budgets

    async def start_due(self, now: datetime) -> int:
        started = 0
        for goal_id in self._store.goals_with_a_timetable():
            try:
                started += await self._one(goal_id, now)
            except CycleLimitReached:
                continue
        return started

    async def _one(self, goal_id: str, now: datetime) -> int:
        goal = await self._store.get_goal(goal_id)
        cycles = {cycle.cycle_id: cycle.state for cycle in await self._store.list_cycles(goal_id)}
        committed = await self._budgets.held_or_spent(cycles, _month(goal, now))
        decision = decide(goal, now, cycles, committed)
        goal = decision.goal
        if decision.start:
            goal = started_as(goal, await self._store.create_cycle(goal_id, [STARTED]))
        self._store.keep_timetable(goal)
        for kind, says in decision.notices:
            await self._store.add_notification(goal.spec.workspace_id, kind, says)
        return int(decision.start)


def _month(goal: Goal, now: datetime) -> datetime:
    """When the month began for which the goal's limit counts now."""
    try:
        return month_start(now, goal.spec.time_zone or "UTC")
    except ValueError:
        return month_start(now, "UTC")  # the zone is not known here, which `decide` tells


def started_as(goal: Goal, cycle: Cycle) -> Goal:
    """The goal with this cycle as the one of its last start."""
    *before, last = goal.last_starts
    return replace(goal, last_starts=(*before, replace(last, cycle_id=cycle.cycle_id)))


def stored_starts(starts: Sequence[PastStart]) -> list[dict[str, str | None]]:
    return [
        {"due_at": one.due_at.isoformat(), "result": one.result, "says": one.says, "cycle_id": one.cycle_id}
        for one in starts
    ]
