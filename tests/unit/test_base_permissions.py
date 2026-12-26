"""A yes given ahead of time: within its limits, and only as long as it stands."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from salience.base.contracts import GoalSpec, PublishTarget
from salience.base.permissions import InMemoryPermissions, Permission, goal_digest, refusal
from salience.base.store import NotFound
from salience.intelligence.video_intent import VideoIntent
from salience.studio.story import EXAMPLE, read_story
from support.places import Clock

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
SHA = "a" * 64

PUBLISH = Permission(
    permission_id="p",
    goal_id="g",
    gate="publish",
    most_micros=2_000_000,
    uses=3,
    used=1,
    until=NOW + timedelta(days=30),
    places=("own-page", "youtube"),
    goal_sha256=SHA,
    given_by="owner",
    given_at=NOW - timedelta(days=1),
    taken_back_at=None,
)
CREATE = replace(PUBLISH, gate="create", places=())


def ask(permission: Permission = PUBLISH, **changes: Any) -> str | None:
    fields = {"gate": permission.gate, "price_micros": 0, "places": ("youtube",), "goal_sha256": SHA, "now": NOW}
    return refusal(permission, **{**fields, **changes})


# --- Whether it covers a step


def test_within_every_limit_nothing_is_refused() -> None:
    assert ask() is None
    assert ask(places=("youtube", "own-page"), price_micros=2_000_000) is None
    assert ask(CREATE, places=(), price_micros=2_000_000) is None
    assert ask(replace(PUBLISH, used=2)) is None
    assert ask(now=PUBLISH.until - timedelta(microseconds=1)) is None


@pytest.mark.parametrize(
    ("permission", "changes", "sentence"),
    [
        (PUBLISH, {"price_micros": 2_000_001}, "This may cost up to $2.000001, and at most $2.00 was allowed."),
        (PUBLISH, {"price_micros": None}, "What this would cost is not known."),
        (replace(PUBLISH, used=3), {}, "This was allowed 3 times, and that is used up."),
        (replace(PUBLISH, uses=1), {}, "This was allowed once, and that is used up."),
        (PUBLISH, {"now": PUBLISH.until}, "The time for which this was allowed is over."),
        (PUBLISH, {"now": NOW - timedelta(days=2)}, "This was allowed at a later time than the clock shows now."),
        (PUBLISH, {"places": ("youtube", "mastodon")}, "This would go to a place that was not allowed ahead of time."),
        (PUBLISH, {"places": ()}, "It is not known where this would be published."),
        (PUBLISH, {"goal_sha256": "b" * 64}, "The goal was changed after this was allowed."),
        (replace(PUBLISH, taken_back_at=NOW), {}, "This permission was taken back."),
        (PUBLISH, {"gate": "create"}, "This was allowed for publishing, not for making a video."),
        (CREATE, {"gate": "publish"}, "This was allowed for making a video, not for publishing."),
    ],
)
def test_just_past_each_limit_it_is_refused_in_a_sentence(
    permission: Permission, changes: dict[str, Any], sentence: str
) -> None:
    assert ask(permission, **changes) == sentence


def test_two_clocks_may_differ_by_a_few_minutes() -> None:
    assert ask(now=PUBLISH.given_at - timedelta(minutes=5)) is None
    assert ask(now=PUBLISH.given_at - timedelta(minutes=6)) is not None


def test_no_permission_lasts_longer_than_90_days_whatever_is_stored() -> None:
    forever = replace(PUBLISH, until=NOW + timedelta(days=5000))
    end = forever.given_at + timedelta(days=90)
    assert ask(forever, now=end - timedelta(seconds=1)) is None
    assert ask(forever, now=end) == "The time for which this was allowed is over."


def test_a_request_that_was_counted_and_then_lost_is_not_refused_as_used_up() -> None:
    """The last use was taken by this very request. Everything else still holds for it."""
    used_up = replace(PUBLISH, used=3)
    assert ask(used_up, counted=True) is None
    assert ask(used_up, counted=True, price_micros=9_000_000) is not None
    assert ask(replace(used_up, taken_back_at=NOW), counted=True) is not None


# --- Which goal it was given for


def goal(**changes: Any) -> GoalSpec:
    fields: dict[str, Any] = {
        "workspace_id": "00000000-0000-0000-0000-000000000001",
        "content_program_id": "00000000-0000-0000-0000-000000000002",
        "niche": "Bees",
    }
    return GoalSpec(**{**fields, **changes})


def intent(**changes: Any) -> VideoIntent:
    fields: dict[str, Any] = {
        "objective": "Show how bees dance",
        "visual_style": "documentary",
        "audience": "families",
        "language": "en",
        "region": "US",
        "duration_seconds": 30,
        "required_actions": ("a bee dances",),
        "requires_subject_motion": True,
        "allow_still_fallback": False,
    }
    return VideoIntent(**{**fields, **changes})


def target(**changes: Any) -> PublishTarget:
    ids = {"publisher_account_id": str(uuid4()), "budget_id": str(uuid4())}
    return PublishTarget(**{**ids, **changes})


CHANGES: dict[str, Callable[[], Any]] = {
    "workspace_id": lambda: str(uuid4()),
    "content_program_id": lambda: str(uuid4()),
    "niche": lambda: "Wasps",
    "mode": lambda: "autonomous",
    "overrides": lambda: {"publish": "person"},
    "max_cycle_spend_micros": lambda: 5,
    "creative_budget_id": lambda: str(uuid4()),
    "approval_ttl_seconds": lambda: 60,
    "target_profile_key": lambda: "tall",
    "target_profile_version": lambda: 2,
    "publish": target,
    "video_intent": intent,
    "video": lambda: {"aspect": "1:1"},
    "places": lambda: [{"place_id": "own-page"}],
    "text": lambda: {"posts": 3},
    "story": lambda: read_story(EXAMPLE),
    "max_cycles": lambda: 4,
    "channel": lambda: {"forms": ["post"]},
}


def test_every_setting_of_a_goal_is_tried_here() -> None:
    assert set(CHANGES) == set(GoalSpec.model_fields) - {"every", "at", "time_zone", "month_limit_micros"}


@pytest.mark.parametrize("name", CHANGES)
def test_changing_any_setting_of_the_goal_changes_its_digest(name: str) -> None:
    budget = {"creative_budget_id": "00000000-0000-0000-0000-000000000003"}
    assert goal_digest(goal(**{**budget, name: CHANGES[name]()})) != goal_digest(goal(**budget))


def test_a_change_deep_inside_a_setting_counts_too() -> None:
    assert goal_digest(goal(video_intent=intent())) == goal_digest(goal(video_intent=intent()))
    assert goal_digest(goal(video_intent=intent())) != goal_digest(goal(video_intent=intent(duration_seconds=31)))


class LaterGoal(GoalSpec):
    """A goal as it may look once it has a timetable, and a setting that nobody thought of here."""

    every: str | None = None
    at: str | None = None
    time_zone: str | None = None
    month_limit_micros: int | None = None
    louder: bool = False


def later(**changes: Any) -> LaterGoal:
    return LaterGoal(**{**goal().model_dump(), **changes})


def test_the_timetable_can_change_without_ending_a_permission() -> None:
    with_timetable = later(every="1d", at="09:00", time_zone="Europe/Berlin", month_limit_micros=9)
    assert goal_digest(with_timetable) == goal_digest(goal())


def test_a_new_kind_of_setting_ends_permissions_only_when_it_is_used() -> None:
    assert goal_digest(later()) == goal_digest(goal())
    assert goal_digest(later(louder=True)) != goal_digest(goal())


# --- Keeping them


@pytest.fixture
def clock() -> Clock:
    return Clock(NOW)


@pytest.fixture
def store(clock: Clock) -> InMemoryPermissions:
    return InMemoryPermissions(clock)


async def give(store: InMemoryPermissions, **changes: Any) -> Permission:
    fields: dict[str, Any] = {
        "goal_id": "g",
        "gate": "publish",
        "most_micros": 0,
        "uses": 2,
        "until": NOW + timedelta(days=30),
        "places": ("youtube",),
        "goal_sha256": SHA,
        "given_by": "owner",
    }
    return await store.give(**{**fields, **changes})


@pytest.mark.asyncio
async def test_what_was_given_is_kept(store: InMemoryPermissions) -> None:
    given = await give(store, places=("youtube", "own-page", "youtube"))
    assert given == Permission(
        permission_id=given.permission_id,
        goal_id="g",
        gate="publish",
        most_micros=0,
        uses=2,
        used=0,
        until=NOW + timedelta(days=30),
        places=("youtube", "own-page"),
        goal_sha256=SHA,
        given_by="owner",
        given_at=NOW,
        taken_back_at=None,
    )
    assert await store.of_goal("g") == [given]
    assert await store.of_goal("another") == []


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"uses": 0}, "at least once"),
        ({"uses": 2**31}, "2,147,483,647 times at most"),
        ({"most_micros": 2**63}, "more than can be kept"),
        ({"most_micros": -1}, "below zero"),
        ({"until": NOW}, "lie ahead"),
        ({"until": NOW + timedelta(days=90, seconds=1)}, "90 days"),
        ({"until": datetime(2027, 1, 1)}, "time zone"),
        ({"places": ()}, "Name the places"),
        ({"places": ("youtube", " ")}, "Name the places"),
        ({"gate": "create"}, "only named for publishing"),
        ({"gate": "evidence", "places": ()}, "making a video, publishing and answering comments"),
    ],
)
@pytest.mark.asyncio
async def test_what_cannot_be_allowed_is_refused_in_a_sentence(
    store: InMemoryPermissions, changes: dict[str, Any], words: str
) -> None:
    with pytest.raises(ValueError, match=words):
        await give(store, **changes)
    assert await store.of_goal("g") == []


@pytest.mark.asyncio
async def test_90_days_are_allowed(store: InMemoryPermissions) -> None:
    assert (await give(store, until=NOW + timedelta(days=90))).until == NOW + timedelta(days=90)


@pytest.mark.asyncio
async def test_it_is_used_as_often_as_was_allowed_and_once_for_each_request(store: InMemoryPermissions) -> None:
    id_ = (await give(store)).permission_id
    assert [await store.use(id_, request) for request in ("a", "a", "b", "c", "a")] == [True, True, True, False, True]
    assert [await store.counted(id_, request) for request in ("a", "b", "c")] == [True, True, False]
    assert (await store.of_goal("g"))[0].used == 2


@pytest.mark.asyncio
async def test_many_requests_at_once_never_use_it_too_often(store: InMemoryPermissions) -> None:
    id_ = (await give(store, uses=5)).permission_id
    said = await asyncio.gather(*(store.use(id_, f"request {n % 20}") for n in range(60)))
    assert sum(said) == 15  # five requests, each asked three times


@pytest.mark.asyncio
async def test_what_was_taken_back_is_not_used_any_more(store: InMemoryPermissions, clock: Clock) -> None:
    id_ = (await give(store)).permission_id
    assert await store.use(id_, "a")
    clock.forward(hours=1)
    back = await store.take_back(id_)
    assert back.taken_back_at == NOW + timedelta(hours=1)
    assert not await store.use(id_, "b")
    assert not await store.use(id_, "a")  # nor by a request that was counted before, if it comes again
    clock.forward(hours=1)
    assert await store.take_back(id_) == back  # the first time stays


@pytest.mark.asyncio
async def test_what_has_run_out_is_not_used_any_more(store: InMemoryPermissions, clock: Clock) -> None:
    id_ = (await give(store)).permission_id
    clock.forward(days=30)
    assert not await store.use(id_, "a")


@pytest.mark.asyncio
async def test_a_clock_set_back_does_not_lengthen_it(store: InMemoryPermissions, clock: Clock) -> None:
    id_ = (await give(store)).permission_id
    clock.forward(days=-1)
    assert not await store.use(id_, "a")
    clock.forward(days=1)
    assert await store.use(id_, "a")


@pytest.mark.asyncio
async def test_a_new_permission_takes_the_place_of_the_one_before(store: InMemoryPermissions, clock: Clock) -> None:
    """So their uses never add up, and taking back the newest leaves none behind."""
    old, create = await give(store), await give(store, gate="create", places=())
    other = await give(store, goal_id="another")
    clock.forward(minutes=5)
    new = await give(store)
    assert await store.of_goal("g") == [replace(old, taken_back_at=clock()), create, new]
    assert await store.of_goal("another") == [other]
    assert not await store.use(old.permission_id, "a")


@pytest.mark.asyncio
async def test_a_permission_that_is_not_there_allows_nothing(store: InMemoryPermissions) -> None:
    assert not await store.use("nobody", "a")
    assert not await store.counted("nobody", "a")
    with pytest.raises(NotFound):
        await store.take_back("nobody")
