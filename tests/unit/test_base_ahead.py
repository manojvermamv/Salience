"""What the owner allowed ahead of time: used within its limits, counted once for each request, and asked again in the
step that begins the paid run or the send."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.base.contracts import Cycle
from salience.base.permissions import BY_PERMISSION, Permission, goal_digest
from salience.base.posting_port import CannotPost
from salience.studio.accepting import as_taken
from salience.studio.inspect import notes, why_not_ready
from salience.studio.production import AcceptVideo, LockShot, RedoShot
from support.places import ScriptedPlace
from support.posting_pipeline import OWNER, OwnPaper, PostingEnv, as_before
from support.video_pipeline import BUDGET

PRICE = 600_000  # the most that the stand-in plan costs
SPENDS = {"max_cycle_spend_micros": 1_000_000, "creative_budget_id": BUDGET}


class Env(PostingEnv):
    def __init__(self, folder: Path) -> None:
        self.paper = ScriptedPlace()
        super().__init__(folder, {"own-page": OwnPaper(), "paper": self.paper}, goal_budgets={BUDGET: 50_000_000})

    async def allow(self, gate: Any, *places: str, most: int = PRICE, uses: int = 5, days: float = 30) -> Permission:
        goal = await self.store.get_goal(self.goal_id)
        assert self.runtime.permissions is not None
        return await self.runtime.permissions.give(
            goal_id=self.goal_id, gate=gate, most_micros=most, uses=uses, places=places,
            until=self.clock() + timedelta(days=days), goal_sha256=goal_digest(goal.spec), given_by="owner",
        )

    async def used(self) -> list[int]:
        assert self.runtime.permissions is not None
        return [one.used for one in await self.runtime.permissions.of_goal(self.goal_id)]

    async def take_back(self, permission: Permission) -> None:
        assert self.runtime.permissions is not None
        await self.runtime.permissions.take_back(permission.permission_id)

    def makes(self) -> int:
        return [phase for phase, _ in self.pipeline.orders].count("make")


async def paid(folder: Path, mode: str = "draft", **fields: Any) -> Env:
    env = Env(folder)
    env.pipeline.shot_micros = 100_000
    await env.goal(mode, places=(), **SPENDS, **fields)
    return env


# --- Paying


@pytest.mark.asyncio
async def test_a_paid_video_is_made_without_asking_within_the_limits(tmp_path: Path) -> None:
    env = await paid(tmp_path)
    await env.allow("create", uses=2)
    for _ in range(2):
        cycle = await env.again()
        assert cycle.state == "ended_at_ceiling", await env.last(cycle)
        (request,) = await env.requests(cycle, "create")
        assert (request.decided_by, request.approver_kind) == (BY_PERMISSION, "person")
        assert "The owner allowed this ahead of time." in (request.reason or "")
        assert "The go-ahead to create was allowed ahead of time by the owner." in await env.summaries(cycle)
    assert (await env.used(), env.makes()) == ([2], 2)
    # Just past the number of uses a person is asked, and told why.
    cycle = await env.again()
    assert (await env.request(cycle)).approver_kind == "person" and env.makes() == 2
    assert "This was allowed 2 times, and that is used up." in await env.summaries(cycle)


@pytest.mark.asyncio
@pytest.mark.parametrize("past", ["price", "date", "taken back", "goal changed", "gate"])
async def test_just_past_a_limit_a_person_is_asked(tmp_path: Path, past: str) -> None:
    env = await paid(tmp_path)
    if past == "gate":
        await env.allow("publish", "own-page")
    else:
        permission = await env.allow("create", most=PRICE - (past == "price"), days=1)
    if past == "date":
        env.clock.forward(days=1)
    elif past == "taken back":
        await env.take_back(permission)
    elif past == "goal changed":
        await env.store.set_mode(env.goal_id, "autonomous", {})
        await env.store.set_mode(env.goal_id, "draft", {})  # and back: it was still changed
    cycle = await env.again()
    assert (cycle.state, cycle.stage) == ("waiting", "create_gate")
    assert (await env.used(), env.makes()) == ([0], 0)


@pytest.mark.asyncio
async def test_a_goal_that_asks_a_person_is_answered_too(tmp_path: Path) -> None:
    env = await paid(tmp_path, "approval")
    await env.allow("create")
    cycle = await env.again()
    assert cycle.stage == "evidence_gate"  # claims are never allowed ahead
    cycle = await env.answer(cycle)
    assert (env.makes(), await env.used()) == (1, [1])
    assert cycle.state == "completed"


@pytest.mark.asyncio
async def test_a_failed_check_is_not_helped_by_it(tmp_path: Path) -> None:
    env = await paid(tmp_path)
    await env.allow("create", most=9_000_000)
    env.pipeline.plan_changes = {"price_micros": 2_000_000, "most_micros": 3_000_000}
    cycle = await env.again()
    assert cycle.state == "held" and "is left for this video" in await env.last(cycle)
    assert (await env.used(), env.makes()) == ([0], 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before the order", "in the very step"])
async def test_taken_back_before_the_paid_run_begins_nothing_is_started(tmp_path: Path, when: str) -> None:
    env = await paid(tmp_path)
    permission = await env.allow("create")
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    while cycle.stage != "creative":
        cycle = await env.orch.advance(cycle.cycle_id)
    if when == "in the very step":
        cycle = await env.orch.advance(cycle.cycle_id)
        assert "run_key" in cycle.data and env.makes() == 0
    await env.take_back(permission)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage, env.makes()) == ("waiting", "create_gate", 0)
    assert "What was allowed ahead of time does not cover this any more, so a person is asked." in await env.summaries(cycle)
    assert (await env.answer(cycle)).state == "ended_at_ceiling" and env.makes() == 1


@pytest.mark.asyncio
async def test_a_request_whose_answer_was_lost_takes_no_second_use(tmp_path: Path, monkeypatch: Any) -> None:
    env = await paid(tmp_path)
    await env.allow("create", uses=1)
    resolve, lost = env.store.resolve_approval, []

    async def loses(approval_id: str, **answer: Any) -> Any:
        if answer["decided_by"] == BY_PERMISSION and not lost:
            lost.append(approval_id)
            raise RuntimeError("the program ended")
        return await resolve(approval_id, **answer)

    monkeypatch.setattr(env.store, "resolve_approval", loses)
    cycle = await env.orch.start_cycle(env.goal_id, OWNER)
    with pytest.raises(RuntimeError):
        await env.orch.run_until_blocked(cycle.cycle_id)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "ended_at_ceiling" and lost
    assert (await env.used(), len(await env.requests(cycle, "create"))) == ([1], 1)


@pytest.mark.asyncio
async def test_a_changed_video_is_another_request_and_an_old_yes_is_not_taken_again(tmp_path: Path) -> None:
    env = await paid(tmp_path)
    permission = await env.allow("create", most=9_000_000)
    cycle = await env.again()

    async def redo(cycle: Cycle) -> Cycle:
        video = await env.videos.get(cycle.data["production_id"])
        await env.orch.change_video(
            video.production_id, OWNER, expected_revision=video.revision, changes=[RedoShot(shot_id="shot-1")]
        )
        return await env.orch.run_until_blocked(cycle.cycle_id)

    cycle = await redo(cycle)
    assert (cycle.state, await env.used()) == ("ended_at_ceiling", [2])
    await env.take_back(permission)
    cycle = await redo(cycle)
    assert (cycle.state, cycle.stage, env.makes()) == ("waiting", "create_gate", 2)


# --- Posting


@pytest.mark.asyncio
async def test_a_post_goes_outside_only_to_the_places_that_were_allowed(tmp_path: Path) -> None:
    env = Env(tmp_path)
    await env.goal("autonomous", places=["paper"])
    await env.allow("publish", "paper", most=0)
    cycle = await env.again()
    assert (await env.requests(cycle))[0].decided_by == BY_PERMISSION
    cycle = await env.go_on(cycle)
    assert env.paper.count("send") == 1 and await env.used() == [1]

    env = Env(tmp_path)
    await env.goal("autonomous", places=["own-page", "paper"])
    await env.allow("publish", "paper", most=0)
    cycle = await env.again()
    assert (cycle.state, await env.used()) == ("waiting", [0])
    assert "This would go to a place that was not allowed ahead of time." in await env.summaries(cycle)


@pytest.mark.asyncio
@pytest.mark.parametrize("ends", ["taken back", "run out"])
async def test_a_post_that_waits_for_its_time_is_asked_about_when_the_permission_ends(tmp_path: Path, ends: str) -> None:
    env = Env(tmp_path)
    at = (env.clock() + timedelta(hours=5)).strftime("%H:%M")
    await env.goal("autonomous", places=[{"place_id": "paper", "at": at, "time_zone": "UTC"}])
    permission = await env.allow("publish", "paper", most=0, days=0.1)
    cycle = await env.go_on(await env.again())
    assert (cycle.stage, (await env.row(cycle)).state) == ("publication", "planned")
    if ends == "taken back":
        await env.take_back(permission)
        row = await env.row(cycle)
        assert not await env.posting.ledger.may_be_sent(row)  # the ledger's own rule, before any step of the cycle
    for _ in range(3):
        cycle = await env.go_on(cycle, hours=2)
    assert env.paper.count("send") == 0
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate")


@pytest.mark.asyncio
async def test_a_finished_video_that_failed_a_check_is_kept_and_nobody_is_asked(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.pipeline.failed = {"rights_known": "Nobody knows whose music this is."}
    await env.goal("autonomous", places=["own-page"])
    cycle = await env.again()
    assert (cycle.state, cycle.stage, cycle.hold_cause) == ("held", "publish_gate", "needs_owner")
    assert "Nobody knows whose music this is." in await env.last(cycle) and await env.requests(cycle) == []
    assert cycle.data["video_sha256"]


@pytest.mark.asyncio
async def test_an_unattended_yes_names_what_it_rests_on(tmp_path: Path) -> None:
    env = Env(tmp_path)
    await env.goal("autonomous", places=["own-page"])
    cycle = await env.again()
    create, publish = (await env.requests(cycle, "create"))[0], (await env.requests(cycle))[0]
    assert create.decided_by == publish.decided_by == "checks"
    assert "It can cost nothing now." in (create.reason or "")
    assert "checks of this very file passed" in (publish.reason or "")
    told = [e.detail.get("rests_on") for e in await env.store.list_events(cycle.cycle_id) if e.kind == "approval_approved"]
    assert told[-2:] == [create.reason, publish.reason]


# --- Places that pass by themselves, or have to be set up


@pytest.mark.asyncio
async def test_a_busy_place_is_asked_again_by_itself_and_not_before_it_said(tmp_path: Path) -> None:
    from salience.posting.contracts import Usable

    env = Env(tmp_path)
    await env.goal("approval", places=["paper"])
    env.paper.usable = Usable(problem="Paper is busy.", cause="passing", wait_seconds=1800)
    cycle = await env.again()
    while cycle.state == "waiting":
        cycle = await env.answer(cycle)
    assert (cycle.stage, cycle.hold_cause) == ("publish_gate", "passing")
    assert cycle.retry_at == env.clock() + timedelta(minutes=30)
    assert not [one for one in await env.notices() if "busy" in one]
    env.paper.usable = ScriptedPlace().usable
    assert (await env.go_on(cycle, minutes=29)).state == "held"
    cycle = await env.go_on(cycle, minutes=2)
    assert (cycle.state, (await env.request(cycle)).gate) == ("waiting", "publish")
    assert env.makes() == 1


@pytest.mark.asyncio
async def test_a_place_that_was_connected_goes_on_by_itself(tmp_path: Path) -> None:
    from salience.posting.contracts import Usable

    env = Env(tmp_path)
    await env.goal("approval", places=["paper"])
    env.paper.usable = Usable(problem="Paper has no key.", cause="needs_setup")
    cycle = await env.again()
    while cycle.state == "waiting":
        cycle = await env.answer(cycle)
    assert (cycle.hold_cause, cycle.data["held_part"]) == ("needs_setup", "place:paper")
    for _ in range(3):
        cycle = await env.go_on(cycle, minutes=6)
    assert cycle.state == "held" and len([one for one in await env.notices() if "no key" in one]) == 1
    env.paper.usable = ScriptedPlace().usable
    cycle = await env.go_on(cycle, minutes=6)
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate")
    assert env.makes() == 1


@pytest.mark.asyncio
async def test_a_file_that_failed_a_check_goes_out_on_no_permission(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.pipeline.failed = {"plays": "It stops after 3 seconds."}
    await env.goal("approval", places=["paper"])
    await env.allow("publish", "paper", most=0)
    cycle = await env.again()
    while cycle.state == "waiting" and cycle.stage != "publish_gate":
        cycle = await env.answer(cycle)
    assert (await env.request(cycle)).approver_kind == "person" and await env.used() == [0]


# --- A stop, and what came after a yes


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["the goal", "everything"])
async def test_a_stop_takes_back_what_was_allowed_and_a_start_does_not_bring_it_back(tmp_path: Path, how: str) -> None:
    env = await paid(tmp_path)
    await env.allow("create")
    if how == "the goal":
        goal = await env.orch.stop_goal(env.goal_id, OWNER)
        assert goal.ended_permissions == ("create",)
    else:
        workspace = (await env.store.get_goal(env.goal_id)).spec.workspace_id
        says = (await env.panic.stop_all(workspace, OWNER, "Enough")).permissions_ended
        assert says is not None and "for making a video was taken back" in says
    assert env.runtime.permissions is not None
    (given,) = await env.runtime.permissions.of_goal(env.goal_id)
    assert given.taken_back_at is not None
    with pytest.raises(ValueError, match="is stopped"):
        await env.allow("create")
    await env.store.reactivate_goal(env.goal_id)
    cycle = await env.again()
    assert (cycle.state, cycle.stage, env.makes()) == ("waiting", "create_gate", 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("between", ["nothing", "another mode", "a permission taken back"])
async def test_a_yes_counts_again_only_while_nothing_came_in_between(tmp_path: Path, between: str) -> None:
    env = await paid(tmp_path, "approval")
    env.pipeline.answers = [{}, {"state": "denied", "denial_reason": "No clip."}]
    cycle = await env.answer(await env.answer(await env.again()))
    assert (cycle.state, env.makes()) == ("held", 1)
    if between == "another mode":
        await env.store.set_mode(env.goal_id, "sandbox_publish", {})
        await env.store.set_mode(env.goal_id, "approval", {})
    elif between == "a permission taken back":
        await env.take_back(await env.allow("create", most=1))
    await env.orch.resume(cycle.cycle_id, OWNER)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    if between == "nothing":
        assert (len(await env.requests(cycle, "create")), env.makes()) == (1, 2)
    else:
        assert (cycle.state, cycle.stage, env.makes()) == ("waiting", "create_gate", 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["draft", "autonomous", "approval"])
async def test_nobody_is_asked_again_about_a_plan_that_did_not_change(tmp_path: Path, mode: str) -> None:
    env = await paid(tmp_path, mode)
    plan = env.pipeline._plan

    def nothing_left(video: Any) -> Any:
        """Free first tools, and a paid one that may step in."""
        made = plan(video) | {"price_micros": 0, "most_micros": 0}
        for shot in made["shots"]:
            shot["price_micros"] = 0
        made["shots"][0]["may_step_in"] = [{"tool": "Dear", "price_micros": 500_000}]
        return made

    env.pipeline._plan = nothing_left  # type: ignore[method-assign]
    env.pipeline.answers = [{}, {"state": "denied", "denial_reason": "No clip."}]
    cycle = await env.again()
    while cycle.state == "waiting":
        cycle = await env.answer(cycle)
    assert (cycle.state, len(await env.requests(cycle, "create"))) == ("held", 1)
    video = await env.videos.get(cycle.data["production_id"])
    nothing = LockShot(shot_id=video.shots[0].shot_id, locked=False)  # it was not locked
    await env.orch.change_video(video.production_id, OWNER, expected_revision=video.revision, changes=[nothing])
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (len(await env.requests(cycle, "create")), env.makes()) == (1, 2)


@pytest.mark.asyncio
async def test_a_stop_does_not_name_a_permission_that_was_used_up(tmp_path: Path) -> None:
    env = await paid(tmp_path)
    await env.allow("create", uses=1)
    await env.again()
    assert await env.used() == [1]
    assert (await env.orch.stop_goal(env.goal_id, OWNER)).ended_permissions == ()


# --- A finished video that a person took as it is


def takes_over(env: Env) -> None:
    """The run after an accept does what `edit` and `inspect` do: the same file, with what was found in it."""
    finish = env.pipeline.finish

    async def finished(job_id: str, phase: str, order: Any, **answer: Any) -> Any:
        run = await finish(job_id, phase, order, **answer)
        if phase != "make":
            return run
        video = await env.videos.get(order.production_id)
        renders = await env.videos.renders(video.production_id)
        accepts = [one for one in await env.videos.changes(video.production_id) if one.change.kind == "accept_video"]
        render = renders[-1]
        if accepts:
            before = next(one for one in renders if one.file_sha256 == accepts[-1].change.file_sha256)
            render = await env.videos.add_render(
                video, file_sha256=before.file_sha256, seconds=12.0, takes=before.takes, credits=before.credits
            )
            render = await env.videos.render_checked(render.render_id, as_taken(before, accepts[-1]))
        why = why_not_ready(video, render.checks)
        output = run.output | {"video_sha256": render.file_sha256, "notes": notes(video, render.checks)}
        run = replace(run, state="denied" if why else "succeeded", output=output | {"denial_reason": why})
        env.pipeline._creative_runs[job_id] = run
        return run

    env.pipeline.finish = finished  # type: ignore[method-assign]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "place", "more"),
    [("approval", "paper", {}), ("autonomous", "own-page", {"overrides": {"create": "person"}})],
)
async def test_a_video_that_was_taken_as_it_is_goes_nowhere_without_a_yes_to_that(
    tmp_path: Path, mode: str, place: str, more: dict[str, Any]
) -> None:
    env = Env(tmp_path)
    takes_over(env)
    await env.goal(mode, places=(place,), **more)
    env.pipeline.failed = {"shots_show_it": "This is not clearly seen in it: Shot 1."}
    if mode == "approval":
        await env.allow("publish", place)
    cycle = await env.again()
    while cycle.state == "waiting":
        cycle = await env.answer(cycle)
    assert cycle.state == "held" and "not clearly seen" in await env.last(cycle)
    video = await env.videos.get(cycle.data["production_id"])
    sha256 = (await env.videos.renders(video.production_id))[-1].file_sha256
    await env.orch.change_video(
        video.production_id,
        OWNER,
        expected_revision=video.revision,
        changes=[AcceptVideo(file_sha256=sha256, reason="I see it.")],
    )
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    while cycle.state == "waiting" and cycle.stage != "publish_gate":
        cycle = await env.answer(cycle)
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate"), await env.last(cycle)
    request = await env.request(cycle)
    assert (request.approver_kind, request.status) == ("person", "pending")
    told = " ".join(request.subject["notes"])  # type: ignore[typeddict-item]
    assert "not clearly seen in it: Shot 1" in told and "took it as it is: “I see it.”" in told
    assert not [row for row in await env.rows(cycle) if row.state != "planned"]
    assert not any("passed every check" in (one.reason or "") for one in await env.requests(cycle, "publish"))
    if mode == "approval":
        (why,) = [one for one in await env.summaries(cycle) if "allowed ahead of time" in one]
        assert why.startswith("What was allowed ahead of time was not used, because a person has to look at this one.")
        assert "took it as it is: “I see it.”" in why and await env.used() == [0]
    else:
        assert not any("allowed ahead of time" in one for one in await env.summaries(cycle))


@pytest.mark.asyncio
async def test_a_permission_that_the_older_code_used_is_not_used_up_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = Env(tmp_path)
    await env.goal("autonomous", ["paper"])
    await env.allow("publish", "paper", uses=1)
    with monkeypatch.context() as older:
        as_before(older)

        async def away(*_: Any, **__: Any) -> Any:
            raise ConnectionError

        older.setattr(env.posting, "plan", away)
        with pytest.raises(ConnectionError):
            await env.again()
        assert await env.used() == [1]
    (cycle,) = await env.store.list_cycles(env.goal_id)
    for _ in range(4):
        cycle = await env.go_on(cycle, minutes=1)
    assert (cycle.state, await env.used()) == ("completed", [1]) and len(await env.requests(cycle)) == 1


@pytest.mark.asyncio
async def test_a_post_that_the_older_code_held_is_not_asked_about_again_when_the_owner_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = Env(tmp_path)
    paper = env.places["paper"]
    paper.card = paper.card.model_copy(update={"takes_picture": True})  # type: ignore[attr-defined]
    await env.goal("autonomous", ["paper"])
    await env.allow("publish", "paper", uses=2)
    with monkeypatch.context() as older:
        as_before(older)

        async def cannot(*_: Any, **__: Any) -> Any:
            raise CannotPost("The connection to Paper is not set up.")

        older.setattr(env.posting, "plan", cannot)
        cycle = await env.again()
    assert (cycle.state, await env.used()) == ("held", [1])
    cycle = await env.orch.run_until_blocked((await env.orch.resume(cycle.cycle_id, OWNER)).cycle_id)
    assert "post_ids" in cycle.data, await env.last(cycle)
    assert await env.used() == [1] and len(await env.requests(cycle)) == 1
