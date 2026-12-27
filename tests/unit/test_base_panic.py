import asyncio
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from temporalio.service import RPCError, RPCStatusCode

from salience.told import Refused
from salience.base.approvals import ApprovalService, NoChecksReviewer
from salience.base.budgets import InMemoryBudgets
from salience.base.contracts import Actor, Cycle, GoalSpec, PublishTarget
from salience.base.orchestrator import Orchestrator
from salience.base.panic import PanicService, StopAllResult, UnknownWorkspace, WorkingCycle, WorkspaceStatus
from salience.base.store_memory import InMemoryBaseStore, InMemoryEvidence
from support.allowed import PaysAsItLikes
from support.base_fakes import FakePipeline

OWNER = Actor("owner")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
WS = "00000000-0000-4000-8000-000000000001"
PROG = "00000000-0000-4000-8000-000000000002"
BUDGET = "00000000-0000-4000-8000-000000000003"
OTHER_WS = "00000000-0000-4000-8000-000000000011"
OTHER_PROG = "00000000-0000-4000-8000-000000000012"
PUBLISH = PublishTarget(
    publisher_account_id="00000000-0000-4000-8000-000000000004",
    budget_id="00000000-0000-4000-8000-000000000005",
)
SPENDING = {"publish": PUBLISH, "max_cycle_spend_micros": 1_000_000, "creative_budget_id": BUDGET}
STOPPED_ALL = "Everything in this workspace was stopped by owner: the bill looked wrong."
NO_GOALS = "This workspace has no goals. Check the workspace id."


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 21, 12, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Env:
    clock: Clock
    store: InMemoryBaseStore
    pipeline: FakePipeline
    budgets: InMemoryBudgets
    orch: Orchestrator
    panic: PanicService
    evidence: InMemoryEvidence
    approvals: ApprovalService

    def starts(self) -> list[str]:
        return [method for method, _ in self.pipeline.calls if method.startswith("start_")]


def build(store_cls: type = InMemoryBaseStore) -> Env:
    clock = Clock()
    store = store_cls(clock=clock)
    evidence = InMemoryEvidence()
    pipeline = FakePipeline(evidence)
    for workspace, program in ((WS, PROG), (OTHER_WS, OTHER_PROG)):
        # An ordinary topic: every research run proposes this claim again.
        pipeline.stable_claims.add(evidence.add(workspace, program, "a supported claim", supporting=1))
        pipeline.register(workspace, program, "n")
    approvals = ApprovalService(store, ai=NoChecksReviewer(), evidence=evidence, clock=clock)
    budgets = InMemoryBudgets({BUDGET: 100_000_000}, store=store, clock=clock)
    orch = Orchestrator(
        store=store, control=pipeline, approvals=approvals, evidence=evidence, budgets=budgets, clock=clock,
        permissions=PaysAsItLikes(clock),
    )
    panic = PanicService(store=store, orchestrator=orch, control=pipeline, budgets=budgets, clock=clock)
    return Env(clock, store, pipeline, budgets, orch, panic, evidence, approvals)


async def goal(env: Env, niche: str, *, workspace: str = WS, program: str = PROG, **kwargs) -> str:
    kwargs.setdefault("mode", "autonomous")
    spec = GoalSpec(workspace_id=workspace, content_program_id=program, niche=niche, **kwargs)
    return (await env.store.create_goal(spec)).goal_id


async def run(env: Env, goal_id: str) -> Cycle:
    cycle = await env.orch.start_cycle(goal_id, OWNER)
    return await env.orch.run_until_blocked(cycle.cycle_id)


async def making_the_video(env: Env, goal_id: str) -> Cycle:
    env.pipeline.stall.add("creative")
    cycle = await run(env, goal_id)
    assert (cycle.state, cycle.stage) == ("running", "creative")
    return cycle


# The steps whose run can be asked to stop, by what the status says they are doing.
STOPPABLE = pytest.mark.parametrize(
    ("stage", "doing"), [("research", "Researching"), ("creative", "Making the video")], ids=["research", "creative"]
)
CANCELS = {"research": "cancel_intelligence", "creative": "cancel_creative"}


async def in_flight(env: Env, goal_id: str, stage: str) -> tuple[Cycle, str, dict[str, Any]]:
    """A cycle whose `stage` run is still going, with that run's id and the fake pipeline's runs of the stage."""
    env.pipeline.stall.add(stage)
    cycle = await run(env, goal_id)
    assert (cycle.state, cycle.stage) == ("running", stage)
    if stage == "research":
        return cycle, cycle.data["research_job_id"], env.pipeline._intelligence_runs
    return cycle, cycle.data["creative_job_id"], env.pipeline._creative_runs


async def waiting_for_person(env: Env, goal_id: str) -> Cycle:
    cycle = await run(env, goal_id)
    assert (cycle.state, cycle.stage) == ("waiting", "evidence_gate")
    return cycle


async def held_at_research(env: Env, goal_id: str) -> Cycle:
    env.pipeline.start_errors = {"start_intelligence": Refused("the program is paused")}
    cycle = await run(env, goal_id)
    env.pipeline.start_errors = {}
    assert (cycle.state, cycle.stage) == ("held", "research")
    return cycle


def assert_plain(sentences: list[str]) -> None:
    for sentence in sentences:
        assert sentence.endswith("."), sentence
        assert not UUID.search(sentence), sentence


@pytest.mark.asyncio
async def test_stop_all_stops_every_goal_and_cycle() -> None:
    env = build()
    making = await goal(env, "gardens", **SPENDING)
    asking = await goal(env, "kitchens", mode="approval", publish=PUBLISH)
    elsewhere = await goal(env, "elsewhere", workspace=OTHER_WS, program=OTHER_PROG, mode="approval", publish=PUBLISH)
    running = await making_the_video(env, making)
    waiting = await waiting_for_person(env, asking)
    held = await held_at_research(env, asking)
    other = await waiting_for_person(env, elsewhere)
    notes_before = len(await env.store.list_notifications())

    result = await env.panic.stop_all(WS, OWNER, "the bill looked wrong")

    assert replace(result, work=[]) == StopAllResult(goals_stopped=2, cycles_stopped=3, failures=[])
    assert (await env.store.get_goal(making)).stopped and (await env.store.get_goal(asking)).stopped
    assert not (await env.store.get_goal(elsewhere)).stopped
    for cycle in (running, waiting, held):
        assert (await env.store.get_cycle(cycle.cycle_id)).state == "stopped"
    assert (await env.store.get_cycle(other.cycle_id)).state == "waiting"
    job_id = running.data["creative_job_id"]
    assert env.pipeline._creative_runs[job_id].state == "cancelled"
    assert (await env.store.get_approval(waiting.pending_approval_id)).status == "cancelled"
    assert (await env.store.get_approval(other.pending_approval_id)).status == "pending"
    # The stopped cycle's budget is closed at once, not on the next tick.
    assert env.budgets._cycles[running.cycle_id].open is False
    # One notification for the whole stop, not one per cycle.
    new_notes = (await env.store.list_notifications())[notes_before:]
    assert [(n.workspace_id, n.cycle_id, n.kind, n.summary) for n in new_notes] == [
        (WS, None, "stopped_all", STOPPED_ALL)
    ]
    timeline = [e.summary for e in await env.store.list_events(running.cycle_id)]
    assert "The owner stopped everything in this workspace: the bill looked wrong." in timeline
    assert "The creative step was asked to stop." in timeline
    assert_plain(timeline)
    with pytest.raises(ValueError):
        await env.orch.start_cycle(making, OWNER)


@pytest.mark.asyncio
async def test_person_rejection_survives_stop_all_before_the_cycle_advances() -> None:
    env = build()
    goal_id = await goal(env, "gardens", mode="approval", publish=PUBLISH)
    cycle = await waiting_for_person(env, goal_id)
    approval = await env.store.get_approval(cycle.pending_approval_id)
    (claim_id,) = [c["claim_id"] for c in approval.subject["claims"]]
    await env.approvals.decide(
        approval.approval_id,
        actor=Actor("reviewer", "robin"),
        action="reject",
        reason="wrong",
        subject_sha256=approval.subject_sha256,
        rejected_claim_ids=[claim_id],
    )

    await env.panic.stop_all(WS, OWNER, "panic")

    assert (await env.store.get_cycle(cycle.cycle_id)).state == "stopped"
    assert claim_id in env.evidence.rejected
    assert claim_id not in env.evidence.verified


@pytest.mark.asyncio
async def test_stop_all_needs_the_owner_and_a_reason() -> None:
    env = build()
    goal_id = await goal(env, "gardens", mode="approval", publish=PUBLISH)
    cycle = await waiting_for_person(env, goal_id)
    with pytest.raises(PermissionError):
        await env.panic.stop_all(WS, Actor("reviewer", "robin"), "panic")
    with pytest.raises(ValueError):
        await env.panic.stop_all(WS, OWNER, "   ")
    assert not (await env.store.get_goal(goal_id)).stopped
    assert (await env.store.get_cycle(cycle.cycle_id)).state == "waiting"


@pytest.mark.asyncio
async def test_stop_all_is_idempotent() -> None:
    env = build()
    goal_id = await goal(env, "gardens", mode="approval", publish=PUBLISH)
    await waiting_for_person(env, goal_id)
    first = await env.panic.stop_all(WS, OWNER, "the bill looked wrong")
    assert replace(first, work=[]) == StopAllResult(goals_stopped=1, cycles_stopped=1, failures=[])
    notes = len(await env.store.list_notifications())

    again = await env.panic.stop_all(WS, OWNER, "still worried")

    assert replace(again, work=[]) == StopAllResult(goals_stopped=0, cycles_stopped=0, failures=[])
    assert len(await env.store.list_notifications()) == notes


@pytest.mark.asyncio
async def test_stop_all_again_asks_only_the_runs_it_could_not_ask_before() -> None:
    env = build()
    env.pipeline.slow_cancel = True
    finished = await run(env, await goal(env, "finished", mode="research_only"))
    reached, reached_job, _ = await in_flight(env, await goal(env, "reached", **SPENDING), "research")
    missed, missed_job, _ = await in_flight(env, await goal(env, "missed", **SPENDING), "research")
    working = env.pipeline.cancel_intelligence

    async def misses_one(job_id):
        if job_id == missed_job:
            raise RPCError("workflow service unavailable", RPCStatusCode.UNAVAILABLE, b"")
        return await working(job_id)

    env.pipeline.cancel_intelligence = misses_one
    await env.panic.stop_all(WS, OWNER, "the bill looked wrong")
    env.pipeline.cancel_intelligence = working
    notes = len(await env.store.list_notifications())
    before = {c.cycle_id: await env.store.list_events(c.cycle_id) for c in (finished, reached)}

    again = await env.panic.stop_all(WS, OWNER, "still worried")

    # Nothing more was stopped, so nothing is counted or notified; the run that was missed has been asked.
    assert replace(again, work=[]) == StopAllResult(goals_stopped=0, cycles_stopped=0, failures=[])
    assert len(await env.store.list_notifications()) == notes
    cancelled = [job for method, job in env.pipeline.calls if method == "cancel_intelligence"]
    assert cancelled == [reached_job, missed_job]
    assert {cycle_id: await env.store.list_events(cycle_id) for cycle_id in before} == before
    assert (await env.store.list_events(missed.cycle_id))[-1].summary == "The research step was asked to stop."
    assert sorted(w.sentence for w in (await env.panic.status(WS)).working) == [
        "Researching; asked to stop just now.", "Researching; asked to stop just now.",
    ]


class FailingStore(InMemoryBaseStore):
    """Fails to stop one goal, with that goal's id in the error."""

    fail_goal: str | None = None

    async def stop_goal(self, goal_id, *, who="owner"):
        if goal_id == self.fail_goal:
            raise RuntimeError(f"the database lost goal {goal_id}")
        return await super().stop_goal(goal_id, who=who)


@pytest.mark.asyncio
async def test_stop_all_continues_past_one_failure() -> None:
    env = build(FailingStore)
    broken = await goal(env, "broken", mode="approval", publish=PUBLISH)
    fine = await goal(env, "fine", mode="approval", publish=PUBLISH)
    env.store.fail_goal = broken
    broken_cycle = await waiting_for_person(env, broken)
    fine_cycle = await waiting_for_person(env, fine)

    result = await env.panic.stop_all(WS, OWNER, "panic")

    assert result.failures == ["One goal could not be stopped: there was an error inside this system."]
    assert_plain(result.failures)
    assert result.goals_stopped == 1
    assert (await env.store.get_goal(fine)).stopped
    assert (await env.store.get_cycle(fine_cycle.cycle_id)).state == "stopped"
    # The goal that failed still has its cycles ended, so nothing of it keeps running.
    assert not (await env.store.get_goal(broken)).stopped
    assert (await env.store.get_cycle(broken_cycle.cycle_id)).state == "stopped"
    assert result.cycles_stopped == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("held_start", ["start_intelligence", "start_creative"])
async def test_stop_all_during_runner_step_starts_nothing(held_start: str) -> None:
    env = build()
    goal_id = await goal(env, "gardens", **SPENDING)
    env.pipeline.stall = {"creative"}
    release = asyncio.Event()
    env.pipeline.hold_starts = {held_start: release}
    cycle = await env.orch.start_cycle(goal_id, OWNER)
    runner = asyncio.create_task(env.orch.run_until_blocked(cycle.cycle_id))
    # The runner is now inside a start call, holding the cycle lock, with later steps queued behind it.
    await asyncio.wait_for(env.pipeline.holding.wait(), timeout=5)
    starts_before_stop = env.starts()
    assert starts_before_stop[-1] == held_start

    stopper = asyncio.create_task(env.panic.stop_all(WS, OWNER, "panic"))
    for _ in range(100):
        if (await env.store.get_goal(goal_id)).stopped:
            break
        await asyncio.sleep(0)
    assert (await env.store.get_goal(goal_id)).stopped
    release.set()
    result, _ = await asyncio.wait_for(asyncio.gather(stopper, runner), timeout=5)
    await env.orch.tick()

    assert env.starts() == starts_before_stop
    assert replace(result, work=[]) == StopAllResult(goals_stopped=1, cycles_stopped=1, failures=[])
    stopped = await env.store.get_cycle(cycle.cycle_id)
    assert stopped.state == "stopped"
    if held_start == "start_creative":
        # The creative run that started just before the stop was asked to stop.
        assert env.pipeline._creative_runs[stopped.data["creative_job_id"]].state == "cancelled"


@STOPPABLE
@pytest.mark.asyncio
async def test_status_reports_a_run_asked_to_stop_until_it_has_ended(stage: str, doing: str) -> None:
    env = build()
    env.pipeline.slow_cancel = True
    goal_id = await goal(env, "gardens", **SPENDING)
    running, job_id, runs = await in_flight(env, goal_id, stage)
    spent = None
    if stage == "creative":
        spent = 420_000
        env.budgets.record_spend(running.cycle_id, spent)
    await env.panic.stop_all(WS, OWNER, "the bill looked wrong")
    assert (CANCELS[stage], job_id) in env.pipeline.calls
    assert runs[job_id].state == "running"

    env.clock.now += timedelta(seconds=30)
    status = await env.panic.status(WS)
    assert status.working == [
        WorkingCycle(
            cycle_id=running.cycle_id,
            goal_niche="gardens",
            stage=stage,
            state="stopped",
            sentence=f"{doing}; asked to stop just now.",
            spent_micros=spent,
        )
    ]
    assert status.all_quiet is False
    assert status.counts == {"stopped": 1}
    assert status.spent_today_micros == (spent or 0)

    env.clock.now += timedelta(seconds=30)
    status = await env.panic.status(WS)
    assert [w.sentence for w in status.working] == [f"{doing}; asked to stop 1 minute ago."]

    env.clock.now += timedelta(seconds=80)
    status = await env.panic.status(WS)
    assert [w.sentence for w in status.working] == [f"{doing}; asked to stop 2 minutes ago."]

    runs[job_id] = replace(runs[job_id], state="cancelled")
    status = await env.panic.status(WS)
    assert status.working == []
    assert status.all_quiet is True


@STOPPABLE
@pytest.mark.asyncio
async def test_stop_all_still_stops_when_asking_a_run_to_stop_fails(stage: str, doing: str) -> None:
    env = build()
    goal_id = await goal(env, "gardens", **SPENDING)
    running, job_id, runs = await in_flight(env, goal_id, stage)

    async def unreachable(job):
        raise RPCError("workflow service unavailable", RPCStatusCode.UNAVAILABLE, b"")

    setattr(env.pipeline, CANCELS[stage], unreachable)

    result = await env.panic.stop_all(WS, OWNER, "panic")

    assert replace(result, work=[]) == StopAllResult(goals_stopped=1, cycles_stopped=1, failures=[])
    assert (await env.store.get_cycle(running.cycle_id)).state == "stopped"
    timeline = [e.summary for e in await env.store.list_events(running.cycle_id)]
    assert f"The {stage} step could not be asked to stop; it may still be running." in timeline
    assert_plain(timeline)
    # Never quiet while the run may still be going: it stays listed until a read shows it ended.
    status = await env.panic.status(WS)
    assert [w.sentence for w in status.working] == [f"{doing}; asking it to stop failed just now."]
    env.clock.now += timedelta(minutes=2)
    status = await env.panic.status(WS)
    assert [w.sentence for w in status.working] == [f"{doing}; asking it to stop failed 2 minutes ago."]
    assert status.all_quiet is False
    runs[job_id] = replace(runs[job_id], state="succeeded")
    assert (await env.panic.status(WS)).all_quiet is True


@STOPPABLE
@pytest.mark.asyncio
async def test_a_run_that_cannot_be_read_after_a_stop_is_never_called_quiet(stage: str, doing: str) -> None:
    env = build()
    goal_id = await goal(env, "gardens", **SPENDING)
    await in_flight(env, goal_id, stage)
    await env.panic.stop_all(WS, OWNER, "panic")

    async def unreadable(job):
        raise RuntimeError("database down")

    setattr(env.pipeline, "get_intelligence" if stage == "research" else "get_creative", unreadable)
    status = await env.panic.status(WS)
    assert [w.sentence for w in status.working] == [f"{doing}; asked to stop just now."]
    assert status.all_quiet is False


@STOPPABLE
@pytest.mark.asyncio
async def test_status_says_a_held_run_was_asked_to_stop_until_it_ends(stage: str, doing: str) -> None:
    env = build()
    env.pipeline.slow_cancel = True
    goal_id = await goal(env, "gardens", **SPENDING)
    running, job_id, runs = await in_flight(env, goal_id, stage)
    env.clock.now += timedelta(seconds=901)
    held = await env.orch.advance(running.cycle_id)
    assert (held.state, held.data["halted_stage"]) == ("held", stage)
    assert (CANCELS[stage], job_id) in env.pipeline.calls

    env.clock.now += timedelta(minutes=3)
    status = await env.panic.status(WS)

    assert [w.sentence for w in status.working] == [
        f"Held: The {stage} step has not finished after 15 minutes; asked to stop 3 minutes ago."
    ]
    assert_plain([w.sentence for w in status.working])
    runs[job_id] = replace(runs[job_id], state="cancelled")
    assert [w.sentence for w in (await env.panic.status(WS)).working] == [
        f"Held: The {stage} step has not finished after 15 minutes."
        # Research is free, so it goes on by itself.
        + (" It is tried again now." if stage == "research" else "")
    ]


@pytest.mark.asyncio
async def test_status_tells_of_a_stop_request_until_its_run_has_confirmed_it() -> None:
    env = build()
    env.pipeline.slow_cancel = True
    goal_id = await goal(env, "gardens", **SPENDING)
    await making_the_video(env, goal_id)
    await env.panic.stop_all(WS, OWNER, "panic")
    env.clock.now += timedelta(hours=23, minutes=59)
    assert [w.sentence for w in (await env.panic.status(WS)).working] == [
        "Making the video; asked to stop 1439 minutes ago."
    ]
    env.clock.now += timedelta(days=2)
    status = await env.panic.status(WS)
    assert [w.sentence for w in status.working] == ["Making the video; asked to stop 2 days ago."]
    assert status.all_quiet is False


@pytest.mark.asyncio
async def test_status_names_what_each_cycle_is_doing() -> None:
    env = build()
    making = await making_the_video(env, await goal(env, "making", **SPENDING))
    env.budgets.record_spend(making.cycle_id, 250_000)
    asking = await waiting_for_person(env, await goal(env, "asking", mode="approval", publish=PUBLISH))
    env.pipeline.stall = {"research"}
    researching = await run(env, await goal(env, "researching"))
    env.pipeline.stall = set()
    held = await held_at_research(env, await goal(env, "held"))
    finished = await run(env, await goal(env, "finished", mode="research_only"))
    assert finished.state == "ended_at_ceiling"
    await waiting_for_person(env, await goal(env, "elsewhere", workspace=OTHER_WS, program=OTHER_PROG, mode="approval"))

    status = await env.panic.status(WS)

    assert status.working == [
        WorkingCycle(making.cycle_id, "making", "creative", "running", "Making the video.", 250_000),
        WorkingCycle(
            asking.cycle_id, "asking", "evidence_gate", "waiting", "Waiting for a person to check the research claims.", None
        ),
        WorkingCycle(researching.cycle_id, "researching", "research", "running", "Researching.", None),
        WorkingCycle(
            held.cycle_id, "held", "research", "held", "Held: The research step could not start: the program is paused.", None
        ),
    ]
    assert status.counts == {"running": 2, "waiting": 1, "held": 1, "ended_at_ceiling": 1}
    assert status.waiting_on_person == 1
    assert status.spent_today_micros == 250_000
    assert status.all_quiet is False
    assert_plain([w.sentence for w in status.working])


@pytest.mark.asyncio
async def test_spent_today_counts_only_since_midnight_utc() -> None:
    env = build()
    env.clock.now = datetime(2026, 12, 21, 23, 30, tzinfo=UTC)
    yesterday = await making_the_video(env, await goal(env, "yesterday", **SPENDING))
    env.budgets.record_spend(yesterday.cycle_id, 100_000)
    env.clock.now = datetime(2026, 12, 22, 0, 10, tzinfo=UTC)
    today = await making_the_video(env, await goal(env, "today", **SPENDING))
    env.budgets.record_spend(today.cycle_id, 200_000)

    status = await env.panic.status(WS)

    assert status.spent_today_micros == 200_000
    assert {w.goal_niche: w.spent_micros for w in status.working} == {"yesterday": 100_000, "today": 200_000}


@pytest.mark.asyncio
async def test_status_all_quiet() -> None:
    env = build()
    finished = await run(env, await goal(env, "finished", mode="research_only"))
    assert finished.state == "ended_at_ceiling"

    status = await env.panic.status(WS)

    assert status == WorkspaceStatus(
        counts={"ended_at_ceiling": 1}, working=[], spent_today_micros=0, waiting_on_person=0, all_quiet=True
    )


@pytest.mark.asyncio
async def test_reactivated_goal_accepts_new_cycles() -> None:
    env = build()
    goal_id = await goal(env, "gardens", mode="approval", publish=PUBLISH)
    await waiting_for_person(env, goal_id)
    await env.panic.stop_all(WS, OWNER, "pause everything")
    with pytest.raises(ValueError, match="stopped"):
        await env.orch.start_cycle(goal_id, OWNER)
    starts = env.starts()
    await env.orch.tick()
    assert env.starts() == starts

    restarted = await env.store.reactivate_goal(goal_id)

    assert restarted.stopped is False
    assert (await env.store.reactivate_goal(goal_id)).revision == restarted.revision
    cycle = await waiting_for_person(env, goal_id)
    assert cycle.state == "waiting"
    assert [g.goal_id for g in await env.store.list_goals(WS)] == [goal_id]
    assert await env.store.list_goals(OTHER_WS) == []


@pytest.mark.asyncio
async def test_workspace_without_goals_is_refused_not_reported_quiet() -> None:
    env = build()
    goal_id = await goal(env, "gardens", mode="approval", publish=PUBLISH)
    cycle = await waiting_for_person(env, goal_id)
    # A goal or program id pasted instead of the workspace id must not read as "all quiet".
    for wrong in (OTHER_WS, PROG, goal_id):
        with pytest.raises(UnknownWorkspace) as raised:
            await env.panic.status(wrong)
        assert raised.value.message == NO_GOALS
        with pytest.raises(UnknownWorkspace):
            await env.panic.stop_all(wrong, OWNER, "panic")
    assert not (await env.store.get_goal(goal_id)).stopped
    assert (await env.store.get_cycle(cycle.cycle_id)).state == "waiting"
    assert [n for n in await env.store.list_notifications() if n.kind == "stopped_all"] == []


@pytest.mark.asyncio
async def test_a_tick_during_stop_all_keeps_the_owners_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tick may end a cycle first, since its goal is stopped already."""
    env = build()
    goal_id = await goal(env, "gardens", **SPENDING)
    cycle = await making_the_video(env, goal_id)
    stop_goal = env.orch.stop_goal

    async def then_tick(*args: Any, **kwargs: Any) -> Any:
        stopped = await stop_goal(*args, **kwargs)
        await env.orch.tick()
        return stopped

    monkeypatch.setattr(env.orch, "stop_goal", then_tick)
    notes_before = len(await env.store.list_notifications())

    result = await env.panic.stop_all(WS, OWNER, "the bill looked wrong")

    assert replace(result, work=[]) == StopAllResult(goals_stopped=1, cycles_stopped=1, failures=[])
    timeline = [e.summary for e in await env.store.list_events(cycle.cycle_id)]
    assert timeline[-2:] == [
        "The owner stopped everything in this workspace: the bill looked wrong.",
        "The creative step was asked to stop.",
    ]
    assert [n.summary for n in (await env.store.list_notifications())[notes_before:]] == [STOPPED_ALL]

    # The reason belongs to that stop only.
    monkeypatch.undo()
    await env.orch.stop_goal(goal_id, OWNER)
    assert env.orch._stop_lines == {}


@pytest.mark.asyncio
async def test_stop_all_stops_every_goal_before_ending_cycles() -> None:
    env = build()
    first = await goal(env, "first", **SPENDING)
    second = await goal(env, "second", mode="approval", publish=PUBLISH)
    waiting = await waiting_for_person(env, second)
    env.pipeline.stall = {"creative"}
    release = asyncio.Event()
    env.pipeline.hold_starts = {"start_creative": release}
    cycle = await env.orch.start_cycle(first, OWNER)
    runner = asyncio.create_task(env.orch.run_until_blocked(cycle.cycle_id))
    # The first goal's cycle lock is held by a paused creative start.
    await asyncio.wait_for(env.pipeline.holding.wait(), timeout=5)

    stopper = asyncio.create_task(env.panic.stop_all(WS, OWNER, "panic"))
    for _ in range(100):
        if (await env.store.get_goal(second)).stopped:
            break
        await asyncio.sleep(0)

    # The second goal is stopped while the first goal's cycle is still waiting to be ended.
    assert (await env.store.get_goal(second)).stopped
    assert (await env.store.get_goal(first)).stopped
    assert (await env.store.get_cycle(cycle.cycle_id)).state == "running"
    release.set()
    result, _ = await asyncio.wait_for(asyncio.gather(stopper, runner), timeout=5)
    assert replace(result, work=[]) == StopAllResult(goals_stopped=2, cycles_stopped=2, failures=[])
    assert (await env.store.get_cycle(cycle.cycle_id)).state == "stopped"
    assert (await env.store.get_cycle(waiting.cycle_id)).state == "stopped"


@pytest.mark.asyncio
async def test_a_last_look_that_fails_does_not_lose_what_was_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    env = build()
    await goal(env, "n")

    async def broken() -> list[str]:
        raise RuntimeError("the database is away")

    monkeypatch.setattr(env.store, "workspaces_going_on", broken)
    result = await env.panic.stop_everything(OWNER, "enough")
    assert result.goals_stopped == 1
    assert any("could not be looked whether anything new came" in one for one in result.failures)
