"""A goal with a video intent on a stack with studio tools: planned, asked about, made, changed and stopped."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

import pytest
from pydantic import ValidationError

from salience.base.approvals import spend_rule
from salience.base.contracts import Actor, GoalSpec, RunRequest, check_new_goal
from salience.base.payloads import CreateSubject
from salience.base.store import CycleLimitReached
from salience.base.store_memory import InMemoryBaseStore
from salience.studio.money import InMemoryTakeMoney
from salience.studio.production import (
    ChangeRefused,
    AcceptVideo,
    ConfirmWords,
    RedoShot,
    SetLine,
    SetShot,
    SettleUnknown,
    VideoSettings,
    recipe,
    shot_part,
)
from salience.told import Conflict
from support.studio_productions import ORDER, PAID_CARD, intent, option
from support.video_pipeline import BUDGET, OWNER, PROG, PUBLISH, SHOTS, WS, Env, build

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
SPENDING: dict[str, Any] = {"max_cycle_spend_micros": 5_000_000, "creative_budget_id": BUDGET}


async def clean(env: Env, cycle: Any) -> None:
    for summary in await env.summaries(cycle):
        assert summary.endswith((".", "!", "?")) and not UUID.search(summary), summary


# --- The goal


def spec(**fields: Any) -> GoalSpec:
    return GoalSpec(workspace_id=WS, content_program_id=PROG, niche="Robots that weld", **fields)


def test_a_goal_can_say_how_it_wants_its_video() -> None:
    goal = spec(video_intent=intent(), video={"aspect": "1:1", "music": "none"})
    assert goal.video == VideoSettings(aspect="1:1", music="none")
    assert GoalSpec.model_validate(goal.model_dump(mode="json")) == goal
    run = RunRequest(
        workspace_id=WS, content_program_id=PROG, niche="n", video_intent=intent(), video=VideoSettings()
    )
    assert run.to_spec().video == VideoSettings()


def test_a_goal_that_was_stored_before_reads_as_it_did() -> None:
    stored = spec(video_intent=intent()).model_dump(mode="json")
    del stored["video"]
    assert GoalSpec.model_validate(stored).video is None


def test_settings_without_an_intent_are_refused_with_what_is_missing() -> None:
    with pytest.raises(ValueError, match="needs a video intent, which says what the video is for"):
        check_new_goal(spec(video=VideoSettings()))
    with pytest.raises(ValidationError):
        spec(video_intent=intent(), video={"aspect": "2:1"})


# --- The rule for spending


def create_subject(**fields: Any) -> CreateSubject:
    known: dict[str, Any] = {
        "brief_id": "b", "dry_run": False, "max_cycle_spend_micros": 500, "cycle_budget_id": BUDGET,
        "cycle_limit_micros": 500, "production_id": "p", "price_micros": 400, "most_micros": 500, "spent_micros": 0,
    }
    return CreateSubject(**{**known, **fields})  # type: ignore[typeddict-item]


def test_a_plan_whose_one_take_of_everything_is_above_the_limit_is_refused() -> None:
    goal = spec()
    assert spend_rule(goal, create_subject()) is None
    assert spend_rule(goal, create_subject(price_micros=501)) == (
        "One take of everything would cost $0.000501, but only $0.0005 is left for this video."
    )
    assert "only $0.0003 is left" in (spend_rule(goal, create_subject(spent_micros=200)) or "")
    # Nothing is paid for in a dry run, so a plan that costs something cannot be right.
    assert spend_rule(goal, create_subject(dry_run=True)) == "This has no spending allowance."
    assert spend_rule(goal, create_subject(dry_run=True, price_micros=0, most_micros=0)) is None


# --- Unattended


@pytest.mark.asyncio
async def test_an_unattended_goal_ends_with_a_video_and_asks_nobody() -> None:
    env = await build("draft")
    cycle = await env.start()
    assert (cycle.state, cycle.stage) == ("ended_at_ceiling", "creative")
    assert env.phases() == ["plan", "make"]
    assert cycle.data["video_sha256"] == (await env.videos.renders(cycle.data["production_id"]))[-1].file_sha256
    assert await env.store.list_approvals("pending") == []
    summaries = await env.summaries(cycle)
    assert summaries[-1] == "The video was made. This goal posts nothing."
    assert "The brief is written from the checked claims." in summaries
    assert "The video is planned: 2 shots in 12 seconds. It costs nothing." in summaries
    await clean(env, cycle)


@pytest.mark.asyncio
async def test_what_is_made_is_what_was_planned() -> None:
    env = await build("draft", video=VideoSettings(aspect="16:9", pace="brisk"))
    cycle = await env.start()
    (_, plan), (_, make) = env.pipeline.orders
    video = await env.video(cycle)
    assert (video.settings.aspect, video.settings.pace, video.topic) == ("16:9", "brisk", "Robots that weld")
    assert (video.brief_id, video.cycle_id, video.budget_id) == (cycle.data["brief_id"], cycle.cycle_id, None)
    assert (plan.production_id, plan.revision, plan.plan_job_id) == (video.production_id, 1, None)
    # Planning saved the script as revision 2, and that is the one to make.
    assert (make.production_id, make.revision, make.plan_job_id) == (video.production_id, 2, cycle.data["plan_job_id"])
    assert plan.dry_run and make.dry_run and not make.a_person_decides


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["draft", "autonomous", "sandbox_publish"])
async def test_what_costs_money_waits_for_a_person_in_every_mode(mode: str) -> None:
    env = await build(mode, **SPENDING)
    env.pipeline.shot_micros = 100_000
    cycle = await env.start()
    assert (cycle.state, cycle.stage, env.phases()) == ("waiting", "create_gate", ["plan"])
    request = await env.request(cycle)
    assert (request.approver_kind, request.status) == ("person", "pending")
    assert request.summary == (
        "Allow this video to be made: 2 shots in 12 seconds. It costs $0.20, and at most $0.60. "
        "Only a person can allow what costs money."
    )
    waits = "Waiting for a person to allow the video to be made, because it costs money: at most $0.60."
    assert (await env.panic.status(WS)).working[0].sentence == waits
    assert (await env.summaries(cycle))[-1] == waits
    # However often the runner looks, nobody but a person moves it.
    assert (await env.go_on(cycle)).state == "waiting" and env.phases() == ["plan"]
    cycle = await env.answer(cycle)
    assert cycle.state in ("ended_at_ceiling", "completed")
    assert env.pipeline.orders[-1][1].plan_job_id == cycle.data["plan_job_id"]


@pytest.mark.asyncio
async def test_a_free_plan_of_a_goal_with_money_still_asks_nobody() -> None:
    env = await build("draft", **SPENDING)
    cycle = await env.start()
    assert cycle.state == "ended_at_ceiling"
    assert all(a.approver_kind == "auto" for a in await env.store.list_approvals())


@pytest.mark.asyncio
@pytest.mark.parametrize("yes", ["ai", "rule", "none"])
async def test_a_run_that_pays_is_not_started_without_a_persons_yes_on_record(yes: str) -> None:
    env = await build("draft", **SPENDING)
    env.pipeline.shot_micros = 100_000
    cycle = await env.start()
    asked = await env.request(cycle)
    if yes != "none":
        # As if the gate had let it through, or an older version had.
        by = {"ai": "ai:no-checks", "rule": "rule:spend_rule"}[yes]
        await env.store.resolve_approval(asked.approval_id, status="approved", decided_by=by, reason="Fine")
        cycle = await env.go_on(cycle)
    else:
        cycle = await env.store.save_cycle(
            replace(cycle, state="running", stage="creative", pending_approval_id=None), []
        )
        cycle = await env.go_on(cycle)
    assert cycle.state == "held" and env.phases() == ["plan"]
    assert (await env.summaries(cycle))[-1] == (
        "No person has allowed this video to cost up to $0.60, so nothing was started. Let it go on to be asked."
    )
    # Resuming does ask, and then it goes on.
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    new = await env.request(cycle)
    assert (new.gate, new.approver_kind) == ("create", "person")
    assert (await env.answer(cycle)).state == "ended_at_ceiling"


@pytest.mark.asyncio
async def test_a_yes_that_no_person_gave_covers_no_later_plan_that_pays() -> None:
    env = await build("draft", **SPENDING)
    cycle = await env.start()
    env.pipeline.shot_micros = 100_000
    cycle = await env.change(cycle, RedoShot(shot_id="shot-1"))
    assert (await env.request(cycle)).approver_kind == "person" and env.phases()[-1] == "plan"


@pytest.mark.asyncio
async def test_a_goal_that_may_spend_plans_and_makes_with_the_money_of_its_cycle() -> None:
    env = await build("draft", **SPENDING)
    env.pipeline.shot_micros = 100_000
    cycle = await env.answer(await env.start())
    assert cycle.state == "ended_at_ceiling"
    video = await env.video(cycle)
    assert video.budget_id == cycle.data["cycle_budget_id"]
    assert [order.dry_run for _, order in env.pipeline.orders] == [False, False]
    assert "The video is planned: 2 shots in 12 seconds. It costs $0.20, and at most $0.60." in (
        await env.summaries(cycle)
    )


@pytest.mark.asyncio
async def test_a_video_goal_whose_money_is_used_up_is_held_before_anything_is_planned() -> None:
    env = await build("draft", goal_limit=0, **SPENDING)
    cycle = await env.start()
    assert (cycle.state, cycle.stage) == ("held", "brief")
    assert (await env.summaries(cycle))[-1] == "The goal's budget is used up."
    assert env.phases() == []


@pytest.mark.asyncio
async def test_a_publishing_goal_ends_with_a_saved_video_until_posting_is_connected() -> None:
    env = await build("autonomous", publish=PUBLISH)
    env.pipeline.notes = ["Nobody checked whether a logo of somebody else is in it."]
    cycle = await env.start()
    assert (cycle.state, cycle.stage) == ("completed", "publication")
    assert (await env.summaries(cycle))[-1] == "Posting is not connected yet; the video is saved."
    request = next(a for a in await env.store.list_approvals() if a.gate == "publish")
    assert request.subject["video_sha256"] == cycle.data["video_sha256"]  # type: ignore[typeddict-item]
    assert request.subject["notes"] == env.pipeline.notes  # type: ignore[typeddict-item]
    assert "ready_package_id" not in request.subject
    assert "start_publication" not in [name for name, _ in env.pipeline.calls]


@pytest.mark.asyncio
async def test_a_goal_without_an_account_says_that_its_video_is_made() -> None:
    env = await build("autonomous")
    cycle = await env.start()
    assert cycle.state == "completed"
    assert (await env.summaries(cycle))[-1] == (
        "The video is made and checked. No publishing account is set on this goal."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("fields", [{}, {"video_intent": None}])
async def test_without_studio_tools_nothing_is_planned(fields: dict[str, Any]) -> None:
    env = await build("draft", studio=bool(fields), **fields)
    cycle = await env.start()
    assert cycle.state == "completed" and env.pipeline.orders == []
    assert "start_creative" in [name for name, _ in env.pipeline.calls]
    assert "production_id" not in cycle.data


@pytest.mark.asyncio
async def test_a_cycle_that_was_past_its_brief_when_the_tools_came_goes_on_as_before() -> None:
    env = await build("approval", studio=False)
    cycle = await env.answer(await env.start())
    assert cycle.stage == "create_gate"
    env.orch._videos = env.videos
    cycle = await env.answer(cycle)
    assert cycle.state == "completed" and env.pipeline.orders == []


@pytest.mark.asyncio
async def test_a_video_whose_tools_are_gone_is_held_with_what_to_do() -> None:
    env = await build("approval")
    cycle = await env.answer(await env.start())
    env.orch._videos = None
    cycle = await env.answer(cycle)
    assert (cycle.state, cycle.stage) == ("held", "creative")
    assert "no tools to make videos any more" in (await env.summaries(cycle))[-1]


# --- With a person


@pytest.mark.asyncio
async def test_a_person_sees_the_plan_they_say_yes_to_and_is_asked_once() -> None:
    env = await build("approval", publish=PUBLISH, **SPENDING)
    env.pipeline.shot_micros = 100_000
    cycle = await env.answer(await env.start())
    request = await env.request(cycle)
    subject: Any = request.subject
    assert request.summary == (
        "Allow this video to be made: 2 shots in 12 seconds. It costs $0.20, and at most $0.60. "
        "Only a person can allow what costs money."
    )
    assert [line["text"] for line in subject["lines"]] == [
        "This arm learned to weld in 40 hours.", "A person checks every seam."
    ]
    assert [(shot["what"], shot["seconds"], shot["tool"]) for shot in subject["shots"]] == [
        (shot.wanted, 6.0, "Stand-in shot") for shot in SHOTS
    ]
    assert (subject["price_micros"], subject["most_micros"], subject["revision"]) == (200_000, 600_000, 2)
    assert subject["production_id"] == cycle.data["production_id"] and len(subject["plan_sha256"]) == 64
    assert env.phases() == ["plan"]
    cycle = await env.answer(cycle)
    assert (cycle.state, cycle.stage, env.phases()) == ("waiting", "publish_gate", ["plan", "make"])
    assert env.pipeline.orders[1][1].a_person_decides
    cycle = await env.answer(cycle)
    assert cycle.state == "completed"
    assert [a.gate for a in await env.store.list_approvals()] == ["evidence", "create", "publish"]


@pytest.mark.asyncio
async def test_a_turned_down_plan_ends_the_cycle_and_makes_nothing() -> None:
    env = await build("approval")
    cycle = await env.answer(await env.answer(await env.start()), "reject")
    assert (cycle.state, env.phases()) == ("rejected", ["plan"])


# --- When a run does not end well


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["plan", "make"])
@pytest.mark.parametrize(
    ("state", "what_to_do"),
    [("denied", "Change the video, or let it go on to try again."), ("failed", "Let it go on to try again.")],
)
async def test_a_run_that_cannot_go_on_holds_the_cycle_and_resuming_starts_another(
    phase: str, state: str, what_to_do: str
) -> None:
    env = await build("draft")
    refusal = {"state": state, "denial_reason": "The disk is nearly full.", "may_be_taken": [], "video_sha256": None}
    env.pipeline.answers = [refusal] if phase == "plan" else [{}, refusal]
    cycle = await env.start()
    assert (cycle.state, cycle.stage) == ("held", "brief" if phase == "plan" else "creative")
    assert (await env.summaries(cycle))[-1] == f"The disk is nearly full. {what_to_do}"
    before = len(env.pipeline.orders)
    await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.go_on(cycle)
    assert cycle.state == "ended_at_ceiling"
    # Only the run that failed is done again, on the same video.
    assert env.phases()[before:] == (["plan", "make"] if phase == "plan" else ["make"])
    assert len({order.production_id for _, order in env.pipeline.orders}) == 1
    assert len({order.idempotency_key for _, order in env.pipeline.orders}) == len(env.pipeline.orders)


@pytest.mark.asyncio
async def test_a_lost_save_starts_no_second_run() -> None:
    class Losing(InMemoryBaseStore):
        lost = False

        async def save_cycle(self, cycle: Any, events: Any) -> Any:
            if "plan_job_id" in cycle.data and not self.lost:
                self.lost = True
                raise Conflict("lost the race")
            return await super().save_cycle(cycle, events)

    env = await build("draft", store_cls=Losing)
    cycle = await env.go_on(await env.start())
    assert (cycle.state, env.phases()) == ("ended_at_ceiling", ["plan", "make"])


# --- Changes and going back


async def ended(**fields: Any) -> tuple[Env, Any]:
    env = await build("draft", **fields)
    return env, await env.start()


@pytest.mark.asyncio
async def test_one_shot_is_made_again_after_an_unattended_cycle_has_ended() -> None:
    env, cycle = await ended()
    first, jobs = cycle.data["video_sha256"], (cycle.data["plan_job_id"], cycle.data["creative_job_id"])
    cycle = await env.change(cycle, RedoShot(shot_id="shot-1"))
    assert (cycle.state, env.phases()) == ("ended_at_ceiling", ["plan", "make"] * 2)
    assert cycle.data["video_sha256"] != first
    assert not {cycle.data["plan_job_id"], cycle.data["creative_job_id"]} & set(jobs)
    # What was made before is still there.
    assert first in [one.file_sha256 for one in await env.videos.renders(cycle.data["production_id"])]
    keys = [order.idempotency_key for _, order in env.pipeline.orders]
    assert len(set(keys)) == 4
    assert "The owner changed the video, so it is planned again." in await env.summaries(cycle)
    changed = next(e for e in await env.store.list_events(cycle.cycle_id) if e.kind == "video_changed")
    assert changed.detail["before"]["video_sha256"] == first
    await clean(env, cycle)


@pytest.mark.asyncio
async def test_a_change_at_the_create_gate_withdraws_the_request_and_asks_about_the_new_plan() -> None:
    env = await build("approval")
    cycle = await env.answer(await env.start())
    old = await env.request(cycle)
    cycle = await env.change(cycle, SetShot(shot_id="shot-2", wanted="A dog sleeps in the sun"))
    new = await env.request(cycle)
    assert new.approval_id != old.approval_id and new.gate == "create"
    assert (await env.store.get_approval(old.approval_id)).status == "cancelled"
    assert new.subject["shots"][1]["what"] == "A dog sleeps in the sun"  # type: ignore[typeddict-item]
    with pytest.raises(Conflict, match="already cancelled"):
        await env.approvals.decide(
            old.approval_id, actor=OWNER, action="approve", reason="late", subject_sha256=old.subject_sha256
        )
    assert (await env.answer(cycle)).state == "completed"


@pytest.mark.asyncio
async def test_a_change_at_the_publish_gate_makes_another_video_to_ask_about() -> None:
    env = await build("approval", publish=PUBLISH)
    cycle = await env.answer(await env.answer(await env.start()))
    old = await env.request(cycle)
    # Nothing in the video changes, so only the file that is made again is asked about.
    cycle = await env.change(cycle, ConfirmWords(line_id="line-1", text="This arm learned to weld in 40 hours."))
    new = await env.request(cycle)
    assert (cycle.stage, new.gate) == ("publish_gate", "publish")
    assert new.subject["video_sha256"] != old.subject["video_sha256"]  # type: ignore[typeddict-item]
    assert (await env.store.get_approval(old.approval_id)).status == "cancelled"
    assert (
        "The plan is the one that was allowed before, so nobody is asked again." in await env.summaries(cycle)
    )


@pytest.mark.asyncio
async def test_making_a_finished_video_again_for_money_needs_a_new_yes() -> None:
    env = await build("approval", publish=PUBLISH, **SPENDING)
    env.pipeline.shot_micros = 100_000
    cycle = await env.answer(await env.answer(await env.start()))
    cycle = await env.change(cycle, RedoShot(shot_id="shot-1"))
    assert (await env.request(cycle)).gate == "create"
    # That new yes counts for this video until it is finished, whatever holds it on the way.
    env.pipeline.answers = [{"state": "denied", "denial_reason": "Line 1 is about something that is not settled."}]
    cycle = await env.answer(cycle)
    assert cycle.state == "held"
    cycle = await env.change(cycle, ConfirmWords(line_id="line-1", text="This arm learned to weld in 40 hours."))
    assert (await env.request(cycle)).gate == "publish"


@pytest.mark.asyncio
async def test_a_tool_that_was_not_named_before_is_asked_about() -> None:
    env = await build("approval", publish=PUBLISH)
    cycle = await env.answer(await env.answer(await env.start()))
    music = {"tool": "Other tunes", "price_micros": 0, "differs": [], "may_step_in": []}
    env.pipeline.plan_changes = {"music": music}
    cycle = await env.change(cycle, RedoShot(shot_id="shot-1"))
    assert (await env.request(cycle)).gate == "create"
    cycle = await env.answer(cycle)
    env.pipeline.plan_changes = {"music": music | {"tool": "Stranger's tunes"}}
    cycle = await env.change(cycle, RedoShot(shot_id="shot-1"))
    assert (await env.request(cycle)).gate == "create"
    env.pipeline.plan_changes = {"music": music | {"tool": "Stranger's tunes"}, "notes": ["Speech will be faster."]}
    cycle = await env.change(await env.answer(cycle), RedoShot(shot_id="shot-1"))
    assert (await env.request(cycle)).gate == "create"


@pytest.mark.asyncio
async def test_an_answer_to_what_held_the_video_is_not_followed_by_the_same_question() -> None:
    env = await build("approval", publish=PUBLISH, **SPENDING)
    env.pipeline.shot_micros = 100_000
    env.pipeline.answers = [{}, {"state": "denied", "denial_reason": "Line 1 is about something that is not settled."}]
    cycle = await env.answer(await env.answer(await env.start()))
    assert (cycle.state, cycle.stage) == ("held", "creative")
    cycle = await env.change(cycle, ConfirmWords(line_id="line-1", text="This arm learned to weld in 40 hours."))
    assert (await env.request(cycle)).gate == "publish"
    # But a plan that may cost more is another one.
    env = await build("approval", publish=PUBLISH, **SPENDING)
    env.pipeline.answers = [{}, {"state": "denied", "denial_reason": "Line 1 is about something that is not settled."}]
    cycle = await env.answer(await env.answer(await env.start()))
    env.pipeline.shot_micros = 100_000
    cycle = await env.change(cycle, ConfirmWords(line_id="line-1", text="This arm learned to weld in 40 hours."))
    assert (await env.request(cycle)).gate == "create"


@pytest.mark.asyncio
async def test_a_failure_between_the_save_and_the_withdrawal_never_ends_the_cycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = await build("approval")
    cycle = await env.answer(await env.start())
    old = await env.request(cycle)

    async def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("the database is away")

    with monkeypatch.context() as patch:
        patch.setattr(env.approvals, "cancel", broken)
        video = await env.video(cycle)
        with pytest.raises(RuntimeError):
            await env.orch.change_video(
                video.production_id,
                OWNER,
                expected_revision=video.revision,
                changes=[SetLine(line_id="line-1", text="The arm learned to weld in 40 hours.")],
            )
    # The next tick goes on where it was cut off.
    cycle = await env.go_on(cycle)
    assert cycle.state == "waiting" and cycle.pending_approval_id != old.approval_id
    assert [a.approval_id for a in await env.store.list_approvals("pending")] == [cycle.pending_approval_id]


@pytest.mark.asyncio
@pytest.mark.parametrize("answered", [False, True])
async def test_a_change_whose_cycle_was_not_saved_is_noticed(answered: bool) -> None:
    env = await build("approval")
    cycle = await env.answer(await env.start())
    video = await env.video(cycle)
    # As after a crash: the video has changed and its cycle still waits with the old plan.
    await env.videos.change(
        video.production_id,
        expected_revision=video.revision,
        changes=[SetShot(shot_id="shot-2", wanted="A dog sleeps")],
        changed_by="owner",
    )
    cycle = await env.answer(cycle) if answered else await env.go_on(cycle)
    assert cycle.state == "waiting" and "make" not in env.phases()
    subject: Any = (await env.request(cycle)).subject
    assert subject["shots"][1]["what"] == "A dog sleeps"


@pytest.mark.asyncio
async def test_a_change_that_a_held_cycle_missed_is_noticed_when_it_is_resumed() -> None:
    env = await build("draft")
    env.pipeline.answers = [{}, {"state": "failed", "denial_reason": "The disk is nearly full."}]
    cycle = await env.start()
    video = await env.video(cycle)
    await env.videos.change(
        video.production_id,
        expected_revision=video.revision,
        changes=[RedoShot(shot_id="shot-1")],
        changed_by="owner",
    )
    await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.go_on(cycle)
    # Not a second try at the old plan, which the run would refuse.
    assert (cycle.state, env.phases()) == ("ended_at_ceiling", ["plan", "make", "plan", "make"])


@pytest.mark.asyncio
async def test_a_request_is_withdrawn_with_the_change_and_not_only_at_the_next_one() -> None:
    env = await build("approval")
    cycle = await env.answer(await env.start())
    old = await env.request(cycle)
    env.pipeline.answers = [{"state": "running"}]
    await env.change(cycle, RedoShot(shot_id="shot-1"))
    assert (await env.store.get_approval(old.approval_id)).status == "cancelled"


@pytest.mark.asyncio
async def test_planning_that_is_tried_again_starts_from_the_video_as_it_is() -> None:
    env = await build("draft")
    env.pipeline.answers = [{"state": "denied", "denial_reason": "No tool could make a shot."}]
    cycle = await env.start()
    # The script was written before the price could not be told.
    assert (await env.video(cycle)).revision == 2
    await env.orch.resume(cycle.cycle_id, OWNER)
    await env.go_on(cycle)
    assert [order.revision for _, order in env.pipeline.orders] == [1, 2, 2]


@pytest.mark.asyncio
async def test_where_nobody_decides_a_confirmation_is_refused_at_once() -> None:
    env = await build("autonomous")
    cycle = await env.start()
    video = await env.video(cycle)
    with pytest.raises(Conflict, match="only be confirmed where a person decides, and in this goal nobody does"):
        await env.change(cycle, ConfirmWords(line_id="line-1", text=video.lines[0].text))
    assert await env.video(cycle) == video


async def not_seen(mode: str = "approval") -> tuple[Any, Any]:
    """A cycle that is held since the eye did not find a shot in the finished file."""
    env = await build(mode, publish=PUBLISH)
    cycle = await env.start()
    if mode == "approval":
        env.pipeline.failed = {"shots_show_it": "This is not clearly seen in it: Shot 1."}
        cycle = await env.answer(await env.answer(cycle))
    return env, cycle


@pytest.mark.asyncio
async def test_a_finished_video_is_taken_as_it_is_only_when_only_the_eye_objects() -> None:
    env, cycle = await not_seen()
    video = await env.video(cycle)
    (render,) = await env.pipeline.videos.renders(video.production_id)
    accept = AcceptVideo(file_sha256=render.file_sha256, reason="I see it.")
    for change, why in (
        ([accept.model_copy(update={"file_sha256": "f" * 64})], "not the newest finished file"),
        ([accept, RedoShot(shot_id="shot-1")], "by itself"),
    ):
        with pytest.raises(Conflict, match=why):
            await env.change(cycle, *change)
    harm = {"status": "fail", "says": "Harm was seen."}
    checks = tuple(
        check.model_copy(update=harm) if check.name == "nobody_is_harmed" else check for check in render.checks
    )
    await env.pipeline.videos.render_checked(render.render_id, checks)
    with pytest.raises(Conflict, match="Harm was seen."):
        await env.change(cycle, accept)
    await env.pipeline.videos.render_checked(render.render_id, render.checks)
    await env.change(cycle, accept)
    assert [one.change for one in await env.pipeline.videos.changes(video.production_id)] == [accept]


@pytest.mark.asyncio
async def test_a_video_is_not_taken_where_nobody_decides_or_when_it_is_ready() -> None:
    env, cycle = await not_seen("autonomous")
    video = await env.video(cycle)
    (render,) = await env.pipeline.videos.renders(video.production_id)
    accept = AcceptVideo(file_sha256=render.file_sha256, reason="I see it.")
    with pytest.raises(Conflict, match="in this goal nobody does"):
        await env.change(cycle, accept)


@pytest.mark.asyncio
async def test_a_refused_change_leaves_the_cycle_as_it_is() -> None:
    env, cycle = await ended()
    video = await env.video(cycle)
    with pytest.raises(ChangeRefused, match="no such shot"):
        await env.change(cycle, RedoShot(shot_id="shot-9"))
    with pytest.raises(Conflict, match="changed in the meantime"):
        await env.orch.change_video(
            video.production_id, OWNER, expected_revision=1, changes=[RedoShot(shot_id="shot-1")]
        )
    with pytest.raises(PermissionError):
        await env.orch.change_video(
            video.production_id,
            Actor("reviewer", "Ann"),
            expected_revision=video.revision,
            changes=[RedoShot(shot_id="shot-1")],
        )
    assert await env.store.get_cycle(cycle.cycle_id) == cycle


@pytest.mark.asyncio
async def test_a_video_is_not_changed_while_a_run_works_on_it() -> None:
    env = await build("draft")
    env.pipeline.answers = [{}, {"state": "running"}]
    cycle = await env.start()
    with pytest.raises(Conflict, match="being made now"):
        await env.change(cycle, RedoShot(shot_id="shot-1"))
    assert (await env.video(cycle)).revision == 2


@pytest.mark.asyncio
async def test_what_was_stopped_stays_stopped() -> None:
    env, cycle = await ended()
    await env.orch.stop_goal(env.goal_id, OWNER)
    with pytest.raises(Conflict, match="goal is stopped. Start it again"):
        await env.change(cycle, RedoShot(shot_id="shot-1"))
    env = await build("draft")
    env.pipeline.answers = [{}, {"state": "running"}]
    cycle = await env.start()
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    with pytest.raises(Conflict, match="This was stopped"):
        await env.change(cycle, RedoShot(shot_id="shot-1"))


@pytest.mark.asyncio
async def test_a_person_can_change_as_often_as_they_like() -> None:
    env, cycle = await ended()
    for _ in range(5):
        env.pipeline.answers = [{"state": "failed", "denial_reason": "The disk is nearly full."}]
        cycle = await env.change(cycle, RedoShot(shot_id="shot-1"))
        assert cycle.state == "held"
    for _ in range(3):
        env.pipeline.answers = [{"state": "failed", "denial_reason": "The disk is nearly full."}]
        await env.orch.resume(cycle.cycle_id, OWNER)
        assert (await env.go_on(cycle)).state == "held"
    with pytest.raises(ValueError, match="resumed too many times"):
        await env.orch.resume(cycle.cycle_id, OWNER)
    env.pipeline.answers = [{"state": "failed", "denial_reason": "The disk is nearly full."}]
    cycle = await env.change(cycle, RedoShot(shot_id="shot-1"))
    await env.orch.resume(cycle.cycle_id, OWNER)
    assert (await env.go_on(cycle)).state == "ended_at_ceiling"


async def lost_take(env: Env, cycle: Any) -> str:
    """A paid take of which nobody knows whether it ran, so that its price stays held."""
    video = await env.videos.save((await env.video(cycle)).model_copy(update={"budget_id": BUDGET}))
    env.videos.money = InMemoryTakeMoney({BUDGET: 1_000_000})
    part = shot_part("shot-1")
    take, _ = await env.videos.claim_take(
        video.production_id, part, recipe(video, part), try_number=1, card=PAID_CARD, order=ORDER,
        option=option(300_000), run_job_id="run",
    )
    await env.videos.start_begun(take.take_id)
    await env.videos.take_outcome_unknown(take.take_id, "Its answer was lost.")
    return take.take_id


@pytest.mark.asyncio
@pytest.mark.parametrize("stopped", [False, True])
async def test_what_a_lost_request_cost_can_be_told_when_the_cycle_is_over(stopped: bool) -> None:
    env = await build("draft")
    env.pipeline.answers = [{}, {"state": "running"}] if stopped else []
    cycle = await env.start()
    if stopped:
        await env.orch.stop_goal(env.goal_id, OWNER)
        cycle = await env.go_on(cycle)
        assert cycle.state == "stopped"
    take_id = await lost_take(env, cycle)
    phases = env.phases()
    after = await env.change(cycle, SettleUnknown(take_id=take_id, charged_micros=None))
    assert env.videos.money.committed(BUDGET) == 0
    # It says nothing about the video, so nothing is made again and the cycle stays as it is.
    assert (after, env.phases()) == (cycle, phases)


# --- Money that was closed


@pytest.mark.asyncio
async def test_a_finished_cycles_money_is_opened_again_as_far_as_the_goal_allows() -> None:
    env, cycle = await ended(goal_limit=6_000_000, **SPENDING)
    env.budgets.record_spend(cycle.cycle_id, 1_000_000)
    await env.budgets.close_finished()
    record = env.budgets._cycles[cycle.cycle_id]
    assert not record.open
    # Another cycle took most of what came back.
    other = await env.start()
    assert (await env.budgets.cycle_spend(other.cycle_id)).limit_micros == 5_000_000  # type: ignore[union-attr]
    env.budgets.record_spend(other.cycle_id, 3_000_000)
    await env.budgets.close_finished()
    cycle = await env.change(cycle, RedoShot(shot_id="shot-1"))
    assert cycle.state == "ended_at_ceiling"
    # 6 dollars less 3 of the other cycle: this one may have 3 in all, 1 of which is spent.
    assert (record.open, record.limit_micros) == (True, 3_000_000)
    await env.budgets.close_finished()
    assert not record.open


@pytest.mark.asyncio
async def test_a_free_change_works_when_the_goals_money_is_gone() -> None:
    env, cycle = await ended(goal_limit=1_000_000, **SPENDING)
    env.budgets.record_spend(cycle.cycle_id, 1_000_000)
    await env.budgets.close_finished()
    cycle = await env.change(cycle, RedoShot(shot_id="shot-1"))
    assert cycle.state == "ended_at_ceiling"
    assert env.budgets._cycles[cycle.cycle_id].limit_micros == 1_000_000


# --- Stops, and what is told meanwhile


async def going(phase: str, **fields: Any) -> tuple[Env, Any, str]:
    env = await build("draft", **fields)
    env.pipeline.answers = [{"state": "running"}] if phase == "plan" else [{}, {"state": "running"}]
    cycle = await env.start()
    return env, cycle, cycle.data["plan_job_id" if phase == "plan" else "creative_job_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["plan", "make"])
async def test_a_stop_reaches_a_run_and_the_status_tells_it_until_it_ends(phase: str) -> None:
    env, cycle, job_id = await going(phase)
    env.pipeline.slow_cancel = True
    await env.panic.stop_all(WS, OWNER, "Enough")
    assert ("cancel_creative", job_id) in env.pipeline.calls
    status = await env.panic.status(WS)
    assert not status.all_quiet
    says = "Planning the video" if phase == "plan" else "Making the video"
    assert status.working[0].sentence == f"{says}; asked to stop just now."
    order = env.pipeline.orders[-1][1]
    await env.pipeline.finish(job_id, phase, order, state="cancelled")
    assert (await env.panic.status(WS)).all_quiet


@pytest.mark.asyncio
async def test_the_status_says_what_is_being_done() -> None:
    env, cycle, _ = await going("make")
    assert (await env.panic.status(WS)).working[0].sentence == "Making the video."
    await env.videos.progress(cycle.data["production_id"], "Making shot 2 of 4: looking at clip 3.")
    assert (await env.panic.status(WS)).working[0].sentence == "Making shot 2 of 4: looking at clip 3."
    env, cycle, job_id = await going("plan")
    assert (await env.panic.status(WS)).working[0].sentence == "Planning the video."
    await env.videos.progress(cycle.data["production_id"], "The plan of the video is ready.")
    env.clock.pass_minutes(1)
    env.pipeline.answers = [{"state": "running"}]
    await env.pipeline.finish(job_id, "plan", env.pipeline.orders[0][1])
    await env.go_on(cycle)
    # What the run before said last is not what is being done now.
    assert (await env.panic.status(WS)).working[0].sentence == "Making the video."


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["plan", "make"])
async def test_a_run_may_take_long_while_it_moves_and_is_held_when_it_stands_still(phase: str) -> None:
    env, cycle, job_id = await going(phase)
    for _ in range(40):
        env.clock.pass_minutes(1)
        await env.videos.progress(cycle.data["production_id"], "Making shot 1 of 2.")
        assert (await env.go_on(cycle)).state == "running"
    for _ in range(9):
        env.clock.pass_minutes(1)
        assert (await env.go_on(cycle)).state == "running"
    env.clock.pass_minutes(2)
    env.pipeline.slow_cancel = True
    await env.go_on(cycle)
    env.clock.pass_minutes(1)
    cycle = await env.go_on(cycle)
    assert cycle.state == "held"
    assert cycle.data["held_reason"] == (
        "Nothing has moved on this video for 10 minutes, so it was asked to stop. "
        "Look whether the worker is running and has the video tools, then let it go on."
    )
    assert ("cancel_creative", job_id) in env.pipeline.calls
    with pytest.raises(ValueError, match="has not stopped yet"):
        await env.orch.resume(cycle.cycle_id, OWNER)


@pytest.mark.asyncio
async def test_a_computer_that_slept_does_not_count_as_standing_still() -> None:
    env, cycle, _ = await going("make")
    await env.videos.progress(cycle.data["production_id"], "Making shot 1 of 2.")
    await env.go_on(cycle)
    env.clock.pass_minutes(8 * 60)
    assert (await env.go_on(cycle)).state == "running"
    await env.videos.progress(cycle.data["production_id"], "Making shot 1 of 2.")
    assert (await env.go_on(cycle)).state == "running"


@pytest.mark.asyncio
async def test_a_run_that_is_ending_is_waited_for() -> None:
    env, cycle, job_id = await going("make")
    env.pipeline._creative_runs[job_id] = replace(env.pipeline._creative_runs[job_id], state="stopping")
    assert (await env.go_on(cycle)).state == "running"


@pytest.mark.asyncio
async def test_a_one_off_run_can_be_changed_without_another_cycle() -> None:
    env, cycle = await ended(max_cycles=1)
    assert (await env.change(cycle, RedoShot(shot_id="shot-1"))).state == "ended_at_ceiling"
    with pytest.raises(CycleLimitReached):
        await env.start()
