"""A video's cycle when things happen at the same moment, or the program ends between two steps."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from salience.base.contracts import Actor
from salience.base.orchestrator import Orchestrator
from salience.base.store_memory import InMemoryBaseStore
from salience.studio.contracts import Camera, Check
from salience.studio.production import (
    HARM_IN_DOUBT,
    NOBODY_IS_HARMED,
    ChooseTake,
    ConfirmWords,
    LockShot,
    RedoShot,
    SetLook,
    SetMusic,
    SetShot,
    SetVoice,
    recipe,
    shot_part,
)
from salience.studio.store import Ending
from salience.told import Conflict
from support.studio_productions import ORDER, card, option
from support.video_pipeline import BUDGET, OWNER, PUBLISH, SHOTS, WS, Env, build

SPENDING: dict[str, Any] = {"max_cycle_spend_micros": 5_000_000, "creative_budget_id": BUDGET}
NO_CLIP = {"state": "denied", "denial_reason": "No clip was good."}
TURNED_DOWN = "This video was just turned down, so it is not changed. Start a new one instead."


class Failing(InMemoryBaseStore):
    """`fails` says for which saves the database is away."""

    fails: Any = staticmethod(lambda cycle: False)

    async def save_cycle(self, cycle: Any, events: Any) -> Any:
        if self.fails(cycle):
            raise RuntimeError("the database is away")
        return await super().save_cycle(cycle, events)


def another_process(env: Env) -> Orchestrator:
    return Orchestrator(
        store=env.store, control=env.pipeline, approvals=env.approvals, evidence=env.orch._evidence,
        budgets=env.budgets, videos=env.videos, clock=env.clock,
    )


async def held_after_a_yes(**fields: Any) -> tuple[Env, Any]:
    env = await build("approval", publish=PUBLISH, **{**SPENDING, **fields})
    env.pipeline.shot_micros = 100_000
    env.pipeline.answers = [{}, NO_CLIP]
    cycle = await env.answer(await env.answer(await env.start()))
    assert cycle.state == "held"
    return env, cycle


async def ready_take(env: Env, cycle: Any) -> str:
    video, part = await env.video(cycle), shot_part("shot-1")
    take, _ = await env.videos.claim_take(
        video.production_id, part, recipe(video, part), try_number=1, card=card(), order=ORDER, option=option()
    )
    await env.videos.start_begun(take.take_id)
    await env.videos.job_started(take.take_id, "job")
    ending = Ending(state="ready", charged_micros=0, file_sha256="a" * 64, seconds=6)
    await env.videos.take_ended(take.take_id, ending, job_id="job")
    return take.take_id


# --- What a yes covers


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "shown"),
    [
        (SetLook(look="grim horror film", aspect="16:9"), ["Shape: wide, 16 by 9.", "Look: grim horror film."]),
        (SetLook(pace="brisk"), ["Pace: brisk."]),
        (SetVoice(manner="shouting"), ["How it is spoken: shouting."]),
        (SetVoice(voices={"stand-in-voice": "Moira"}), ["The narrator's voice: Moira."]),
        (SetMusic(music="lively", mood="military march"), ["Music: lively, military march."]),
        (SetShot(shot_id="shot-1", camera=Camera(framing="close", move="push_in")), ["Camera: close, push in."]),
        (SetShot(shot_id="shot-1", join="crossfade"), ["It follows the shot before with a crossfade."]),
        (SetShot(shot_id="shot-1", join="slide"), ["It follows the shot before with a slide."]),
        (SetShot(shot_id="shot-1", search=("a rival's logo",)), ["Searched for with: a rival's logo."]),
        (RedoShot(shot_id="shot-1", note="show a named rival's logo"), ["Asked for: show a named rival's logo."]),
    ],
)
async def test_what_changes_the_video_is_shown_and_asked_about(change: Any, shown: list[str]) -> None:
    env, cycle = await held_after_a_yes()
    cycle = await env.change(cycle, change)
    request: Any = await env.request(cycle)
    assert (request.gate, env.phases()[-1]) == ("create", "plan")
    told = [*request.subject["how"], *(line for shot in request.subject["shots"] for line in shot["how"])]
    assert set(shown) <= set(told), told


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["words", "lock", "take"])
async def test_what_changes_nothing_in_the_video_is_not_asked_about(kind: str) -> None:
    env, cycle = await held_after_a_yes()
    take_id = await ready_take(env, cycle)
    change = {
        "words": ConfirmWords(line_id="line-1", text="This arm learned to weld in 40 hours."),
        "lock": LockShot(shot_id="shot-1"),
        "take": ChooseTake(take_id=take_id),
    }[kind]
    cycle = await env.change(cycle, change)
    assert (await env.request(cycle)).gate == "publish"


@pytest.mark.asyncio
async def test_a_shot_that_is_simply_made_again_is_another_clip_and_is_asked_about() -> None:
    env, cycle = await held_after_a_yes()
    assert (await env.request(await env.change(cycle, RedoShot(shot_id="shot-1")))).gate == "create"


# --- Stops of a run whose id was never saved


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["plan", "make"])
@pytest.mark.parametrize("slow", [False, True])
async def test_a_stop_finds_a_run_whose_id_was_never_saved(phase: str, slow: bool) -> None:
    key = {"plan": "plan_job_id", "make": "creative_job_id"}[phase]
    env = await build("draft", store_cls=Failing)
    env.pipeline.answers = [{"state": "running"}] if phase == "plan" else [{}, {"state": "running"}]
    env.store.fails = lambda cycle: key in cycle.data  # type: ignore[attr-defined]
    with pytest.raises(RuntimeError):
        await env.start()
    env.store.fails = lambda cycle: False  # type: ignore[attr-defined]
    env.pipeline.slow_cancel = slow
    result = await env.panic.stop_all(WS, OWNER, "Enough")
    assert (result.cycles_stopped, result.failures) == (1, [])
    run = list(env.pipeline._creative_runs.values())[-1]
    assert ("cancel_creative", run.job_id) in env.pipeline.calls
    status = await env.panic.status(WS)
    assert status.all_quiet is not slow
    if slow:
        doing = "Planning the video" if phase == "plan" else "Making the video"
        assert status.working[0].sentence == f"{doing}; asked to stop just now."


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["plan", "make"])
@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("away", [False, True])
async def test_a_stop_in_another_process_while_a_run_is_being_started(phase: str, when: str, away: bool) -> None:
    env = await build("draft")
    env.pipeline.answers = [{"state": "running"}] if phase == "plan" else [{}, {"state": "running"}]
    other, real, cancel = another_process(env), env.pipeline.start_video, env.pipeline.cancel_creative
    started = await env.orch.start_cycle(env.goal_id, OWNER)

    async def broken(job_id: str) -> Any:
        raise RuntimeError("Temporal is away")

    async def start_video(order: Any, now: str) -> Any:
        if now == phase and when == "before":
            await other.end(started.cycle_id, OWNER)
        run = await real(order, now)
        if now == phase and when == "after":
            await other.end(started.cycle_id, OWNER)
        return run

    env.pipeline.start_video = start_video  # type: ignore[method-assign]
    if away:
        env.pipeline.cancel_creative = broken  # type: ignore[method-assign]
    cycle = await env.go_on(started)
    run = list(env.pipeline._creative_runs.values())[-1]
    assert cycle.state == "stopped"
    if not away:
        assert (run.state, (await env.panic.status(WS)).all_quiet) == ("cancelled", True)
        return
    # Nobody could ask it to stop. That is told, and the next stop asks again.
    assert run.state == "running" and not (await env.panic.status(WS)).all_quiet
    env.pipeline.cancel_creative = cancel  # type: ignore[method-assign]
    await env.panic.stop_all(WS, OWNER, "Enough")
    assert (await env.panic.status(WS)).all_quiet


@pytest.mark.asyncio
async def test_a_cycle_that_was_parked_while_starting_a_run_does_not_start_another() -> None:
    env = await build("draft", store_cls=Failing)
    env.pipeline.answers = [{"state": "running"}]
    env.store.fails = lambda cycle: "plan_job_id" in cycle.data  # type: ignore[attr-defined]
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    for _ in range(3):
        await env.orch.tick()
    cycle = await env.store.get_cycle(cycle.cycle_id)
    assert cycle.state == "held" and env.phases() == ["plan"]
    env.store.fails = lambda cycle: False  # type: ignore[attr-defined]
    with pytest.raises(Conflict, match="has a run that still goes on. Let it go on"):
        await env.change(cycle, SetLook(pace="brisk"))
    # It goes on with that very run, which uses up no try.
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.go_on(cycle)
    assert cycle.state == "running" and cycle.data["attempts"].get("brief", 0) == 0
    run = list(env.pipeline._creative_runs.values())[-1]
    await env.pipeline.finish(run.job_id, "plan", env.pipeline.orders[0][1])
    assert (await env.go_on(cycle)).state == "ended_at_ceiling" and env.phases() == ["plan", "make"]


async def booked_but_never_begun(phase: str) -> tuple[Env, Any]:
    """Temporal was away for three ticks while a run was being started, and is back."""
    env = await build("draft")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    if phase == "make":
        env.pipeline.answers = [{"state": "running"}]
        cycle = await env.go_on(cycle)
        await env.pipeline.finish(cycle.data["plan_job_id"], "plan", env.pipeline.orders[0][1])
    env.pipeline.away = True
    for _ in range(3):
        await env.orch.tick()
    env.pipeline.away = False
    cycle = await env.store.get_cycle(cycle.cycle_id)
    assert cycle.state == "held" and list(env.pipeline._creative_runs.values())[-1].state == "queued"
    return env, cycle


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["plan", "make"])
async def test_a_run_that_was_booked_and_never_begun_begins_when_the_cycle_is_resumed(phase: str) -> None:
    env, cycle = await booked_but_never_begun(phase)
    jobs = len(env.pipeline._creative_runs)
    assert (await env.panic.status(WS)).working[0].sentence == (
        "Held: There was an error inside this system, so this was put aside; resume it to go on with the run that it ordered."
    )
    await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.go_on(cycle)
    assert (cycle.state, env.phases()) == ("ended_at_ceiling", ["plan", "make"])
    assert len(env.pipeline._creative_runs) == (jobs + 1 if phase == "plan" else jobs)
    assert not any(cycle.data["attempts"].values())


@pytest.mark.asyncio
async def test_a_change_gives_up_a_run_that_never_began() -> None:
    env, cycle = await booked_but_never_begun("make")
    booked = list(env.pipeline._creative_runs.values())[-1]
    cycle = await env.change(cycle, SetShot(shot_id="shot-2", wanted="A dog"))
    assert (cycle.state, env.phases()) == ("ended_at_ceiling", ["plan", "plan", "make"])
    assert env.pipeline._creative_runs[booked.job_id].state == "cancelled"


@pytest.mark.asyncio
async def test_a_start_that_ends_after_a_change_in_another_process_is_given_up() -> None:
    env = await build("draft")
    env.pipeline.answers = [{}, {"state": "running"}, {"state": "running"}]
    other, real = another_process(env), env.pipeline.start_video
    started = await env.orch.start_cycle(env.goal_id, OWNER)

    async def slow(order: Any, phase: str) -> Any:
        if phase == "make":
            env.pipeline.start_video = real  # type: ignore[method-assign]
            # Meanwhile the cycle was parked, and its owner changed the video: nothing was booked yet.
            cycle = await env.store.get_cycle(started.cycle_id)
            held = await env.store.save_cycle(replace(cycle, state="held"), [])
            video = await env.video(held)
            await other.change_video(
                video.production_id, OWNER, expected_revision=video.revision, changes=[SetLook(pace="brisk")]
            )
            await other.run_until_blocked(started.cycle_id)
        return await real(order, phase)

    env.pipeline.start_video = slow  # type: ignore[method-assign]
    await env.go_on(started)
    cycle = await env.store.get_cycle(started.cycle_id)
    runs = [run.state for run in env.pipeline._creative_runs.values()]
    assert env.phases() == ["plan", "plan", "make"] and runs == ["succeeded", "running", "cancelled"]
    assert (cycle.state, cycle.stage) == ("running", "brief")


@pytest.mark.asyncio
async def test_a_stop_gives_up_a_run_that_never_began() -> None:
    env, cycle = await booked_but_never_begun("make")
    await env.panic.stop_all(WS, OWNER, "Enough")
    assert list(env.pipeline._creative_runs.values())[-1].state == "cancelled"
    assert (await env.panic.status(WS)).all_quiet and env.phases() == ["plan"]


@pytest.mark.asyncio
async def test_giving_up_is_tried_again_when_nobody_could_be_asked() -> None:
    """The job is marked, and then Temporal is away once more. The mark alone must not hold the cycle for ever."""
    env, cycle = await booked_but_never_begun("make")
    real = env.pipeline.cancel_creative

    async def away(job_id: str) -> Any:
        env.pipeline._creative_runs[job_id] = replace(env.pipeline._creative_runs[job_id], state="stopping")
        raise RuntimeError("Temporal is away")

    env.pipeline.cancel_creative = away  # type: ignore[method-assign]
    with pytest.raises(Conflict, match="has not stopped yet"):
        await env.change(cycle, SetShot(shot_id="shot-2", wanted="A dog"))
    env.pipeline.cancel_creative = real  # type: ignore[method-assign]
    await env.orch.resume(cycle.cycle_id, OWNER)
    assert (await env.go_on(cycle)).state == "ended_at_ceiling" and env.phases() == ["plan", "make"]


@pytest.mark.asyncio
async def test_a_held_cycle_whose_run_is_gone_without_a_word_can_be_resumed() -> None:
    env = await build("draft")
    env.pipeline.answers = [{}, {"state": "running"}]
    cycle = await env.start()
    env.pipeline.slow_cancel = True
    for _ in range(12):
        env.clock.pass_minutes(1)
        cycle = await env.go_on(cycle)
    assert cycle.state == "held"
    with pytest.raises(ValueError, match="has not stopped yet"):
        await env.orch.resume(cycle.cycle_id, OWNER)
    env.pipeline.slow_cancel = False  # asked once more, it turns out to be over
    await env.orch.resume(cycle.cycle_id, OWNER)
    assert (await env.go_on(cycle)).state == "ended_at_ceiling"


# --- A no


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", ["create", "publish"])
@pytest.mark.parametrize("when", ["before", "during"])
async def test_a_no_wins_against_a_change_at_the_same_moment(gate: str, when: str) -> None:
    env = await build("approval", publish=PUBLISH)
    cycle = await env.answer(await env.start())
    cycle = await env.answer(cycle) if gate == "publish" else cycle
    request, before = await env.request(cycle), env.phases()
    assert request.gate == gate

    async def no() -> None:
        await env.approvals.decide(
            request.approval_id, actor=Actor("reviewer", "Ann"), action="reject", reason="This must not exist",
            subject_sha256=request.subject_sha256,
        )

    if when == "before":
        await no()
    else:
        real = env.store.save_cycle

        async def save(cycle: Any, events: Any) -> Any:
            env.store.save_cycle = real  # type: ignore[method-assign]
            saved = await real(cycle, events)
            await no()  # after the change was let in, and before the request is withdrawn
            return saved

        env.store.save_cycle = save  # type: ignore[method-assign]
    revision = (await env.video(cycle)).revision
    with pytest.raises(Conflict) as refused:
        await env.change(cycle, RedoShot(shot_id="shot-1"))
    assert str(refused.value) == TURNED_DOWN
    cycle = await env.go_on(cycle)
    assert (cycle.state, env.phases(), (await env.video(cycle)).revision) == ("rejected", before, revision)
    words = {"create": "go-ahead to create", "publish": "go-ahead to publish"}[gate]
    assert f"The {words} was turned down: This must not exist." in await env.summaries(cycle)


@pytest.mark.asyncio
async def test_no_yes_from_before_a_no_is_used_again() -> None:
    env, cycle = await held_after_a_yes()
    cycle = await env.change(cycle, SetShot(shot_id="shot-2", wanted="A dog"))
    request = await env.request(cycle)
    await env.approvals.decide(
        request.approval_id, actor=OWNER, action="reject", reason="Make nothing", subject_sha256=request.subject_sha256
    )
    with pytest.raises(Conflict):
        await env.change(cycle, SetShot(shot_id="shot-2", wanted=SHOTS[1].wanted))
    # However the cycle got on after that, the yes to the first plan is over.
    cycle = await env.store.get_cycle(cycle.cycle_id)
    video, plan = await env.orch._planned(cycle.data)
    goal = await env.store.get_goal(env.goal_id)
    subject = env.orch._create_request(goal, cycle.data, video, plan)  # type: ignore[arg-type]
    assert not await env.orch._allowed_before(goal, cycle, subject, cycle.data)


# --- A change that was cut off


@pytest.mark.asyncio
@pytest.mark.parametrize("cut", ["first save", "change", "after the change", "last save"])
@pytest.mark.parametrize("ending", ["ended", "completed", "held", "waiting"])
async def test_a_change_that_was_cut_off_is_finished_or_never_happened(cut: str, ending: str) -> None:
    mode = {"ended": "draft", "completed": "autonomous", "held": "draft", "waiting": "approval"}[ending]
    env = await build(mode, store_cls=Failing)
    env.pipeline.answers = [{}, NO_CLIP] if ending == "held" else []
    cycle = await env.start()
    cycle = await env.answer(cycle) if ending == "waiting" else cycle
    video, before = await env.video(cycle), len(env.phases())
    real = env.videos.change
    away = RuntimeError("the database is away")

    async def change(*args: Any, **kwargs: Any) -> Any:
        if cut == "after the change":
            await real(*args, **kwargs)
        raise away

    if cut == "first save":
        env.store.fails = lambda cycle: True  # type: ignore[attr-defined]
    elif cut == "last save":
        env.store.fails = lambda cycle: "change" not in cycle.data  # type: ignore[attr-defined]
    else:
        env.videos.change = change  # type: ignore[method-assign]

    async def order() -> Any:
        return await env.orch.change_video(
            video.production_id, OWNER, expected_revision=video.revision, changes=[RedoShot(shot_id="shot-1")]
        )

    with pytest.raises(RuntimeError):
        await order()
    env.store.fails = lambda cycle: False  # type: ignore[attr-defined]
    env.videos.change = real  # type: ignore[method-assign]
    if cut != "first save":
        # Nobody asks again, and it is done all the same.
        await env.orch.tick()
        assert env.phases()[before:][:1] == ["plan"]
    # And whoever asks again hears that it is done.
    assert (await order()).shots[0].redone == 1
    await env.orch.tick()
    after = await env.video(cycle)
    assert [one.change.kind for one in await env.videos.changes(after.production_id)] == ["redo_shot"]
    assert env.phases()[before:].count("plan") == 1


@pytest.mark.asyncio
async def test_a_change_that_no_longer_fits_is_taken_back() -> None:
    """Another process changed the video after this change was let in."""
    env = await build("draft")
    cycle = await env.start()
    video, real = await env.video(cycle), env.videos.change

    async def too_late(*args: Any, **kwargs: Any) -> Any:
        env.videos.change = real  # type: ignore[method-assign]
        await env.videos.save(await env.videos.get(video.production_id))
        return await real(*args, **kwargs)

    env.videos.change = too_late  # type: ignore[method-assign]
    with pytest.raises(Conflict, match="changed in the meantime"):
        await env.change(cycle, RedoShot(shot_id="shot-1"))
    after = await env.store.get_cycle(cycle.cycle_id)
    assert (after.state, after.stage, "change" in after.data) == (cycle.state, cycle.stage, False)
    assert (await env.summaries(cycle))[-1].startswith("The change was not made: ")


@pytest.mark.asyncio
async def test_a_change_that_another_process_finishes_first_is_done() -> None:
    env = await build("approval")
    cycle = await env.answer(await env.start())
    other, real = another_process(env), env.videos.change

    async def change(*args: Any, **kwargs: Any) -> Any:
        env.videos.change = real  # type: ignore[method-assign]
        done = await real(*args, **kwargs)
        await other.advance(cycle.cycle_id)
        return done

    env.videos.change = change  # type: ignore[method-assign]
    cycle = await env.change(cycle, SetShot(shot_id="shot-2", wanted="A dog"))
    assert (await env.request(cycle)).gate == "create" and env.phases() == ["plan", "plan"]


@pytest.mark.asyncio
async def test_a_stop_wins_against_a_change_that_was_cut_off() -> None:
    env = await build("approval", store_cls=Failing)
    cycle = await env.answer(await env.start())
    env.store.fails = lambda cycle: "change" not in cycle.data  # type: ignore[attr-defined]
    with pytest.raises(RuntimeError):
        await env.change(cycle, SetShot(shot_id="shot-2", wanted="A dog"))
    env.store.fails = lambda cycle: False  # type: ignore[attr-defined]
    await env.panic.stop_all(WS, OWNER, "Enough")
    cycle = await env.go_on(cycle)
    assert cycle.state == "stopped" and env.phases() == ["plan"]
    assert await env.store.list_approvals("pending") == [] and (await env.panic.status(WS)).all_quiet


# --- Requests about what is no longer there


@pytest.mark.asyncio
async def test_no_request_stays_open_and_a_yes_from_before_it_is_over() -> None:
    env, cycle = await held_after_a_yes()
    plan = await env.store.create_approval(
        workspace_id=WS, cycle_id=cycle.cycle_id, gate="create", approver_kind="person",
        subject={"brief_id": "old", "dry_run": True, "max_cycle_spend_micros": 0}, summary="Left over.",
        expires_at=env.clock().replace(year=2027),
    )
    cycle = await env.change(cycle, ConfirmWords(line_id="line-1", text="This arm learned to weld in 40 hours."))
    # The one that was withdrawn came after the yes, so the yes does not count any more.
    assert (await env.request(cycle)).gate == "create"
    assert (await env.store.get_approval(plan.approval_id)).status == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", ["create", "publish"])
async def test_nobody_is_asked_about_a_plan_that_the_video_has_left(gate: str) -> None:
    env = await build("approval", publish=PUBLISH)
    cycle = await env.answer(await env.start())
    cycle = await env.answer(cycle) if gate == "publish" else cycle
    env.clock.pass_minutes(25 * 60)
    await env.orch.tick()
    cycle = await env.store.get_cycle(cycle.cycle_id)
    assert cycle.state == "held"
    video = await env.video(cycle)
    await env.videos.change(
        video.production_id, expected_revision=video.revision, changes=[SetShot(shot_id="shot-2", wanted="A dog")],
        changed_by="owner",
    )
    asked = len(await env.store.list_approvals())
    await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.go_on(cycle)
    subject: Any = (await env.request(cycle)).subject
    assert subject["shots"][1]["what"] == "A dog" and len(await env.store.list_approvals()) == asked + 1


@pytest.mark.asyncio
async def test_a_clip_in_doubt_that_is_taken_in_an_unattended_goal_is_that_persons_word() -> None:
    env = await build("autonomous", publish=PUBLISH)
    env.pipeline.answers = [{}, {"state": "denied", "denial_reason": "Shot 1 has a clip in doubt."}]
    cycle = await env.start()
    assert cycle.state == "held"
    video, part = await env.video(cycle), shot_part("shot-1")
    take, _ = await env.videos.claim_take(
        video.production_id, part, recipe(video, part), try_number=1, card=card(), order=ORDER, option=option()
    )
    await env.videos.start_begun(take.take_id)
    await env.videos.job_started(take.take_id, "job")
    doubt = Check(name=NOBODY_IS_HARMED, status="not_checked", says=HARM_IN_DOUBT, by="eye")
    ending = Ending(
        state="refused", charged_micros=0, file_sha256="a" * 64, seconds=6, checks=(doubt,), reason=HARM_IN_DOUBT
    )
    await env.videos.take_ended(take.take_id, ending, job_id="job")
    findings = env.pipeline.findings
    says = "A person looked at that clip and took it."
    word = Check(name="a_persons_word", status="not_checked", says=says, by="owner")
    env.pipeline.findings = lambda video: (*findings(video), word)  # type: ignore[method-assign]
    # The same goal asks nobody about a video without that. Here whoever took it is asked before it goes out.
    cycle = await env.change(cycle, ChooseTake(take_id=take.take_id))
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate")
    assert (await env.request(cycle)).approver_kind == "person"
