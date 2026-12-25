"""A channel through the API: it chooses its own topics, forms and times, looks into another topic when one gives nothing,
and learns from what came of each."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.base.channel import _turns, as_planned
from salience.base.contracts import Goal, GoalSpec
from salience.base.payloads import CyclePlan
from salience.base.permissions import goal_digest
from salience.base.report import tell_what_is_due
from salience.posting.contracts import Numbers
from salience.studio.production import Line
from support.home_page import House
from support.places import LIVE, TakesWords
from support.posting_pipeline import OwnPaper, proof
from support.talking import TalkingPaper
from support.video_pipeline import PROG, WS
from tests.integration.test_base_loop import AGENT, ask, talk

FIELD = "Solar power"
NEWS = ("Morocco opens the Noor desert plant", "India records highest solar capacity")


class Paper(TakesWords, TalkingPaper):
    """Takes words, and people write under them."""


@pytest.fixture
def paper() -> Paper:
    return Paper(limits=(*TakesWords().card.limits, *TalkingPaper().card.limits), judged_by="views")


@pytest.fixture
def house(tmp_path: Path, paper: Paper) -> House:
    made = House(tmp_path, {"own-page": OwnPaper(), "paper": paper, "films": OwnPaper(place_id="films", name="Films")})
    pipeline = made.env.pipeline
    pipeline.stable_claims.clear()  # each research finds only what is new since the last
    pipeline.evidence._claims.clear()
    made.asked = asked = []  # type: ignore[attr-defined]
    order = pipeline.start_intelligence

    async def start(**given: Any) -> Any:
        asked.append(given["niche"])
        return await order(**given)

    pipeline.start_intelligence = start  # type: ignore[method-assign]
    return made


def begin(house: House, *, status: int = 202, **asked: Any) -> Any:
    body = {"about": FIELD, "places": [{"place_id": "paper", "who_can_see": "everyone"}], "forms": ["post"], **asked}
    return ask(house, "POST", "/channels", status=status, json=body)


def finds(house: House, text: str) -> None:
    """The next research finds this too, and the writer tells it."""
    claim_id = house.env.evidence.add(WS, PROG, text, supporting=1, proof=proof())
    house.env.pipeline.lines = (Line(line_id="line-1", shot_id="shot-1", text=text, claim_ids=(claim_id,)),)


def reads(house: House, *titles: str) -> None:
    counts = dict.fromkeys(
        ("headline_only", "not_read", "copies", "not_considered", "not_judged", "already_turned_down", "confirmed",
         "one_source", "disputed", "not_checked"), 0,
    )  # fmt: skip
    articles = [
        {"title": title, "publisher": f"Paper {at}", "address": f"https://news.example/{at}", "state": "read", "reason": ""}
        for at, title in enumerate(titles)
    ]
    house.env.pipeline.research_reading = {
        "has_judge": True, "from_pages": True, "read": len(titles), "reasons": {}, "articles": articles, **counts,
    }


def next_one(house: House, goal_id: str, text: str = "") -> Any:
    """One more cycle, as far as it goes by itself."""
    if text:
        finds(house, text)
    return ask(house, "POST", f"/goals/{goal_id}/cycles", status=202)


def let_out(house: House) -> None:
    for one in house.home()["needs_you"]:
        if one["kind"] == "request":
            house.answer(one["approval_id"])
    for _ in range(3):
        house.tick(seconds=5)


def planned(cycle: Any) -> list[str]:
    return [line["summary"] for line in cycle["timeline"] if line["kind"] == "planned"]


def ideas(house: House, state: str = "open") -> list[Any]:
    found: list[Any] = ask(house, "GET", "/ideas", params={"state": state})
    return found


def test_a_channel_takes_its_topics_from_what_it_reads_and_shows_no_outside_words(house: House, paper: Paper) -> None:
    reads(house, *NEWS)
    finds(house, "The plant makes 500 megawatts.")
    started = begin(house)
    goal_id = started["goal"]["goal_id"]
    # Nothing is known yet, so the first is about the field itself.
    assert house.asked == [FIELD]  # type: ignore[attr-defined]
    assert planned(started["cycle"]) == [
        "A post about “Solar power”. There is no idea that was not told yet, so it is about the field itself."
    ]
    found = ideas(house)
    assert {one["source"] for one in found} == {"news"} and len(found) == 2
    assert all(one["text"].startswith(f"{FIELD} ") and one["goal_id"] == goal_id for one in found)
    let_out(house)
    assert len(paper.posted) == 1

    second = next_one(house, goal_id, "Capacity grew by a third.")
    topic = house.asked[1]  # type: ignore[attr-defined]
    assert topic in {one["text"] for one in found}
    assert planned(second)[0].startswith(f"A post about “{topic}”. No result says yet what does well. It was in the news.")
    # The home page tells its owner what it is about; what others see is never made of a headline.
    (waits,) = house.home()["needs_you"]
    assert topic not in str(ask(house, "GET", f"/approvals/{waits['approval_id']}")["subject"])
    video = asyncio.run(house.env.videos.get(second["outputs"]["production_id"]))
    assert video.topic == FIELD
    assert len(video.leave_out) == 1
    assert [one["text"] for one in ideas(house, "used")] == [topic] and len(ideas(house)) == 1


def test_a_topic_without_news_gives_way_to_another_in_the_same_cycle(house: House) -> None:
    reads(house, *NEWS)
    finds(house, "The plant makes 500 megawatts.")
    goal_id = begin(house)["goal"]["goal_id"]
    let_out(house)
    house.env.pipeline._keys = keys = []  # type: ignore[attr-defined]
    order = house.env.pipeline.start_intelligence

    async def start(**given: Any) -> Any:
        keys.append(given["idempotency_key"])
        return await order(**given)

    house.env.pipeline.start_intelligence = start  # type: ignore[method-assign]
    # Nothing new is found from now on.
    cycle = next_one(house, goal_id)
    assert len(set(keys)) == 3  # each topic has a run of its own
    assert len(house.asked) == 4 and len(set(house.asked[1:])) == 3  # type: ignore[attr-defined]
    assert cycle["state"] == "ended_empty"
    passed = [line["summary"] for line in cycle["timeline"] if line["kind"] == "another_topic"]
    assert len(passed) == 2 and all(one.endswith("So another topic is taken.") for one in passed)
    # The next one begins with all its topics again.
    assert next_one(house, goal_id, "Capacity grew by a third.")["state"] == "waiting"


def test_the_owners_idea_comes_first_and_an_agents_words_are_not_shown(house: House) -> None:
    reads(house, *NEWS)
    finds(house, "The plant makes 500 megawatts.")
    goal_id = begin(house)["goal"]["goal_id"]
    let_out(house)
    # The only channel gets what is added without naming one.
    own = ask(house, "POST", "/ideas", status=201, json={"text": "Solar roofs on schools"})
    assert own["goal_id"] == goal_id
    second = next_one(house, goal_id, "Schools save a tenth.")
    assert planned(second)[0].startswith("A post about “Solar roofs on schools”. It was asked for")
    assert asyncio.run(house.env.videos.get(second["outputs"]["production_id"])).topic == "Solar roofs on schools"
    let_out(house)
    ask(house, "POST", "/ideas", status=201, headers=AGENT, json={"text": "Solar paint that never fades"})
    third = next_one(house, goal_id, "Paint lasts nine years.")
    assert house.asked[-1] == "Solar paint that never fades"  # type: ignore[attr-defined]
    assert asyncio.run(house.env.videos.get(third["outputs"]["production_id"])).topic == FIELD


def test_forms_take_turns_and_a_time_of_day_is_kept(house: House, paper: Paper) -> None:
    house.env.pipeline.answers = []
    finds(house, "The plant makes 500 megawatts.")
    started = begin(
        house, forms=["post", "thread"], posts=4, times=["08:00", "18:00"], time_zone="Europe/Berlin"
    )
    goal_id, cycles = started["goal"]["goal_id"], [started["cycle"]]
    for number in range(3):
        let_out(house)
        cycles.append(next_one(house, goal_id, f"Fact {number} about roofs is {number + 11} percent."))
    forms = [planned(one)[0].split(" about ")[0] for one in cycles]
    assert sorted(forms) == ["A post", "A post", "A thread", "A thread"]
    times = [planned(one)[0].split("to go out at ")[1][:5] for one in cycles]
    assert sorted(times) == ["08:00", "08:00", "18:00", "18:00"]
    request = next(one for one in house.home()["needs_you"] if one["kind"] == "request")
    subject = ask(house, "GET", f"/approvals/{request['approval_id']}")["subject"]
    assert times[-1] in subject["posts"][0]["send_at"]


def test_what_is_allowed_ahead_covers_every_topic_and_form(house: House, paper: Paper) -> None:
    finds(house, "The plant makes 500 megawatts.")
    started = begin(house, forms=["post", "thread"])
    goal_id = started["goal"]["goal_id"]
    let_out(house)
    until = (house.env.clock() + timedelta(days=30)).isoformat()
    allowed = {"gate": "publish", "uses": 5, "until": until, "places": ["paper"]}
    ask(house, "POST", f"/goals/{goal_id}/permissions", status=201, json=allowed)
    ask(house, "POST", "/ideas", status=201, json={"text": "Solar roofs on schools"})
    for number in range(2):
        next_one(house, goal_id, f"Fact {number} about roofs is {number + 11} percent.")
        for _ in range(3):
            house.tick(seconds=5)
    assert len(paper.posted) == 3 and house.home()["needs_you"] == []


def test_a_question_under_a_post_becomes_a_topic(house: House, paper: Paper) -> None:
    finds(house, "The plant makes 500 megawatts.")
    goal_id = begin(house)["goal"]["goal_id"]
    let_out(house)
    paper.somebody_says("How long do rooftop batteries last in winter?")
    paper.somebody_says("Rooftop batteries in winter, how long do they last?", author="Bo")
    paper.somebody_says("Nice!")
    house.env.clock.forward(minutes=20)
    talk(house)
    second = next_one(house, goal_id, "Batteries last nine years.")
    assert planned(second)[0].endswith("2 people asked about it.")
    (idea,) = ideas(house, "used")
    assert idea["source"] == "question" and idea["seen"] == 2 and idea["from_comment"] is not None


def test_results_decide_and_can_be_read(house: House, paper: Paper) -> None:
    finds(house, "Fact is 1 percent.")
    goal_id = begin(house, forms=["post", "thread"])["goal"]["goal_id"]
    let_out(house)
    views = [10, 10, 10, 40]
    for number in range(2, 5):
        next_one(house, goal_id, f"Fact is {number} percent of all.")
        let_out(house)

    async def numbers(handle: str) -> Numbers:
        return Numbers(read_at=house.env.clock(), views=views.pop(0))  # the oldest post is read first

    paper.numbers = numbers  # type: ignore[method-assign]
    house.env.clock.forward(hours=72)
    asyncio.run(house.env.posting.readings.read_due())
    learned = ask(house, "GET", f"/goals/{goal_id}/learned")
    assert [one["kind"] for one in learned["lessons"]] == ["form"]
    assert [one["times_the_usual"] for one in learned["plans"]] == [None, None, None, 4.0]
    assert {one["form"] for one in learned["plans"]} == {"post", "thread"}


@pytest.mark.parametrize(
    ("asked", "says"),
    [
        ({"about": "x" * 101}, "100 letters"),
        ({"places": []}, "at least 1"),
        ({"places": [{"place_id": "nowhere"}]}, "no such place"),
        ({"forms": []}, "at least 1"),
        ({"forms": ["post", "post"]}, "once"),
        ({"times": ["18:00"]}, "time zone"),
        ({"times": ["25:00"], "time_zone": "Europe/Berlin"}, "time"),
        ({"times": ["18:00"], "time_zone": "Mars/One"}, "time zone"),
        ({"times": ["18:00"], "time_zone": "UTC", "places": [{"place_id": "paper", "at": "09:00", "time_zone": "UTC"}]}, "not both"),
        ({"places": [{"place_id": "films"}]}, "takes videos only"),  # it takes videos only
    ],
)
def test_what_a_channel_cannot_be_is_said_at_once(house: House, asked: dict[str, Any], says: str) -> None:
    assert says in str(begin(house, status=422, **asked)["detail"])


def test_a_yes_ahead_of_time_is_for_the_goal_as_it_was_set(house: House) -> None:
    spec = GoalSpec.model_validate(begin(house)["goal"]["spec"])
    goal = Goal(goal_id="g", spec=spec, stopped=False, revision=0)
    plan = CyclePlan(about=FIELD, topic="Solar roofs", is_owners=True, form="thread", at=None, time_zone=None)
    one = as_planned(goal, plan)
    assert one.spec.niche == "Solar roofs" and one.spec.text is not None
    assert goal_digest(one.own_spec) == goal_digest(spec) != goal_digest(one.spec)


# --- Changing it, and what its owner hears


def test_a_channel_is_changed_and_what_was_allowed_ends(house: House, paper: Paper) -> None:
    finds(house, "The plant makes 500 megawatts.")
    goal_id = begin(house, times=["08:00"], time_zone="UTC")["goal"]["goal_id"]
    let_out(house)
    until = (house.env.clock() + timedelta(days=30)).isoformat()
    allowed = {"gate": "publish", "uses": 5, "until": until, "places": ["paper"]}
    ask(house, "POST", f"/goals/{goal_id}/permissions", status=201, json=allowed)
    changed = ask(house, "POST", f"/goals/{goal_id}/channel", json={"about": "Wind power", "forms": ["thread"], "times": []})
    spec = changed["spec"]
    assert (spec["niche"], spec["video_intent"]["objective"]) == ("Wind power", "Wind power")
    assert spec["channel"] == {"forms": ["thread"], "posts": 5, "characters": 500, "times": [], "time_zone": None}
    assert not ask(house, "GET", f"/goals/{goal_id}/permissions")[0]["stands"]
    assert planned(next_one(house, goal_id, "Wind grew by a tenth."))[0].startswith("A thread about “Wind power”.")
    assert "to be changed" in ask(house, "POST", f"/goals/{goal_id}/channel", status=422, json={})["detail"]
    assert "once" in str(ask(house, "POST", f"/goals/{goal_id}/channel", status=422, json={"forms": ["post", "post"]}))
    house.start()
    other = ask(house, "GET", "/home")["done"][0]["goal_id"]
    assert "no channel" in ask(house, "POST", f"/goals/{other}/channel", status=422, json={"forms": ["post"]})["detail"]


def test_the_owner_reads_how_it_goes_and_hears_of_it_each_week(house: House, paper: Paper) -> None:
    empty = ask(house, "GET", "/report")
    assert empty["says"] == "In the last 7 days no posts went out. No things are planned. Nothing needs you."
    finds(house, "The plant makes 500 megawatts.")
    begin(house)
    let_out(house)
    paper.somebody_says("Nice!")
    paper.numbers = lambda handle: numbers(1234)  # type: ignore[method-assign, assignment, return-value]

    async def numbers(count: int) -> Numbers:
        return Numbers(read_at=house.env.clock(), views=count)

    house.env.clock.forward(hours=24)
    asyncio.run(house.env.posting.readings.read_due())
    talk(house)
    seen = ask(house, "GET", "/report")
    title = seen["posts"][0]["title"]
    assert seen["says"].startswith(f"In the last 7 days 1 post went out. “{title}” on Paper has the most views: 1,234. ")
    assert seen["says"].endswith("Nothing needs you. 1 comment waits for an answer.")
    assert seen["posts"][0]["numbers"] == {"views": 1234} and seen["learned"][0]["title"] == FIELD
    assert len(seen["coming"]) >= 6  # one a day

    def told(kind: str) -> list[str]:
        asyncio.run(tell_what_is_due(house.env.runtime))
        return [one["summary"] for one in ask(house, "GET", "/notifications") if one["kind"] == kind]

    # A comment is told of soon, and once. The first report comes when there was a week.
    assert told("comments") == ["1 comment waits for an answer. `content base comments` shows them."]
    assert len(told("comments")) == 1 and told("report") == []
    house.env.clock.forward(days=6, hours=1)
    next_one(house, seen["learned"][0]["goal_id"], "Capacity grew by a third.")
    let_out(house)
    assert told("report") == told("report") and len(told("report")) == 1
    assert told("report")[0].endswith("`content base report` tells more.")
    paper.somebody_says("Again!")
    house.env.clock.forward(minutes=20)
    talk(house)
    assert len(told("comments")) == 2


def test_a_channels_video_waits_for_nobody_until_somebody_changes_it(house: House) -> None:
    finds(house, "The plant makes 500 megawatts.")
    cycle = begin(house, forms=["video"], places=[{"place_id": "films"}])["cycle"]
    orders = house.env.pipeline.orders
    assert [(phase, order.a_person_decides) for phase, order in orders] == [("plan", True), ("make", False)]
    video = asyncio.run(house.env.videos.get(cycle["outputs"]["production_id"]))
    changes = [{"kind": "set_line", "line_id": video.lines[0].line_id, "text": "It makes 500 megawatts."}]
    asked = {"expected_revision": video.revision, "changes": changes}
    ask(house, "POST", f"/videos/{video.production_id}/changes", status=202, json=asked)
    house.tick(seconds=5)
    assert [(phase, order.a_person_decides) for phase, order in orders[2:]] == [("plan", True), ("make", True)]


# --- What a review found


def rows(house: House, goal_id: str) -> list[Any]:
    return asyncio.run(house.env.posting.records.of_goal(goal_id))


def test_a_waiting_post_keeps_its_hour_when_the_channels_times_change(house: House, paper: Paper) -> None:
    finds(house, "The plant makes 500 megawatts.")
    goal_id = begin(house, times=["18:00"], time_zone="Europe/Berlin")["goal"]["goal_id"]
    for change in ({"times": []}, {"times": ["18:00"], "time_zone": "Asia/Tokyo"}):
        ask(house, "POST", f"/goals/{goal_id}/channel", json=change)
        house.tick(seconds=5)
        (waits,) = house.home()["needs_you"]
        send_at = ask(house, "GET", f"/approvals/{waits['approval_id']}")["subject"]["posts"][0]["send_at"]
        assert send_at == "At the next 18:00 in Europe/Berlin after the yes."
    let_out(house)
    assert paper.posted == []


@pytest.mark.parametrize("ahead", [True, False])
def test_a_place_that_was_taken_away_gets_nothing_more_and_leaves_no_cycle_behind(tmp_path: Path, ahead: bool) -> None:
    second = Paper(place_id="second", name="Second", limits=TakesWords().card.limits)
    first = Paper(limits=TakesWords().card.limits)
    house = House(tmp_path, {"paper": first, "second": second})
    house.env.pipeline.stable_claims.clear()
    finds(house, "The plant makes 500 megawatts.")
    started = begin(house, times=["18:00"], time_zone="UTC")
    goal_id, cycle_id = started["goal"]["goal_id"], started["cycle"]["cycle_id"]
    if ahead:
        ask(house, "POST", f"/cycles/{cycle_id}/end")
        until = (house.env.clock() + timedelta(days=30)).isoformat()
        allowed = {"gate": "publish", "uses": 5, "until": until, "places": ["paper"]}
        ask(house, "POST", f"/goals/{goal_id}/permissions", status=201, json=allowed)
        cycle_id = next_one(house, goal_id, "Capacity grew by a third.")["cycle_id"]
    let_out(house)
    assert [row.state for row in rows(house, goal_id)] == ["planned"]
    ask(house, "POST", f"/goals/{goal_id}/channel", json={"places": [{"place_id": "second"}]})
    assert [row.state for row in rows(house, goal_id)] == ["cancelled"]
    house.tick(seconds=5)
    assert ask(house, "GET", f"/cycles/{cycle_id}")["state"] == "completed"
    house.env.clock.forward(hours=30)
    house.tick(seconds=5)
    assert first.posted == [] == second.posted


def test_another_field_takes_nothing_of_the_old_one(house: House, paper: Paper) -> None:
    reads(house, *NEWS)
    finds(house, "The plant makes 500 megawatts.")
    goal_id = begin(house)["goal"]["goal_id"]
    let_out(house)
    paper.somebody_says("Are perovskite modules recyclable afterwards?")
    house.env.clock.forward(minutes=20)
    talk(house)
    assert ideas(house)
    ask(house, "POST", f"/goals/{goal_id}/channel", json={"about": "Wind turbines"})
    assert ideas(house) == []
    house.env.pipeline.research_reading = None
    second = next_one(house, goal_id, "Wind grew by a tenth.")
    assert planned(second)[0].startswith("A post about “Wind turbines”.") and ideas(house) == []


def test_two_at_once_tell_different_facts(house: House) -> None:
    finds(house, "The plant makes 500 megawatts.")
    claim = next(iter(house.env.evidence._claims))
    house.env.pipeline.stable_claims.add(claim)
    house.env.pipeline.answers = [{"state": "running"}]
    started = begin(house)
    goal_id, first = started["goal"]["goal_id"], started["cycle"]["cycle_id"]
    second = next_one(house, goal_id)
    # It waits until it is known what the first one tells, and orders nothing.
    assert (second["state"], second["stage"]) == ("running", "brief") and len(house.env.pipeline.orders) == 1
    job_id = ask(house, "GET", f"/cycles/{first}")["outputs"]["plan_job_id"]
    asyncio.run(house.env.pipeline.finish(job_id, *house.env.pipeline.orders[0]))
    house.tick(seconds=5)
    house.tick(seconds=5)
    assert ask(house, "GET", f"/cycles/{first}")["state"] == "waiting"
    assert ask(house, "GET", f"/cycles/{second['cycle_id']}")["state"] == "ended_empty"


def test_what_was_not_made_as_planned_teaches_nothing_about_it(house: House, paper: Paper) -> None:
    finds(house, "Fact is 1 percent.")
    goal_id = begin(house, forms=["thread"], times=["12:00"], time_zone="UTC", posts=2)["goal"]["goal_id"]
    let_out(house)
    (row,) = rows(house, goal_id)
    later = (house.env.clock() + timedelta(hours=9)).isoformat()
    ask(house, "POST", f"/posts/{row.row_id}/move", json={"send_at": later})
    house.env.clock.forward(hours=10)
    house.tick(seconds=5)

    async def numbers(handle: str) -> Numbers:
        return Numbers(read_at=house.env.clock(), views=5)

    paper.numbers = numbers  # type: ignore[method-assign]
    asyncio.run(house.env.posting.records.keep(row.row_id, 72, house.env.clock(), asyncio.run(numbers("")), 2.0, on_time=False))
    (one,) = ask(house, "GET", f"/goals/{goal_id}/learned")["plans"]
    assert (one["form"], one["made"], one["on_time"], one["times_the_usual"]) == ("thread", "post", False, 2.0)
    history = asyncio.run(house.env.posting.records.plans(goal_id))
    assert [turn.standing for kind in ("form", "time") for turn in _turns(kind, history)] == [None, None]  # type: ignore[arg-type]


def test_the_owner_hears_when_their_idea_gave_nothing_and_a_close_one_is_made_too(house: House) -> None:
    finds(house, "The plant makes 500 megawatts.")
    goal_id = begin(house)["goal"]["goal_id"]
    let_out(house)
    for text in ("Solar roofs on schools", "Solar roofs"):
        ask(house, "POST", "/ideas", status=201, json={"text": text})
        house.env.clock.forward(minutes=1)
    next_one(house, goal_id, "Schools save a tenth.")
    assert planned(next_one(house, goal_id))[0].startswith("A post about “Solar roofs”. It was asked for")
    told = [one["summary"] for one in ask(house, "GET", "/notifications") if one["kind"] == "another_topic"]
    assert len(told) == 1 and told[0].startswith("“Solar roofs”: ") and told[0].endswith("So another topic is taken.")


def test_the_same_topic_is_not_called_another_one(house: House) -> None:
    finds(house, "The plant makes 500 megawatts.")
    goal_id = begin(house)["goal"]["goal_id"]
    let_out(house)
    cycle = next_one(house, goal_id)
    assert house.asked == [FIELD, FIELD]  # type: ignore[attr-defined]
    assert cycle["state"] == "ended_empty" and cycle["timeline"][-1]["summary"].startswith("There is no other topic")


def test_a_channel_that_waits_for_its_owner_is_told_of_each_week(house: House) -> None:
    finds(house, "The plant makes 500 megawatts.")
    begin(house)
    told = 0
    for _ in range(4):
        house.env.clock.forward(days=8)
        told += asyncio.run(tell_what_is_due(house.env.runtime))
    assert told == 4
    said = [one["summary"] for one in ask(house, "GET", "/notifications") if one["kind"] == "report"]
    assert all("needs you" in one for one in said)


def test_a_dropped_question_stays_dropped_however_much_news_comes(house: House, paper: Paper) -> None:
    finds(house, "The plant makes 500 megawatts.")
    goal_id = begin(house)["goal"]["goal_id"]
    let_out(house)
    paper.somebody_says("How long do rooftop batteries last in winter?")
    house.env.clock.forward(minutes=20)
    talk(house)
    next_one(house, goal_id)
    (asked,) = [one for state in ("used", "open") for one in ideas(house, state)]
    kept = house.env.runtime.ideas
    kept._ideas[asked["idea_id"]] = replace(kept._ideas[asked["idea_id"]], state="dropped", cycle_id=None)  # type: ignore[attr-defined]
    for number in range(301):
        asyncio.run(kept.add(f"News {number}", note="", heard_id=None, who="salience", goal_id=goal_id, source="news"))
    next_one(house, goal_id)
    assert [one for one in ideas(house) if one["source"] == "question"] == []
