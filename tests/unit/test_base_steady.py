"""A goal goes on by itself: passing trouble is tried again, setup is looked at, and only what it must is asked."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest
from temporalio.service import RPCError, RPCStatusCode

from salience.base import tries
from salience.base.contracts import TERMINAL_STATES, Cycle, Goal
from salience.base.permissions import BY_PERMISSION
from salience.base.store import Conflict
from salience.workflows.intelligence import TOOK_TOO_LONG
from support.steady import BUDGET, FEED_DOWN, OWNER, Away, Env

HTTP_503 = "The research step did not finish: source request failed with HTTP 503."


# --- Automatic tries


@pytest.mark.asyncio
async def test_a_feed_that_is_down_for_five_minutes_delays_the_cycle_and_nobody_is_asked() -> None:
    env = Env()
    env.pipeline.research = [FEED_DOWN, FEED_DOWN]
    cycle = await env.start()
    assert (cycle.state, cycle.hold_cause) == ("held", "passing")
    assert cycle.retry_at == env.clock.now + timedelta(minutes=1)
    assert (await env.lines(cycle))[-2:] == [HTTP_503, "Trying again at 09:01 UTC (1 of 3)."]

    assert (await env.tick(cycle, seconds=50)).state == "held"  # not before its time
    cycle = await env.tick(cycle, seconds=30)
    assert (cycle.state, cycle.data["auto_tries"]) == ("held", {"research": 1})
    assert (await env.lines(cycle))[-1] == "Trying again at 09:11 UTC (2 of 3)."

    cycle = await env.tick(cycle, minutes=10)
    assert cycle.state == "completed"
    assert len(set(env.pipeline.research_keys)) == 3
    assert HTTP_503 not in await env.notices()
    assert (cycle.hold_cause, cycle.retry_at) == (None, None)
    assert not {"auto_tries", "failing_since"} & set(cycle.data)
    assert cycle.data["attempts"] == {}  # none of the owner's


@pytest.mark.asyncio
async def test_a_feed_that_stays_down_asks_its_owner_once_with_what_was_tried() -> None:
    env = Env()
    env.pipeline.research = [FEED_DOWN] * 9
    cycle = await env.start()
    for minutes in (1, 10, 60):
        cycle = await env.tick(cycle, minutes=minutes, seconds=1)
    assert (cycle.state, cycle.hold_cause, cycle.retry_at) == ("held", "needs_owner", None)
    asked = f"{HTTP_503} Tried 3 times in 71 minutes."
    assert cycle.data["held_reason"] == asked
    for _ in range(5):
        cycle = await env.tick(cycle, hours=5)
    assert len(env.pipeline.research_keys) == 4
    assert [one for one in await env.notices() if "503" in one] == [asked]


@pytest.mark.asyncio
async def test_after_the_owner_resumed_it_is_tried_again_by_itself_with_new_runs() -> None:
    env = Env()
    env.pipeline.research = [FEED_DOWN] * 5
    cycle = await env.start()
    for minutes in (1, 10, 60):
        cycle = await env.tick(cycle, minutes=minutes, seconds=1)
    await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.tick(cycle)
    assert (cycle.hold_cause, (await env.lines(cycle))[-1][-9:]) == ("passing", "(1 of 3).")
    cycle = await env.tick(cycle, minutes=1)
    assert cycle.state == "completed"
    assert len(set(env.pipeline.research_keys)) == 6
    assert cycle.data["attempts"] == {"research": 1}


@pytest.mark.asyncio
async def test_a_run_that_was_asked_to_stop_has_ended_before_the_next_one_begins() -> None:
    env = Env()
    env.pipeline.stall.add("research")
    env.pipeline.slow_cancel = True
    cycle = await env.start()
    cycle = await env.tick(cycle, minutes=16)
    assert (cycle.hold_cause, cycle.data["halted_stage"]) == ("passing", "research")
    for minutes in (2, 5):  # each time it is looked at a little later
        cycle = await env.tick(cycle, minutes=minutes)
        assert (cycle.state, len(env.pipeline.research_keys)) == ("held", 1)
    env.pipeline.stall.clear()
    job_id = cycle.data["research_job_id"]
    env.pipeline._intelligence_runs[job_id] = replace(env.pipeline._intelligence_runs[job_id], state="cancelled")
    cycle = await env.tick(cycle, minutes=16)
    assert (cycle.state, len(env.pipeline.research_keys)) == ("completed", 2)


@pytest.mark.asyncio
async def test_a_run_that_never_stops_is_told_after_an_hour() -> None:
    env = Env()
    env.pipeline.stall.add("research")
    env.pipeline.slow_cancel = True
    cycle = await env.start()
    cycle = await env.tick(cycle, minutes=16)
    for _ in range(40):
        cycle = await env.tick(cycle, minutes=2)
    assert cycle.hold_cause == "needs_owner" and "still goes on" in cycle.data["held_reason"]
    assert len(env.pipeline.research_keys) == 1


@pytest.mark.asyncio
async def test_a_run_that_ended_well_after_it_was_given_up_is_kept() -> None:
    env = Env()
    env.pipeline.stall.add("research")
    env.pipeline.slow_cancel = True
    cycle = await env.start()
    cycle = await env.tick(cycle, minutes=16)
    env.pipeline.stall.clear()
    job_id = cycle.data["research_job_id"]
    env.pipeline._intelligence_runs[job_id] = replace(env.pipeline._intelligence_runs[job_id], state="succeeded")
    cycle = await env.tick(cycle, minutes=2)
    assert (cycle.state, len(env.pipeline.research_keys)) == ("completed", 1)


@pytest.mark.asyncio
async def test_the_older_creative_step_never_tries_again_by_itself() -> None:
    env = Env(goal_budgets={BUDGET: 1_000_000})
    env.pipeline.creative_state, env.pipeline.creative_denial = "failed", TOOK_TOO_LONG
    cycle = await env.start(max_cycle_spend_micros=1000, creative_budget_id=BUDGET)
    assert (cycle.stage, cycle.hold_cause, cycle.retry_at) == ("creative", "needs_owner", None)
    await env.tick(cycle, times=3, hours=7)
    assert [method for method, _ in env.pipeline.calls].count("start_creative") == 1


@pytest.mark.asyncio
async def test_two_processes_that_see_the_same_time_begin_one_run() -> None:
    env = Env()
    env.pipeline.research = [FEED_DOWN]
    cycle = await env.start()
    env.clock.forward(minutes=2)
    stored = await env.store.get_cycle(cycle.cycle_id)
    # The other process has read the cycle, and saves after this one.
    assert await env.orch._try_again(cycle.cycle_id) == 1
    with pytest.raises(Conflict):
        await env.store.save_cycle(replace(stored, state="running"), [])
    assert await env.orch._try_again(cycle.cycle_id) == 0
    cycle = await env.tick(cycle)
    assert (cycle.state, len(env.pipeline.research_keys)) == ("completed", 2)


@pytest.mark.asyncio
async def test_a_time_from_a_clock_that_was_wrong_has_come() -> None:
    env = Env()
    env.pipeline.research = [FEED_DOWN]
    cycle = await env.start()
    env.clock.now -= timedelta(days=300)
    assert (await env.tick(cycle)).state == "completed"


@pytest.mark.asyncio
async def test_a_stopped_goal_is_not_tried_again_but_stopped() -> None:
    env = Env()
    env.pipeline.research = [FEED_DOWN]
    cycle = await env.start()
    await env.orch.stop_goal(env.goal_id, OWNER)
    cycle = await env.tick(cycle, minutes=2)
    assert (cycle.state, len(env.pipeline.research_keys)) == ("stopped", 1)


# --- What has to be set up


NOT_USABLE = {"state": "failed", "denial_reason": "HTTP 403", "failure_code": "feeds_not_usable"}


@pytest.mark.asyncio
async def test_what_has_to_be_set_up_is_told_once_and_goes_on_when_its_check_passes() -> None:
    ready: list[bool] = []
    asked: list[str] = []

    async def feeds(goal: Goal) -> bool:
        asked.append(goal.goal_id)
        return bool(ready)

    env = Env(setup={"feeds": feeds})
    env.pipeline.research = [NOT_USABLE]
    cycle = await env.start()
    assert (cycle.hold_cause, cycle.retry_at) == ("needs_setup", env.clock.now + timedelta(minutes=5))
    lines = await env.lines(cycle)
    for _ in range(20):
        cycle = await env.tick(cycle, minutes=5)
    assert len(asked) == 20 and len(env.pipeline.research_keys) == 1
    assert await env.lines(cycle) == lines and len(await env.notices()) == 1
    ready.append(True)
    cycle = await env.tick(cycle, minutes=5)
    assert cycle.state == "completed"
    assert "It is tried again by itself, to see whether what was missing is there now." in await env.lines(cycle)


@pytest.mark.asyncio
async def test_what_nobody_here_can_check_is_tried_an_hour_later_three_times_at_most() -> None:
    env = Env()
    env.pipeline.research = [NOT_USABLE] * 9
    cycle = await env.start()
    assert cycle.retry_at == env.clock.now + timedelta(hours=1)
    for _ in range(12):
        cycle = await env.tick(cycle, minutes=61)
    assert (cycle.hold_cause, len(env.pipeline.research_keys)) == ("needs_owner", 4)
    assert len([one for one in await env.notices() if "403" in one]) == 2  # what is missing, and the question at last


@pytest.mark.asyncio
async def test_a_check_that_breaks_counts_as_not_there_yet() -> None:
    async def broken(goal: Goal) -> bool:
        raise RuntimeError("secret-address")

    env = Env(setup={"feeds": broken})
    env.pipeline.research = [NOT_USABLE]
    cycle = await env.start()
    cycle = await env.tick(cycle, minutes=6)
    assert (cycle.state, len(env.pipeline.research_keys)) == ("held", 1)


# --- Nothing to work with


@pytest.mark.asyncio
async def test_research_that_found_nothing_ends_the_cycle_saying_why() -> None:
    env = Env()
    env.pipeline.research = [{"state": "succeeded", "opportunity_ids": []}]
    cycle = await env.start()
    assert cycle.state == "ended_empty" and "ended_empty" in TERMINAL_STATES
    assert (await env.lines(cycle))[-1] == "Research found nothing worth making."
    assert (await env.panic.status((await env.store.get_goal(env.goal_id)).spec.workspace_id)).all_quiet
    with pytest.raises(ValueError, match="only a held cycle"):
        await env.orch.resume(cycle.cycle_id, OWNER)


# --- The database or Temporal is away


async def parked(env: Env, cycle: Cycle, away: Away, *reads: tuple[Any, str]) -> Cycle:
    """Three rounds in a row fail to reach something, and then it is back."""
    for thing, name in reads:
        away.begin(thing, name)
    cycle = await env.tick(cycle, times=3)
    away.end()
    assert (cycle.state, cycle.hold_cause) == ("held", "passing")
    return cycle


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", ["evidence", "create"])
@pytest.mark.parametrize("answer", ["approve", "reject", "expire", None])
async def test_an_outage_at_a_gate_keeps_the_question_and_its_answer(monkeypatch, gate: str, answer: str | None) -> None:
    env = Env()
    cycle = await env.start("approval")
    if gate == "create":
        await env.decide(cycle)
        cycle = await env.tick(cycle)
    request = await env.request(cycle)
    asked = len(await env.store.list_approvals())
    cycle = await parked(env, cycle, Away(monkeypatch), (env.store, "get_approval"))
    assert cycle.pending_approval_id == request.approval_id
    if answer in ("approve", "reject"):
        await env.decide(cycle, answer)
    elif answer == "expire":
        env.clock.forward(days=2)
    cycle = await env.tick(cycle, minutes=2)
    assert [a.approval_id for a in await env.store.list_approvals()].index(request.approval_id) == asked - 1
    evidence = [a for a in await env.store.list_approvals() if a.gate == gate]
    assert len(evidence) == 1
    if answer == "approve":
        assert cycle.stage != f"{gate}_gate"
    elif answer == "reject":
        assert cycle.state == "rejected"
    elif answer == "expire":
        assert (cycle.state, cycle.hold_cause) == ("held", "needs_owner") and "expired" in cycle.data["held_reason"]
    else:
        assert (cycle.state, cycle.pending_approval_id) == ("waiting", request.approval_id)


@pytest.mark.asyncio
async def test_an_answer_ends_the_wait_for_the_next_look(monkeypatch) -> None:
    env = Env()
    cycle = await env.start("approval")
    away = Away(monkeypatch)
    for minutes in (1, 10):
        cycle = await parked(env, cycle, away, (env.store, "get_approval"))
        env.clock.forward(minutes=minutes)
    cycle = await parked(env, cycle, away, (env.store, "get_approval"))
    assert cycle.retry_at is not None and cycle.retry_at - env.clock.now > timedelta(minutes=55)
    await env.decide(cycle)
    # As the route does after every answer.
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage, cycle.retry_at) == ("waiting", "create_gate", None)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["research", "creative", "publication"])
async def test_an_outage_in_a_running_step_looks_at_the_same_run_again(monkeypatch, stage: str) -> None:
    from salience.base.contracts import PublishTarget

    account = PublishTarget(publisher_account_id=BUDGET, budget_id=BUDGET)
    env = Env(goal_budgets={BUDGET: 1_000_000})
    env.pipeline.stall.add(stage)
    cycle = await env.start("autonomous", max_cycle_spend_micros=1000, creative_budget_id=BUDGET, publish=account)
    assert (cycle.state, cycle.stage) == ("running", stage)
    getter = {"research": "get_intelligence", "creative": "get_creative", "publication": "get_publication"}[stage]
    calls = list(env.pipeline.calls)
    for wait in (1, 10):
        cycle = await parked(env, cycle, Away(monkeypatch), (env.pipeline, getter))
        cycle = await env.tick(cycle, minutes=wait)
        assert cycle.state == "running"
    assert env.pipeline.calls == calls  # nothing was started a second time
    assert "auto_tries" not in cycle.data
    runs = {
        "research": env.pipeline._intelligence_runs,
        "creative": env.pipeline._creative_runs,
        "publication": env.pipeline._publication_runs,
    }[stage]
    env.pipeline.stall.clear()
    job_id = cycle.data[f"{stage}_job_id"]
    runs[job_id] = replace(runs[job_id], state="succeeded")
    assert (await env.tick(cycle)).state == "completed"


@pytest.mark.asyncio
async def test_an_outage_while_a_run_is_ordered_orders_the_same_one_again(monkeypatch) -> None:
    env = Env()
    await env.goal()
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    error = RuntimeError("Failed client connect: Server connection error")
    booked: list[str] = []

    async def away(**asked: Any) -> Any:
        booked.append(asked["idempotency_key"])
        raise error

    monkeypatch.setattr(env.pipeline, "start_intelligence", away)
    cycle = await env.tick(cycle, times=3)
    assert cycle.hold_cause == "passing"
    monkeypatch.undo()
    cycle = await env.tick(cycle, minutes=1)
    assert cycle.state == "completed"
    assert set(booked) == set(env.pipeline.research_keys) and len(env.pipeline.research_keys) == 1


@pytest.mark.asyncio
async def test_an_outage_that_lasts_asks_the_owner_and_a_resume_only_looks_again(monkeypatch) -> None:
    env = Env()
    cycle = await env.start("approval")
    away = Away(monkeypatch)
    for minutes in (1, 10, 60):
        cycle = await parked(env, cycle, away, (env.store, "get_approval"))
        env.clock.forward(minutes=minutes)
    away.begin(env.store, "get_approval")
    cycle = await env.tick(cycle, times=4)
    away.end()
    assert (cycle.hold_cause, cycle.retry_at) == ("needs_owner", None)
    assert cycle.data["held_reason"].startswith(tries.OUT_OF_REACH + " Tried 3 times in ")
    assert len([one for one in await env.notices() if tries.OUT_OF_REACH in one]) == 1
    await env.decide(cycle, "reject")
    await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.tick(cycle)
    assert (cycle.state, cycle.data["attempts"]) == ("rejected", {})


@pytest.mark.asyncio
async def test_a_second_outage_days_later_is_counted_anew(monkeypatch) -> None:
    env = Env()
    cycle = await env.start("approval", approval_ttl_seconds=2_000_000)
    away = Away(monkeypatch)
    for _ in range(5):
        cycle = await parked(env, cycle, away, (env.store, "get_approval"))
        assert (await env.lines(cycle))[-1].endswith("(1 of 3).")
        cycle = await env.tick(cycle, minutes=2)
        env.clock.forward(days=1)
    assert cycle.state == "waiting"


@pytest.mark.parametrize(
    ("error", "passes"),
    [
        (RPCError("away", RPCStatusCode.UNAVAILABLE, b""), True),
        (RPCError("slow", RPCStatusCode.DEADLINE_EXCEEDED, b""), True),
        (RPCError("no", RPCStatusCode.PERMISSION_DENIED, b""), False),
        (ConnectionRefusedError(), True),
        (RuntimeError("Failed client connect: no"), True),
        (RuntimeError("a fault of ours"), False),
        (KeyError("x"), False),
    ],
)
def test_only_what_could_not_be_reached_is_an_outage(error: Exception, passes: bool) -> None:
    assert tries.is_outage(error) is passes
    wrapped = ValueError("could not")
    wrapped.__cause__ = error
    assert tries.is_outage(wrapped) is passes


@pytest.mark.asyncio
async def test_the_time_of_the_next_try_is_kept_by_the_store_alone() -> None:
    # Everything that a restart leaves is the store, so another process goes on at the same time.
    env = Env()
    env.pipeline.research = [FEED_DOWN]
    cycle = await env.start()
    again = Env()
    again.store, again.clock = env.store, env.clock
    orch = type(env.orch)(
        store=env.store, control=env.pipeline, approvals=env.approvals, evidence=env.evidence,
        budgets=env.runtime.budgets, clock=env.clock,
    )
    env.clock.forward(seconds=30)
    await orch.tick()
    assert (await env.store.get_cycle(cycle.cycle_id)).retry_at == cycle.retry_at
    env.clock.forward(seconds=31)
    await orch.tick()
    assert (await env.store.get_cycle(cycle.cycle_id)).state == "completed"
    assert isinstance(cycle.retry_at, datetime)


# --- The record


@pytest.mark.asyncio
async def test_a_whole_cycle_leaves_a_chain_that_fits_with_who_decided_what() -> None:
    from salience.base.contracts import PublishTarget
    from salience.base.record import check_all
    from support.steady import WS

    account = PublishTarget(publisher_account_id=BUDGET, budget_id=BUDGET)
    env = Env(goal_budgets={BUDGET: 1_000_000})
    cycle = await env.start("autonomous", max_cycle_spend_micros=1000, creative_budget_id=BUDGET, publish=account)
    assert cycle.state == "completed"
    record = env.runtime.record
    assert record is not None and await check_all(record, WS) is None
    assert [(one.kind, one.who) for one in await record.entries(WS)] == [
        ("permission", "owner"), ("decision", "ai:no-checks"), ("decision", BY_PERMISSION), ("paid_start", "base"), ("paid_outcome", "base"),
        ("decision", "ai:no-checks"), ("public_start", "base"), ("public_outcome", "base"),
    ]
    env.pipeline.stall.add("research")
    second = await env.orch.start_cycle(env.goal_id, OWNER)
    await env.orch.end(second.cycle_id, OWNER)
    await env.orch.stop_goal(env.goal_id, OWNER)
    assert [(one.kind, one.who, one.says) for one in (await record.entries(WS))[-3:]] == [
        ("stop", "owner", "The owner ended this cycle."), ("stop", "owner", "The goal was stopped."),
        ("permission", "owner", "What was allowed ahead of time for making a video was taken back."),
    ]


@pytest.mark.asyncio
async def test_every_notification_carries_the_newest_entry() -> None:
    from salience.base.notifications import deliver_pending
    from support.steady import WS

    sent: list[Any] = []

    class Keeps:
        async def send(self, notification: Any) -> None:
            sent.append(notification)

    env = Env()
    await env.start("approval")
    record = env.runtime.record
    assert record is not None
    await deliver_pending(env.store, [Keeps()], sent=set(), record=record)
    assert "record" not in sent[0].detail  # nothing is in the record yet
    await env.orch.stop_goal(env.goal_id, OWNER)
    await env.orch.tick()
    await deliver_pending(env.store, [Keeps()], sent=set(), record=record)
    newest = await record.latest(WS)
    assert newest is not None and sent[-1].detail["record"] == {"seq": newest.seq, "sha256": newest.sha256}


# --- Reminders


@pytest.mark.asyncio
async def test_a_person_is_told_when_asked_once_at_half_the_time_and_when_it_ran_out() -> None:
    env = Env()
    cycle = await env.start("approval", approval_ttl_seconds=7200)
    for _ in range(80):
        cycle = await env.tick(cycle, minutes=2)
    notices = await env.notices()
    assert notices == [
        "Waiting for a person to check the research claims.",
        "Still waiting for a person to check the research claims. The time for it runs out at 11:00 UTC on 24 December.",
        "The request for the evidence check expired before anyone answered.",
    ]
    assert cycle.hold_cause == "needs_owner"
    # The next request is another one, with its own three.
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    await env.tick(cycle, minutes=61)
    assert len(await env.notices()) == 5


@pytest.mark.asyncio
async def test_the_reminder_tells_the_time_in_the_goals_own_zone() -> None:
    env = Env()
    cycle = await env.start("approval", every="1d", at="09:00", time_zone="Asia/Kolkata")
    await env.tick(cycle, hours=13)
    assert (await env.notices())[-1].endswith("runs out at 14:30 on 25 December.")


@pytest.mark.asyncio
async def test_a_cycle_that_another_process_has_put_off_again_is_left_alone() -> None:
    env = Env()
    env.pipeline.research = [FEED_DOWN]
    cycle = await env.start()
    assert await env.orch._try_again(cycle.cycle_id) == 0
    assert await env.store.get_cycle(cycle.cycle_id) == cycle


@pytest.mark.asyncio
async def test_a_stopped_goal_that_waits_for_setup_is_stopped_all_the_same() -> None:
    async def never(goal: Goal) -> bool:
        return False

    env = Env(setup={"feeds": never})
    env.pipeline.research = [NOT_USABLE]
    cycle = await env.start()
    await env.orch.stop_goal(env.goal_id, OWNER)
    assert (await env.tick(cycle, minutes=6)).state == "stopped"


@pytest.mark.asyncio
async def test_a_feed_that_fails_after_an_outage_is_begun_anew(monkeypatch) -> None:
    env = Env()
    env.pipeline.stall.add("research")
    cycle = await env.start()
    cycle = await parked(env, cycle, Away(monkeypatch), (env.pipeline, "get_intelligence"))
    job_id = cycle.data["research_job_id"]
    run = env.pipeline._intelligence_runs[job_id]
    env.pipeline._intelligence_runs[job_id] = replace(
        run, state="failed", output={**run.output, "denial_reason": "HTTP 503", "failure_code": "feeds_unreachable"}
    )
    env.pipeline.stall.clear()
    cycle = await env.tick(cycle, minutes=1)
    assert (cycle.hold_cause, "parked" in cycle.data) == ("passing", False)
    cycle = await env.tick(cycle, minutes=2)
    assert (cycle.state, len(env.pipeline.research_keys)) == ("completed", 2)


# --- Who says yes to real research


RELEVANCE = {
    "outcome": "kept", "found": 3, "about": 2, "not_about": 1, "unchecked": 0, "not_considered": 0, "left_out": [],
    "topic_meaning": "n", "judge_id": "j",
}


def with_proof(env: Env) -> None:
    for claim in env.evidence._claims.values():
        claim["proof"] = {
            "label": "one_source", "quote": claim["text"], "said_by": "Herald", "address": "https://h.example/a",
            "published_at": "2026-12-20T08:00:00+00:00", "sources": [],
        }
    env.pipeline.research_relevance = RELEVANCE
    env.pipeline.research_reading = {
        "has_judge": True, "from_pages": True, "read": 1, "headline_only": 0, "not_read": 0, "reasons": {},
        "articles": [
            {"title": "T", "publisher": "Herald", "address": "https://h.example/a", "state": "read", "reason": ""}
        ],
        "copies": 0, "not_considered": 0, "not_judged": 0, "already_turned_down": 0, "confirmed": 0, "one_source": 1,
        "disputed": 0, "not_checked": 0,
    }


@pytest.mark.asyncio
async def test_with_real_judges_the_checks_say_yes_and_the_older_step_that_pays_asks_a_person() -> None:
    env = Env(goal_budgets={BUDGET: 1_000_000})
    with_proof(env)
    cycle = await env.start("autonomous", may_pay=False, max_cycle_spend_micros=1000, creative_budget_id=BUDGET)
    evidence, create = await env.store.list_approvals()
    assert (evidence.gate, evidence.decided_by) == ("evidence", "checks"), await env.lines(cycle)
    assert "Each claim has the exact words of an article" in (evidence.reason or "")
    assert (create.gate, create.approver_kind, create.status) == ("create", "person", "pending")
    assert [method for method, _ in env.pipeline.calls].count("start_creative") == 0


@pytest.mark.asyncio
async def test_the_older_step_that_costs_nothing_goes_on_with_real_research() -> None:
    env = Env()
    with_proof(env)
    cycle = await env.start("autonomous")
    assert cycle.state == "completed"
    assert {one.decided_by for one in await env.store.list_approvals()} == {"checks"}
