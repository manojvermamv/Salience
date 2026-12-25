"""Posts through the API and the command line, with the owner's real own page and a stand-in for a place outside."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from salience.api.app import create_app
from salience.api.routes.watch import watch_router
from salience.base_cli import add_base_parser, run_base_command
from salience.posting.contracts import PlaceBroken, Usable
from salience.posting.places.own_page import OwnPage
from salience.sdk.base import BaseApiError, BaseClient
from support.desk import CUT_OFF
from support.places import DELIVERED, LIVE, NOT_THERE, UNKNOWN, ScriptedPlace, refused
from support.posting_pipeline import PostingEnv
from support.studio_productions import intent
from support.video_pipeline import PROG, WS

OWNER = {"Authorization": "Bearer t"}
OWN, PAPER = {"place_id": "own-page"}, {"place_id": "paper", "who_can_see": "everyone"}


class Here:
    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.page = folder / "page"
        self.paper = ScriptedPlace()
        own = OwnPage({"OWN_PAGE_DIR": str(self.page), "OWN_PAGE_ADDRESS": "http://127.0.0.1"})
        self.env = PostingEnv(folder, {"own-page": own, "paper": self.paper})
        app = create_app(control_token="t", control_plane=self.env.pipeline, base_runtime=self.env.runtime)
        app.include_router(watch_router(self.page))
        self.http = TestClient(app, headers=OWNER, base_url="http://127.0.0.1")

        def forward(method: str, url: str, **kwargs: Any) -> httpx.Response:
            kwargs.pop("timeout")
            return self.http.request(method, url, **kwargs)

        monkeypatch.setattr("salience.sdk.base.httpx.request", forward)
        self.client = BaseClient("http://127.0.0.1", "t")

    def body(self, *places: Any, mode: str = "autonomous", **fields: Any) -> dict[str, Any]:
        return {
            "workspace_id": WS, "content_program_id": PROG, "niche": "Robots that weld", "mode": mode,
            "video_intent": intent().model_dump(mode="json"), "places": list(places), **fields,
        }

    def run(self, *places: Any, **fields: Any) -> dict[str, Any]:
        """A one-off run as far as it goes, with a yes to whatever asks for one."""
        started = self.http.post("/v1/base/runs", json=self.body(*places, **fields))
        assert started.status_code == 202, started.text
        cycle: dict[str, Any] = started.json()["cycle"]
        while cycle["state"] == "waiting":
            request = self.client.get_approval(cycle["pending_approval_id"])
            self.client.decide(
                request.approval_id, action="approve", reason="Fine", subject_sha256=request.subject_sha256
            )
            cycle = self.cycle(cycle)
        return cycle

    def cycle(self, cycle: dict[str, Any]) -> dict[str, Any]:
        view: dict[str, Any] = self.http.get(f"/v1/base/cycles/{cycle['cycle_id']}").json()
        return view

    def rounds(self, count: int = 1, **time: float) -> None:
        """What the two runners do beside the API."""

        async def one() -> None:
            self.env.clock.forward(**time)
            await self.env.posting.sender.send_due()
            await self.env.posting.sender.look_due()
            await self.env.orch.tick()

        for _ in range(count):
            asyncio.run(one())

    def posts(self, cycle: dict[str, Any]) -> list[Any]:
        return self.client.goal_posts(cycle["goal_id"])

    def command(self, *argv: str) -> Any:
        parser = argparse.ArgumentParser(prog="content base")
        add_base_parser(parser)
        out = run_base_command(parser.parse_args(argv), self.client)
        json.dumps(out)
        return out


@pytest.fixture
def here(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Here:
    return Here(tmp_path, monkeypatch)


def test_an_unattended_goal_ends_on_the_own_page_and_can_be_taken_down(here: Here) -> None:
    cycle = here.run(OWN)
    here.rounds()
    cycle = here.cycle(cycle)
    assert (cycle["state"], cycle["timeline"][-1]["summary"]) == ("completed", "On your own page.")
    (post,) = here.posts(cycle)
    assert (post.state, post.sentence, post.place) == ("live", "On your own page.", "Your own page")
    page = here.http.get(post.address)
    assert page.status_code == 200
    for words in ("Robots that weld", "Made with AI", "Ada Example", "https://weld.example/arm"):
        assert words in page.text
    assert here.http.get(f"{post.address}/video.mp4").content[4:8] == b"ftyp"
    assert here.http.get(f"{post.address}/captions.vtt").text.startswith("WEBVTT")
    here.rounds(3)
    assert len(list((here.page / "videos").iterdir())) == 1

    gone = here.client.take_down_post(post.post_id)
    assert (gone.state, gone.sentence) == ("removed", "Taken down from your own page.")
    assert here.http.get(post.address).status_code == 404
    assert here.client.take_down_post(post.post_id).state == "removed"
    assert here.cycle(cycle)["state"] == "completed"


def test_the_places_say_whether_they_work(here: Here) -> None:
    here.paper.usable = Usable(problem="Connect Paper again.", cause="needs_setup")
    own, paper = here.client.places()
    assert (own.place_id, own.works, own.outside, own.account) == (
        "own-page", True, False, "Your own page on this computer"
    )
    assert (paper.works, paper.why_not, paper.outside) == (False, "Connect Paper again.", True)
    here.paper.usable = PlaceBroken("Paper is down.")
    assert here.client.places()[1].why_not == "Paper is down."
    here.paper.usable = RuntimeError("token=abc")
    assert here.client.places()[1].why_not == "Paper could not be checked because of a fault in this system."


def test_every_field_of_the_client_comes_from_the_api(here: Here) -> None:
    here.run(OWN)
    here.rounds()
    here.env.clock.forward(minutes=61)
    asyncio.run(here.env.posting.readings.read_due())
    (goal,) = here.client.list_goals(WS)
    (post,) = here.client.goal_posts(goal.goal_id)
    assert [(one.age_hours, one.numbers) for one in post.numbers] == [(1, {"views": 0})]
    for view in (*here.client.places(), post, *post.numbers, *here.client.status(WS).posts):
        assert set(type(view).model_fields) == view.model_fields_set, type(view).__name__


def test_a_reviewer_can_read_and_not_command(here: Here) -> None:
    cycle = here.run(OWN)
    here.rounds()
    (post,) = here.posts(cycle)
    reviewer = {"Authorization": f"Bearer {here.client.add_reviewer('robin').token}"}
    for path in ("places", f"goals/{cycle['goal_id']}/posts", f"posts/{post.post_id}"):
        assert here.http.get(f"/v1/base/{path}", headers=reviewer).status_code == 200
        assert here.http.get(f"/v1/base/{path}", headers={"Authorization": "Bearer wrong"}).status_code == 401
    for command in ("take-down", "look", "try-again", "cancel"):
        refusal = here.http.post(f"/v1/base/posts/{post.post_id}/{command}", headers=reviewer)
        assert refusal.status_code == 403, command
    body = {"there": False, "asked_about": "2026-12-23T12:00:00Z"}
    assert here.http.post(f"/v1/base/posts/{post.post_id}/settle", headers=reviewer, json=body).status_code == 403
    assert here.http.get(f"/v1/base/posts/{post.post_id}").json()["state"] == "live"
    for unknown in ("not-an-id", PROG):
        assert here.http.get(f"/v1/base/posts/{unknown}").status_code == 404
        assert here.http.post(f"/v1/base/posts/{unknown}/look").status_code == 404
        assert here.http.get(f"/v1/base/goals/{unknown}/posts").status_code == 404


def test_a_planned_post_is_cancelled_and_not_sent(here: Here) -> None:
    cycle = here.run({**OWN, "at": "18:00", "time_zone": "UTC"})
    (post,) = here.posts(cycle)
    assert post.state == "planned" and post.sentence.startswith("Waiting to post to your own page at 18:00")
    with pytest.raises(BaseApiError, match="was not sent yet. Cancel it instead"):
        here.client.take_down_post(post.post_id)
    assert here.client.cancel_post(post.post_id).state == "cancelled"
    cycle = here.cycle(cycle)
    assert (cycle["state"], cycle["timeline"][-1]["summary"]) == (
        "completed", "Not sent to your own page: This was cancelled before the video was sent."
    )
    here.rounds(2, hours=5)
    assert not (here.page / "videos").exists()
    with pytest.raises(BaseApiError, match="was cancelled"):
        here.client.try_post_again(post.post_id)


def test_an_unknown_post_is_settled_once(here: Here) -> None:
    here.paper.now_send([CUT_OFF, LIVE])
    here.paper.now_look(UNKNOWN)
    cycle = here.run(PAPER)
    here.rounds()
    here.rounds(minutes=6)
    assert here.cycle(cycle)["state"] == "held"
    (post,) = here.posts(cycle)
    assert post.state == "unknown" and "Please look there and say whether it is" in post.sentence
    with pytest.raises(BaseApiError, match="not known whether this post is there"):
        here.client.try_post_again(post.post_id)
    with pytest.raises(BaseApiError, match="Say first whether it is"):
        here.client.cancel_post(post.post_id)
    settle = f"/v1/base/posts/{post.post_id}/settle"
    assert here.http.post(settle, json={"there": True, "asked_about": post.sent_at}).status_code == 422
    assert here.http.post(settle, json={"there": False}).status_code == 422
    assert here.http.post(settle, json={"there": False, "asked_about": "2026-12-23T12:00:00"}).status_code == 422
    with pytest.raises(BaseApiError, match="not the address of a post on Paper"):
        here.client.settle_post(post.post_id, asked_about=post.sent_at, address="https://elsewhere.example/1")
    late = "2026-12-23T11:00:00+00:00"
    with pytest.raises(BaseApiError, match="about an earlier try"):
        here.client.settle_post(post.post_id, asked_about=late, address=None)

    status = here.client.status(WS)
    assert [one.state for one in status.posts] == ["unknown"] and not status.all_quiet
    assert (status.posts[0].what_to_do or "").startswith(f"content base post settle {post.post_id} --asked-about ")

    after = here.client.settle_post(post.post_id, asked_about=post.sent_at, address=None)
    assert after.state == "planned" and here.cycle(cycle)["state"] == "running"
    # The second click of the same answer.
    with pytest.raises(BaseApiError, match="not sent yet, or is about to be sent"):
        here.client.settle_post(post.post_id, asked_about=post.sent_at, address=None)
    here.paper.now_look(LIVE)
    here.rounds()
    assert here.cycle(cycle)["state"] == "completed" and here.paper.count("send") == 2


def test_the_owner_says_where_an_unknown_post_is(here: Here) -> None:
    here.paper.now_send(CUT_OFF)
    here.paper.now_look(UNKNOWN)
    cycle = here.run(PAPER)
    here.rounds()
    here.rounds(minutes=6)
    (post,) = here.posts(cycle)
    here.command("post", "settle", post.post_id, "--asked-about", post.sent_at, "--there", "https://paper.example/7")
    (post,) = here.posts(cycle)
    assert (post.state, post.address) == ("live", "https://paper.example/7")
    assert here.cycle(cycle)["state"] == "completed" and here.paper.count("send") == 1


def test_a_refused_post_is_tried_again(here: Here) -> None:
    here.paper.now_send([refused(), LIVE])
    cycle = here.run(OWN, PAPER)
    here.rounds()
    assert here.cycle(cycle)["state"] == "completed"
    paper = next(post for post in here.posts(cycle) if post.place_id == "paper")
    assert paper.sentence == "Paper refused it: Paper does not take videos of bees."
    assert here.client.try_post_again(paper.post_id).state == "planned"
    here.rounds()
    assert here.cycle(cycle)["timeline"][-1]["summary"] == "On your own page. On Paper."
    here.paper.now_look(NOT_THERE)
    assert here.client.look_at_post(paper.post_id).state == "removed"
    here.client.stop_goal(cycle["goal_id"])


def test_a_mode_that_is_changed_counts_at_once(here: Here) -> None:
    cycle = here.run({**OWN, "at": "18:00", "time_zone": "UTC"})
    here.client.set_mode(cycle["goal_id"], "draft")
    assert here.cycle(cycle)["state"] == "ended_at_ceiling"
    here.rounds(hours=7)
    assert here.posts(cycle)[0].state == "cancelled"


def test_the_command_line(here: Here, tmp_path: Path) -> None:
    places, wish = tmp_path / "places.json", tmp_path / "intent.json"
    places.write_text(json.dumps([OWN]))
    wish.write_text(json.dumps(intent().model_dump(mode="json")))
    flags = ["--workspace-id", WS, "--program-id", PROG, "--niche", "Robots that weld", "--mode", "autonomous"]
    out = here.command("run", *flags, "--video-intent-json", str(wish), "--places-json", str(places))
    assert out["goal"]["spec"]["places"] == [{"place_id": "own-page", "who_can_see": None, "at": None, "time_zone": None}]
    here.rounds()
    assert [one["place_id"] for one in here.command("places")] == ["own-page", "paper"]
    (post,) = here.command("posts", out["goal"]["goal_id"])
    assert here.command("post", "show", post["post_id"])["state"] == "live"
    assert here.command("status", "--workspace-id", WS)["posts"][0]["what_to_do"] == (
        f"content base post take-down {post['post_id']}"
    )
    assert here.command("post", "look", post["post_id"])["state"] == "live"
    assert here.command("post", "take-down", post["post_id"])["state"] == "removed"
    places.write_text('[{"place_id": "own-page", "at": "18:00"}]')
    with pytest.raises(SystemExit):
        here.command("run", *flags, "--video-intent-json", str(wish), "--places-json", str(places))


def test_a_goal_that_makes_no_sense_is_refused_with_a_sentence(here: Here) -> None:
    def refusal(**fields: Any) -> str:
        answer = here.http.post("/v1/base/goals", json=here.body(OWN, **fields))
        assert answer.status_code == 422
        return str(answer.json()["detail"])

    assert "also needs a video intent" in refusal(video_intent=None)
    assert "time zone by its name" in refusal(places=[{**OWN, "at": "18:00", "time_zone": "Mars/Base"}])


def test_what_was_learned_is_told_with_every_choice(here: Here) -> None:
    cycle = here.run(OWN)
    told = here.command("learned", cycle["goal_id"])
    assert [lesson["kind"] for lesson in told["lessons"]] == ["opening", "pace"]
    assert all(lesson["winner"] is None for lesson in told["lessons"])
    assert "Not enough results yet" in told["lessons"][0]["says"]
    (choice,) = told["choices"]
    assert (choice["number"], choice["cycle_id"], choice["times_the_usual"]) == (1, cycle["cycle_id"], None)
    assert told["note"].startswith("Each video is judged by its views on your own page")
    quiet = here.run(PAPER | {"who_can_see": "only_me"})
    assert "None of this goal's places gives a number" in here.command("learned", quiet["goal_id"])["note"]
    here.paper.card = here.paper.card.model_copy(update={"judged_by": "likes"})
    assert "Only you can see this goal's posts on Paper" in here.command("learned", quiet["goal_id"])["note"]


def test_a_place_that_can_never_work_is_told_when_the_goal_is_made(here: Here) -> None:
    for path in ("goals", "runs"):
        for body, why in (
            (here.body({"place_id": "nowhere"}), "“nowhere” is not set up on this installation"),
            (here.body(PAPER, mode="sandbox_publish"), "Sandbox mode posts only to places on this computer"),
        ):
            answer = here.http.post(f"/v1/base/{path}", json=body)
            assert answer.status_code == 422 and why in answer.json()["detail"]
    # A mode that does not post says nothing of it.
    assert here.http.post("/v1/base/goals", json=here.body({"place_id": "nowhere"}, mode="draft")).status_code == 201


def test_a_post_that_is_sent_at_the_moment_of_the_cancel_is_not_called_cancelled(here: Here) -> None:
    cycle = here.run({**OWN, "at": "18:00", "time_zone": "UTC"})
    (post,) = here.posts(cycle)
    sender = here.env.posting.sender
    cancel = sender.cancel

    async def too_late(row_id: str, **more: Any) -> Any:
        here.env.clock.forward(hours=6)
        await sender.send_due()
        return await cancel(row_id, **more)

    sender.cancel = too_late  # type: ignore[method-assign]
    with pytest.raises(BaseApiError, match="is there already. Take it down instead"):
        here.client.cancel_post(post.post_id)


def test_the_command_shows_a_posts_text_line_by_line(here: Here) -> None:
    cycle = here.run(OWN)
    here.rounds()
    (post,) = here.posts(cycle)
    assert post.text.count("\n") > 3
    for shown in (here.command("post", "show", post.post_id), here.command("posts", cycle["goal_id"])[0]):
        assert shown["text"] == post.text


def test_a_post_found_late_says_which_numbers_are_left_out(here: Here) -> None:
    here.paper.now_send(DELIVERED)
    here.paper.now_look(LIVE)
    cycle = here.run(PAPER)
    asyncio.run(here.env.posting.sender.send_due())
    here.rounds(hours=5)
    (post,) = here.posts(cycle)
    assert post.numbers_note == (
        "It is not known closely enough since when this post is there, so its numbers at 1 hour, 6 hours and 24 hours "
        "are not read."
    )


def test_the_answers_show_every_setting_of_the_video(here: Here) -> None:
    body = here.body(OWN, video={"aspect": "1:1"})
    goal = here.http.post("/v1/base/goals", json=body).json()
    assert goal["spec"]["video"]["pace"] == "steady" and goal["spec"]["video"]["aspect"] == "1:1"
    assert "video_given" not in goal["spec"]


def test_no_note_about_numbers_for_a_place_that_gives_none(here: Here) -> None:
    here.paper.card = here.paper.card.model_copy(update={"gives_numbers": False})
    here.paper.now_send(DELIVERED)
    here.paper.now_look(LIVE)
    cycle = here.run(PAPER)
    asyncio.run(here.env.posting.sender.send_due())
    here.rounds(hours=5)
    (post,) = here.posts(cycle)
    assert post.state == "live" and post.numbers_note is None


def test_after_a_start_on_another_port_every_address_works(here: Here) -> None:
    cycle = here.run(OWN)
    later = here.run({**OWN, "at": "18:00", "time_zone": "UTC"})
    here.rounds()
    (old,) = here.posts(cycle)
    moved = OwnPage({"OWN_PAGE_DIR": str(here.page), "OWN_PAGE_ADDRESS": "http://127.0.0.1:8001"})
    here.env.places["own-page"] = moved  # type: ignore[index]
    asyncio.run(here.env.posting.renew_addresses())
    (post,) = here.posts(cycle)
    assert post.address == old.address.replace("http://127.0.0.1/", "http://127.0.0.1:8001/")
    # The page is the same one, so what was allowed for it still goes out, and it can be taken down.
    here.rounds(hours=6)
    (post_later,) = here.posts(later)
    assert post_later.state == "live" and post_later.address.startswith("http://127.0.0.1:8001/watch/")
    assert here.client.take_down_post(post.post_id).state == "removed"


def test_after_a_move_to_a_public_address_a_post_is_taken_down_and_none_goes_there_unasked(here: Here) -> None:
    cycle, later = here.run(OWN), here.run({**OWN, "at": "18:00", "time_zone": "UTC"})
    here.rounds()
    (post,) = here.posts(cycle)
    here.env.places["own-page"] = OwnPage(  # type: ignore[index]
        {"OWN_PAGE_DIR": str(here.page), "OWN_PAGE_ADDRESS": "https://videos.example.com"}
    )
    assert here.client.look_at_post(post.post_id).state == "live"
    assert here.client.take_down_post(post.post_id).state == "removed"
    here.rounds(hours=6)
    # What was allowed for this computer does not go out to a public page.
    assert here.posts(later)[0].state != "live" and list((here.page / "videos").iterdir()) == []
