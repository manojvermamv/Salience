"""A goal with places: what it says, whose yes it needs, and what is put to them."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from salience.base import going_out
from salience.base.choices import lessons, next_choice, openings_of, opens_with, why_not_counted
from salience.base.contracts import Approval, Cycle, GoalSpec, PlaceWish, RunRequest, check_new_goal, read_spec, stored_spec
from salience.base.payloads import PostSubject, PostView, is_about_posts
from salience.base.policy import publish_block_reason
from salience.base.post_words import sources_of
from salience.base.post_view import learned_view, places_view
from salience.base.posting import send_at
from salience.posting.contracts import Limit, PlaceBroken, Post, Shown, Usable
from salience.posting.records import KeptChoice
from salience.shared.clock import utcnow
from salience.studio.production import Line, RedoShot, VideoSettings
from salience.told import Conflict
from support.desk import CUT_OFF
from support.places import ACCOUNT, DELIVERED, LIVE, NOT_THERE, UNKNOWN, ScriptedPlace, refused
from support.posting_pipeline import OWNER, SOURCE, OwnPaper, PostingEnv, proof, as_before
from support.studio_productions import intent, production
from support.video_pipeline import PROG, PUBLISH, WS

OWN = {"place_id": "own-page"}


def spec(**fields: Any) -> GoalSpec:
    return GoalSpec(workspace_id=WS, content_program_id=PROG, niche="Robots that weld", **fields)


def view(**changes: Any) -> PostView:
    fields: dict[str, Any] = {
        "place_id": "own-page", "name": "Your own page", "account": "Your own page", "title": "T", "text": "x",
        "who_can_see": "everyone", "send_at": "At once.", "outside": False, "post_sha256": "a" * 64,
    }
    return PostView(**{**fields, **changes})  # type: ignore[typeddict-item]


def subject(*posts: PostView) -> PostSubject:
    return PostSubject(
        production_id="p", video_sha256="b" * 64, title="T", captions_sha256=None, made_with_ai=True, posts=list(posts),
        already_there=[], notes=[],
    )


def approval(asked: PostSubject, decided_by: str | None, status: Any = "approved") -> Approval:
    return Approval(
        approval_id="a", workspace_id=WS, cycle_id="c", gate="publish", status=status, approver_kind="auto",
        subject=asked, subject_sha256="", summary="", expires_at=utcnow(), decided_by=decided_by,
    )


OUTSIDE = view(place_id="paper", name="Paper", outside=True)


# --- What a goal says


def test_a_goal_names_places_and_when() -> None:
    goal = spec(video_intent=intent(), places=[OWN, {"place_id": "paper", "at": "18:00", "time_zone": "Europe/Berlin"}])
    assert goal.places == (
        PlaceWish(place_id="own-page"), PlaceWish(place_id="paper", at="18:00", time_zone="Europe/Berlin")
    )
    assert GoalSpec.model_validate(goal.model_dump(mode="json")) == goal
    check_new_goal(goal)
    run = RunRequest(workspace_id=WS, content_program_id=PROG, niche="n", video_intent=intent(), places=[OWN])  # type: ignore[list-item]
    assert run.to_spec().places == (PlaceWish(place_id="own-page"),)


def test_a_goal_that_was_stored_before_places_reads_as_it_did() -> None:
    stored = spec(publish=PUBLISH).model_dump(mode="json")
    del stored["places"]
    goal = GoalSpec.model_validate(stored)
    assert goal.places == () and goal.publish == PUBLISH


@pytest.mark.parametrize(
    ("places", "why"),
    [
        ([OWN, OWN], "each place once"),
        ([{**OWN, "at": "18:00"}], "needs its time zone"),
        ([{**OWN, "time_zone": "Europe/Berlin"}], "goes only with a time of day"),
        ([{**OWN, "at": "24:00", "time_zone": "UTC"}], "hours and minutes"),
        ([{**OWN, "at": "6pm", "time_zone": "UTC"}], "hours and minutes"),
        ([{**OWN, "who_can_see": "friends"}], "who_can_see"),
        ([{**OWN, "color": "red"}], "color"),
    ],
)
def test_a_wish_that_makes_no_sense_is_refused(places: list[Any], why: str) -> None:
    with pytest.raises(ValidationError, match=why):
        spec(video_intent=intent(), places=places)


def test_places_and_a_publishing_account_do_not_go_together() -> None:
    with pytest.raises(ValidationError, match="either places or a publishing account"):
        spec(video_intent=intent(), places=[OWN], publish=PUBLISH)


def test_a_new_goal_with_places_needs_a_real_time_zone_and_a_video() -> None:
    wish = {**OWN, "at": "18:00", "time_zone": "Mars/Olympus"}
    with pytest.raises(ValueError, match="time zone by its name"):
        check_new_goal(spec(video_intent=intent(), places=[wish]))
    with pytest.raises(ValueError, match="which says what its video or text is for"):
        check_new_goal(spec(places=[OWN]))
    # A stored goal is read all the same: the names a computer knows can differ, and a stop has to read every goal.
    assert spec(video_intent=intent(), places=[wish]).places[0].time_zone == "Mars/Olympus"


def test_a_stored_goal_still_tells_whether_its_pace_was_fixed() -> None:
    def pace_is_fixed(video: Any) -> bool:
        stored = read_spec(stored_spec(spec(video_intent=intent(), video=video, places=[OWN])))
        return stored.video is not None and "pace" in stored.video.model_fields_set

    assert not pace_is_fixed({"aspect": "1:1"})
    # Every answer has all settings, and so has what is stored. Only what the owner gave is noted beside them.
    goal = spec(video_intent=intent(), video={"aspect": "1:1"})
    assert goal.model_dump(mode="json")["video"] == VideoSettings(aspect="1:1").model_dump(mode="json")
    assert stored_spec(goal) == goal.model_dump(mode="json")
    run = RunRequest(workspace_id=WS, content_program_id=PROG, niche="n", video_intent=intent(), video={"aspect": "1:1"})  # type: ignore[arg-type]
    assert run.to_spec().video.model_fields_set == {"aspect"}  # type: ignore[union-attr]
    assert pace_is_fixed({"pace": "steady"}) and pace_is_fixed(VideoSettings(pace="calm"))


# --- What a mode allows


def test_a_goal_with_places_publishes_where_its_mode_does() -> None:
    def blocked(mode: Any) -> str | None:
        return publish_block_reason(spec(video_intent=intent(), places=[OWN], mode=mode))

    assert blocked("draft") == blocked("research_only") == "This goal's mode does not publish."
    assert blocked("approval") is blocked("sandbox_publish") is blocked("autonomous") is None


# --- Whose yes lets a post out


def test_only_a_person_lets_a_post_leave_this_computer() -> None:
    own, both = subject(view()), subject(view(), OUTSIDE)
    assert going_out.who_is_asked("auto", own) == "auto"
    assert going_out.who_is_asked("person", own) == "person"
    assert going_out.who_is_asked("auto", both) == "person"
    for nobody in ("ai:no-checks", "rule:publish_rule", "system", None):
        assert not going_out.is_enough(approval(both, nobody), "auto")
        assert going_out.is_enough(approval(own, nobody), "auto") and not going_out.is_enough(approval(own, nobody), "person")
    for person in ("owner", "reviewer:ana"):
        assert going_out.is_enough(approval(both, person), "auto") and going_out.is_enough(approval(own, person), "person")
    assert not going_out.is_enough(approval(own, "owner", status="pending"), "auto")
    assert not going_out.is_enough(approval(both, "owner", status="cancelled"), "auto")


def test_a_view_that_does_not_say_where_it_goes_counts_as_outside() -> None:
    unclear = view()
    del unclear["outside"]  # type: ignore[misc]
    assert going_out.who_is_asked("auto", subject(unclear)) == "person"


def test_the_wait_names_where_it_goes() -> None:
    assert going_out.waits_for_a_person(subject(view(), OUTSIDE)) == (
        "Waiting for a person to allow posting to Paper, because that goes outside this computer."
    )
    more = subject(OUTSIDE, view(place_id="wall", name="Wall", outside=True))
    assert "posting to Paper and Wall, because" in (going_out.waits_for_a_person(more) or "")
    assert going_out.waits_for_a_person(subject(view())) is None


# --- What is asked at the gate


PAPER = {"place_id": "paper", "who_can_see": "everyone"}
LATER = {"place_id": "own-page", "at": "18:00", "time_zone": "UTC"}


def two(tmp_path: Path, **paper: Any) -> tuple[PostingEnv, OwnPaper, ScriptedPlace]:
    own, outside = OwnPaper(), ScriptedPlace(**paper)
    return PostingEnv(tmp_path, {"own-page": own, "paper": outside}), own, outside


async def shown(env: PostingEnv, cycle: Cycle) -> PostSubject:
    subject = (await env.request(cycle)).subject
    assert is_about_posts(subject)
    return subject


async def to_the_gate(env: PostingEnv, *args: Any, **fields: Any) -> Cycle:
    cycle = await env.start(*args, **fields)
    while cycle.state == "waiting" and cycle.stage != "publish_gate":
        cycle = await env.answer(cycle)
    return cycle


@pytest.mark.asyncio
async def test_a_person_sees_each_post_as_it_will_read(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    cycle = await to_the_gate(
        env, "approval", ["own-page", {"place_id": "paper", "at": "18:00", "time_zone": "Europe/Berlin"}]
    )
    request = await env.request(cycle)
    asked = await shown(env, cycle)
    assert (asked["title"], asked["made_with_ai"], asked["video_sha256"]) == (
        "Robots that weld", True, cycle.data["video_sha256"]
    )
    own, paper = asked["posts"]
    assert (own["name"], own["who_can_see"], own["send_at"], own["outside"]) == (
        "Your own page", "everyone", "At once after the yes.", False
    )
    assert own["title"] == "Robots that weld" and SOURCE in own["text"]
    # Outside nothing is public unless the goal says so.
    assert (paper["account"], paper["who_can_see"], paper["outside"]) == (ACCOUNT, "only_me", True)
    assert paper["send_at"] == "At the next 18:00 in Europe/Berlin after the yes."
    assert request.summary == (
        "Allow “Robots that weld” to be posted: your own page for everyone; Paper for only you as "
        "Bee Channel, at the next 18:00 in Europe/Berlin. "
        "Only a person can allow what goes outside this computer."
    )
    assert await env.last(cycle) == (
        "Waiting for a person to allow posting to Paper, because that goes outside this computer."
    )
    assert await env.rows(cycle) == []


@pytest.mark.asyncio
async def test_the_notes_of_the_video_are_in_the_request(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    env.pipeline.notes = ["Nobody checked whether a logo of somebody else is in it."]
    cycle = await to_the_gate(env, "approval")
    assert (await shown(env, cycle))["notes"] == env.pipeline.notes
    assert (await env.request(cycle)).summary.endswith("Read its notes first: they say what nobody could check.")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["autonomous", "sandbox_publish"])
async def test_the_own_page_goes_on_unattended(tmp_path: Path, mode: str) -> None:
    env, own, _ = two(tmp_path)
    cycle = await env.start(mode)
    assert (cycle.state, cycle.stage) == ("running", "publication")
    cycle = await env.go_on(cycle)
    assert (cycle.state, await env.last(cycle)) == ("completed", "On your own page.")
    assert own.count("send") == 1 and all(one.approver_kind == "auto" for one in await env.store.list_approvals())


@pytest.mark.asyncio
async def test_in_an_automated_mode_what_goes_outside_waits_for_a_person(tmp_path: Path) -> None:
    env, own, paper = two(tmp_path)
    cycle = await env.start("autonomous", ["own-page", PAPER])
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate")
    assert (await env.request(cycle)).approver_kind == "person"
    waits = "Waiting for a person to allow posting to Paper, because that goes outside this computer."
    assert await env.last(cycle) == (await env.panic.status(WS)).working[0].sentence == waits
    for _ in range(3):
        cycle = await env.go_on(cycle, minutes=5)
    assert cycle.state == "waiting" and own.count("send") == paper.count("send") == 0
    cycle = await env.go_on(await env.answer(cycle))
    assert (cycle.state, await env.last(cycle)) == ("completed", "On your own page. On Paper.")


@pytest.mark.asyncio
@pytest.mark.parametrize("by", ["ai:no-checks", "rule:publish_rule", "system"])
async def test_a_yes_that_no_person_gave_sends_nothing_outside(tmp_path: Path, by: str) -> None:
    env, _, paper = two(tmp_path)
    cycle = await env.start("autonomous", [PAPER])
    asked = await env.request(cycle)
    # As if the gate had let it through, or an older version had.
    await env.store.resolve_approval(asked.approval_id, status="approved", decided_by=by, reason="Fine")
    for _ in range(3):
        cycle = await env.go_on(cycle)
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate")
    assert (await env.request(cycle)).approval_id != asked.approval_id
    assert await env.rows(cycle) == [] and paper.count("send") == 0
    cycle = await env.go_on(await env.answer(cycle))
    assert cycle.state == "completed" and paper.count("send") == 1


@pytest.mark.asyncio
async def test_sandbox_mode_posts_only_on_this_computer(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    cycle = await env.start("sandbox_publish", [PAPER])
    assert (cycle.state, cycle.stage) == ("held", "brief")
    assert await env.last(cycle) == "Sandbox mode posts only to places on this computer, and Paper is not one."
    assert env.pipeline.orders == [] and paper.calls == []


@pytest.mark.asyncio
async def test_what_a_place_can_never_take_is_told_before_the_video_is_planned(tmp_path: Path) -> None:
    limit = Limit(name="max_seconds", value=10, source_url="https://paper.example/rules", checked_on=date(2026, 12, 1))
    env, _, _ = two(tmp_path, limits=(limit,))
    cycle = await env.start("autonomous", [PAPER, "nowhere"])
    assert (cycle.state, cycle.stage) == ("held", "brief") and env.pipeline.orders == []
    told = await env.last(cycle)
    assert "The place “nowhere” is not set up on this installation." in told
    assert "The video is 12 seconds long; Paper allows 10." in told


@pytest.mark.asyncio
async def test_a_problem_at_the_gate_holds_the_cycle_and_asks_nobody(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    paper.usable = Usable(problem="Paper no longer accepts the connection. Connect it again.", cause="needs_setup")
    cycle = await to_the_gate(env, "approval", ["own-page", PAPER])
    assert (cycle.state, cycle.stage) == ("held", "publish_gate")
    assert await env.last(cycle) == (
        "Paper no longer accepts the connection. Connect it again. Nothing was posted. This is looked at every 5 "
        "minutes, and once it is mended it goes on by itself."
    )
    assert await env.requests(cycle) == []
    for _ in range(5):  # as often as it takes, since looking starts nothing
        cycle = await env.orch.resume(cycle.cycle_id, OWNER)
        assert cycle.state == "held"
    paper.usable = Usable(account=ACCOUNT)
    assert (await env.orch.resume(cycle.cycle_id, OWNER)).state == "waiting"


@pytest.mark.asyncio
async def test_sources_are_left_out_until_the_text_fits_and_credits_never(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    more = env.evidence.add(WS, PROG, "Seams are checked.", supporting=1, proof=proof("Seam Post", "https://seam.example/1"))
    env.pipeline.stable_claims.add(more)
    first, second = env.pipeline.lines
    env.pipeline.lines = (first, second.model_copy(update={"claim_ids": (more,)}))
    both = f"{SOURCE}\nSource: Seam Post, 2026-12-21, https://seam.example/1"

    def allows(characters: int) -> None:
        limit = Limit(
            name="text_characters", value=characters, source_url="https://own.example", checked_on=date(2026, 12, 1)
        )
        own.card = own.card.model_copy(update={"limits": (limit,)})
        own.shown = lambda post: Shown(  # type: ignore[method-assign]
            title=post.title, text=f"{post.text}|{post.credits}", title_length=1,
            text_length=len(post.text) + len(post.credits),
        )

    credits = env.pipeline.credits[0]
    allows(len(both) + len(credits))
    assert (await shown(env, await to_the_gate(env, "approval")))["posts"][0]["text"] == f"{both}|{credits}"
    allows(len(both) + len(credits) - 1)
    assert (await shown(env, await to_the_gate(env, "approval")))["posts"][0]["text"] == f"{SOURCE}|{credits}"
    allows(len(credits))
    assert (await shown(env, await to_the_gate(env, "approval")))["posts"][0]["text"] == f"|{credits}"
    allows(len(credits) - 1)
    cycle = await to_the_gate(env, "approval")
    assert cycle.state == "held" and "The text is 49 characters long; Your own page allows 48." in await env.last(cycle)


@pytest.mark.asyncio
async def test_what_a_post_that_fits_was_shown_as_is_what_is_planned(tmp_path: Path) -> None:
    """The number of sources that fitted is found again without asking the place once more."""
    env, own, _ = two(tmp_path)
    limit = Limit(name="text_characters", value=5, source_url="https://own.example", checked_on=date(2026, 12, 1))
    own.card = own.card.model_copy(update={"limits": (limit,)})
    cycle = await env.allowed("approval")
    asked = own.count("problems")
    assert cycle.stage == "publication"
    row = await env.row(cycle)
    assert row.post.text == "" and row.post.credits == env.pipeline.credits[0]
    assert own.count("problems") == asked


@pytest.mark.asyncio
async def test_a_video_without_a_headline_is_called_by_its_first_line(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    env.pipeline.headline = ""
    cycle = await to_the_gate(env, "approval")
    assert (await shown(env, cycle))["title"] == "This arm learned to weld in 40 hours."
    first, second = env.pipeline.lines
    env.pipeline.lines = (first.model_copy(update={"text": "Very " * 25 + "long."}), second)
    cycle = await to_the_gate(env, "approval")
    assert cycle.state == "held" and "it has nothing to be posted under" in await env.last(cycle)


@pytest.mark.asyncio
async def test_without_places_set_up_a_goal_with_places_says_so(tmp_path: Path) -> None:
    env = PostingEnv(tmp_path, {})
    cycle = await env.start()
    assert cycle.state == "held" and "“own-page” is not set up on this installation" in await env.last(cycle)
    env.orch._posting = None
    assert await env.last(await env.start()) == (
        "No place to post is set up on this installation. Set POSTING_PLACES and start it again. This is "
        "looked at every 5 minutes, and once it is mended it goes on by itself."
    )


# --- After the yes


@pytest.mark.asyncio
async def test_the_cycle_is_at_its_step_before_anything_is_planned(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    plan, seen = env.posting.ledger.plan, []

    async def watched(**fields: Any) -> Any:
        cycle = await env.store.get_cycle(fields["cycle_id"])
        seen.append((cycle.state, cycle.stage))
        return await plan(**fields)

    env.posting.ledger.plan = watched  # type: ignore[method-assign]
    await env.start("autonomous")
    assert seen == [("running", "publication")]


@pytest.mark.asyncio
async def test_two_places_of_which_one_refuses(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    paper.now_send(refused())
    cycle = await env.go_on(await env.allowed("approval", ["own-page", PAPER]))
    assert cycle.state == "completed"
    assert await env.last(cycle) == "On your own page. Paper refused it: Paper does not take videos of bees."
    assert "The video goes to your own page now and to Paper now." in await env.summaries(cycle)
    assert await env.last(cycle) in await env.notices()


@pytest.mark.asyncio
async def test_when_every_place_refuses_the_cycle_is_held_and_resuming_tries_again(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    own.now_send([refused("The disk is full.", again="never"), LIVE])
    cycle = await env.go_on(await env.start())
    assert (cycle.state, cycle.stage) == ("held", "publication")
    assert await env.last(cycle) == (
        "Your own page refused it: The disk is full. Let it go on to try again, or end it."
    )
    before = await env.row(cycle)
    # Nothing goes on by itself.
    for _ in range(3):
        assert (await env.go_on(cycle, hours=1)).state == "held"
    assert own.count("send") == 1
    cycle = await env.orch.resume(cycle.cycle_id, OWNER)
    assert cycle.state == "running"
    cycle = await env.go_on(await env.go_on(cycle))
    assert (cycle.state, await env.last(cycle)) == ("completed", "On your own page.")
    assert (await env.row(cycle)).row_id == before.row_id and len(await env.requests(cycle)) == 1


@pytest.mark.asyncio
async def test_another_account_needs_another_yes(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    cycle = await env.allowed("approval", [PAPER])
    paper.usable = Usable(account="Wasp Channel")
    cycle = await env.go_on(cycle)
    assert cycle.state == "held" and "connected as Wasp Channel now, but the yes was for Bee Channel" in await env.last(cycle)
    assert paper.count("send") == 0
    cycle = await env.orch.run_until_blocked((await env.orch.resume(cycle.cycle_id, OWNER)).cycle_id)
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate")
    assert (await shown(env, cycle))["posts"][0]["account"] == "Wasp Channel"
    cycle = await env.answer(cycle)
    cycle = await env.go_on(cycle)
    assert cycle.state == "completed" and paper.count("send") == 1


@pytest.mark.asyncio
async def test_an_unknown_post_is_asked_about_once_and_the_answer_goes_on(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    paper.now_send([CUT_OFF, LIVE])
    paper.now_look(UNKNOWN)
    cycle = await env.go_on(await env.allowed("approval", [PAPER]))
    for _ in range(4):
        cycle = await env.go_on(cycle, minutes=6)
    question = "It is not known whether the video is on Paper. Please look there and say whether it is."
    assert cycle.state == "held" and question in await env.last(cycle)
    assert sum(question in notice for notice in await env.notices()) == 1
    assert sum(question in line for line in await env.summaries(cycle)) == 1
    with pytest.raises(ValueError, match="Say first whether the video is there"):
        await env.orch.resume(cycle.cycle_id, OWNER)
    row = await env.row(cycle)
    await env.posting.sender.settle_unknown(row.row_id, address=None, sent_at=row.sent_at)
    cycle = await env.go_on(cycle)
    assert cycle.state in ("running", "completed")
    paper.now_look(LIVE)
    cycle = await env.go_on(cycle)
    assert (cycle.state, await env.last(cycle)) == ("completed", "On Paper.") and paper.count("send") == 2


@pytest.mark.asyncio
async def test_a_place_that_can_tell_after_all_ends_the_wait(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    paper.now_send(CUT_OFF)
    paper.now_look(UNKNOWN)
    cycle = await env.go_on(await env.allowed("approval", [PAPER]))
    cycle = await env.go_on(cycle, minutes=6)
    assert cycle.state == "held"
    paper.now_look(LIVE)
    cycle = await env.go_on(cycle, hours=1)
    assert (cycle.state, await env.last(cycle)) == ("completed", "On Paper.")


@pytest.mark.asyncio
async def test_a_place_that_takes_its_time_is_waited_for(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    paper.now_send(DELIVERED)
    paper.now_look(DELIVERED)
    cycle = await env.go_on(await env.allowed("approval", [PAPER]))
    for _ in range(5):
        cycle = await env.go_on(cycle, hours=2)
        assert cycle.state == "running"
    assert "Paper has had the video for more than 6 hours" in (await env.panic.status(WS)).working[0].sentence
    paper.now_look(LIVE)
    assert (await env.go_on(cycle, hours=1)).state == "completed"


@pytest.mark.asyncio
async def test_a_changed_title_after_the_yes_needs_a_new_one(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    cycle = await to_the_gate(env, "approval", [PAPER])
    request = await env.request(cycle)
    video = await env.videos.get(cycle.data["production_id"])
    # Not a change of the video that would have it planned again: only what it is called.
    env.videos._productions[video.production_id] = video.model_copy(update={"headline": "Another name"})
    await env.runtime.approvals.decide(
        request.approval_id, actor=OWNER, action="approve", reason="Fine", subject_sha256=request.subject_sha256
    )
    cycle = await env.go_on(await env.go_on(cycle))
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate")
    assert "What would be posted has changed since the yes, so it is asked about again." in await env.summaries(cycle)
    assert (await shown(env, cycle))["title"] == "Another name"
    assert await env.rows(cycle) == [] and paper.count("send") == 0
    assert (await env.go_on(await env.answer(cycle))).state == "completed"


@pytest.mark.asyncio
async def test_posts_that_never_come_out_as_shown_do_not_go_round_for_ever(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    count = iter(range(1000))
    own.shown = lambda post: Shown(title=None, text=str(next(count)), title_length=0, text_length=1)  # type: ignore[method-assign]
    cycle = await env.go_on(await env.start())
    assert cycle.state == "held" and "came out different each time" in await env.last(cycle)
    assert len(await env.requests(cycle)) <= 5 and own.count("send") == 0


class LosesSaves:
    """A store whose saves of a cycle at this step fail as often as it is told."""

    def __init__(self, env: PostingEnv, stage: str) -> None:
        self.save, self.stage, self.times = env.store.save_cycle, stage, 1
        env.store.save_cycle = self  # type: ignore[method-assign, assignment]

    async def __call__(self, cycle: Cycle, events: Any) -> Cycle:
        if cycle.stage == self.stage and self.times and "post_ids" in cycle.data:
            self.times -= 1
            raise RuntimeError("the connection was lost")
        return await self.save(cycle, events)


@pytest.mark.asyncio
async def test_a_save_that_is_lost_after_planning_makes_no_second_post(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    LosesSaves(env, "publication")
    with pytest.raises(RuntimeError):
        await env.start("autonomous", [{"place_id": "own-page", "at": "18:00", "time_zone": "UTC"}])
    (cycle,) = await env.store.list_cycles(env.goal_id)
    planned_at = (await env.row(cycle)).send_at
    cycle = await env.go_on(cycle, hours=1)
    assert cycle.state == "running" and (await env.row(cycle)).send_at == planned_at
    cycle = await env.go_on(await env.go_on(cycle, hours=6))
    assert cycle.state == "completed" and own.count("send") == 1 and len(await env.rows(cycle)) == 1


# --- When


BERLIN = {"at": "02:30", "time_zone": "Europe/Berlin"}


@pytest.mark.parametrize(
    ("since", "at"),
    [
        # The night of 28 March 2027 has no 02:30: the clocks jump from 2 to 3, so it is the first moment after.
        ("2027-03-27T12:00:00+00:00", "2027-03-28T01:00:00+00:00"),
        # The night of 31 October 2027 has two; the first of them counts.
        ("2027-10-30T12:00:00+00:00", "2027-10-31T00:30:00+00:00"),
        # A yes right at the time is for the next day.
        ("2027-06-01T00:30:00+00:00", "2027-06-02T00:30:00+00:00"),
    ],
)
def test_a_time_of_day_is_the_next_one_after_the_yes_also_when_the_clocks_change(since: str, at: str) -> None:
    wish = PlaceWish(place_id="own-page", **BERLIN)
    assert send_at(wish, datetime.fromisoformat(since)) == datetime.fromisoformat(at)
    assert send_at(PlaceWish(place_id="own-page"), datetime.fromisoformat(since)) is None


@pytest.mark.asyncio
async def test_a_post_waits_for_its_time_and_the_status_says_until_when(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    cycle = await env.start("autonomous", [{"place_id": "own-page", "at": "18:00", "time_zone": "Europe/Berlin"}])
    waits = "Waiting to post to your own page at 18:00 on 23 December (Europe/Berlin)."
    assert await env.last(cycle) == "The video goes to your own page at 18:00 on 23 December (Europe/Berlin)."
    assert (await env.panic.status(WS)).working[0].sentence == waits
    for _ in range(4):
        cycle = await env.go_on(cycle, hours=1)
    assert cycle.state == "running" and own.count("send") == 0  # 17:00 in Berlin, long past any 15 minutes
    cycle = await env.go_on(cycle, hours=1)
    assert cycle.state == "completed" and own.count("send") == 1


@pytest.mark.asyncio
async def test_a_time_that_passed_while_the_system_was_off_is_told_and_gets_the_next_one(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    cycle = await env.start("autonomous", [{"place_id": "own-page", "at": "18:00", "time_zone": "UTC"}])
    cycle = await env.go_on(cycle, hours=9)
    assert cycle.state == "held" and own.count("send") == 0
    assert "passed more than 2 hours ago, so the video was not sent" in await env.last(cycle)
    assert sum("passed more than 2 hours ago" in notice for notice in await env.notices()) == 1
    cycle = await env.go_on(await env.orch.resume(cycle.cycle_id, OWNER))
    assert cycle.state == "running"
    assert (await env.row(cycle)).send_at == datetime.fromisoformat("2026-12-24T18:00:00+00:00")
    cycle = await env.go_on(await env.go_on(cycle, hours=20), hours=1)
    assert cycle.state == "completed" and own.count("send") == 1


# --- Changing one's mind


@pytest.mark.asyncio
async def test_a_goal_stopped_after_the_yes_sends_nothing(tmp_path: Path) -> None:
    env, own, paper = two(tmp_path)
    cycle = await env.allowed("approval", ["own-page", PAPER])
    assert [row.state for row in await env.rows(cycle)] == ["planned", "planned"]
    await env.store.stop_goal(env.goal_id)
    cycle = await env.go_on(cycle)
    assert cycle.state == "stopped" and own.count("send") == paper.count("send") == 0
    assert [row.state for row in await env.rows(cycle)] == ["cancelled", "cancelled"]
    await env.store.reactivate_goal(env.goal_id)
    await env.go_on(cycle, hours=5)
    assert own.count("send") == 0


@pytest.mark.asyncio
async def test_a_stop_says_what_is_there_and_takes_nothing_down(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    cycle = await env.start("autonomous", ["own-page"])
    cycle = await env.go_on(cycle)
    await env.panic.stop_all(WS, OWNER, "Trying it")
    status = await env.panic.status(WS)
    (post,) = status.posts
    row = await env.row(cycle)
    assert (post.state, post.address, post.place) == ("live", LIVE.address, "Your own page")
    assert post.sentence == "“Robots that weld” is on your own page. It stays there until you take it down."
    assert post.what_to_do == f"content base post take-down {row.row_id}"
    assert status.all_quiet and own.count("remove") == 0


@pytest.mark.asyncio
async def test_ending_a_cycle_names_what_it_leaves_with_its_address(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    cycle = await env.go_on(await env.start("autonomous", ["own-page", {**LATER, "place_id": "wall"}]))
    assert cycle.state == "held"  # there is no wall yet, so nothing was made
    wall = OwnPaper(place_id="wall", name="Wall")
    env = PostingEnv(tmp_path, {"own-page": own, "wall": wall})
    cycle = await env.go_on(await env.start("autonomous", ["own-page", {**LATER, "place_id": "wall"}]))
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert await env.last(cycle) == f"It is on your own page ({LIVE.address}). Nothing is taken down by this."
    await env.go_on(cycle, hours=7)
    assert wall.count("send") == 0


@pytest.mark.asyncio
async def test_resuming_speaks_only_of_the_posts_that_still_go_out(tmp_path: Path) -> None:
    wall = OwnPaper(place_id="wall", name="Wall")
    env = PostingEnv(tmp_path, {"own-page": OwnPaper(), "wall": wall})
    cycle = await env.go_on(await env.start("autonomous", ["own-page", {**LATER, "place_id": "wall"}]))
    cycle = await env.go_on(cycle, hours=9)
    assert cycle.state == "held"
    cycle = await env.go_on(await env.orch.resume(cycle.cycle_id, OWNER))
    assert await env.last(cycle) == "The video goes to Wall at 18:00 on 24 December (UTC)."


@pytest.mark.asyncio
async def test_a_stop_while_a_post_is_on_its_way_is_not_called_quiet(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    paper.now_send(DELIVERED)
    paper.now_look(DELIVERED)
    cycle = await env.go_on(await env.allowed("approval", [PAPER]))
    await env.panic.stop_all(WS, OWNER, "Trying it")
    status = await env.panic.status(WS)
    assert not status.all_quiet and [post.state for post in status.posts] == ["delivered"]
    assert await env.last(cycle) == "It may be on, or on its way to, Paper. Nothing is taken down by this."


@pytest.mark.asyncio
async def test_a_mode_that_no_longer_publishes_ends_the_wait_and_sends_nothing(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    cycle = await env.start("autonomous", [{"place_id": "own-page", "at": "18:00", "time_zone": "UTC"}])
    await env.store.set_mode(env.goal_id, "draft", {})
    await env.orch.tick()
    cycle = await env.go_on(cycle, hours=7)
    assert cycle.state == "ended_at_ceiling" and own.count("send") == 0
    assert (await env.row(cycle)).state == "cancelled"


@pytest.mark.asyncio
async def test_a_mode_that_now_asks_a_person_does_so_before_the_post_is_sent(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    wish = {"place_id": "own-page", "at": "18:00", "time_zone": "UTC"}
    cycle = await env.start("autonomous", [wish])
    await env.store.set_mode(env.goal_id, "approval", {})
    await env.orch.tick()
    cycle = await env.go_on(cycle, hours=7)
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate") and own.count("send") == 0
    cycle = await env.answer(cycle)
    # The time of day counts from the new yes.
    assert (await env.row(cycle)).send_at == datetime.fromisoformat("2026-12-24T18:00:00+00:00")
    cycle = await env.go_on(await env.go_on(cycle, hours=22, minutes=30), minutes=30)
    assert cycle.state == "completed" and own.count("send") == 1


async def held_with_one_to_come(env: PostingEnv, paper: ScriptedPlace, **fields: Any) -> Cycle:
    """Held for a question about one post, while another one waits for its time."""
    paper.now_send(CUT_OFF)
    paper.now_look(UNKNOWN)
    cycle = await env.go_on(await env.allowed("autonomous", [LATER, PAPER], **fields))
    cycle = await env.go_on(cycle, minutes=6)
    assert cycle.state == "held" and [row.state for row in await env.rows(cycle)] == ["planned", "unknown"]
    return cycle


@pytest.mark.asyncio
async def test_a_held_cycle_does_not_send_what_the_mode_no_longer_allows(tmp_path: Path) -> None:
    env, own, paper = two(tmp_path)
    cycle = await held_with_one_to_come(env, paper)
    await env.store.set_mode(env.goal_id, "draft", {})
    await env.orch.tick()
    cycle = await env.go_on(cycle, hours=6)
    assert cycle.state == "ended_at_ceiling" and own.count("send") == 0
    # The open question is not lost with it.
    assert "It may be on, or on its way to, Paper." in await env.last(cycle)
    assert [post.state for post in (await env.panic.status(WS)).posts] == ["unknown"]


@pytest.mark.asyncio
async def test_a_held_cycle_asks_again_when_the_mode_became_stricter(tmp_path: Path) -> None:
    env = PostingEnv(tmp_path, {"own-page": (own := OwnPaper()), "paper": (paper := OwnPaper(place_id="paper", name="Paper"))})
    cycle = await held_with_one_to_come(env, paper)
    assert all(one.approver_kind == "auto" for one in await env.store.list_approvals())
    await env.store.set_mode(env.goal_id, "approval", {})
    await env.orch.tick()
    cycle = await env.go_on(cycle, hours=6)
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate") and own.count("send") == 0


@pytest.mark.asyncio
async def test_a_goal_put_into_sandbox_mode_sends_nothing_outside_any_more(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    cycle = await env.allowed("approval", [{**PAPER, "at": "18:00", "time_zone": "UTC"}])
    await env.store.set_mode(env.goal_id, "sandbox_publish", {})
    await env.orch.tick()
    cycle = await env.go_on(cycle, hours=6)
    assert (cycle.state, cycle.stage) == ("held", "publish_gate") and paper.count("send") == 0
    assert "Sandbox mode posts only to places on this computer" in await env.last(cycle)


@pytest.mark.asyncio
async def test_one_faulty_cycle_does_not_keep_other_held_ones_waiting(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    first = await held_with_one_to_come(env, paper)
    second = await held_with_one_to_come(env, paper)
    paper.now_look(LIVE)
    await env.posting.sender.look((await env.rows(second))[1].row_id)
    standing = env.posting.standing

    async def faulty(goal: Any, cycle_id: str) -> Any:
        if cycle_id == first.cycle_id:
            raise RuntimeError("a fault")
        return await standing(goal, cycle_id)

    env.posting.standing = faulty  # type: ignore[method-assign]
    await env.orch.tick()
    assert (await env.store.get_cycle(first.cycle_id)).state == "held"
    assert (await env.store.get_cycle(second.cycle_id)).state == "running"


@pytest.mark.asyncio
async def test_a_fault_in_a_place_is_told_without_its_words(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    paper.says = RuntimeError("https://paper.example/?token=secret")
    cycle = await to_the_gate(env, "approval", [PAPER])
    assert cycle.state == "held"
    assert (await env.last(cycle)).startswith("Paper could not be checked because of a fault in this system.")
    assert "secret" not in str(await env.store.list_events(cycle.cycle_id))


@pytest.mark.asyncio
async def test_a_video_that_is_posted_is_not_changed_until_it_is_taken_down(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    cycle = await env.start("autonomous", [{"place_id": "own-page", "at": "18:00", "time_zone": "UTC"}])
    video = await env.videos.get(cycle.data["production_id"])

    async def redo() -> None:
        now = await env.videos.get(video.production_id)
        await env.orch.change_video(
            now.production_id, OWNER, expected_revision=now.revision, changes=[RedoShot(shot_id="shot-1")]
        )

    with pytest.raises(Conflict, match="about to be posted. Cancel its posts"):
        await redo()
    cycle = await env.go_on(cycle, hours=6)
    assert cycle.state == "completed"
    with pytest.raises(Conflict, match="Take it down first"):
        await redo()
    own.now_look([LIVE, NOT_THERE])
    first = await env.row(cycle)
    assert (await env.posting.sender.take_down(first.row_id)).state == "removed"
    own.now_look(LIVE)
    await redo()
    cycle = await env.go_on(await env.orch.run_until_blocked(cycle.cycle_id))
    assert cycle.stage == "publication"
    rows = await env.rows(cycle)
    assert len(rows) == 2 and rows[1].post.video_sha256 != rows[0].post.video_sha256


@pytest.mark.asyncio
async def test_a_refused_post_of_a_cycle_that_ended_is_sent_again_with_the_cycle_open(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    paper.now_send([refused(), LIVE])
    cycle = await env.go_on(await env.allowed("approval", ["own-page", PAPER]))
    assert cycle.state == "completed"
    row = (await env.rows(cycle))[1]

    async def send() -> None:
        await env.posting.sender.try_again(row.row_id)

    await env.orch.send_again(row, OWNER, send)
    cycle = await env.go_on(cycle)
    assert (cycle.state, await env.last(cycle)) == ("completed", "On your own page. On Paper.")
    await env.store.stop_goal(env.goal_id)
    with pytest.raises(Conflict, match="goal is stopped"):
        await env.orch.send_again(row, OWNER, send)


@pytest.mark.asyncio
async def test_no_line_of_the_timeline_has_an_id(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    paper.now_send(refused())
    cycle = await env.go_on(await env.allowed("approval", ["own-page", PAPER]))
    for line in await env.summaries(cycle):
        assert line.endswith((".", "!", "?")) and not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", line), line


def test_sources_are_named_once_each_and_in_the_videos_language() -> None:
    line = Line(line_id="one", shot_id="arm", text="x", claim_ids=("a", "b", "gone"))
    video = production(
        lines=(line, line.model_copy(update={"line_id": "two"})), intent=intent(language="de"),
        settings=VideoSettings(), shots=production().shots[:1],
    )
    known: Any = {"text": "t", "verification_status": "verified", "reviewed_by": None, "supporting": 1, "contradicting": 0}
    claims: list[Any] = [
        {**known, "claim_id": "b", "said_by": "", "published": None, "address": "https://b.example/2"},
        {**known, "claim_id": "a", "said_by": "A", "published": "2026-12-01T00:00:00Z", "address": "https://a.example/1"},
    ]
    assert sources_of(video, claims) == ["Quelle: A, 2026-12-01, https://a.example/1", "Quelle: https://b.example/2"]
    assert sources_of(video, [{**known, "claim_id": "a"}]) == []


# --- What each video tries


def lines(env: PostingEnv, first: str, *, claimed: bool = True, over: str = "shot-1") -> None:
    one, two = env.pipeline.lines
    ids = one.claim_ids if claimed else ()
    env.pipeline.lines = (one.model_copy(update={"text": first, "claim_ids": ids, "shot_id": over}), two)


@pytest.mark.asyncio
async def test_a_goal_that_leaves_it_open_has_its_opening_and_pace_chosen(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    cycle = await env.start(video={"aspect": "1:1"})
    (choice,) = await env.posting.records.choices(env.goal_id)
    video = await env.videos.get(cycle.data["production_id"])
    assert (video.settings.aspect, video.settings.opening, video.settings.pace) == ("1:1", choice.opening, choice.pace)
    summaries = await env.summaries(cycle)
    assert choice.why in summaries and "Not enough results yet" in choice.why
    assert summaries.index(choice.why) < next(
        at for at, line in enumerate(summaries) if line.startswith("The video is planned")
    )


class LosesTheOrder(LosesSaves):
    async def __call__(self, cycle: Cycle, events: Any) -> Cycle:
        if self.times and "video_revision" in cycle.data:
            self.times -= 1
            raise RuntimeError("the connection was lost")
        return await self.save(cycle, events)


@pytest.mark.asyncio
async def test_a_repeated_step_gives_the_same_choice(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    await env.goal()
    for _ in range(4):  # so that another choice would come out as another one
        await env.again()
    before = await env.posting.records.choices(env.goal_id)
    LosesTheOrder(env, "brief")
    with pytest.raises(RuntimeError):
        await env.again()
    kept = (await env.posting.records.choices(env.goal_id))[-1]
    assert len(before) == 4 and kept.number == 5
    await env.orch.tick()
    cycle = await env.store.get_cycle(kept.cycle_id)
    # Which post decides is written down later, and nothing else changes.
    now = await env.posting.records.choices(env.goal_id)
    assert [replace(one, post_id=None) for one in now] == [replace(one, post_id=None) for one in [*before, kept]]
    video = await env.videos.get(cycle.data["production_id"])
    assert (video.settings.opening, video.settings.pace) == (kept.opening, kept.pace)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "places", "video"),
    [("draft", ["own-page"], None), ("autonomous", ["own-page"], {"opening": "scene"}), ("autonomous", [], None)],
)
async def test_nothing_is_chosen_where_nothing_could_be_learned(
    tmp_path: Path, mode: str, places: list[Any], video: Any
) -> None:
    env, _, _ = two(tmp_path)
    cycle = await env.start(mode, places, video=video)
    assert await env.posting.records.choices(env.goal_id) == []
    made = await env.videos.get(cycle.data["production_id"])
    assert made.settings.opening == (video or {}).get("opening") and made.settings.pace == "steady"


@pytest.mark.asyncio
async def test_a_goal_that_fixed_its_pace_learns_only_about_openings(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    await env.goal(video={"pace": "brisk"})
    for _ in range(3):
        cycle = await env.again()
        assert (await env.videos.get(cycle.data["production_id"])).settings.pace == "brisk"
    kept = await env.posting.records.choices(env.goal_id)
    assert {one.opening for one in kept} == {"question", "fact", "scene"} and {one.pace for one in kept} == {None}
    assert all("pace" not in one.why for one in kept)


ALL: tuple[Any, ...] = ("question", "fact", "scene")


def tried(opening: Any, number: int, standing: float) -> KeptChoice:
    at = utcnow()
    return KeptChoice(str(number), number, opening, None, "", at, standing=standing, standing_at=at)


def test_with_a_fixed_pace_the_reason_and_the_lessons_never_speak_of_another() -> None:
    history = [
        tried(opening, 3 * turn + at, value + turn / 100)
        for turn in range(1, 21)
        for at, (opening, value) in enumerate((("question", 9.0), ("fact", 2.0), ("scene", 0.5)))
    ]
    openings = {next_choice(history, number, about=("opening",), can_open=ALL).opening for number in range(64, 84)}
    whys = [next_choice(history, number, about=("opening",), can_open=ALL).why for number in range(64, 84)]
    assert "question" in openings and len(openings) > 1  # one in five still tries another
    assert not any("pace" in why for why in whys)
    opening, pace = lessons(history, about=("opening",), can_open=ALL)
    assert opening.winner == "question" and pace.says == "The goal fixes the pace, so nothing is tried there."


@pytest.mark.asyncio
@pytest.mark.parametrize("follows", [True, False])
async def test_a_result_counts_only_for_a_video_that_turned_out_as_chosen(tmp_path: Path, follows: bool) -> None:
    env, _, _ = two(tmp_path)
    await env.goal()
    opening = (await env.posting.choice(await env.store.get_goal(env.goal_id), "x") or tried("fact", 1, 1)).opening
    env.posting.records._choices.clear()  # type: ignore[attr-defined]
    says = {
        "question": ("Can an arm learn to weld?", False, "shot-1"),
        "fact": ("This arm learned to weld.", True, "shot-1"),
        "scene": ("This arm learned to weld.", True, "shot-2"),
    }
    wanted = opening if follows else {"question": "fact", "fact": "question", "scene": "fact"}[opening]
    text, claimed, over = says[wanted]
    lines(env, text, claimed=claimed, over=over)
    cycle = await env.again()
    choice = await env.posting.records.choice_of(cycle.cycle_id)
    assert choice is not None and choice.opening == opening
    told = [line for line in await env.summaries(cycle) if "does not count for what is learned" in line]
    if follows:
        assert choice.post_id == (await env.row(cycle)).row_id and told == []
    else:
        assert choice.post_id is None and len(told) == 1


@pytest.mark.asyncio
async def test_the_first_place_with_a_fair_number_decides(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path, judged_by="likes")
    own.card = own.card.model_copy(update={"judged_by": None})
    goal = await env.store.get_goal(await env.goal("approval", ["own-page", PAPER]))
    cycle = await env.again()
    while cycle.state == "waiting":
        cycle = await env.answer(cycle)
    video = await env.videos.get(cycle.data["production_id"])
    if await env.posting.why_not_counted(cycle.cycle_id, video) is None:
        paper = next(row for row in await env.rows(cycle) if row.place_id == "paper")
        choice = await env.posting.records.choice_of(cycle.cycle_id)
        assert choice is not None and choice.post_id == paper.row_id
    assert learned_view(env.posting, goal, [], ALL)["note"] == (
        "Each video is judged by its likes on Paper 3 days after it was posted, against the goal's last 10 there."
    )


@pytest.mark.parametrize(
    ("opening", "first", "over", "right"),
    [
        ("question", "Can it weld?", "arm", True),
        ("question", "It can weld.", "arm", False),
        ("fact", "It can weld.", "arm", True),
        ("fact", "Can it weld?", "arm", False),
        ("scene", "It can weld.", "arm", False),
        ("scene", "It can weld.", "check", True),
    ],
)
def test_how_a_video_really_opens(opening: Any, first: str, over: str, right: bool) -> None:
    line = Line(line_id="one", shot_id=over, text=first, claim_ids=("c1",))
    assert opens_with(opening, production(lines=(line,)), ()) is right


# --- Odd moments


@pytest.mark.asyncio
async def test_a_time_of_day_counts_from_the_yes_and_not_from_when_it_was_noticed(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    cycle = await to_the_gate(env, "approval", [LATER])
    env.clock.forward(hours=5, minutes=59)
    request = await env.request(cycle)
    await env.runtime.approvals.decide(
        request.approval_id, actor=OWNER, action="approve", reason="Fine", subject_sha256=request.subject_sha256
    )
    # The program was off for half an hour right after the yes at 17:59.
    env.clock.forward(minutes=30)
    await env.orch.tick()
    assert (await env.row(cycle)).send_at == datetime.fromisoformat("2026-12-23T18:00:00+00:00")
    assert (await env.go_on(cycle)).state == "completed" and own.count("send") == 1


@pytest.mark.asyncio
async def test_a_place_that_was_taken_away_after_the_yes_is_told(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    cycle = await to_the_gate(env, "approval")
    request = await env.request(cycle)
    await env.runtime.approvals.decide(
        request.approval_id, actor=OWNER, action="approve", reason="Fine", subject_sha256=request.subject_sha256
    )
    env.posting.places = {}
    cycle = await env.go_on(cycle)
    assert cycle.state == "held" and "“own-page” is not set up on this installation" in await env.last(cycle)
    assert await env.rows(cycle) == []


@pytest.mark.asyncio
async def test_a_step_that_is_repeated_does_not_send_a_refused_post_again(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    own.now_send(refused())
    LosesSaves(env, "publication")
    with pytest.raises(RuntimeError):
        await env.start()
    await env.posting.sender.send_due()
    (cycle,) = await env.store.list_cycles(env.goal_id)
    cycle = await env.go_on(await env.go_on(cycle))
    assert cycle.state == "held" and own.count("send") == 1


@pytest.mark.asyncio
async def test_a_request_that_nobody_can_answer_rightly_any_more_is_withdrawn(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    save, lost = env.store.save_cycle, []

    async def loses_the_request(cycle: Cycle, events: Any) -> Cycle:
        if cycle.stage == "publish_gate" and cycle.state == "waiting" and not lost:
            lost.append(cycle)
            raise RuntimeError("the connection was lost")
        return await save(cycle, events)

    env.store.save_cycle = loses_the_request  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        await to_the_gate(env, "approval")
    own.usable = Usable(problem="The folder cannot be written to.", cause="needs_setup")
    await env.orch.tick()
    (cycle,) = await env.store.list_cycles(env.goal_id)
    assert cycle.state == "held"
    assert [one.status for one in await env.requests(cycle)] == ["cancelled"]


def test_a_pace_that_a_person_changed_does_not_count() -> None:
    line = Line(line_id="one", shot_id="arm", text="It can weld.", claim_ids=("c1",))
    choice = replace(tried("fact", 1, 1.0), pace="brisk")
    brisk = production(lines=(line,), settings=VideoSettings(pace="brisk"), shots=production().shots[:1])
    assert why_not_counted(choice, brisk, ()) is None
    calm = brisk.model_copy(update={"settings": VideoSettings(pace="calm")})
    assert "pace of this video was changed" in (why_not_counted(choice, calm, ()) or "")
    # A pace that the goal fixed was never a choice.
    assert why_not_counted(replace(choice, pace=None), calm, ()) is None


@pytest.mark.asyncio
async def test_posts_that_cannot_be_read_are_never_called_quiet(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    await env.goal()

    async def broken(workspace_id: str) -> Any:
        raise RuntimeError("the database is away")

    env.posting.after_stop = broken  # type: ignore[method-assign]
    status = await env.panic.status(WS)
    assert not status.all_quiet and status.posts_note == (
        "The posts could not be read, so some of them may still be on their way."
    )


# --- The last check, right before a send


WALL = {"place_id": "wall", "who_can_see": "everyone"}
AT_18 = {"at": "18:00", "time_zone": "UTC"}


async def change_mode(env: PostingEnv, cycle: Cycle, mode: Any) -> Cycle:
    """As the route does."""
    await env.store.set_mode(env.goal_id, mode, {})
    await env.orch.posts_moved(cycle.cycle_id)
    return await env.orch.run_until_blocked(cycle.cycle_id)


async def held_once_more(tmp_path: Path) -> tuple[PostingEnv, ScriptedPlace, Cycle]:
    """Paper waits for 18:00. Wall's time was missed, and when the owner resumed, Wall had to be connected again."""
    paper, wall = ScriptedPlace(), ScriptedPlace(place_id="wall", name="Wall")
    env = PostingEnv(tmp_path, {"paper": paper, "wall": wall})
    cycle = await env.allowed("autonomous", [{**PAPER, **AT_18}, {**WALL, "at": "13:00", "time_zone": "UTC"}])
    cycle = await env.go_on(cycle, hours=3.5)
    wall.usable = Usable(problem="Wall needs to be connected again.", cause="needs_setup")
    cycle = await env.orch.run_until_blocked((await env.orch.resume(cycle.cycle_id, OWNER)).cycle_id)
    assert cycle.state == "held" and "post_ids" not in cycle.data
    assert await env.last(cycle) == (
        "Wall needs to be connected again. Waiting to post to Paper at 18:00 on 23 December (UTC). "
        "Let it go on to try again, or end it."
    )
    return env, paper, cycle


@pytest.mark.asyncio
@pytest.mark.parametrize("looked_after", [True, False])
@pytest.mark.parametrize("mode", ["sandbox_publish", "research_only", "draft"])
async def test_no_state_of_a_cycle_lets_out_what_the_mode_forbids(tmp_path: Path, mode: str, looked_after: bool) -> None:
    env, paper, cycle = await held_once_more(tmp_path)
    if looked_after:
        cycle = await change_mode(env, cycle, mode)
    else:
        await env.store.set_mode(env.goal_id, mode, {})  # type: ignore[arg-type]
    env.clock.forward(hours=2.6)
    await env.posting.sender.send_due()  # before anybody else has looked
    assert paper.count("send") == 0
    await env.go_on(cycle, seconds=5)
    assert paper.count("send") == 0


@pytest.mark.asyncio
async def test_what_is_still_allowed_goes_out_while_the_cycle_is_held(tmp_path: Path) -> None:
    env, paper, cycle = await held_once_more(tmp_path)
    # A person allowed it, so a mode that asks a person has nothing against it.
    cycle = await change_mode(env, cycle, "approval")
    cycle = await env.go_on(cycle, hours=2.6)
    assert paper.count("send") == 1 and cycle.state == "held"


@pytest.mark.asyncio
async def test_a_cycle_parked_after_planning_sends_only_what_is_allowed(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    cycle = await to_the_gate(env, "autonomous", [{**PAPER, **AT_18}])
    lost = LosesSaves(env, "publication")
    lost.times = 3
    request = await env.request(cycle)
    await env.runtime.approvals.decide(
        request.approval_id, actor=OWNER, action="approve", reason="Fine", subject_sha256=request.subject_sha256
    )
    for _ in range(4):
        await env.orch.tick()
    cycle = await env.store.get_cycle(cycle.cycle_id)
    assert cycle.state == "held" and "put aside" in await env.last(cycle)
    await change_mode(env, cycle, "sandbox_publish")
    await env.go_on(cycle, hours=6.05)
    assert paper.count("send") == 0


@pytest.mark.asyncio
async def test_a_cut_off_send_is_not_repeated_when_it_is_no_longer_allowed(tmp_path: Path) -> None:
    """The same key would be safe to send with again, but the yes does not cover it any more."""
    env, _, paper = two(tmp_path, same_key_seconds=3600)
    paper.now_send([CUT_OFF, LIVE])
    paper.now_look(UNKNOWN)
    cycle = await env.allowed("autonomous", [PAPER])
    await env.posting.sender.send_due()
    await env.store.set_mode(env.goal_id, "sandbox_publish", {})
    for _ in range(12):
        env.clock.forward(seconds=20)
        await env.posting.sender.send_due()
        await env.posting.sender.look_due()
    assert paper.count("send") == 1 and paper.count("look") <= 8  # and the place is not asked over and over
    for _ in range(20):
        cycle = await env.go_on(cycle, minutes=6)
    assert (await env.row(cycle)).state == "unknown" and paper.count("send") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["sandbox_publish", "draft"])
async def test_an_answer_asks_whether_it_is_allowed_before_the_post_is_touched(tmp_path: Path, mode: str) -> None:
    env, _, paper = two(tmp_path)
    paper.now_send([CUT_OFF, LIVE])
    paper.now_look(UNKNOWN)
    cycle = await env.go_on(await env.allowed("autonomous", [PAPER]))
    cycle = await env.go_on(cycle, minutes=6)
    row = await env.row(cycle)
    assert row.state == "unknown"
    cycle = await change_mode(env, cycle, mode)
    seen = []

    async def answer() -> None:
        now = await env.store.get_cycle(cycle.cycle_id)
        seen.append((now.state, now.stage))
        await env.posting.sender.settle_unknown(row.row_id, address=None, sent_at=row.sent_at)

    await env.orch.send_again(row, OWNER, answer, is_answer=True)
    assert seen == [("running", "publish_gate") if mode == "sandbox_publish" else ("ended_at_ceiling", "publication")]
    await env.posting.sender.send_due()
    await env.go_on(cycle, seconds=5)
    assert paper.count("send") == 1
    assert (await env.row(cycle)).state == ("planned" if mode == "sandbox_publish" else "cancelled")


# --- Two versions


@pytest.mark.asyncio
@pytest.mark.parametrize("ends_in_between", [True, False])
async def test_a_change_at_the_moment_of_a_planned_time_leaves_one_version(
    tmp_path: Path, ends_in_between: bool
) -> None:
    paper, wall = ScriptedPlace(), ScriptedPlace(place_id="wall", name="Wall")
    env = PostingEnv(tmp_path, {"paper": paper, "wall": wall})
    cycle = await env.allowed("autonomous", [{**PAPER, **AT_18}, {**WALL, "at": "13:00", "time_zone": "UTC"}])
    cycle = await env.go_on(cycle, hours=3.5)
    env.clock.forward(hours=2.51)
    save = env.store.save_cycle

    async def and_the_sender_comes(now: Cycle, events: Any) -> Cycle:
        saved = await save(now, events)
        if "change" in now.data:
            env.store.save_cycle = save  # type: ignore[method-assign]
            await env.posting.sender.send_due()
            if ends_in_between:
                raise RuntimeError("the program ends")
        return saved

    env.store.save_cycle = and_the_sender_comes  # type: ignore[method-assign]
    video = await env.videos.get(cycle.data["production_id"])
    change = env.orch.change_video(
        video.production_id, OWNER, expected_revision=video.revision, changes=[RedoShot(shot_id="shot-1")]
    )
    if ends_in_between:
        with pytest.raises(RuntimeError):
            await change
    else:
        await change
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    while cycle.state == "waiting":
        cycle = await env.answer(cycle)
    cycle = await env.go_on(cycle, hours=24.1)
    there = [row for row in await env.rows(cycle) if row.place_id == "paper" and row.state == "live"]
    assert paper.count("send") == len(there) == 1


@pytest.mark.asyncio
async def test_a_change_is_taken_back_when_the_post_was_just_sent(tmp_path: Path) -> None:
    paper, wall = ScriptedPlace(), ScriptedPlace(place_id="wall", name="Wall")
    env = PostingEnv(tmp_path, {"paper": paper, "wall": wall})
    cycle = await env.allowed("autonomous", [{**PAPER, **AT_18}, {**WALL, "at": "13:00", "time_zone": "UTC"}])
    cycle = await env.go_on(cycle, hours=3.5)
    before = await env.store.get_cycle(cycle.cycle_id)
    env.clock.forward(hours=2.51)
    attempt = env.orch._try_change

    async def and_the_sender_comes(*args: Any) -> None:
        await attempt(*args)
        await env.posting.sender.send_due()  # after the posts were looked at, and before the change is noted

    env.orch._try_change = and_the_sender_comes  # type: ignore[method-assign]
    video = await env.videos.get(cycle.data["production_id"])
    with pytest.raises(Conflict, match="This video is posted, or may be, so it cannot be changed"):
        await env.orch.change_video(
            video.production_id, OWNER, expected_revision=video.revision, changes=[RedoShot(shot_id="shot-1")]
        )
    now = await env.store.get_cycle(cycle.cycle_id)
    assert (now.state, now.stage, now.data) == (before.state, before.stage, before.data)
    assert (await env.last(cycle)).startswith("The change was not made: This video is posted, or may be")
    assert (await env.videos.get(video.production_id)).revision == video.revision


# --- What is there is told as there


async def own_page_live_and_wall_to_come(tmp_path: Path, **own: Any) -> tuple[PostingEnv, OwnPaper, Cycle]:
    page = OwnPaper(**own)
    wall = OwnPaper(place_id="wall", name="Wall", outside=False)
    env = PostingEnv(tmp_path, {"own-page": page, "wall": wall})
    cycle = await env.go_on(await env.start("autonomous", ["own-page", {**WALL, **AT_18}]))
    return env, page, cycle


THERE = f"It is on your own page ({LIVE.address})."


@pytest.mark.asyncio
async def test_a_second_look_at_the_gate_never_says_that_nothing_was_posted(tmp_path: Path) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper(), "wall": ScriptedPlace(place_id="wall", name="Wall")})
    cycle = await env.go_on(await env.allowed("autonomous", ["own-page", {**WALL, **AT_18}]))
    cycle = await change_mode(env, cycle, "sandbox_publish")
    assert await env.last(cycle) == (
        "Sandbox mode posts only to places on this computer, and Wall is not one. " + THERE
        + " Let it go on to check again."
    )
    cycle = await env.orch.end(cycle.cycle_id, OWNER)
    assert await env.last(cycle) == THERE + " Nothing is taken down by this."


@pytest.mark.asyncio
async def test_a_place_that_has_the_video_is_not_asked_about_or_checked_anew(tmp_path: Path) -> None:
    limit = Limit(name="posts_a_day", value=1, source_url="https://own.example", checked_on=date(2026, 12, 1))
    env, page, cycle = await own_page_live_and_wall_to_come(tmp_path, limits=(limit,))
    checked = page.count("check")
    cycle = await change_mode(env, cycle, "approval")
    asked = await shown(env, cycle)
    assert [post["place_id"] for post in asked["posts"]] == ["wall"] and asked["already_there"] == [THERE]
    assert (await env.request(cycle)).summary == (
        f"Allow “Robots that weld” to be posted: Wall for everyone, at the next 18:00 in UTC. {THERE}"
    )
    assert page.count("check") == checked
    cycle = await env.answer(cycle)
    cycle = await env.go_on(cycle, hours=6)
    assert (cycle.state, await env.last(cycle)) == ("completed", "On your own page. On Wall.")
    assert page.count("send") == 1


@pytest.mark.asyncio
async def test_after_a_no_the_cycle_says_what_stays(tmp_path: Path) -> None:
    env, _, cycle = await own_page_live_and_wall_to_come(tmp_path)
    cycle = await env.answer(await change_mode(env, cycle, "approval"), "reject")
    assert cycle.state == "rejected"
    assert (await env.summaries(cycle))[-2:] == [
        "The go-ahead to publish was turned down: Looked at it.", THERE + " Nothing is taken down by this."
    ]


@pytest.mark.asyncio
async def test_a_request_that_expires_says_what_is_there(tmp_path: Path) -> None:
    env, _, cycle = await own_page_live_and_wall_to_come(tmp_path)
    cycle = await env.go_on(await change_mode(env, cycle, "approval"), hours=25)
    assert cycle.state == "held" and THERE in await env.last(cycle)


@pytest.mark.asyncio
async def test_nothing_is_asked_when_no_post_is_left_to_be_asked_about(tmp_path: Path) -> None:
    env, _, cycle = await own_page_live_and_wall_to_come(tmp_path)
    env.posting.places["wall"].usable = Usable(problem="Wall is not connected.", cause="needs_setup")  # type: ignore[attr-defined]
    cycle = await change_mode(env, cycle, "approval")
    assert cycle.state == "held"
    wall = next(row for row in await env.rows(cycle) if row.place_id == "wall")
    await env.posting.sender.cancel(wall.row_id)
    cycle = await env.orch.run_until_blocked((await env.orch.resume(cycle.cycle_id, OWNER)).cycle_id)
    assert cycle.state == "completed" and len(await env.requests(cycle)) == 1
    assert (await env.last(cycle)).startswith("On your own page. Not sent to Wall:")


# --- How a video opens


def test_a_video_opens_in_one_way_only() -> None:
    for text in ("It can weld.", "Can it weld?"):
        late = production(lines=(Line(line_id="one", shot_id="check", text=text, claim_ids=("c1",)),))
        assert [one for one in ALL if opens_with(one, late, ())] == ["scene"]
    silent = production(lines=())
    assert not any(opens_with(one, silent, ()) for one in ALL)


@pytest.mark.parametrize(
    ("writers", "openings"),
    [(["mac-writer"], ()), (["other"], ALL), (["other", "mac-writer"], ()), ([], ())],
)
def test_only_what_every_writer_can_be_asked_for_is_tried(writers: list[str], openings: tuple[str, ...]) -> None:
    assert openings_of(writers) == openings


@pytest.mark.asyncio
async def test_with_a_writer_that_takes_no_wish_only_the_pace_is_tried(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    env.writers.writers = ("mac-writer",)
    await env.goal()
    for _ in range(6):
        cycle = await env.again()
        assert (await env.videos.get(cycle.data["production_id"])).settings.opening is None
        assert not any("open" in line or "scene" in line for line in await env.summaries(cycle))
    kept = await env.posting.records.choices(env.goal_id)
    assert {one.opening for one in kept} == {None}
    assert sorted(one.pace or "" for one in kept) == ["brisk", "brisk", "calm", "calm", "steady", "steady"]
    assert all(one.post_id is not None for one in kept)  # each counts for the pace
    goal = await env.store.get_goal(env.goal_id)
    said = learned_view(env.posting, goal, kept, ())["lessons"]
    assert "only be opened in one way" in said[0]["says"] and "a pace" not in said[1]["says"]
    assert "Not enough results yet to say which pace works" in said[1]["says"]


@pytest.mark.asyncio
async def test_a_goal_with_a_fixed_pace_tries_nothing_with_such_a_writer(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    env.writers.writers = ("mac-writer",)
    await env.start(video={"pace": "calm"})
    assert await env.posting.records.choices(env.goal_id) == []
    env.writers.writers = ()  # and when nobody knows which writer there is
    await env.start()
    assert await env.posting.records.choices(env.goal_id) == []


@pytest.mark.asyncio
async def test_an_opening_that_the_owner_wants_is_not_asked_of_a_writer_that_cannot_give_it(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    env.writers.writers = ("mac-writer",)
    cycle = await env.start(video={"opening": "question"})
    assert (await env.videos.get(cycle.data["production_id"])).settings.opening is None
    assert "The writer here takes no wish for how a video opens" in " ".join(await env.summaries(cycle))


def test_what_paces_have_shown_is_told_without_a_word_about_openings() -> None:
    at = utcnow()
    values = {"brisk": 9.0, "steady": 2.0, "calm": 0.5}
    history = [
        KeptChoice(f"{turn}{pace}", 3 * turn + n, None, pace, "", at, standing=value + turn / 100, standing_at=at)  # type: ignore[arg-type]
        for turn in range(1, 21)
        for n, (pace, value) in enumerate(values.items())
    ]
    choices = [next_choice(history, number, about=("pace",), can_open=()) for number in range(64, 84)]
    assert sum(one.pace == "brisk" for one in choices) == 16  # one in five still tries another
    assert not any("open" in one.why or "scene" in one.why for one in choices)
    assert lessons(history, about=("pace",), can_open=())[1].winner == "brisk"


# --- Small things


@pytest.mark.asyncio
async def test_both_orders_of_a_goals_posts_stay_when_one_is_tried_again(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    own.now_send([refused(), LIVE])
    first = await env.go_on(await env.start())
    env.clock.forward(minutes=1)
    second = await env.go_on(await env.again())
    await env.go_on(await env.orch.resume(first.cycle_id, OWNER), minutes=1)
    assert [row.cycle_id for row in await env.posting.records.of_goal(env.goal_id)] == [second.cycle_id, first.cycle_id]


@pytest.mark.asyncio
async def test_a_new_try_asks_whether_it_is_allowed_first(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    paper.now_send([refused(), LIVE])
    cycle = await env.go_on(await env.allowed("autonomous", ["own-page", PAPER]))
    row = (await env.rows(cycle))[1]

    async def send() -> None:
        await env.posting.sender.try_again(row.row_id)
        await env.posting.sender.send_due()

    await env.store.set_mode(env.goal_id, "sandbox_publish", {})
    await env.orch.send_again(row, OWNER, send)
    cycle = await env.go_on(cycle)
    assert paper.count("send") == 1 and (cycle.state, cycle.stage) == ("held", "publish_gate")
    await env.store.set_mode(env.goal_id, "draft", {})
    with pytest.raises(Conflict):
        await env.orch.send_again(row, OWNER, send)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [{"account": "Wasp Channel"}, {"post_sha256": "0" * 64}, {"place_id": "wall"}, {}])
async def test_a_yes_covers_only_the_very_post_that_was_shown(tmp_path: Path, change: dict[str, str]) -> None:
    env, _, paper = two(tmp_path)
    cycle = await env.allowed("autonomous", [PAPER])
    row, goal = await env.row(cycle), await env.store.get_goal(env.goal_id)
    request = (await env.requests(cycle))[0]
    assert going_out.allows(goal.spec, request, replace(row, **change)) is (change == {})
    assert not going_out.allows(goal.spec, None, row)


def test_videos_of_another_writer_are_not_mixed_in() -> None:
    at = utcnow()
    before = [KeptChoice(str(n), n, "scene", "steady", "", at) for n in range(1, 6)]
    since = [KeptChoice(str(n), n, None, "calm", "", at) for n in range(6, 8)]
    assert "2 of 2 videos" not in next_choice([*before, *since], 8, about=("pace",), can_open=()).why
    assert "(0 of 2 videos that compare paces)" in next_choice([*before, *since], 8, about=("pace",), can_open=()).why
    assert "(0 of 5 videos)" in next_choice([*before, *since], 8, about=("opening", "pace"), can_open=ALL).why


# --- A refusal by the last check always ends in a question or a final state


@pytest.mark.asyncio
@pytest.mark.parametrize("held", [True, False])
async def test_a_post_that_the_newest_yes_does_not_cover_is_asked_about(tmp_path: Path, held: bool) -> None:
    own, wall = OwnPaper(send=CUT_OFF, look=UNKNOWN), OwnPaper(place_id="wall", name="Wall")
    env = PostingEnv(tmp_path, {"own-page": own, "wall": wall})
    cycle = await env.start("autonomous", ["own-page", {**WALL, **AT_18}])
    own.now_look(PlaceBroken("Your own page did not answer."))
    await env.posting.sender.send_due()
    # Only Wall is asked about, since the own page may have the video.
    cycle = await change_mode(env, cycle, "approval")
    assert [post["place_id"] for post in (await shown(env, cycle))["posts"]] == ["wall"]
    cycle = await env.answer(cycle)
    if held:
        cycle = await env.store.save_cycle(replace(cycle, state="held"), [])
    own.now_look(NOT_THERE)
    own.now_send(LIVE)
    for _ in range(4):
        cycle = await env.go_on(cycle, minutes=6)
    assert (cycle.state, cycle.stage) == ("waiting", "publish_gate") and own.count("send") == 1
    assert "own-page" in [post["place_id"] for post in (await shown(env, cycle))["posts"]]
    own.now_look(LIVE)
    cycle = await env.go_on(await env.answer(cycle), seconds=5)
    cycle = await env.go_on(cycle, hours=6)
    assert (cycle.state, await env.last(cycle)) == ("completed", "On your own page. On Wall.")
    assert (own.count("send"), wall.count("send")) == (2, 1)


@pytest.mark.asyncio
async def test_a_place_that_has_the_video_by_then_is_told_as_there(tmp_path: Path) -> None:
    own, wall = OwnPaper(send=CUT_OFF, look=UNKNOWN), OwnPaper(place_id="wall", name="Wall")
    env = PostingEnv(tmp_path, {"own-page": own, "wall": wall})
    cycle = await env.start("autonomous", ["own-page", {**WALL, "at": "12:30", "time_zone": "UTC"}])
    own.now_look(PlaceBroken("Your own page did not answer."))
    await env.posting.sender.send_due()
    cycle = await env.answer(await change_mode(env, cycle, "approval"))
    cycle = await env.go_on(cycle, minutes=31)
    own.now_look(NOT_THERE)
    for _ in range(3):
        cycle = await env.go_on(cycle, minutes=6)
    asked = await shown(env, cycle)
    assert [post["place_id"] for post in asked["posts"]] == ["own-page"]
    assert asked["already_there"] == [f"It is on Wall ({LIVE.address})."] and wall.count("send") == 1


@pytest.mark.asyncio
async def test_a_cut_off_send_that_may_not_be_repeated_is_asked_about_soon(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path, same_key_seconds=86_400)
    paper.now_send([CUT_OFF, LIVE])
    paper.now_look(UNKNOWN)
    cycle = await env.allowed("autonomous", [PAPER])
    await env.posting.sender.send_due()
    cycle = await change_mode(env, cycle, "sandbox_publish")
    cycle = await env.go_on(await env.go_on(cycle, minutes=2), minutes=2)
    assert (await env.row(cycle)).state == "unknown" and cycle.state == "held" and paper.count("send") == 1
    assert "Please look there and say whether it is" in await env.last(cycle)
    # Allowed again, it is still not sent a second time by itself.
    await change_mode(env, cycle, "autonomous")
    for _ in range(5):
        cycle = await env.go_on(cycle, minutes=6)
    assert paper.count("send") == 1 and cycle.state == "held"


async def source_becomes(env: PostingEnv, cycle: Cycle, said_by: str) -> Cycle:
    """The source of what is said has another name now, and something has the cycle ask anew."""
    for claim in env.evidence._claims.values():
        claim["proof"]["said_by"] = said_by
    now = await env.store.get_cycle(cycle.cycle_id)
    await env.store.save_cycle(replace(now, data=env.orch._ask_anew(now, now.data, "Anew.")[0].data, stage="publish_gate"), [])
    return await env.orch.run_until_blocked(cycle.cycle_id)


@pytest.mark.asyncio
async def test_a_text_that_changes_back_is_asked_about_once_and_posted(tmp_path: Path) -> None:
    env, own, _ = two(tmp_path)
    cycle = await env.allowed("approval", [LATER])
    cycle = await source_becomes(env, cycle, "Other News")
    assert "Other News" in (await shown(env, cycle))["posts"][0]["text"]
    cycle = await env.answer(cycle)
    cycle = await source_becomes(env, cycle, "Weld News")
    assert cycle.state == "waiting" and "Weld News" in (await shown(env, cycle))["posts"][0]["text"]
    cycle = await env.answer(cycle)
    for _ in range(3):
        cycle = await env.go_on(cycle, seconds=5)
    assert (cycle.state, cycle.stage) == ("running", "publication") and len(await env.requests(cycle)) == 3
    assert (await env.panic.status(WS)).working[0].sentence.startswith("Waiting to post to your own page at 18:00")
    cycle = await env.go_on(cycle, hours=6)
    assert (cycle.state, await env.last(cycle)) == ("completed", "On your own page.") and own.count("send") == 1
    (sent,) = [row for row in await env.rows(cycle) if row.state == "live"]
    assert "Weld News" in sent.post.text


@pytest.mark.asyncio
async def test_a_yes_that_no_person_gave_does_not_save_the_question_later(tmp_path: Path) -> None:
    env, _, _ = two(tmp_path)
    cycle = await env.start("autonomous", [LATER])
    cycle = await change_mode(env, cycle, "approval")
    assert cycle.state == "waiting"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["approval", "autonomous"])
async def test_a_yes_from_before_a_stricter_mode_does_not_count_again(tmp_path: Path, mode: str) -> None:
    env, _, paper = two(tmp_path)
    cycle = await env.allowed("approval", [{**PAPER, **AT_18}])
    cycle = await change_mode(env, cycle, "sandbox_publish")
    assert cycle.state == "held"
    cycle = await change_mode(env, cycle, mode)
    cycle = await env.orch.run_until_blocked((await env.orch.resume(cycle.cycle_id, OWNER)).cycle_id)
    assert (cycle.state, len(await env.requests(cycle))) == ("waiting", 2)
    cycle = await env.go_on(cycle, hours=6.5)
    assert cycle.state == "waiting" and paper.count("send") == 0


@pytest.mark.asyncio
async def test_a_yes_from_before_another_account_and_an_expired_request_does_not_count_again(tmp_path: Path) -> None:
    env, _, paper = two(tmp_path)
    cycle = await env.allowed("approval", [{**PAPER, **AT_18}])
    paper.usable = Usable(account="Wasp Channel")
    cycle = await source_becomes(env, cycle, "Weld News")
    assert cycle.state == "waiting"
    env.clock.forward(hours=25)
    await env.orch.tick()
    cycle = await env.store.get_cycle(cycle.cycle_id)
    assert cycle.state == "held"
    paper.usable = Usable(account=ACCOUNT)
    cycle = await env.orch.run_until_blocked((await env.orch.resume(cycle.cycle_id, OWNER)).cycle_id)
    assert (cycle.state, len(await env.requests(cycle))) == ("waiting", 3)
    assert paper.count("send") == 0


@pytest.mark.asyncio
async def test_the_timeline_says_which_post_turned_out_not_to_be_there(tmp_path: Path) -> None:
    own, wall = OwnPaper(send=CUT_OFF, look=UNKNOWN), OwnPaper(place_id="wall", name="Wall")
    env = PostingEnv(tmp_path, {"own-page": own, "wall": wall})
    cycle = await env.start("autonomous", ["own-page", {**WALL, **AT_18}])
    own.now_look(PlaceBroken("Your own page did not answer."))
    await env.posting.sender.send_due()
    cycle = await change_mode(env, cycle, "approval")
    mode = "This goal's posts still need a yes for the way it is set now, so nothing more is sent until then."
    assert (await env.summaries(cycle)).count(mode) == 1
    cycle = await env.answer(cycle)
    own.now_look(NOT_THERE)
    for _ in range(3):
        cycle = await env.go_on(cycle, minutes=6)
    summaries = await env.summaries(cycle)
    assert summaries.count(mode) == 1 and (
        "It turned out that the video is not on your own page, so it is asked about again, together with what was not "
        "sent yet." in summaries
    )


# --- The picture before it plays


async def with_picture(env: PostingEnv, tmp_path: Path, content: bytes = b"one") -> bytes:
    made = b"\xff\xd8\xff" + content
    (tmp_path / "still.jpg").write_bytes(made)
    env.pipeline.picture_sha256 = await env.files.keep(tmp_path / "still.jpg")
    return made


@pytest.mark.asyncio
async def test_a_picture_goes_with_the_post_where_the_place_takes_one_and_the_request_says_so(tmp_path: Path) -> None:
    own, paper = OwnPaper(takes_picture=True), ScriptedPlace()
    env = PostingEnv(tmp_path, {"own-page": own, "paper": paper})
    made = await with_picture(env, tmp_path)
    cycle = await env.start("approval", ["own-page", PAPER])
    while cycle.stage != "publish_gate":
        cycle = await env.answer(cycle)
    subject = await shown(env, cycle)
    assert subject["picture_sha256"] == env.pipeline.picture_sha256
    assert [one.get("has_picture") for one in subject["posts"]] == [True, None]
    summary = (await env.request(cycle)).summary
    assert "On your own page a picture from its first shot is shown before it plays." in summary
    assert "`content base video save` writes it beside the video" in summary
    video_id, file = subject["production_id"], subject["video_sha256"]
    assert subject["to_see_the_picture"] == f"content base video save {video_id} --file {file} --to video.mp4"
    await env.answer(cycle)
    posts = {row.place_id: row.post for row in await env.rows(cycle)}
    assert posts["own-page"].picture is not None and posts["own-page"].picture.read_bytes() == made
    assert posts["paper"].picture is None


@pytest.mark.asyncio
async def test_another_picture_is_not_what_was_allowed(tmp_path: Path) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper(takes_picture=True)})
    await with_picture(env, tmp_path)
    cycle = await env.start("approval", ["own-page"])
    while cycle.stage != "publish_gate":
        cycle = await env.answer(cycle)
    request = await env.request(cycle)
    await with_picture(env, tmp_path, b"two")
    now = await env.store.get_cycle(cycle.cycle_id)
    other = {**now.data, "picture_sha256": env.pipeline.picture_sha256}
    await env.store.save_cycle(replace(now, data=other), [])  # type: ignore[arg-type]
    cycle = await env.answer(now)
    assert cycle.state == "waiting" and cycle.pending_approval_id != request.approval_id
    assert await env.rows(cycle) == []


@pytest.mark.asyncio
async def test_a_video_without_a_picture_is_posted_without_one(tmp_path: Path) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper(takes_picture=True)})
    cycle = await env.allowed("approval", ["own-page"])
    assert (await env.row(cycle)).post.picture is None
    request = (await env.requests(cycle))[-1]
    assert "No picture goes with it, so your own page may show none before it plays." in request.summary
    assert "to_see_the_picture" not in request.subject


@pytest.mark.asyncio
async def test_a_picture_that_is_lost_is_asked_about_and_does_not_hold_the_video_up(tmp_path: Path) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper(takes_picture=True)})
    await with_picture(env, tmp_path)
    cycle = await env.start("approval", ["own-page"])
    while cycle.stage != "publish_gate":
        cycle = await env.answer(cycle)
    assert env.pipeline.picture_sha256 is not None
    env.files.path(env.pipeline.picture_sha256).unlink()
    cycle = await env.answer(cycle)
    assert cycle.state == "waiting" and "No picture goes with it" in (await env.request(cycle)).summary
    cycle = await env.answer(cycle)
    assert (await env.row(cycle)).post.picture is None


# --- What was asked and allowed before captions and pictures were told


@pytest.mark.asyncio
@pytest.mark.parametrize("at", [{}, AT_18])
async def test_a_yes_to_a_request_of_the_older_code_is_enough(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, at: dict[str, str]
) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper(takes_picture=True)})
    with monkeypatch.context() as older:
        as_before(older)
        cycle = await env.start("approval", [{"place_id": "own-page", **at}])
        while cycle.stage != "publish_gate":
            cycle = await env.answer(cycle)
    cycle = await env.answer(cycle)
    assert cycle.state == "running" and len(await env.requests(cycle)) == 1, await env.last(cycle)
    for _ in range(4):
        cycle = await env.go_on(cycle, hours=2)
    assert cycle.state == "completed" and (await env.row(cycle)).state == "live"


@pytest.mark.asyncio
async def test_a_post_that_the_older_code_planned_goes_out_on_its_yes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper(takes_picture=True)})
    with monkeypatch.context() as older:
        as_before(older)
        cycle = await env.allowed("approval", [{"place_id": "own-page", **AT_18}])
        assert (await env.row(cycle)).state == "planned"
    for _ in range(4):
        cycle = await env.go_on(cycle, hours=2)
    assert cycle.state == "completed" and len(await env.requests(cycle)) == 1


@pytest.mark.asyncio
async def test_a_request_of_the_older_code_whose_save_was_lost_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = PostingEnv(tmp_path, {"own-page": OwnPaper(takes_picture=True)})
    with monkeypatch.context() as older:
        as_before(older)
        cycle = await env.start("approval", ["own-page"])
        while cycle.stage != "publish_gate":
            cycle = await env.answer(cycle)
    first = cycle.pending_approval_id
    await env.store.save_cycle(replace(cycle, state="running", pending_approval_id=None), [])
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert (cycle.state, cycle.pending_approval_id) == ("waiting", first) and len(await env.requests(cycle)) == 1
    cycle = await env.answer(cycle)
    assert "post_ids" in cycle.data


# --- A place that takes less text than when the yes was given


class ShorterLater(OwnPaper):
    """Takes any text, until `most` says how many characters."""

    most: int | None = None

    async def problems(self, post: Post) -> tuple[str, ...]:
        is_long = self.most is not None and len(post.text) > self.most
        return ("This text is too long.",) if is_long else ()


@pytest.mark.asyncio
async def test_a_post_that_became_too_long_is_asked_about_as_it_fits_now(tmp_path: Path) -> None:
    own = ShorterLater(send=refused("This text is too long."))
    env = PostingEnv(tmp_path, {"own-page": own})
    cycle = await env.allowed("approval", ["own-page"])
    for _ in range(3):
        cycle = await env.go_on(cycle, minutes=1)
    assert cycle.state == "held" and own.count("send") >= 1, await env.last(cycle)
    own.most, sent = 5, own.count("send")
    cycle = await env.orch.run_until_blocked((await env.orch.resume(cycle.cycle_id, OWNER)).cycle_id)
    assert cycle.state == "waiting" and "Weld News" not in (await shown(env, cycle))["posts"][0]["text"]
    assert len(await env.requests(cycle)) == 2 and own.count("send") == sent
    own.now_send(LIVE)
    cycle = await env.answer(cycle)
    for _ in range(3):
        cycle = await env.go_on(cycle, minutes=1)
    assert cycle.state == "completed" and own.count("send") == sent + 1


@pytest.mark.asyncio
async def test_an_open_request_of_the_older_code_with_a_text_that_no_longer_fits_is_not_taken_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = ShorterLater(takes_picture=True)
    env = PostingEnv(tmp_path, {"own-page": own})
    with monkeypatch.context() as older:
        as_before(older)
        cycle = await env.start("approval", ["own-page"])
        while cycle.stage != "publish_gate":
            cycle = await env.answer(cycle)
    first, own.most = cycle.pending_approval_id, 5
    await env.store.save_cycle(replace(cycle, state="running", pending_approval_id=None), [])
    cycle = await env.orch.run_until_blocked(cycle.cycle_id)
    assert cycle.state == "waiting" and cycle.pending_approval_id != first
    assert "Weld News" not in (await shown(env, cycle))["posts"][0]["text"]


# --- A place that asked to be left alone


@pytest.mark.asyncio
async def test_a_place_that_asked_to_be_left_alone_is_not_called_for_the_base_either(tmp_path: Path) -> None:
    """Not to list the places, to see whether it is set up, or at the publish gate."""
    env, _, paper = two(tmp_path)
    paper.usable = Usable(problem="Paper is busy.", cause="passing", wait_seconds=1800)
    goal = await env.store.get_goal(await env.goal("approval", [PAPER]))

    async def says_of_paper() -> str | None:
        (told,) = [one["why_not"] for one in await places_view(env.posting) if one["place_id"] == "paper"]
        return told

    assert await says_of_paper() == "Paper is busy." and paper.calls == ["check"]
    assert await says_of_paper() == "Paper is busy." and paper.calls == ["check"]
    assert not await env.posting.is_set_up(goal, "place:paper") and paper.calls == ["check"]
    cycle = await to_the_gate(env, "approval", [PAPER])
    assert (cycle.state, cycle.hold_cause, paper.calls) == ("held", "passing", ["check"])
    paper.usable = Usable(account=ACCOUNT)
    env.clock.forward(minutes=30)
    assert await says_of_paper() is None and await env.posting.is_set_up(goal, "place:paper")


@pytest.mark.asyncio
async def test_a_wish_to_be_left_alone_counts_from_whichever_call_heard_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, own, _ = two(tmp_path)
    cycle = await env.go_on(await env.start("autonomous", ["own-page"]))
    assert (await env.row(cycle)).state == "live"

    async def busy(_: str) -> Any:
        raise PlaceBroken("Your own page is asked too often.", wait_seconds=1800)

    monkeypatch.setattr(own, "numbers", busy)
    env.clock.forward(hours=1)
    await env.posting.readings.read_due()
    calls = len(own.calls)
    (told, _) = await places_view(env.posting)
    assert (told["why_not"], len(own.calls)) == ("Your own page is asked too often.", calls)
