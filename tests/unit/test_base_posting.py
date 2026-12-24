"""A goal with places: what it says, whose yes it needs, and what is put to them."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from salience.base import going_out
from salience.base.contracts import Approval, GoalSpec, PlaceWish, RunRequest, check_new_goal
from salience.base.payloads import PostSubject, PostView
from salience.base.policy import publish_block_reason
from salience.base.store import utcnow
from salience.studio.production import VideoSettings
from support.studio_productions import intent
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
        notes=[],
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
    with pytest.raises(ValueError, match="needs a video intent"):
        check_new_goal(spec(places=[OWN]))
    # A stored goal is read all the same: the names a computer knows can differ, and a stop has to read every goal.
    assert spec(video_intent=intent(), places=[wish]).places[0].time_zone == "Mars/Olympus"


def test_a_stored_goal_still_tells_whether_its_pace_was_fixed() -> None:
    def pace_is_fixed(video: Any) -> bool:
        stored = GoalSpec.model_validate(spec(video_intent=intent(), video=video).model_dump(mode="json"))
        return stored.video is not None and "pace" in stored.video.model_fields_set

    assert not pace_is_fixed({"aspect": "1:1"})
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
    for nobody in ("ai:fixture-approver", "rule:publish_rule", "system", None):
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
