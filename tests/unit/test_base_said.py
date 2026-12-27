"""A claim that may not be said any more goes nowhere, and a stop reaches a post until the moment it is made."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from salience.base.contracts import Cycle
from salience.base.permissions import goal_digest
from salience.intelligence.claims import checked_by_person, why_not_said
from salience.posting.contracts import Notes, Post, Standing
from salience.sdk.views import words_to_confirm
from salience.studio.production import SetLine
from support.places import LIVE, ScriptedPlace
from support.posting_pipeline import CLAIM, OWNER, OwnPaper, PostingEnv, proof
from support.video_pipeline import PROG, WS

AT_18 = {"at": "18:00", "time_zone": "UTC"}
PAPER = {"place_id": "paper", "who_can_see": "everyone"}


def claim_of(env: PostingEnv) -> str:
    (claim,) = env.pipeline.stable_claims
    return claim


async def turned_down(env: PostingEnv) -> None:
    """A person says no to it, in another goal of the program where that is asked still."""
    first = env.goal_id
    if checked_by_person(env.evidence.reviewed_by.get(claim_of(env))):
        await env.evidence.reject_claims(WS, PROG, [claim_of(env)])
        return
    other = await env.start("approval", ["own-page"])
    request = await env.request(other)
    await env.runtime.approvals.decide(
        request.approval_id, actor=OWNER, action="reject", reason="This is false.",
        subject_sha256=request.subject_sha256, rejected_claim_ids=[claim_of(env)],
    )
    env.goal_id = first


async def contradicted(env: PostingEnv) -> None:
    await env.evidence.contradict_claims(WS, PROG, [claim_of(env)])


async def allow(env: PostingEnv, *places: str) -> None:
    goal = await env.store.get_goal(env.goal_id)
    assert env.runtime.permissions is not None
    await env.runtime.permissions.give(
        goal_id=env.goal_id, gate="publish", most_micros=0, uses=3, until=env.clock() + timedelta(days=9),
        places=places, goal_sha256=goal_digest(goal.spec), given_by="owner",
    )


NOT_ANY_MORE = [(turned_down, "turned this down, and that is final."), (contradicted, "sources disagree about it")]


@pytest.mark.parametrize(
    ("status", "proof", "by", "told", "why"),
    [
        ("verified", {"label": "confirmed"}, "checks", None, None),
        ("verified", None, None, None, None),
        ("rejected", {"label": "confirmed"}, "owner", True, "turned_down"),
        ("contradicted", {"label": "confirmed"}, "owner", None, "disputed"),
        ("contradicted", {"label": "disputed"}, "owner", True, None),
        ("contradicted", {"label": "disputed"}, "owner", False, "disputed"),
        ("verified", {"label": "disputed"}, "owner", None, None),
        ("verified", {"label": "disputed"}, "owner", False, "disputed"),
        ("unverified", {"label": "confirmed"}, None, None, "unchecked"),
        ("verified", {"label": "one_source", "partly_compared": True}, "checks", None, "unchecked"),
        ("verified", {"label": "one_source", "partly_compared": True}, "owner", False, None),
        ("verified", {"label": "not_checked"}, "reviewer:Anna", False, None),
        ("verified", {"label": "not_checked"}, "checks", False, "unchecked"),
    ],
)
def test_one_rule_says_what_may_be_said(status: str, proof: Any, by: Any, told: Any, why: Any) -> None:
    provenance = {"reviewed_by": by, **({"proof": proof} if proof else {})}
    assert why_not_said(status, provenance, told_as_disputed=told) == why


@pytest.mark.asyncio
@pytest.mark.parametrize(("happens", "says"), NOT_ANY_MORE)
async def test_a_claim_that_falls_while_the_video_is_made_keeps_it_from_the_own_page(
    tmp_path: Path, happens: Callable[[PostingEnv], Awaitable[None]], says: str
) -> None:
    own = OwnPaper()
    env = PostingEnv(tmp_path, {"own-page": own})
    env.pipeline.answers = [{}, {"state": "running"}]
    cycle = await env.start("autonomous")
    phase, order = env.pipeline.orders[-1]
    await happens(env)
    await env.pipeline.finish(cycle.data["creative_job_id"], phase, order)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    for _ in range(3):
        cycle = await env.go_on(cycle, seconds=10)
    assert cycle.state == "held" and own.count("send") == 0 and await env.rows(cycle) == []
    told = await env.last(cycle)
    assert happens is not turned_down or "The owner turned this down" in told
    assert CLAIM.rstrip(".") in told and says in told and "content base video change" in told


@pytest.mark.asyncio
@pytest.mark.parametrize(("happens", "says"), NOT_ANY_MORE)
@pytest.mark.parametrize("ahead", [True, False])
async def test_a_post_that_waits_for_its_time_is_held_whoever_said_yes(
    tmp_path: Path, happens: Callable[[PostingEnv], Awaitable[None]], says: str, ahead: bool
) -> None:
    paper = ScriptedPlace()
    env = PostingEnv(tmp_path, {"paper": paper, "own-page": OwnPaper()})
    await env.goal("autonomous", [{**PAPER, **AT_18}])
    if ahead:
        await allow(env, "paper")
    cycle = await env.again()
    while cycle.state == "waiting":
        cycle = await env.answer(cycle)
    assert (await env.row(cycle)).state == "planned"
    await happens(env)
    for _ in range(5):
        cycle = await env.go_on(cycle, hours=1.5)
    assert cycle.state == "held" and says in await env.last(cycle) and paper.count("send") == 0
    held = [one for one in await env.summaries(cycle) if says in one]
    assert len(held) == 1  # told once, however often it is looked at


@pytest.mark.asyncio
async def test_a_person_who_is_asked_to_publish_is_told_first(tmp_path: Path) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper()})
    cycle = await env.start("approval")
    while cycle.stage != "publish_gate":
        cycle = await env.answer(cycle)
    request = await env.request(cycle)
    await turned_down(env)
    cycle = await env.go_on(cycle, seconds=2)
    assert cycle.state == "held" and "turned this down" in await env.last(cycle)
    assert (await env.store.get_approval(request.approval_id)).status == "cancelled"
    cycle = await env.orch.run_until_blocked((await env.orch.resume(cycle.cycle_id, OWNER)).cycle_id)
    assert cycle.state == "held" and "turned this down" in await env.last(cycle)


async def confirm(env: PostingEnv, cycle: Cycle) -> Cycle:
    """What `content base video confirm-words` does."""
    video = await env.videos.get(cycle.data["production_id"])
    lines = [{"number": at, "line_id": line.line_id, "text": line.text} for at, line in enumerate(video.lines, 1)]
    words = words_to_confirm(SimpleNamespace(lines=lines, doing=video.doing), 1)  # type: ignore[arg-type]
    assert words is not None, video.doing
    await env.orch.change_video(video.production_id, OWNER, expected_revision=video.revision, changes=[words])
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    while cycle.state == "waiting":
        cycle = await env.answer(cycle)
    return cycle


@pytest.mark.asyncio
async def test_a_person_can_answer_for_words_that_are_only_disputed(tmp_path: Path) -> None:
    own = OwnPaper()
    env = PostingEnv(tmp_path, {"own-page": own})
    cycle = await env.allowed("approval", [{"place_id": "own-page", **AT_18}])
    await contradicted(env)
    cycle = await env.go_on(cycle, seconds=5)
    assert cycle.state == "held"
    cycle = await confirm(env, cycle)
    assert cycle.state == "running", await env.last(cycle)
    for _ in range(3):
        cycle = await env.go_on(cycle, hours=3)
    assert cycle.state == "completed" and own.count("send") == 1
    # A no ends it all the same.
    assert await env.posting.tell_of_claims() == 0
    await env.evidence.reject_claims(WS, PROG, [claim_of(env)])
    assert await env.posting.tell_of_claims() == 1


@pytest.mark.asyncio
async def test_a_line_that_says_itself_that_sources_disagree_goes_out(tmp_path: Path) -> None:
    own = OwnPaper()
    env = PostingEnv(tmp_path, {"own-page": own})
    cycle = await env.start("approval", [{"place_id": "own-page", **AT_18}])
    while cycle.stage != "publish_gate":
        cycle = await env.answer(cycle)
    video = await env.videos.get(cycle.data["production_id"])
    told = SetLine(line_id="line-1", text=f"Sources disagree about this: {CLAIM}")
    await env.orch.change_video(video.production_id, OWNER, expected_revision=video.revision, changes=[told])
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    while cycle.state == "waiting":
        cycle = await env.answer(cycle)
    await contradicted(env)
    for _ in range(3):
        cycle = await env.go_on(cycle, hours=3)
    assert cycle.state == "completed" and own.count("send") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("happens", "says"), NOT_ANY_MORE)
async def test_the_owner_is_told_once_of_a_post_that_is_there_and_nothing_is_taken_down(
    tmp_path: Path, happens: Callable[[PostingEnv], Awaitable[None]], says: str
) -> None:
    own = OwnPaper()
    env = PostingEnv(tmp_path, {"own-page": own})
    cycle = await env.allowed("autonomous")
    cycle = await env.go_on(cycle, seconds=5)
    row = await env.row(cycle)
    assert row.state == "live" and await env.posting.tell_of_claims() == 0
    await happens(env)
    assert [await env.posting.tell_of_claims() for _ in range(3)] == [1, 0, 0]
    (told,) = [one for one in await env.notices() if "may not be said any more" in one]
    assert says in told and told.endswith(f"It stays there until you take it down: `content base post take-down {row.row_id}`.")
    assert "confirm-words" not in told and "video change" not in told
    assert (await env.row(cycle)).state == "live" and own.count("remove") == 0


@pytest.mark.asyncio
async def test_a_claim_that_falls_at_the_last_moment_is_seen_in_the_step_that_begins_the_send(tmp_path: Path) -> None:
    own = OwnPaper()
    env = PostingEnv(tmp_path, {"own-page": own})
    cycle = await env.allowed("autonomous", [{"place_id": "own-page", **AT_18}])
    problems = own.problems

    async def meanwhile(post: Post) -> tuple[str, ...]:
        await env.evidence.reject_claims(WS, PROG, [claim_of(env)])
        return await problems(post)

    env.clock.forward(hours=6, seconds=5)
    own.problems = meanwhile  # type: ignore[method-assign]
    await env.posting.sender.send_due()
    assert own.count("send") == 0 and (await env.row(cycle)).state == "planned"


# --- Right before the post is made


class Uploads(ScriptedPlace):
    """A send in parts. The test does something after the first."""

    def __init__(self) -> None:
        super().__init__()
        self.begun, self.go_on = asyncio.Event(), asyncio.Event()

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        await notes.write("part", "1")
        self.begun.set()
        await self.go_on.wait()
        await notes.write("part", "2")  # notes always go through
        return await super().send(post, key, notes)


async def uploading(tmp_path: Path) -> tuple[PostingEnv, Uploads, Cycle, asyncio.Task[int]]:
    paper = Uploads()
    env = PostingEnv(tmp_path, {"paper": paper, "own-page": OwnPaper()})
    cycle = await env.allowed("approval", [PAPER])
    sending = asyncio.create_task(env.posting.sender.send_due())
    await paper.begun.wait()
    return env, paper, cycle, sending


@pytest.mark.asyncio
async def test_a_stop_reaches_an_upload_that_has_begun(tmp_path: Path) -> None:
    env, paper, cycle, sending = await uploading(tmp_path)
    result = await env.panic.stop_all(WS, OWNER, "Stop!")
    (post,) = [one for one in result.work if "being sent" in one.says]
    assert post.state == "cannot_stop" and "that still goes on" in post.says
    assert (await env.panic.status(WS)).all_quiet is False
    paper.go_on.set()
    await sending
    row = await env.row(cycle)
    assert paper.count("send") == 0 and (row.state, row.address, row.notes) == ("cancelled", None, {})
    assert row.reason == "This was stopped while the video was on its way, so no post was made of it."
    assert (await env.panic.status(WS)).all_quiet is True


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["claim", "mode"])
async def test_what_ends_the_yes_reaches_an_upload_too(tmp_path: Path, what: str) -> None:
    env, paper, cycle, sending = await uploading(tmp_path)
    if what == "claim":
        await turned_down(env)
    else:
        await env.store.set_mode(env.goal_id, "sandbox_publish", {})
    paper.go_on.set()
    await sending
    row = await env.row(cycle)
    assert paper.count("send") == 0 and (row.state, row.tries) == ("planned", 0)
    for _ in range(3):
        cycle = await env.go_on(cycle, minutes=2)
    assert cycle.state == "held" and paper.count("send") == 0


@pytest.mark.asyncio
async def test_a_send_that_nobody_stops_makes_one_post(tmp_path: Path) -> None:
    env, paper, cycle, sending = await uploading(tmp_path)
    paper.now_send(LIVE)
    paper.go_on.set()
    await sending
    assert (await env.row(cycle)).state == "live" and paper.count("send") == 1


# --- A no that names other claims


OTHER = "The arm costs ten euros."


async def asked_beside(env: PostingEnv, mode: str = "approval") -> tuple[str, Any]:
    """Another goal of the program is asked about the claim of the video and about one more."""
    first = env.goal_id
    other = env.evidence.add(WS, PROG, OTHER, supporting=1, proof=proof(address="https://weld.example/x"))
    env.pipeline.stable_claims.add(other)
    request = await env.request(await env.start(mode, ["own-page"]))
    env.pipeline.stable_claims.discard(other)
    env.goal_id = first
    return other, request


async def says_no(env: PostingEnv, request: Any, *claims: str) -> None:
    await env.runtime.approvals.decide(
        request.approval_id, actor=OWNER, action="reject", reason="This one is wrong.",
        subject_sha256=request.subject_sha256, rejected_claim_ids=list(claims),
    )


async def status_of(env: PostingEnv, claim: str) -> tuple[str, str | None]:
    (found,) = await env.evidence.claims_for(WS, PROG, [claim])
    return found["verification_status"], found["reviewed_by"]


@pytest.mark.asyncio
@pytest.mark.parametrize("asked_first", [False, True])
async def test_a_no_to_one_claim_leaves_a_video_alone_that_says_another(tmp_path: Path, asked_first: bool) -> None:
    own = OwnPaper()
    env = PostingEnv(tmp_path, {"own-page": own})
    claim = claim_of(env)
    if asked_first:  # so the request lists the claim as unchecked, and it is kept by the checks only after that
        other, request = await asked_beside(env)
    env.pipeline.answers = [{}, {"state": "running"}]
    cycle = await env.start("autonomous")
    run = env.pipeline.orders[-1]
    kept = await status_of(env, claim)
    if not asked_first:
        other, request = await asked_beside(env)
    listed = {one["claim_id"]: "previously_reviewed_by" in one for one in request.subject["claims"]}
    assert listed == {claim: not asked_first, other: False}
    await says_no(env, request, other)
    assert kept[0] == "verified" and await status_of(env, claim) == kept
    assert (await status_of(env, other))[0] == "rejected"
    await env.pipeline.finish(cycle.data["creative_job_id"], *run)
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    for _ in range(3):
        cycle = await env.go_on(cycle, seconds=10)
    assert cycle.state == "completed" and own.count("send") == 1, await env.last(cycle)
    # The no is applied again whenever its cycle takes the step. That changes nothing either.
    assert await status_of(env, claim) == kept


@pytest.mark.asyncio
@pytest.mark.parametrize("fell", ["unchecked", "disputed"])
async def test_a_no_to_one_claim_never_lifts_another_that_fell_meanwhile(tmp_path: Path, fell: str) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper()})
    await env.start("autonomous")
    other, request = await asked_beside(env)
    if fell == "disputed":
        await contradicted(env)
    else:
        await env.evidence.unverify_claims(WS, PROG, [claim_of(env)])
    before = await status_of(env, claim_of(env))
    await says_no(env, request, other)
    assert before[0] == {"unchecked": "unverified", "disputed": "contradicted"}[fell]
    assert await status_of(env, claim_of(env)) == before


@pytest.mark.asyncio
async def test_after_a_no_that_names_claims_each_goal_asks_as_its_mode_says_and_once(tmp_path: Path) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper()})
    claim = claim_of(env)
    await env.start("autonomous")
    other, request = await asked_beside(env)
    await says_no(env, request, other)
    # Where a person decides, they are asked about what only a check has kept, and not about what was turned down.
    cycle = await env.start("approval", ["own-page"])
    again = await env.request(cycle)
    assert again.gate == "evidence" and [one["claim_id"] for one in again.subject["claims"]] == [claim]  # type: ignore[typeddict-item]
    cycle = await env.answer(cycle)
    assert (await env.request(cycle)).gate == "create"
    # Kept by a person now, so nobody is asked again, and the unattended goal asks nobody at all.
    assert (await env.request(await env.start("approval", ["own-page"]))).gate == "create"
    assert (await env.start("autonomous")).state != "waiting"


# --- While a request waits


async def at_gate(env: PostingEnv, gate: str) -> Cycle:
    cycle = await env.start("approval")
    while cycle.stage != gate:
        cycle = await env.answer(cycle)
    return cycle


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", ["create_gate", "publish_gate"])
@pytest.mark.parametrize("crash", [False, True])
async def test_a_request_is_withdrawn_when_a_claim_falls_also_when_the_save_after_it_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gate: str, crash: bool
) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper()})
    cycle = await at_gate(env, gate)
    request = await env.request(cycle)
    await env.evidence.reject_claims(WS, PROG, [claim_of(env)])
    if crash:
        with monkeypatch.context() as broken:

            async def away(*_: Any) -> Any:
                raise ConnectionError

            broken.setattr(env.store, "save_cycle", away)
            await env.go_on(cycle, seconds=2)
        assert (await env.store.get_approval(request.approval_id)).status == "cancelled"
    cycle = await env.go_on(cycle, seconds=2)
    assert (cycle.state, cycle.stage) == ("held", gate) and "turned this down" in await env.last(cycle)
    assert (await env.store.get_approval(request.approval_id)).status == "cancelled"
    # It can be mended: the line is changed, and the video is planned anew.
    video = await env.videos.get(cycle.data["production_id"])
    told = SetLine(line_id="line-1", text="Look at this arm.", claim_ids=())
    await env.orch.change_video(video.production_id, OWNER, expected_revision=video.revision, changes=[told])
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "create_gate"), await env.last(cycle)


# --- The look at posts that are there


@pytest.mark.asyncio
async def test_only_posts_whose_claim_fell_are_read(tmp_path: Path) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper()})
    cycle = await env.go_on(await env.allowed("autonomous"), seconds=5)
    assert (await env.row(cycle)).state == "live"
    said, looked = env.posting._said, []
    assert said is not None
    of_cycle = said.of_cycle

    async def counted(goal_id: str, cycle_id: str) -> Any:
        looked.append(cycle_id)
        return await of_cycle(goal_id, cycle_id)

    said.of_cycle = counted  # type: ignore[method-assign]
    assert await env.posting.tell_of_claims() == 0 and looked == []
    await contradicted(env)
    assert [await env.posting.tell_of_claims() for _ in range(3)] == [1, 0, 0] and looked == [cycle.cycle_id]
