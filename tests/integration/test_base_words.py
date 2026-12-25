"""A text or a thread through the API: written, looked at by a person, posted once, stopped and taken down."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from salience.posting.contracts import PlaceBroken
from support.home_page import OWNER, House
from support.places import LIVE, NOT_THERE, TakesWords, refused
from support.posting_pipeline import OwnPaper
from tests.integration.test_base_loop import AGENT, ask

ONE = "Bees dance to tell the others the way."


@pytest.fixture
def paper() -> TakesWords:
    return TakesWords()


@pytest.fixture
def house(tmp_path: Path, paper: TakesWords) -> House:
    board = TakesWords(place_id="board", name="Board", takes_threads=False)
    return House(tmp_path, {"own-page": OwnPaper(), "paper": paper, "board": board})


def order(house: House, *parts: str, to: tuple[str, ...] = ("paper",), status: int = 202, **more: Any) -> Any:
    headers = more.pop("headers", OWNER)
    wish = {name: more.pop(name) for name in ("at", "time_zone", "who_can_see") if name in more}
    body = {"parts": parts or (ONE,), "places": [{"place_id": one, **wish} for one in to], **more}
    return ask(house, "POST", "/words", status=status, headers=headers, json=body)


def request_of(house: House) -> dict[str, Any]:
    (asked,) = house.home()["needs_you"]
    shown: dict[str, Any] = ask(house, "GET", f"/approvals/{asked['approval_id']}")
    return shown


def go_out(house: House) -> dict[str, Any]:
    house.answer(house.home()["needs_you"][0]["approval_id"])
    house.tick(seconds=5)
    house.tick(seconds=5)
    post: dict[str, Any] = ask(house, "GET", "/posts")[0]
    return post


def test_a_persons_text_goes_out_after_their_yes_and_only_once(house: House, paper: TakesWords) -> None:
    started = order(house, who_can_see="everyone")
    assert started["cycle"]["state"] == "waiting" and paper.count("send") == 0
    assert started["cycle"]["words"]["parts"] == [ONE] and house.env.pipeline.orders == []
    asked = request_of(house)
    assert asked["summary"].startswith(
        f"Allow a post without a video to go out, “{ONE}”: Paper for everyone as Bee Channel. The owner wrote it. "
        "Only a person can allow what goes outside this computer."
    )
    (seen,) = asked["subject"]["posts"]
    assert (seen["text"], seen["title"], "parts" in seen, "has_picture" in seen) == (ONE, None, False, False)
    assert asked["subject"]["notes"] == ["Nobody checked whether what these words say is true."]
    post = go_out(house)
    assert (post["state"], post["kind"], post["text"], post["video_sha256"]) == ("live", "post", ONE, None)
    assert [one.parts for one in paper.posted] == [(ONE,)]
    for _ in range(3):
        house.tick(minutes=5)
    assert paper.count("send") == 1
    assert ask(house, "GET", f"/cycles/{started['cycle']['cycle_id']}")["state"] == "completed"
    again = order(house, f"  {ONE}\n", status=409)
    assert again["detail"] == "These words are on Paper already, or on their way there."


def test_an_agents_words_are_marked_and_it_cannot_say_otherwise(house: House, paper: TakesWords) -> None:
    order(house, headers=AGENT, made_with_ai=False)
    asked = request_of(house)
    assert asked["subject"]["made_with_ai"] and asked["subject"]["posts"][0]["text"] == f"{ONE}\n\nMade with AI"
    assert "An agent (scout) wrote it." in asked["summary"]
    body = {"action": "approve", "reason": "Fine", "subject_sha256": asked["subject_sha256"]}
    advice = ask(house, "POST", f"/approvals/{asked['approval_id']}/decision", headers=AGENT, json=body)
    assert advice["status"] == "pending" and paper.count("send") == 0  # an agent's answer is advice
    assert go_out(house)["made_with_ai"] and paper.posted[0].made_with_ai


def test_a_thread_is_shown_part_by_part_and_as_one_post_where_there_are_none(house: House, paper: TakesWords) -> None:
    order(house, "One.", "Two.", "Three.", to=("paper", "board"), who_can_see="everyone")
    asked = request_of(house)
    thread, joined = asked["subject"]["posts"]
    assert thread["parts"] == ["One.", "Two.", "Three."] and "parts" not in joined
    assert joined["text"] == "One.\n\nTwo.\n\nThree."
    assert "Allow a thread of 3 posts to go out" in asked["summary"]
    assert asked["subject"]["notes"][1] == "Board has no threads, so all parts are one post there."
    go_out(house)
    posts = ask(house, "GET", "/posts")
    assert {(one["place"], one["state"], one["kind"]) for one in posts} == {
        ("Paper", "live", "thread"), ("Board", "live", "thread")
    }
    assert paper.posted[0].parts == ("One.", "Two.", "Three.")


def test_words_for_the_owners_own_page_need_a_person_too(tmp_path: Path) -> None:
    own = TakesWords(place_id="own-page", name="Your own page", outside=False)
    house = House(tmp_path, {"own-page": own})
    started = order(house, to=("own-page",), headers=AGENT)
    assert started["cycle"]["state"] == "waiting"
    assert request_of(house)["approver_kind"] == "person" and own.count("send") == 0


def test_what_was_allowed_ahead_of_time_does_not_cover_words(house: House, paper: TakesWords) -> None:
    started = order(house)
    goal_id = started["goal"]["goal_id"]
    until = (house.env.clock.now.replace(day=30)).isoformat()
    allowed = {"gate": "publish", "uses": 5, "until": until, "places": ["paper"]}
    answer = house.by_token.post(f"/v1/base/goals/{goal_id}/permissions", json=allowed)
    assert answer.status_code in (200, 201), answer.text
    house.tick(seconds=5)
    assert ask(house, "GET", f"/cycles/{started['cycle']['cycle_id']}")["state"] == "waiting" and paper.posted == []


@pytest.mark.parametrize(
    ("given", "says"),
    [
        ({"parts": ["One", " "], "places": [{"place_id": "paper"}]}, "Every part of a post needs words."),
        ({"parts": ["x" * 301], "places": [{"place_id": "paper"}]}, "The post is 301 characters long; Paper allows 300."),
        ({"parts": [ONE], "places": [{"place_id": "own-page"}]}, "Your own page takes videos only"),
        ({"parts": [ONE], "places": [{"place_id": "nowhere"}]}, "There is no such place to post to here."),
        ({"parts": [ONE], "places": [{"place_id": "paper"}, {"place_id": "paper"}]}, "Name each place once."),
        ({"parts": ["Fine.", "pay \u202e001"], "places": [{"place_id": "paper"}]}, "Part 2 has a character that a reader cannot see (U+202E)."),
        ({"parts": ["a\x00b"], "places": [{"place_id": "paper"}]}, "The text has a character that a reader cannot see (U+0000)."),
        ({"parts": ["x" * 10_001], "places": [{"place_id": "paper"}]}, "10,000 characters at most"),
        ({"parts": [ONE], "places": [{"place_id": "paper", "at": "18:00", "time_zone": "Mars/Base"}]}, "Give a time zone by its name"),
    ],
)
def test_what_cannot_be_posted_is_said_at_once_and_nothing_begins(house: House, given: Any, says: str) -> None:
    said = ask(house, "POST", "/words", status=422, json=given)
    assert says in str(said["detail"])
    assert house.home()["needs_you"] == [] and house.home()["done"] == []


def test_a_no_or_a_stop_leaves_nothing_there(house: House, paper: TakesWords) -> None:
    order(house)
    house.answer(house.home()["needs_you"][0]["approval_id"], "reject")
    order(house, "Another.", at="18:00", time_zone="UTC")
    house.answer(house.home()["needs_you"][0]["approval_id"])
    house.tick(seconds=5)
    (planned,) = house.home()["planned"]
    assert planned["title"] == "Another." and house.home()["now"] == []
    stopped = ask(house, "POST", "/stop-everything", json={"reason": "Enough"})
    assert stopped["failures"] == []
    house.tick(hours=8)
    assert paper.count("send") == 0
    (post,) = ask(house, "GET", "/posts")
    assert post["state"] == "cancelled" and post["sentence"].endswith("This was stopped or has ended, so the post was not sent.")


def test_a_refused_text_says_so_and_goes_out_when_it_is_let_go_on(house: House, paper: TakesWords) -> None:
    paper.now_send([refused("Paper is closed today."), LIVE])
    paper.now_look(NOT_THERE)
    started = order(house)
    assert go_out(house)["state"] == "refused"
    cycle_id = started["cycle"]["cycle_id"]
    assert ask(house, "GET", f"/cycles/{cycle_id}")["state"] == "held"
    ask(house, "POST", f"/cycles/{cycle_id}/resume")
    paper.now_look(LIVE)
    for _ in range(3):
        house.tick(seconds=5)
    assert ask(house, "GET", "/posts")[0]["state"] == "live" and paper.count("send") == 2


def test_a_text_is_taken_down_like_any_post(house: House, paper: TakesWords) -> None:
    order(house)
    post = go_out(house)
    asked = ask(house, "POST", f"/posts/{post['post_id']}/take-down")
    assert asked["sentence"] == "Paper was asked to take the post down, but it is still there. It is asked again."
    paper.now_look(NOT_THERE)
    house.tick(minutes=1)
    gone = ask(house, "GET", "/posts")[0]
    assert (gone["state"], gone["sentence"]) == ("removed", "Taken down from Paper.")


def test_what_was_shown_is_what_goes_out_or_it_is_asked_again(house: House, paper: TakesWords) -> None:
    """A place that reads the words otherwise by now, as after an update, gets no post on the old yes."""
    order(house)
    approval = house.home()["needs_you"][0]["approval_id"]
    shows = paper.shown_words
    paper.shown_words = lambda words: shows(words).model_copy(update={"parts": ("Other words.",)})  # type: ignore[method-assign]
    house.answer(approval)
    house.tick(seconds=5)
    assert paper.count("send") == 0 and request_of(house)["subject"]["posts"][0]["text"] == "Other words."


def test_two_orders_of_the_same_words_make_one_post(house: House, paper: TakesWords) -> None:
    order(house)
    order(house)
    for asked in house.home()["needs_you"]:
        house.answer(asked["approval_id"])
    for _ in range(4):
        house.tick(seconds=5)
    assert paper.count("send") == 1
    (held,) = house.home()["needs_you"]
    assert "This post is already in this place, or on its way there" in held["says"]


def test_a_thread_that_waits_in_the_middle_says_how_much_is_there(house: House, paper: TakesWords) -> None:
    async def two_of_three(words: Any, key: str, notes: Any) -> Any:
        await notes.may_post()
        for number in (1, 2):
            await notes.write(f"part {number}", str(number))
        raise PlaceBroken("Paper asked for a pause.", may_have_sent=True, wait_seconds=3600)

    paper.send_words = two_of_three  # type: ignore[method-assign]
    order(house, "One.", "Two.", "Three.")
    house.answer(house.home()["needs_you"][0]["approval_id"])
    house.tick(seconds=5)
    (post,) = ask(house, "GET", "/posts")
    assert (post["state"], post["sentence"]) == ("sending", "Paper asked for a pause. 2 of its 3 posts are there by now.")


def test_the_same_words_are_the_same_as_one_post_or_as_a_thread(house: House) -> None:
    order(house, "One.", "Two.", to=("board",))
    go_out(house)
    again = order(house, "One.\n\nTwo.", to=("board",), status=409)
    assert again["detail"] == "These words are on Board already, or on their way there."


def test_the_calendar_shows_a_text_at_its_time(house: House) -> None:
    order(house, at="18:00", time_zone="Europe/Berlin")
    house.answer(house.home()["needs_you"][0]["approval_id"])
    house.tick(seconds=5)
    days = ask(house, "GET", "/calendar?time_zone=Europe/Berlin")["days"]
    ((entry,),) = [day["entries"] for day in days if day["entries"]]
    assert (entry["title"], entry["place"], entry["kind"]) == (ONE, "Paper", "post") and "T18:00" in entry["at"]


def test_the_rounds_of_the_runner_find_nothing_wrong_with_words(house: House) -> None:
    order(house)
    go_out(house)
    posting = house.env.runtime.posting
    assert posting is not None
    assert asyncio.run(posting.tell_of_claims()) == 0
