"""Slides through the API: ordered in a few words, looked at by a person as the very pictures, and posted after a yes."""

from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path
from typing import Any

import pytest
import uvicorn

from salience.api.routes.watch import watch_router
from salience.base.contracts import GoalSpec, check_new_goal
from salience.posting.places.own_page import OwnPage
from salience.studio.production import MOST_SLIDES
from support.chrome import Chrome, needs_chrome
from support.home_page import OWNER, House
from support.places import NOT_THERE, TakesSlides, TakesWords, make_slides
from support.posting_pipeline import CLAIM, SOURCE
from support.studio_productions import intent
from support.video_pipeline import PROG, WS

SAYS = ("Robots that weld", "This arm learned to weld in 40 hours.\nWeld News, 2026-12-21", "Sources\n2. Weld News, 2026-12-21, weld.example/arm")
CAPTION = f"Robots that weld\n\n{SOURCE}"


class Slides(House):
    """The house with a studio that draws: its plan has these pictures, as real files."""

    def __init__(self, folder: Path, places: Any) -> None:
        super().__init__(folder, places)
        self.pictures = make_slides(folder / "drawn", *SAYS).slides
        kept = [asyncio.run(self.env.files.keep(one.file)) for one in self.pictures]
        self.env.pipeline.headline = "Robots that weld"
        self.env.pipeline.plan_changes = {
            "headline": "Robots that weld",
            "slides": [{"sha256": sha256, "says": one.says} for sha256, one in zip(kept, self.pictures, strict=True)],
        }

    def ask(self, method: str, path: str, status: int = 200, **more: Any) -> Any:
        answer = self.browser().request(method, f"/v1/base{path}", headers=OWNER, **more)
        assert answer.status_code == status, answer.text
        return answer.json()

    def order(self, *to: str, status: int = 202, wish: dict[str, Any] | None = None, **asked: Any) -> Any:
        places = [{"place_id": one, **(wish or {})} for one in to]
        return self.ask("POST", "/slides", status, json={"about": "Robots that weld", "places": places, **asked})

    def request(self) -> Any:
        (asked,) = self.home()["needs_you"]
        return self.ask("GET", f"/approvals/{asked['approval_id']}")

    def say_yes(self) -> None:
        self.answer(self.home()["needs_you"][0]["approval_id"])
        for _ in range(3):
            self.tick(seconds=5)

    def text(self) -> Any:
        (_, order), *_ = self.env.pipeline.orders
        return asyncio.run(self.env.videos.get(order.production_id)).text


@pytest.fixture
def paper() -> TakesSlides:
    return TakesSlides()


@pytest.fixture
def house(tmp_path: Path, paper: TakesSlides) -> Slides:
    own = OwnPage({"OWN_PAGE_DIR": str(tmp_path / "page")})
    few = TakesSlides(place_id="few", name="Few", slides=4)
    return Slides(tmp_path, {"own-page": own, "paper": paper, "few": few, "words": TakesWords(place_id="words", name="Words")})


def test_the_very_pictures_are_shown_before_the_yes_and_then_posted(house: Slides, paper: TakesSlides) -> None:
    started = house.order("paper", wish={"who_can_see": "everyone"})
    assert started["goal"]["spec"]["text"] == {"posts": 7, "characters": 500, "slides": True}
    assert [phase for phase, _ in house.env.pipeline.orders] == ["plan"]  # nothing is filmed, and nothing paid
    asked = house.request()
    assert (asked["gate"], asked["approver_kind"]) == ("publish", "person")
    assert asked["summary"].startswith("Allow a post of 3 slides to go out, “Robots that weld”: Paper for everyone as Bee Channel. It was written here from 1 checked fact.")
    subject = asked["subject"]
    assert [one["says"] for one in subject["slides"]] == list(SAYS)
    assert subject["posts"][0]["text"] == f"{CAPTION}\n\nMade with AI" and subject["made_with_ai"]
    assert subject["facts"] == [{"text": CLAIM, "said_by": "Weld News", "address": "https://weld.example/arm"}]
    assert subject["to_see_the_slides"] == f"content base video slides {subject['production_id']} --to slides"
    for one, picture in zip(subject["slides"], house.pictures, strict=True):
        file = house.browser().get(f"/v1/base/videos/{subject['production_id']}/file?sha256={one['sha256']}", headers=OWNER)
        assert (file.status_code, file.headers["content-type"], file.content) == (200, "image/jpeg", picture.file.read_bytes())
    house.say_yes()
    (posted,) = paper.shown_as_pictures
    assert [one.says for one in posted.slides] == list(SAYS) and posted.made_with_ai and posted.text == CAPTION
    assert [one.file.read_bytes() for one in posted.slides] == [one.file.read_bytes() for one in house.pictures]
    done = house.ask("GET", f"/cycles/{started['cycle']['cycle_id']}")
    assert done["state"] == "completed" and "The slides are written, checked and drawn: 3 pictures." in [line["summary"] for line in done["timeline"]]


def test_the_own_page_shows_them(house: Slides, tmp_path: Path) -> None:
    house.order("own-page")
    house.say_yes()
    (post,) = house.ask("GET", "/posts")
    assert (post["kind"], post["state"]) == ("slide post", "live")
    house.app.include_router(watch_router(tmp_path / "page"))
    page = house.browser().get(post["address"]).text
    assert page.count("<img ") == 3 and "This arm learned to weld in 40 hours." in page and "Made with AI" in page


def test_a_deck_is_planned_for_the_place_that_takes_the_fewest(house: Slides) -> None:
    house.order("paper", "few", slides=9)
    assert (house.text().posts, house.text().slides) == (4, True)
    # Nine tenths of (300 - 14), as for every place that may count some signs twice.
    assert house.text().characters == 257


def test_what_cannot_go_there_is_told_at_once(house: Slides) -> None:
    refused = [
        house.order("words", status=422), house.order("paper", status=422, slides=2), house.order("paper", status=422, slides=MOST_SLIDES + 1),
        house.order("paper", status=422, about="One two three four five six seven eight nine ten eleven"), house.order("nowhere", status=422),
    ]  # fmt: skip
    says = [str(one) for one in refused]
    assert "Words takes no slides." in says[0] and "3 to 10 slides" in says[1] and "3 to 10 slides" in says[2]
    assert "in 10 words at most" in says[3] and house.home()["now"] == []


def test_a_place_with_room_for_fewer_than_three_pictures_is_no_place_for_slides(tmp_path: Path) -> None:
    house = Slides(tmp_path, {"two": TakesSlides(place_id="two", name="Two", slides=2)})
    assert "Two takes 2 pictures in one post, and slides need at least 3." in str(house.order("two", status=422))


def test_a_picture_that_is_gone_is_told_and_nothing_is_asked(house: Slides) -> None:
    for one in house.env.pipeline.plan_changes["slides"]:
        house.env.files.path(one["sha256"]).unlink()
    house.order("paper")
    (held,) = house.home()["needs_you"]
    assert "missing from the studio's folder" in held["says"] and held.get("approval_id") is None


def test_the_same_slides_are_in_one_place_once_and_can_go_to_one_more(house: Slides, paper: TakesSlides) -> None:
    started = house.order("paper")
    house.say_yes()
    cycle_id = started["cycle"]["cycle_id"]
    house.ask("POST", f"/cycles/{cycle_id}/post", 409, json={"place_id": "paper"})
    assert "takes no slides" in str(house.ask("POST", f"/cycles/{cycle_id}/post", 422, json={"place_id": "words"}))
    house.ask("POST", f"/cycles/{cycle_id}/post", 202, json={"place_id": "few"})
    assert [one["says"] for one in house.request()["subject"]["slides"]] == list(SAYS)


def test_slides_whose_send_is_lost_are_asked_about_and_not_sent_again(house: Slides, paper: TakesSlides) -> None:
    from salience.posting.contracts import PlaceBroken, Standing

    paper.now_send(PlaceBroken("Paper gave no answer.", may_have_sent=True))
    paper.now_look(Standing(state="unknown"))
    house.order("paper")
    house.say_yes()
    for _ in range(12):
        house.tick(hours=1)
    assert paper.count("send") == 1
    (post,) = house.ask("GET", "/posts")
    assert post["state"] == "unknown" and "whether the slide post is on Paper" in post["sentence"]
    paper.now_look(NOT_THERE)


def test_slides_are_ordered_like_a_text_when_a_goal_is_given_whole() -> None:
    def spec(**changes: Any) -> GoalSpec:
        fields = {"video_intent": intent(), "text": {"posts": 5, "slides": True}, "niche": "Robots that weld", "mode": "draft", **changes}
        return GoalSpec(workspace_id=WS, content_program_id=PROG, **fields)

    check_new_goal(spec())
    with pytest.raises(ValueError, match="in 10 words at most, since it may stand on the cover"):
        check_new_goal(spec(niche="one two three four five six seven eight nine ten eleven"))


@needs_chrome
@pytest.mark.asyncio
async def test_the_page_shows_the_pictures_with_the_question(house: Slides, tmp_path: Path) -> None:
    await asyncio.to_thread(house.order, "paper")
    server = uvicorn.Server(uvicorn.Config(house.app, host="127.0.0.1", port=0, log_level="error", lifespan="off", ws="none"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        address = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
        async with Chrome(tmp_path) as page:
            await page.go(f"{address}/#code={await asyncio.to_thread(house.code)}")
            await page.until("localStorage.length === 1")
            await page.click("Look at it before it is posted")
            seen = await page.until(
                "(() => { const all = [...document.querySelectorAll('.slides img')];"
                " return all.length === 3 && all.every((one) => one.complete && one.naturalWidth) && all.map((one) => one.alt); })()"
            )
            assert seen == list(SAYS)
            assert page.errors == []
            if folder := os.environ.get("SHOW_SLIDES_IN"):
                await page.picture(Path(folder) / "question.png")
    finally:
        server.should_exit = server.force_exit = True
        thread.join(5)
