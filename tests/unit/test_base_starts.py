"""A goal's timetable: a cycle at each time, none that overlaps, and a question when nothing comes of it."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest

from salience.base.contracts import Goal, GoalSpec, RunRequest, check_new_goal
from support.steady import BUDGET, OWNER, PROG, WS, Env


async def hours(env: Env, count: int, **step: float) -> Goal:
    """The runner's rounds at each full hour, and a little after."""
    for _ in range(count):
        env.clock.forward(**(step or {"hours": 1}))
        await round_(env)
    return await env.store.get_goal(env.goal_id)


async def round_(env: Env) -> None:
    await env.runtime.starts.start_due(env.clock())
    await env.orch.tick()


async def begin(env: Env, mode: str = "draft", **fields: Any) -> None:
    await env.goal(mode, **{"every": "1h", **fields})
    await round_(env)
    env.clock.forward(seconds=1)


@pytest.mark.asyncio
async def test_an_hourly_goal_runs_by_itself_and_never_twice_at_one_time() -> None:
    env = Env()
    await begin(env)
    first = (await env.store.get_goal(env.goal_id)).next_start_at
    assert first is not None and await env.store.list_cycles(env.goal_id) == []
    goal = await hours(env, 3)
    cycles = await env.store.list_cycles(env.goal_id)
    assert [cycle.state for cycle in cycles] == ["completed"] * 3
    assert (await env.lines(cycles[0]))[0] == "It was started by the goal's timetable."
    # Each time keeps its distance from the first, however late the rounds are.
    assert goal.next_start_at == first + timedelta(hours=3)
    for _ in range(5):
        await round_(env)
    assert len(await env.store.list_cycles(env.goal_id)) == 3


@pytest.mark.asyncio
async def test_a_start_that_would_overlap_is_left_out_and_noted() -> None:
    env = Env()
    await begin(env, "approval")
    goal = await hours(env, 2)
    assert len(await env.store.list_cycles(env.goal_id)) == 1
    assert [one.result for one in goal.last_starts] == ["unfinished", "skipped"]
    assert goal.last_starts[1].says == "An earlier one is not finished, so no new one was started."
    assert goal.timetable_paused_reason is None


@pytest.mark.asyncio
async def test_three_starts_that_led_to_nothing_pause_it_and_ask_once() -> None:
    env = Env()
    await begin(env, "approval")
    goal = await hours(env, 9)
    assert goal.next_start_at is None and len(goal.last_starts) == 4
    asked = [one for one in await env.notices() if "is paused" in one]
    assert len(asked) == 1 and asked[0].startswith("The timetable of “n” is paused, because its last three starts led to nothing.")
    assert goal.timetable_paused_reason == asked[0]
    await env.store.unpause_timetable(env.goal_id)
    goal = await hours(env, 1)
    assert (goal.timetable_paused_reason, goal.last_starts) == (None, ()) and goal.next_start_at is not None


@pytest.mark.asyncio
async def test_nothing_new_to_tell_pauses_nothing_and_is_told_each_time() -> None:
    env = Env()
    nothing = {"state": "succeeded", "opportunity_ids": []}
    env.pipeline.research = [nothing] * 5
    await begin(env)
    goal = await hours(env, 5)
    assert goal.timetable_paused_reason is None and goal.next_start_at is not None
    assert [one.result for one in goal.last_starts][:4] == ["nothing_new"] * 4
    assert len([one for one in await env.notices() if "Research found nothing" in one]) == 5


@pytest.mark.asyncio
async def test_a_channel_goes_on_while_a_few_wait_for_a_yes_and_is_never_paused_for_that() -> None:
    env = Env()
    await begin(env, "approval", channel={"forms": ["post"]})
    goal = await hours(env, 9)
    assert len(await env.store.list_cycles(env.goal_id)) == 3
    assert goal.timetable_paused_reason is None and goal.last_starts[-1].result == "skipped"
    first = (await env.store.list_cycles(env.goal_id))[0]
    await env.orch.end(first.cycle_id, OWNER)
    await hours(env, 1)
    assert len(await env.store.list_cycles(env.goal_id)) == 4


@pytest.mark.asyncio
async def test_the_months_limit_ends_the_starts_until_the_next_month_and_is_told_once() -> None:
    env = Env(goal_budgets={BUDGET: 10_000_000})
    await begin(env, max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET, month_limit_micros=2_000_000)
    make = env.runtime.budgets.record_spend  # type: ignore[attr-defined]
    for _ in range(2):
        await hours(env, 1)
        make((await env.store.list_cycles(env.goal_id))[-1].cycle_id, 900_000)
    goal = await hours(env, 6)
    assert len(await env.store.list_cycles(env.goal_id)) == 2
    assert goal.timetable_paused_reason is None and goal.last_starts[-1].result == "month_limit"
    assert len([one for one in await env.notices() if "This month's limit" in one]) == 1
    env.clock.now = datetime(2027, 1, 1, 0, 30, tzinfo=env.clock.now.tzinfo)
    await round_(env)  # that time was missed long ago
    await hours(env, 1)
    assert len(await env.store.list_cycles(env.goal_id)) == 3


@pytest.mark.asyncio
async def test_what_an_unfinished_cycle_may_still_spend_counts_for_the_month() -> None:
    env = Env(goal_budgets={BUDGET: 10_000_000})
    env.pipeline.stall.add("creative")
    await begin(env, max_cycle_spend_micros=1_000_000, creative_budget_id=BUDGET, month_limit_micros=1_500_000)
    await hours(env, 1)
    cycle = (await env.store.list_cycles(env.goal_id))[0]
    assert await env.runtime.budgets.held_or_spent([cycle.cycle_id], env.clock() - timedelta(days=1)) == 1_000_000


@pytest.mark.asyncio
async def test_missed_times_are_never_caught_up() -> None:
    env = Env()
    await begin(env)
    env.clock.forward(days=2, minutes=70)  # the computer slept
    await round_(env)
    goal = await env.store.get_goal(env.goal_id)
    assert len(await env.store.list_cycles(env.goal_id)) == 0
    assert [one.result for one in goal.last_starts] == ["skipped"] and "asleep or off" in goal.last_starts[0].says
    assert goal.next_start_at is not None and goal.next_start_at - env.clock() <= timedelta(hours=1)
    await hours(env, 1)
    assert len(await env.store.list_cycles(env.goal_id)) == 1


@pytest.mark.asyncio
async def test_a_stopped_goal_never_starts_by_itself_and_goes_on_from_now_once_started() -> None:
    env = Env()
    await begin(env)
    await env.orch.stop_goal(env.goal_id, OWNER)
    goal = await hours(env, 5)
    assert goal.next_start_at is None and await env.store.list_cycles(env.goal_id) == []
    await env.store.reactivate_goal(env.goal_id)
    await round_(env)
    goal = await env.store.get_goal(env.goal_id)
    assert goal.next_start_at == env.clock() + timedelta(hours=1)


@pytest.mark.asyncio
async def test_a_goal_whose_cycles_are_used_up_says_so_once() -> None:
    env = Env()
    await begin(env, max_cycles=1)
    goal = await hours(env, 4)
    assert len(await env.store.list_cycles(env.goal_id)) == 1
    assert "made all that it was to make" in (goal.timetable_paused_reason or "")
    assert len([one for one in await env.notices() if "made all that it was to make" in one]) == 1


@pytest.mark.asyncio
async def test_the_owner_changes_pauses_and_ends_the_timetable() -> None:
    env = Env()
    await env.goal()
    await env.store.set_timetable(env.goal_id, {"every": "1d", "at": "09:30", "time_zone": "Europe/Berlin"})
    await round_(env)
    goal = await env.store.get_goal(env.goal_id)
    assert goal.next_start_at is not None and (goal.next_start_at.hour, goal.next_start_at.minute) == (8, 30)
    assert "The owner paused it." == (await env.store.pause_timetable(env.goal_id, "The owner paused it.")).timetable_paused_reason
    goal = await hours(env, 30)
    assert goal.next_start_at is None and await env.store.list_cycles(env.goal_id) == []
    goal = await env.store.set_timetable(env.goal_id, {"every": None})
    assert (goal.spec.every, goal.timetable_paused_reason) == (None, None)


@pytest.mark.asyncio
async def test_a_zone_that_this_computer_does_not_know_asks_instead_of_failing() -> None:
    env = Env()
    await begin(env, every="1d", at="09:00", time_zone="Mars/Base")
    goal = await env.store.get_goal(env.goal_id)
    assert "Mars/Base" in (goal.timetable_paused_reason or "")


@pytest.mark.parametrize(
    "wrong",
    [
        {"every": "5m"}, {"every": "1h", "at": "09:00", "time_zone": "UTC"}, {"every": "1d", "at": "9"},
        {"at": "09:00"}, {"month_limit_micros": 5}, {"time_zone": "UTC"}, {"every": "1d", "at": "09:00"},
    ],
)
def test_a_timetable_that_makes_no_sense_is_refused(wrong: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        check_new_goal(GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n", **wrong))


def test_a_new_goal_needs_a_known_zone_and_a_run_has_no_timetable() -> None:
    known = GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n", every="1d", at="09:00", time_zone="Asia/Kolkata")
    check_new_goal(known)
    with pytest.raises(ValueError, match="time zone"):
        check_new_goal(known.model_copy(update={"time_zone": "Mars/Base"}))
    with pytest.raises(ValueError, match="one-off run"):
        RunRequest(workspace_id=WS, content_program_id=PROG, niche="n", every="1h")
    assert replace(Goal("g", known, False, 1), stopped=True).next_start_at is None


def test_what_counts_towards_a_pause_is_not_lost_among_what_does_not() -> None:
    from salience.base.contracts import PastStart
    from salience.base.starts import _with

    spec = GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n", every="1h")
    at = datetime.fromisoformat("2026-12-24T09:00:00+00:00")
    goal = Goal("g", spec, False, 1)
    for result in ("skipped", "skipped", *["month_limit"] * 40):
        goal = _with(goal, PastStart(at, result, "x"))  # type: ignore[arg-type]
    kept = [one.result for one in goal.last_starts]
    assert kept == ["skipped"] * 2 + ["month_limit"] * 10
