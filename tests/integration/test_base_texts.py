"""A text from checked facts through the API: written, looked at by a person, posted, changed, and stopped when its facts
fall."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from salience.base.contracts import Actor
from salience.studio.production import Line
from support.home_page import OWNER, House
from support.places import LIVE, NOT_THERE, TakesWords
from support.posting_pipeline import CLAIM, SOURCE, OwnPaper, proof
from support.studio_productions import intent
from support.video_pipeline import PROG, WS
from tests.integration.test_base_loop import AGENT, ask

FIRST, SECOND = "This arm learned to weld in 40 hours.", "A person checks every seam."


@pytest.fixture
def paper() -> TakesWords:
    return TakesWords()


@pytest.fixture
def house(tmp_path: Path, paper: TakesWords) -> House:
    own = TakesWords(place_id="own-page", name="Your own page", outside=False)
    board = TakesWords(place_id="board", name="Board", takes_threads=False)
    return House(tmp_path, {"own-page": own, "paper": paper, "board": board, "films": OwnPaper(place_id="films", name="Films")})


def write(house: House, *, to: tuple[str, ...] = ("paper",), status: int = 202, **asked: Any) -> Any:
    headers = asked.pop("headers", OWNER)
    wish = {name: asked.pop(name) for name in ("who_can_see",) if name in asked}
    body = {"about": "Robots that weld", "places": [{"place_id": one, **wish} for one in to], **asked}
    return ask(house, "POST", "/texts", status=status, headers=headers, json=body)


def request_of(house: House) -> dict[str, Any]:
    (asked,) = house.home()["needs_you"]
    shown: dict[str, Any] = ask(house, "GET", f"/approvals/{asked['approval_id']}")
    return shown


def say_yes(house: House) -> None:
    house.answer(house.home()["needs_you"][0]["approval_id"])
    for _ in range(3):
        house.tick(seconds=5)


def cycle_of(house: House, started: Any) -> Any:
    return ask(house, "GET", f"/cycles/{started['cycle']['cycle_id']}")


def test_a_text_is_written_from_facts_and_posted_after_a_yes(house: House, paper: TakesWords) -> None:
    started = write(house, who_can_see="everyone")
    assert started["goal"]["spec"]["text"] == {"posts": 1, "characters": 500}
    # Nothing is made, so no plan is asked about, and only the writing run was ordered.
    assert [phase for phase, _ in house.env.pipeline.orders] == ["plan"]
    asked = request_of(house)
    whole = f"{FIRST}\n\n{SECOND}\n\n{SOURCE}"
    assert asked["gate"] == "publish" and asked["approver_kind"] == "person"
    assert asked["summary"] == (
        f"Allow a post without a video to go out, “{FIRST}…”: Paper for everyone as Bee Channel. "
        "It was written here from 1 checked fact. Only a person can allow what goes outside this computer."
    ).replace(f"{FIRST}…", asked["subject"]["title"])
    subject = asked["subject"]
    assert subject["facts"] == [{"text": CLAIM, "said_by": "Weld News", "address": "https://weld.example/arm"}]
    assert "written_by" not in subject and subject["made_with_ai"] and subject["notes"] == []
    assert subject["posts"][0]["text"] == f"{whole}\n\nMade with AI"
    say_yes(house)
    assert [one.parts for one in paper.posted] == [(whole,)] and paper.posted[0].made_with_ai
    done = cycle_of(house, started)
    assert (done["state"], done["words"]["parts"]) == ("completed", [whole])
    assert "video" not in " ".join(line["summary"] for line in done["timeline"]).replace("without a video", "")


def test_a_thread_has_its_sources_where_there_is_room(house: House, paper: TakesWords) -> None:
    write(house, posts=4)
    (post,) = request_of(house)["subject"]["posts"]
    assert post["parts"] == [f"{FIRST}\n\n{SOURCE}\n\nMade with AI", SECOND]
    say_yes(house)
    assert paper.posted[0].parts == (f"{FIRST}\n\n{SOURCE}", SECOND)


def test_a_text_is_as_long_as_its_strictest_place_allows(house: House) -> None:
    write(house, to=("paper", "board"), posts=2)
    (_, order), *_ = house.env.pipeline.orders
    video = asyncio.run(house.env.videos.get(order.production_id))
    assert video.text is not None
    # Board has no threads, so both posts and the label that AI made it stand in one there: nine tenths of (300 - 14), for signs that
    # some places count twice, by 2, less the empty line.
    assert (video.text.posts, video.text.characters) == (2, 126)
    first, second = request_of(house)["subject"]["posts"]
    assert first["text"] == second["text"] == f"{FIRST}\n\n{SECOND}\n\n{SOURCE}\n\nMade with AI"


def test_an_address_without_room_is_told_and_one_word_calls_nobody(house: House) -> None:
    claim = next(iter(house.env.evidence._claims.values()))
    claim["proof"] = proof(address="https://weld.example/" + "a" * 280)
    lines = house.env.pipeline.lines
    house.env.pipeline.lines = (lines[0].model_copy(update={"text": "@weld says\u202e 40 hours, mail a@b.example."}), *lines[1:])
    write(house)
    subject = request_of(house)["subject"]
    assert subject["posts"][0]["text"].startswith("weld says 40 hours, mail a@b.example.")
    assert subject["notes"] == ["There was no room for the address of one source. The request names it."]


def test_without_a_place_it_is_written_and_kept(house: House) -> None:
    done = cycle_of(house, write(house, to=()))
    assert done["state"] == "ended_at_ceiling" and done["words"]["parts"][0].startswith(FIRST)
    assert done["timeline"][-1]["summary"] == "The text is written and checked: one post. This goal posts nothing."
    assert house.home()["done"][0]["is_text"]


def test_a_finished_text_goes_to_one_more_place(house: House, paper: TakesWords) -> None:
    started = write(house, to=())
    cycle_id = started["cycle"]["cycle_id"]
    more = ask(house, "POST", f"/cycles/{cycle_id}/post", status=202, json={"place_id": "paper"})
    assert more["cycle"]["state"] == "waiting" and len(house.env.pipeline.orders) == 1
    assert "facts" in request_of(house)["subject"]
    say_yes(house)
    assert len(paper.posted) == 1
    again = ask(house, "POST", f"/cycles/{cycle_id}/post", status=409, json={"place_id": "paper"})
    assert again["detail"] == "This text is on Paper already, or on its way there."
    refused = ask(house, "POST", f"/cycles/{cycle_id}/post", status=422, json={"place_id": "films"})
    assert refused["detail"] == "Films takes videos only, so words alone cannot go there."


def test_a_changed_line_is_checked_and_asked_about_again(house: House, paper: TakesWords) -> None:
    started = write(house)
    first = request_of(house)
    production_id = cycle_of(house, started)["outputs"]["production_id"]
    video = ask(house, "GET", f"/videos/{production_id}")
    assert video["text"]["posts"] == 1 and video["shots"] == []
    line = {"kind": "set_line", "line_id": "line-1", "text": "In 40 hours this arm learned to weld."}
    body = {"expected_revision": video["revision"], "changes": [line]}
    changed = ask(house, "POST", f"/videos/{production_id}/changes", status=202, json=body)
    assert "The owner changed the text, so it is checked again." in [one["summary"] for one in changed["cycle"]["timeline"]]
    second = request_of(house)
    assert second["approval_id"] != first["approval_id"]
    assert ask(house, "GET", f"/approvals/{first['approval_id']}")["status"] == "cancelled"
    assert second["subject"]["posts"][0]["text"].startswith("In 40 hours this arm learned to weld.")
    say_yes(house)
    assert len(paper.posted) == 1 and paper.posted[0].parts[0].startswith("In 40 hours")
    video = ask(house, "GET", f"/videos/{production_id}")
    body = {"expected_revision": video["revision"], "changes": [line | {"text": "Something else."}]}
    refused = ask(house, "POST", f"/videos/{production_id}/changes", status=409, json=body)
    assert refused["detail"].startswith("This text is posted, or may be, so it cannot be changed.")


def test_a_changed_text_goes_out_anew_after_the_old_one_was_taken_down(house: House, paper: TakesWords) -> None:
    started = write(house)
    say_yes(house)
    post = ask(house, "GET", "/posts")[0]
    ask(house, "POST", f"/posts/{post['post_id']}/take-down")
    paper.now_look(NOT_THERE)
    house.tick(minutes=1)
    assert ask(house, "GET", f"/posts/{post['post_id']}")["state"] == "removed"
    paper.now_look(LIVE)
    production_id = cycle_of(house, started)["outputs"]["production_id"]
    video = ask(house, "GET", f"/videos/{production_id}")
    line = {"kind": "set_line", "line_id": "line-1", "text": "In 40 hours this arm learned to weld."}
    ask(house, "POST", f"/videos/{production_id}/changes", status=202, json={"expected_revision": video["revision"], "changes": [line]})
    say_yes(house)
    assert [one.parts[0][:11] for one in paper.posted] == ["This arm le", "In 40 hours"]


def test_a_fact_that_is_turned_down_stops_the_text(house: House, paper: TakesWords) -> None:
    started = write(house)
    (claim_id,) = house.env.evidence._claims
    asyncio.run(house.env.evidence.reject_claims(WS, PROG, [claim_id]))
    house.tick(minutes=1)
    held = cycle_of(house, started)
    assert held["state"] == "held" and "turned this down" in held["timeline"][-1]["summary"]
    assert "and the text is checked again" in held["timeline"][-1]["summary"]
    assert paper.posted == []


def test_a_fact_that_falls_before_its_time_of_day_keeps_the_text_from_going_out(house: House, paper: TakesWords) -> None:
    body = {"about": "Robots that weld", "places": [{"place_id": "paper", "at": "18:00", "time_zone": "UTC"}]}
    started = ask(house, "POST", "/texts", status=202, json=body)
    say_yes(house)
    (claim_id,) = house.env.evidence._claims
    asyncio.run(house.env.evidence.reject_claims(WS, PROG, [claim_id]))
    for _ in range(4):
        house.tick(hours=3)
    assert paper.posted == [] and cycle_of(house, started)["state"] == "held"


def test_a_no_ends_it_and_a_stop_leaves_nothing_there(house: House, paper: TakesWords) -> None:
    started = write(house)
    house.answer(house.home()["needs_you"][0]["approval_id"], "reject")
    assert cycle_of(house, started)["state"] == "rejected"
    house.env.pipeline.answers = [{"state": "running"}]
    going_on = write(house)
    (now,) = house.home()["now"]
    assert now["is_text"] and house.home()["says"].startswith("Nothing is being made. 1 text is being written or posted.")
    stopped = ask(house, "POST", "/stop-everything", json={"reason": "Enough"})
    assert stopped["failures"] == [] and cycle_of(house, going_on)["state"] == "stopped"
    assert paper.posted == []


def test_what_an_agent_orders_waits_for_a_person_too(house: House, paper: TakesWords) -> None:
    write(house, headers=AGENT, to=("own-page",))
    asked = request_of(house)
    body = {"action": "approve", "reason": "Fine", "subject_sha256": asked["subject_sha256"]}
    advice = ask(house, "POST", f"/approvals/{asked['approval_id']}/decision", headers=AGENT, json=body)
    assert advice["status"] == "pending" and advice["approver_kind"] == "person"


def test_what_was_allowed_ahead_of_time_covers_checked_texts(house: House, paper: TakesWords) -> None:
    house.env.pipeline.answers = [{"state": "running"}]
    started = write(house)
    until = house.env.clock.now.replace(day=30).isoformat()
    allowed = {"gate": "publish", "uses": 1, "until": until, "places": ["paper"]}
    given = house.by_token.post(f"/v1/base/goals/{started['goal']['goal_id']}/permissions", json=allowed)
    assert given.status_code in (200, 201), given.text

    async def written() -> None:
        ((job_id, run),) = [(job, run) for job, run in house.env.pipeline._creative_runs.items() if run.state == "running"]
        await house.env.pipeline.finish(job_id, "plan", house.env.pipeline.orders[-1][1])

    asyncio.run(written())
    for _ in range(4):
        house.tick(seconds=5)
    assert len(paper.posted) == 1
    assert "allowed this ahead of time" in str(cycle_of(house, started)["timeline"]) or cycle_of(house, started)["state"] == "completed"


def test_on_the_owners_own_page_the_goals_mode_decides(house: House) -> None:
    async def goal() -> str:
        return await house.env.goal("autonomous", ("own-page",), text={"posts": 1}, max_cycles=1)

    goal_id = asyncio.run(goal())
    cycle = asyncio.run(house.env.orch.start_cycle(goal_id, Actor("owner")))
    asyncio.run(house.env.orch.run_until_blocked(cycle.cycle_id))
    for _ in range(3):
        house.tick(seconds=5)
    assert ask(house, "GET", f"/cycles/{cycle.cycle_id}")["state"] == "completed"
    (request,) = [one for one in asyncio.run(house.env.store.list_approvals(cycle_id=cycle.cycle_id)) if one.gate == "publish"]
    assert request.decided_by == "checks"
    assert request.reason == (
        "Each line passed the check against the facts it rests on, or a person answers for it. Its 2 lines rest on one checked fact."
    )


def test_a_series_writes_one_each_time(house: House) -> None:
    started = write(house, every="1d", at="09:00", time_zone="Europe/Berlin", posts=3)
    assert started["cycle"] is None and started["goal"]["spec"]["max_cycles"] is None
    assert started["goal"]["spec"]["text"]["posts"] == 3


def test_an_idea_becomes_a_text(house: House) -> None:
    idea = ask(house, "POST", "/ideas", status=201, json={"text": "Robots that weld"})
    made = ask(house, "POST", f"/ideas/{idea['idea_id']}/make", status=202, json={"as_text": True, "posts": 3, "post_to": "paper"})
    assert made["idea"]["state"] == "used" and made["goal"]["spec"]["text"]["posts"] == 3


@pytest.mark.parametrize(
    ("given", "says"),
    [
        ({"about": " "}, "Say in a few words what the text should be about."),
        ({"about": "x" * 161}, "Say it in 160 letters at most."),
        ({"posts": 11}, "A text can have 1 to 10 posts."),
        ({"characters": 50}, "A post can have 100 to 5,000 characters."),
        ({"places": [{"place_id": "nowhere"}]}, "There is no such place to post to here."),
        ({"places": [{"place_id": "films"}]}, "Films takes videos only, so words alone cannot go there."),
        ({"places": [{"place_id": "paper"}, {"place_id": "paper"}]}, "Name each place once."),
    ],
)
def test_what_cannot_be_written_is_said_at_once_and_nothing_begins(house: House, given: Any, says: str) -> None:
    said = ask(house, "POST", "/texts", status=422, json={"about": "Robots that weld", **given})
    assert says in str(said["detail"])
    assert house.home()["now"] == [] and house.env.pipeline.orders == []


@pytest.mark.parametrize(
    ("given", "says"),
    [
        ({"video_intent": None}, "also needs a video intent"),
        ({"video": {}}, "either a video or a text"),
        ({"max_cycle_spend_micros": 5, "creative_budget_id": WS}, "A text costs nothing"),
    ],
)
def test_a_goal_with_a_text_is_whole(house: House, given: Any, says: str) -> None:
    spec = {
        "workspace_id": WS, "content_program_id": PROG, "niche": "Robots that weld", "mode": "draft",
        "video_intent": intent().model_dump(mode="json"), "text": {}, **given,
    }
    assert says in str(ask(house, "POST", "/goals", status=422, json=spec)["detail"])


def test_a_line_must_not_be_too_long_for_its_post(house: House) -> None:
    """What the studio's own check would miss is still found where the place looks at it."""
    long = Line(line_id="line-1", shot_id="shot-1", text="The arm welds. " * 25, claim_ids=house.env.pipeline.lines[0].claim_ids)
    house.env.pipeline.lines = (long,)
    held = cycle_of(house, write(house))
    assert held["state"] == "held" and "Paper allows 300" in held["timeline"][-1]["summary"]


# --- Nothing twice, and nothing by half


def series(house: House, *lines: tuple[str, str], mode: str = "autonomous") -> list[Any]:
    """The cycles of one goal, one after the other. Each finds one more claim, and its writer tells all that are new."""
    goal_id = asyncio.run(house.env.goal(mode, ("own-page",), text={"posts": 1}))
    ended = []
    for claim_text, line in lines:
        if claim_text:
            claim_id = house.env.evidence.add(WS, PROG, claim_text, supporting=1, proof=proof())
            house.env.pipeline.stable_claims.add(claim_id)
            house.env.pipeline.lines = (Line(line_id="line-1", shot_id="shot-1", text=line, claim_ids=(claim_id,)),)
        cycle = asyncio.run(house.env.again())
        for _ in range(3):
            house.tick(seconds=5)
        ended.append(ask(house, "GET", f"/cycles/{cycle.cycle_id}"))
    assert goal_id
    return ended


def test_a_series_tells_nothing_twice_and_ends_quietly_when_nothing_is_new(house: House) -> None:
    first, second, third = series(house, ("", ""), ("", ""), ("The plant has nine arms.", "The plant has nine arms."))
    assert first["state"] == "completed"
    assert (second["state"], second["timeline"][-1]["summary"]) == (
        "ended_empty",
        "Everything that research found was told in an earlier text of this goal, so there is nothing new to write.",
    )
    assert "production_id" not in second["outputs"]
    assert third["state"] == "completed"
    video = asyncio.run(house.env.videos.get(third["outputs"]["production_id"]))
    assert video.text is not None and len(video.text.leave_out) == 1


def test_the_same_words_are_not_asked_about_again(house: House, paper: TakesWords) -> None:
    write(house)
    say_yes(house)
    again = cycle_of(house, write(house))
    assert again["state"] == "ended_empty" and house.home()["needs_you"] == [] and len(paper.posted) == 1
    assert again["timeline"][-1]["summary"] == "These very words are on Paper already, so nothing is posted."
    more = cycle_of(house, write(house, to=("paper", "board")))
    assert more["state"] == "held" and "These words are on Paper already" in more["timeline"][-1]["summary"]


def test_a_text_that_was_changed_back_after_it_was_taken_down_is_not_asked_about(house: House, paper: TakesWords) -> None:
    started = write(house)
    production_id = cycle_of(house, started)["outputs"]["production_id"]

    def change(text: str) -> None:
        video = ask(house, "GET", f"/videos/{production_id}")
        line = {"kind": "set_line", "line_id": "line-1", "text": text}
        body = {"expected_revision": video["revision"], "changes": [line]}
        ask(house, "POST", f"/videos/{production_id}/changes", status=202, json=body)

    def out_and_down() -> None:
        paper.now_look(LIVE)
        say_yes(house)
        paper.now_look(NOT_THERE)
        ask(house, "POST", f"/posts/{ask(house, 'GET', '/posts')[0]['post_id']}/take-down")
        house.tick(minutes=1)

    out_and_down()
    change("In 40 hours this arm learned to weld.")
    out_and_down()
    change(FIRST)
    assert house.home()["needs_you"] == [] and len(paper.posted) == 2


def test_a_place_that_takes_less_is_refused_at_once(tmp_path: Path) -> None:
    house = House(tmp_path, {"own-page": OwnPaper(), "tiny": TakesWords(place_id="tiny", name="Tiny", most=60)})
    cycle_id = write(house, to=())["cycle"]["cycle_id"]
    said = ask(house, "POST", f"/cycles/{cycle_id}/post", status=422, json={"place_id": "tiny"})
    assert "Tiny allows 60" in said["detail"] and house.home()["needs_you"] == []
    said = write(house, to=("tiny",), posts=4, status=422)
    assert said["detail"].startswith("4 posts do not fit there: each could have 46 characters, and 100 are needed.")


def test_an_agents_name_and_what_was_withdrawn_are_told_rightly(house: House) -> None:
    started = write(house)
    first = request_of(house)
    video = ask(house, "GET", f"/videos/{cycle_of(house, started)['outputs']['production_id']}")
    line = {"kind": "set_line", "line_id": "line-1", "text": "In 40 hours this arm learned to weld."}
    body = {"expected_revision": video["revision"], "changes": [line]}
    named = {**OWNER, "X-Salience-Agent": "videobot"}
    changed = ask(house, "POST", f"/videos/{video['production_id']}/changes", status=202, headers=named, json=body)
    says = [one["summary"] for one in changed["cycle"]["timeline"]]
    assert "An agent (videobot) changed the text, so it is checked again." in says
    assert ask(house, "GET", f"/approvals/{first['approval_id']}")["reason"] == "The text was changed."


def test_what_still_goes_on_of_a_stopped_text_is_not_called_a_video(house: House) -> None:
    house.env.pipeline.answers, house.env.pipeline.slow_cancel = [{"state": "running"}], True
    write(house)
    stopped = ask(house, "POST", "/stop-everything", json={"reason": "Enough"})
    assert [(one["what"], one["says"]) for one in stopped["work"]] == [(
        "“Robots that weld”: writing the text",
        "“Robots that weld”: Writing the text; asked to stop just now. It has not said yet that it stopped.",
    )]


@pytest.mark.parametrize(("with_a_video", "says"), [(False, "2 texts were"), (True, "3 videos or texts were")])
def test_texts_that_are_ordered_faster_than_they_are_stopped_are_called_so(
    house: House, with_a_video: bool, says: str
) -> None:
    write(house)
    stop_all, texts = house.env.panic.stop_all, asyncio.run(house.env.store.see_cycles(1))[0].goal.spec
    if with_a_video:
        house.start(ask_first=True)
    orders = [texts, texts]
    if with_a_video:
        orders.append(asyncio.run(house.env.store.see_cycles(1))[0].goal.spec)

    async def and_always_more(*args: Any) -> Any:
        done = await stop_all(*args)
        for order in orders:
            await house.env.store.create_goal(order)
        return done

    house.env.panic.stop_all = and_always_more  # type: ignore[method-assign]
    stopped = ask(house, "POST", "/stop-everything", json={"reason": "Enough"})
    assert stopped["failures"] == [
        f"{says} ordered while everything was being stopped, and still go on. Stop everything once more."
    ]


@pytest.mark.parametrize("held", [False, True])
def test_a_text_that_cannot_be_ended_with_its_goal_is_not_called_a_video(
    house: House, held: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if held:
        house.env.pipeline.answers = [{"state": "failed"}] * 9
    started = write(house)
    assert cycle_of(house, started)["state"] == ("held" if held else "waiting")

    async def breaks(*_: Any, **__: Any) -> Any:
        raise RuntimeError("secret words of the system")

    monkeypatch.setattr(house.env.orch, "end" if held else "run_until_blocked", breaks)
    stopped = ask(house, "POST", f"/goals/{started['goal']['goal_id']}/stop")
    assert stopped["failures"] == [
        "One of its texts could not be ended: there was an error inside this system. Stop the goal again to try once more."
        if held
        else "One of its texts could not be ended yet. That is tried again by itself."
    ]
