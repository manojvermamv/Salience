"""What the page shows and does: what needs a person, what is being made, what is planned and what is done."""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from salience.base.contracts import Actor, GoalSpec
from salience.studio.services import Artists
from support.home_page import House
from support.places import ScriptedPlace
from support.posting_pipeline import CLAIM, OwnPaper


OWNER_ACTOR = Actor("owner")


@pytest.fixture
def house(tmp_path: Path) -> House:
    return House(tmp_path, {"own-page": OwnPaper(), "paper": ScriptedPlace()})


def titles(items: list[dict[str, Any]]) -> list[str]:
    return [item["title"] for item in items]


# --- Starting


def test_a_few_words_start_a_video_that_costs_nothing_and_is_posted_nowhere(house: House) -> None:
    started = house.start()
    spec = started["goal"]["spec"]
    assert (spec["niche"], spec["mode"], spec["max_cycles"]) == ("Robots that weld", "draft", 1)
    assert spec["max_cycle_spend_micros"] == 0 and spec["places"] == [] and spec["overrides"] == {}
    assert spec["video_intent"]["duration_seconds"] == 30
    assert spec["video_intent"]["allow_still_fallback"] is True
    assert started["cycle"]["state"] == "ended_at_ceiling"
    (done,) = house.home()["done"]
    assert done["title"] == "Robots that weld" and done["video_sha256"]


def test_whoever_wants_to_be_asked_is_asked_at_each_step(house: House) -> None:
    started = house.start(ask_first=True, seconds=60)
    assert started["goal"]["spec"]["overrides"] == {"evidence": "person", "create": "person"}
    assert started["goal"]["spec"]["video_intent"]["duration_seconds"] == 60
    assert started["cycle"]["state"] == "waiting"


def test_a_video_that_is_to_be_posted_asks_before_it_is(house: House) -> None:
    started = house.start(post_to="own-page", post_at="18:00", time_zone="Europe/Berlin")
    spec = started["goal"]["spec"]
    assert spec["mode"] == "autonomous" and spec["overrides"] == {"publish": "person"}
    (wish,) = spec["places"]
    assert (wish["place_id"], wish["at"], wish["time_zone"]) == ("own-page", "18:00", "Europe/Berlin")
    (asked,) = house.home()["needs_you"]
    assert asked["gate"] == "publish" and asked["kind"] == "request"


def test_whoever_asks_at_each_step_and_posts_is_asked_at_every_gate(house: House) -> None:
    assert house.start(post_to="own-page", ask_first=True)["goal"]["spec"]["mode"] == "approval"


def test_a_goal_starts_again_and_again(house: House) -> None:
    started = house.start(every="1d", at="09:00", time_zone="Europe/Berlin")
    assert started["cycle"] is None
    assert started["goal"]["timetable"].startswith("One starts every day at 09:00 in Europe/Berlin.")
    (planned,) = house.home()["planned"]
    assert planned["kind"] == "timetable" and planned["at"] == started["goal"]["next_start_at"]
    assert (planned["every"], planned["time"], planned["is_paused"]) == ("1d", "09:00", False)


def connected(house: House, *, works: bool = True) -> None:
    """Runway is connected, and the worker has said whether it works."""
    house.env.runtime.artists = Artists(house.folder / "connections", {"RUNWAYML_API_SECRET": "made-up-for-a-test"})
    house.env.runtime.artists.use("runway/happywan")

    async def states() -> list[dict[str, object]]:
        why_not = None if works else "There is no credit left in the Runway account."
        return [{"tool_id": "runway-video", "name": "HappyWan at Runway", "ability": "shot", "free": False, "works": works, "why_not": why_not}]

    house.env.runtime.studio.tools.states = states  # type: ignore[method-assign, union-attr]


def test_a_video_that_may_cost_something_has_an_allowance_and_the_owners_artist_first(house: House) -> None:
    connected(house)
    started = house.start(spend_usd=2.5)
    spec = started["goal"]["spec"]
    assert spec["max_cycle_spend_micros"] == 2_500_000 and spec["creative_budget_id"]
    assert spec["video"]["first"] == {"shot": "runway-video"} and spec["video"]["item_limit_micros"] == 2_500_000
    assert spec["video"]["tools"] == {}  # so that what is free steps in where the artist cannot do it


@pytest.mark.parametrize(
    "spend, says",
    [
        (0, "A video may cost more than nothing and up to $100."),
        (101, "A video may cost more than nothing and up to $100."),
        (2, "HappyWan at Runway cannot be used now. There is no credit left in the Runway account."),
    ],
)
def test_what_cannot_be_paid_is_not_started(house: House, spend: float, says: str) -> None:
    connected(house, works=False)
    refused = house.by_token.post("/v1/base/videos", json={"about": "Robots that weld", "spend_usd": spend})
    assert refused.status_code == 422 and refused.json()["detail"] == says


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
SCRIPT = """
# Two friends
language: hi
Priya: an Indian woman of 28
Katya (katya.png): a Russian woman of 29
> wide: Priya and Katya walk
Priya: अरे कात्या!
"""


def story(house: House, **changes: Any) -> Any:
    asked = {"script": SCRIPT, "spend_usd": 5, "pictures": {"katya.png": base64.b64encode(PNG).decode()}, **changes}
    return house.by_token.post("/v1/base/stories", json=asked)


def test_a_story_is_filmed_from_the_owners_own_script_and_nothing_is_researched(house: House) -> None:
    connected(house)
    started = story(house)
    assert started.status_code == 202, started.text
    spec, cycle = started.json()["goal"]["spec"], started.json()["cycle"]
    assert (spec["niche"], spec["max_cycle_spend_micros"], spec["max_cycles"]) == ("Two friends", 5_000_000, 1)
    assert spec["video"]["tools"] == {"shot": ["runway-video"]} and spec["video_intent"]["language"] == "hi"
    priya, katya = spec["video"]["cast"]
    assert priya["pictures"] == [] and len(katya["pictures"]) == 1
    assert house.env.files.path(katya["pictures"][0]).read_bytes() == PNG
    assert "research_job_id" not in cycle["data"] if "data" in cycle else True
    video = asyncio.run(house.env.videos.get(asyncio.run(_cycle(house, cycle)).data["production_id"]))
    assert video.is_story and [line.text for line in video.lines][0] == "अरे कात्या!"


async def _cycle(house: House, cycle: dict[str, Any]) -> Any:
    return await house.env.runtime.store.get_cycle(cycle["cycle_id"])


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"script": "# A\nlanguage: en"}, "The script shows nothing."),
        ({"pictures": {}}, "The script names the picture katya.png, which was not given with it."),
        ({"pictures": {"katya.png": base64.b64encode(b"no picture").decode()}}, "katya.png is no picture that can be used."),
        ({"post_to": "nowhere"}, "There is no such place to post to here."),
    ],
)
def test_a_story_that_cannot_be_filmed_says_why(house: House, changes: dict[str, Any], says: str) -> None:
    connected(house)
    refused = story(house, **changes)
    assert refused.status_code == 422 and refused.json()["detail"].startswith(says), refused.text


def test_without_an_artist_nobody_can_be_paid(house: House) -> None:
    house.env.runtime.artists = Artists(house.folder / "connections", {})
    refused = house.by_token.post("/v1/base/videos", json={"about": "Robots that weld", "spend_usd": 2})
    assert refused.status_code == 422 and refused.json()["detail"].startswith("No artist is chosen that could be paid.")


@pytest.mark.parametrize(
    "wrong, says",
    [
        ({"about": "  "}, "Say in a few words what the video should be about."),
        ({"about": "x" * 161}, "Say it in 160 letters at most. Yours has 161."),
        ({"seconds": 5}, "A video can have 10 to 180 seconds."),
        ({"post_to": "moon"}, "There is no such place to post to here."),
        ({"post_at": "18:00", "time_zone": "Europe/Berlin"}, "A time for the post goes only with a place to post to."),
        ({"every": "1d", "at": "9 o'clock", "time_zone": "Europe/Berlin"}, None),
        ({"every": "1d", "at": "09:00", "time_zone": "Mars/Base"}, None),
        ({"every": "5 minutes"}, None),
    ],
)
def test_what_cannot_be_started_says_what_to_do(house: House, wrong: dict[str, Any], says: str | None) -> None:
    refused = house.by_token.post("/v1/base/videos", json={"about": "Robots that weld", **wrong})
    assert refused.status_code == 422, refused.text
    told = refused.json()["detail"]
    assert isinstance(told, str) and told == (says or told) and told.endswith(".") and "Traceback" not in told
    home = house.home()
    assert not home["now"] and not home["done"] and not home["planned"]


def test_all_videos_from_the_page_share_one_home(house: House) -> None:
    """So a claim that was turned down for one is not used in the next."""
    first, second = house.start()["goal"]["spec"], house.start(about="Bees")["goal"]["spec"]
    assert first["workspace_id"] == second["workspace_id"]


def test_without_tools_nothing_is_started(house: House) -> None:
    house.env.runtime.studio = None
    refused = house.by_token.post("/v1/base/videos", json={"about": "Bees"})
    assert refused.status_code == 409
    assert refused.json()["detail"].startswith("This installation has no tools to make videos, so nothing was started.")
    assert house.home()["trouble"] == ["This installation has no tools to make videos."]


def test_only_the_owner_starts(house: House) -> None:
    token = house.by_token.post("/v1/base/reviewers", json={"name": "Robin"}).json()["token"]
    robin = house.signed_in({"Authorization": f"Bearer {token}"})
    assert robin.post("/v1/base/videos", json={"about": "Bees"}).status_code == 403
    assert robin.get("/v1/base/home").json()["you"] == {"is_owner": False, "name": "Robin"}
    assert house.home()["you"] == {"is_owner": True, "name": ""}


# --- What is told


def test_nothing_was_done_yet(house: House) -> None:
    assert house.home() == {
        "you": {"is_owner": True, "name": ""}, "needs_you": [], "now": [], "planned": [], "done": [], "more_done": False,
        "trouble": [], "says": "Nothing is being made.", "talk": {"new": 0, "waiting": 0},
        "now_at": house.env.clock().isoformat(),
    }


def test_a_worker_that_is_not_there_is_told(house: House) -> None:
    house.env.writers.writers = ()
    assert house.home()["trouble"] == ["The worker has not said which tools it has. Look whether it is running."]


def test_what_waits_for_a_person_comes_with_until_when(house: House) -> None:
    started = house.start(ask_first=True)
    house.env.clock.forward(minutes=12)
    home = house.home()
    (asked,) = home["needs_you"]
    assert asked["kind"] == "request" and asked["gate"] == "evidence" and asked["title"] == "Robots that weld"
    assert asked["approval_id"] == started["cycle"]["pending_approval_id"]
    assert asked["says"] == "Waiting for a person to check the research claims."
    assert asked["since"] < home["now_at"] < asked["ends_at"]
    assert home["says"] == "1 thing needs you. Nothing is being made."
    assert home["now"] == []


def test_what_is_being_made_is_told_in_the_words_of_the_status(house: House) -> None:
    house.env.pipeline.answers = [{}, {"state": "running"}]
    started = house.start()
    house.env.clock.forward(minutes=3)
    home = house.home()
    (making,) = home["now"]
    status = house.by_token.get(f"/v1/base/status?workspace_id={started['goal']['spec']['workspace_id']}").json()
    assert making["says"] == status["working"][0]["sentence"]
    assert making["since"] == started["cycle"]["timeline"][0]["at"]
    assert home["says"] == "1 video is being made."


def test_a_held_video_says_why_and_what_can_be_done(house: House) -> None:
    house.env.pipeline.answers = [{}, {"state": "denied", "denial_reason": "The voice does not work."}]
    house.start()
    (held,) = house.home()["needs_you"]
    assert held["kind"] == "held" and held["says"].startswith("The voice does not work.")
    assert "content base" not in held["says"]


def test_a_post_that_waits_for_its_time_is_planned(house: House) -> None:
    house.start(post_to="own-page", post_at="18:00", time_zone="Europe/Berlin")
    house.answer(house.home()["needs_you"][0]["approval_id"])
    house.tick()
    home = house.home()
    (planned,) = home["planned"]
    assert planned["kind"] == "post" and planned["title"] == "Robots that weld"
    assert planned["at"].startswith("2026-12-23T17:00:00") and planned["place"] == "Your own page"
    assert home["now"] == []
    assert house.by_token.post(f"/v1/base/posts/{planned['post_id']}/cancel").status_code == 200
    house.tick()
    assert house.home()["planned"] == []


def test_what_is_done_names_where_it_was_posted(house: House) -> None:
    house.start(post_to="own-page")
    house.answer(house.home()["needs_you"][0]["approval_id"])
    house.tick(seconds=5)
    house.tick(seconds=5)
    (done,) = house.home()["done"]
    (post,) = done["posts"]
    assert done["state"] == "completed" and post["state"] == "live" and post["place"] == "Your own page"


def test_a_post_that_nobody_can_find_asks_whether_it_is_there(house: House, tmp_path: Path) -> None:
    from support.desk import CUT_OFF
    from support.places import UNKNOWN

    house = House(tmp_path, {"own-page": OwnPaper(send=[CUT_OFF], look=UNKNOWN)})
    house.start(post_to="own-page")
    house.answer(house.home()["needs_you"][0]["approval_id"])
    for _ in range(3):
        house.tick(seconds=30)
    asks = [one for one in house.home()["needs_you"] if one["kind"] == "post"]
    assert len(asks) == 1 and asks[0]["post_id"] and asks[0]["sent_at"]


def test_a_paused_timetable_asks_and_a_stopped_one_can_be_started_again(house: House) -> None:
    goal_id = house.start(every="1d")["goal"]["goal_id"]
    assert house.by_token.post(f"/v1/base/goals/{goal_id}/timetable/pause").status_code == 200
    (planned,) = house.home()["planned"]
    assert planned["is_paused"] and planned["at"] is None
    house.by_token.post("/v1/base/stop-everything", json={"reason": "Enough"})
    (planned,) = house.home()["planned"]
    assert planned["is_stopped"]
    assert house.by_token.post(f"/v1/base/goals/{goal_id}/start").status_code == 200
    assert not house.home()["planned"][0]["is_stopped"]


def test_only_the_newest_of_what_is_done_is_shown_until_more_is_wanted(house: House) -> None:
    for number in range(4):
        house.env.clock.forward(minutes=1)
        house.start(about=f"Topic {number}")
    home = house.by_token.get("/v1/base/home?done=3").json()
    assert len(home["done"]) == 3 and home["more_done"]
    assert home["done"][0]["at"] > home["done"][1]["at"]
    assert not house.by_token.get("/v1/base/home?done=4").json()["more_done"]


# --- Stopping everything


def in_another_workspace(house: House) -> dict[str, Any]:
    """The order of a run there, which waits for a person."""
    workspace, program = str(uuid4()), str(uuid4())
    house.env.pipeline.register(workspace, program)
    house.env.pipeline.stable_claims.add(house.env.evidence.add(workspace, program, "Another claim."))
    return {"workspace_id": workspace, "content_program_id": program, "niche": "n", "mode": "approval"}


def test_stopping_everything_stops_it_in_every_workspace(house: House) -> None:
    house.start(ask_first=True)
    house.start(every="1d")
    body = in_another_workspace(house)
    assert house.by_token.post("/v1/base/runs", json=body).status_code == 202
    assert len(house.home()["needs_you"]) == 2
    stopped = house.by_token.post("/v1/base/stop-everything", json={"reason": "Enough"})
    assert stopped.status_code == 200, stopped.text
    assert (stopped.json()["goals_stopped"], stopped.json()["cycles_stopped"]) == (3, 2)
    assert stopped.json()["failures"] == []
    home = house.home()
    assert home["needs_you"] == home["now"] == []
    # Once more changes nothing, and is no mistake.
    again = house.by_token.post("/v1/base/stop-everything", json={"reason": "Enough"}).json()
    assert (again["goals_stopped"], again["cycles_stopped"]) == (0, 0)


def test_one_workspace_that_cannot_be_stopped_keeps_no_other_going(
    house: House, monkeypatch: pytest.MonkeyPatch
) -> None:
    house.start(ask_first=True)
    body = in_another_workspace(house)
    house.by_token.post("/v1/base/runs", json=body)
    stop_all = house.env.panic.stop_all

    async def fails_for_one(workspace_id: str, *args: Any) -> Any:
        if workspace_id == body["workspace_id"]:
            raise RuntimeError("secret words")
        return await stop_all(workspace_id, *args)

    monkeypatch.setattr(house.env.panic, "stop_all", fails_for_one)
    stopped = house.by_token.post("/v1/base/stop-everything", json={"reason": "Enough"}).json()
    assert stopped["cycles_stopped"] == 1
    assert len(stopped["failures"]) == 1 and "secret" not in stopped["failures"][0]


def test_stopping_everything_needs_a_reason_and_works_where_there_is_nothing(house: House) -> None:
    assert house.by_token.post("/v1/base/stop-everything", json={"reason": " "}).status_code == 422
    stopped = house.by_token.post("/v1/base/stop-everything", json={"reason": "Enough"})
    assert stopped.status_code == 200 and stopped.json()["cycles_stopped"] == 0


# --- The facts of a video


def test_a_video_comes_with_the_facts_it_rests_on(house: House) -> None:
    production_id = house.start()["cycle"]["outputs"]["production_id"]
    (fact,) = house.by_token.get(f"/v1/base/videos/{production_id}").json()["facts"]
    assert fact["text"] == CLAIM and fact["lines"] == [1] and fact["may_be_said"] is True
    assert (fact["said_by"], fact["address"]) == ("Weld News", "https://weld.example/arm")
    assert fact["says"].startswith("One source says this: Weld News")


def test_a_video_that_is_ordered_while_everything_stops_is_stopped_too(house: House) -> None:
    """Somebody else, or an agent, orders one after the stop has looked at what there is."""
    house.start(ask_first=True)
    stop_all, order, more = house.env.panic.stop_all, a_spec(house), [1, 1]

    async def and_one_more(*args: Any) -> Any:
        done = await stop_all(*args)
        if more:
            more.pop()
            goal = await house.env.store.create_goal(order)
            await house.env.orch.start_cycle(goal.goal_id, OWNER_ACTOR)
        return done

    house.env.panic.stop_all = and_one_more  # type: ignore[method-assign]
    stopped = house.by_token.post("/v1/base/stop-everything", json={"reason": "Enough"}).json()
    assert (stopped["cycles_stopped"], stopped["failures"]) == (3, [])
    assert house.home()["now"] == house.home()["needs_you"] == []


def test_a_stop_that_never_catches_up_ends_and_says_so(house: House) -> None:
    house.start(ask_first=True)
    stop_all, order = house.env.panic.stop_all, a_spec(house)

    async def and_always_one_more(*args: Any) -> Any:
        done = await stop_all(*args)
        goal = await house.env.store.create_goal(order)
        await house.env.orch.start_cycle(goal.goal_id, OWNER_ACTOR)
        return done

    house.env.panic.stop_all = and_always_one_more  # type: ignore[method-assign]
    stopped = house.by_token.post("/v1/base/stop-everything", json={"reason": "Enough"}).json()
    assert stopped["failures"] == [
        "1 video was ordered while everything was being stopped, and still goes on. Stop everything once more."
    ]


def a_spec(house: House) -> GoalSpec:
    return asyncio.run(house.env.store.see_cycles(1))[0].goal.spec


def test_a_preview_can_be_seen_while_the_video_is_made(house: House, tmp_path: Path) -> None:
    house.env.pipeline.answers = [{}, {"state": "running"}]
    production_id = house.start()["cycle"]["outputs"]["production_id"]
    assert house.home()["now"][0]["preview_sha256"] is None
    path = tmp_path / "preview.mp4"
    path.write_bytes(b"\0\0\0\x18ftypmp42" + b"p" * 100)

    async def preview() -> str:
        sha = await house.env.files.keep(path)
        await house.env.videos.keep_preview(production_id, (await house.env.videos.get(production_id)).revision, sha)
        return sha

    sha = asyncio.run(preview())
    assert house.home()["now"][0]["preview_sha256"] == sha
    assert house.by_token.get(f"/v1/base/videos/{production_id}").json()["preview_sha256"] == sha
    assert house.by_token.get(f"/v1/base/videos/{production_id}/file?sha256={sha}").status_code == 200


def test_a_video_knows_its_own_posts_however_old_it_is(house: House) -> None:
    started = house.start(post_to="own-page")
    house.answer(house.home()["needs_you"][0]["approval_id"])
    house.tick(seconds=5)
    house.tick(seconds=5)
    production_id = started["cycle"]["outputs"].get("production_id")
    (post,) = house.by_token.get(f"/v1/base/videos/{production_id}").json()["posts"]
    assert (post["state"], post["place"]) == ("live", "Your own page") and post["post_id"]


def test_the_page_can_ask_for_the_sentences_without_commands(house: House) -> None:
    """Where a button is, the command for it is no help. Nothing else of a sentence is touched."""
    says = "A hive has a life cycle. " + "To see it: “content base video show VIDEO”."
    house.env.pipeline.answers = [{}, {"state": "denied", "denial_reason": says}]
    cycle = house.start()["cycle"]
    with_it = house.by_token.get(f"/v1/base/cycles/{cycle['cycle_id']}").json()["timeline"][-1]["summary"]
    without = house.by_token.get(f"/v1/base/cycles/{cycle['cycle_id']}?commands=false").json()["timeline"][-1]["summary"]
    assert "content base video show" in with_it and "content base" not in without
    assert without == "A hive has a life cycle. Change the video, or let it go on to try again."


def test_a_line_that_a_person_can_answer_for_says_what_is_against_it(house: House) -> None:
    production_id = house.start()["cycle"]["outputs"]["production_id"]
    against = (
        "Line 2 cannot be said as it was changed. It has the number 9. If you answer for these very words, confirm "
        "them: “content base video confirm-words VIDEO 2”."
    )
    asyncio.run(house.env.videos.progress(production_id, against))
    video = house.by_token.get(f"/v1/base/videos/{production_id}?commands=false").json()
    assert "content base" not in video["doing"]
    assert [line["objection"] for line in video["lines"]] == [None, against]
