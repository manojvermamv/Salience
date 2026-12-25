"""An agent with a person's token: it can do the work, and it can never pass for the person."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from support.home_page import OWNER, House

AGENT = {**OWNER, "X-Salience-Agent": "scout"}
ONLY_IN_PERSON = "Only the owner in person can do this, and no agent. Ask them to."


@pytest.fixture
def house(tmp_path: Path) -> House:
    return House(tmp_path)


def asked(house: House) -> dict[str, Any]:
    house.start(ask_first=True)
    approval_id = house.home()["needs_you"][0]["approval_id"]
    shown: dict[str, Any] = house.by_token.get(f"/v1/base/approvals/{approval_id}").json()
    return shown


def say(house: House, request: dict[str, Any], action: str, headers: dict[str, str] = AGENT, **more: Any) -> Any:
    body = {"action": action, "reason": "The source says so.", "subject_sha256": request["subject_sha256"], **more}
    return house.browser().post(f"/v1/base/approvals/{request['approval_id']}/decision", json=body, headers=headers)


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_what_an_agent_answers_is_written_down_and_a_person_still_decides(house: House, action: str) -> None:
    request = asked(house)
    answered = say(house, request, action)
    assert answered.status_code == 200, answered.text
    assert answered.json()["status"] == "pending" and answered.json()["decided_by"] is None
    (advice,) = answered.json()["advice"]
    assert (advice["by"], advice["action"], advice["reason"]) == ("ai:scout", action, "The source says so.")
    shown = house.by_token.get(f"/v1/base/approvals/{request['approval_id']}").json()
    assert shown["status"] == "pending" and shown["advice"] == [advice]
    timeline = house.by_token.get(f"/v1/base/cycles/{request['cycle_id']}").json()["timeline"]
    yes = "yes" if action == "approve" else "no"
    assert timeline[-1]["summary"] == f"An agent (scout) advises {yes}. A person still decides."
    house.tick()
    assert house.home()["needs_you"][0]["approval_id"] == request["approval_id"]
    # The person's own answer counts as before, and is written down as theirs.
    decided = say(house, request, "approve", OWNER)
    assert decided.json()["status"] == "approved" and decided.json()["decided_by"] == "owner"


def test_the_last_advice_of_an_agent_counts(house: House) -> None:
    request = asked(house)
    say(house, request, "approve")
    say(house, request, "approve")
    say(house, request, "reject", {**OWNER, "X-Salience-Agent": "other"})
    advice = say(house, request, "reject").json()["advice"]
    assert [(one["by"], one["action"]) for one in advice] == [("ai:other", "reject"), ("ai:scout", "reject")]


def test_advice_that_makes_no_sense_is_refused(house: House) -> None:
    request = asked(house)
    assert say(house, request, "approve", reason=" ").status_code == 422
    assert say(house, request, "approve", subject_sha256="0" * 64).status_code == 409
    say(house, request, "approve", OWNER)
    late = say(house, request, "approve")
    assert late.status_code == 409 and late.json()["detail"] == "This request is already approved."


def test_an_agent_with_a_reviewers_token_is_no_reviewer(house: House) -> None:
    token = house.by_token.post(
        "/v1/base/reviewers", json={"name": "Robin", "may_spend": True, "may_publish": True}
    ).json()["token"]
    robin = {"Authorization": f"Bearer {token}"}
    request = asked(house)
    assert say(house, request, "approve", {**robin, "X-Salience-Agent": "scout"}).json()["status"] == "pending"
    # And the header gives no right that the token does not have.
    refused = house.browser().post(
        "/v1/base/videos", json={"about": "Bees"}, headers={**robin, "X-Salience-Agent": "scout"}
    )
    assert refused.status_code == 403
    assert say(house, request, "approve", robin).json()["decided_by"] == "reviewer:Robin"


def test_an_agent_starts_changes_and_stops_under_its_own_name(house: House) -> None:
    browser = house.browser()
    browser.headers.update(AGENT)
    started = browser.post("/v1/base/videos", json={"about": "Bees"}).json()
    cycle, production_id = started["cycle"], started["cycle"]["outputs"]["production_id"]
    assert cycle["timeline"][0]["summary"] == "An agent (scout) started it."
    video = browser.get(f"/v1/base/videos/{production_id}").json()
    change = {"kind": "redo_shot", "shot_id": "shot-1", "note": "closer"}
    body = {"expected_revision": video["revision"], "changes": [change]}
    changed = browser.post(f"/v1/base/videos/{production_id}/changes", json=body)
    assert changed.status_code == 202, changed.text
    assert changed.json()["video"]["changes"][-1]["changed_by"] == "ai:scout"
    told = [line["summary"] for line in changed.json()["cycle"]["timeline"]]
    assert "An agent (scout) changed the video, so it is planned again." in told
    waiting = browser.post("/v1/base/videos", json={"about": "Bees", "ask_first": True}).json()["cycle"]
    ended = browser.post(f"/v1/base/cycles/{waiting['cycle_id']}/end").json()
    assert ended["timeline"][-1]["summary"] == "An agent (scout) ended it."


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "accept_video", "file_sha256": "0" * 64, "reason": "Fine"},
        {"kind": "confirm_words", "line_id": "line-1", "text": "x"},
        {"kind": "confirm_characters", "file_sha256": "0" * 64},
        {"kind": "choose_take", "take_id": "00000000-0000-4000-8000-000000000001"},
        {"kind": "settle_unknown", "take_id": "00000000-0000-4000-8000-000000000001", "charged_micros": 0},
    ],
)
def test_an_agent_takes_nothing_on_itself_in_a_persons_place(house: House, change: dict[str, Any]) -> None:
    production_id = house.start()["cycle"]["outputs"]["production_id"]
    body = {"expected_revision": 1, "changes": [change]}
    refused = house.browser().post(f"/v1/base/videos/{production_id}/changes", json=body, headers=AGENT)
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Only a person can answer for that, and no agent. Ask the owner to."


def test_an_agent_cannot_change_who_is_asked(house: House) -> None:
    goal_id = house.start(every="1d", ask_first=True)["goal"]["goal_id"]
    nobody = "00000000-0000-4000-8000-000000000001"
    allow = {"gate": "publish", "uses": 1, "until": "2027-01-01T00:00:00+00:00"}
    for path, body in (
        (f"/goals/{goal_id}/mode", {"mode": "autonomous"}),
        (f"/goals/{goal_id}/permissions", allow),
        ("/reviewers", {"name": "me", "may_spend": True}),
        ("/reviewers/remove", {"name": "Robin"}),
        (f"/posts/{nobody}/settle", {"there": False, "asked_about": "2026-12-24T09:00:00+00:00"}),
    ):
        refused = house.browser().post(f"/v1/base{path}", json=body, headers=AGENT)
        assert (refused.status_code, refused.json()["detail"]) == (403, ONLY_IN_PERSON), path


@pytest.mark.parametrize("name", ["", " ", "x" * 41, "a\tb", "<b>", "owner\u00e9"])
def test_an_agent_has_a_plain_name(house: House, name: str) -> None:
    refused = house.browser().get("/v1/base/home", headers={**OWNER, "X-Salience-Agent": name.encode("latin-1")})  # type: ignore[dict-item]
    assert refused.status_code == 400


# --- What the owner stopped, paused or limited stays so


def agent_does(house: House, path: str, body: Any = None) -> Any:
    return house.browser().post(f"/v1/base{path}", json=body, headers=AGENT)


def a_series(house: House, **limits: Any) -> str:
    goal_id = str(house.start(every="1d")["goal"]["goal_id"])
    if limits:
        assert house.by_token.post(f"/v1/base/goals/{goal_id}/timetable", json={"every": "1d", **limits}).status_code == 200
    return goal_id


def goal_of(house: House, goal_id: str) -> dict[str, Any]:
    shown: dict[str, Any] = house.by_token.get(f"/v1/base/goals/{goal_id}").json()
    return shown


def test_only_the_owner_starts_again_what_was_stopped(house: House) -> None:
    goal_id = a_series(house)
    house.by_token.post(f"/v1/base/goals/{goal_id}/stop")
    refused = agent_does(house, f"/goals/{goal_id}/start")
    assert (refused.status_code, refused.json()["detail"]) == (
        403, "It was stopped, and only the owner in person starts it again. Ask them to."
    )
    assert goal_of(house, goal_id)["stopped"] is True
    assert house.by_token.post(f"/v1/base/goals/{goal_id}/start").json()["stopped"] is False


@pytest.mark.parametrize("wish", [None, 5_000_001, 50_000_000])
def test_an_agent_neither_lifts_nor_raises_the_months_limit(house: House, wish: int | None) -> None:
    goal_id = a_series(house, month_limit_micros=5_000_000)
    refused = agent_does(house, f"/goals/{goal_id}/timetable", {"month_limit_micros": wish})
    assert (refused.status_code, refused.json()["detail"]) == (
        403, "Only the owner in person raises or removes a limit for money. Ask them to."
    )
    assert goal_of(house, goal_id)["spec"]["month_limit_micros"] == 5_000_000
    assert agent_does(house, f"/goals/{goal_id}/timetable", {"month_limit_micros": 1_000_000}).status_code == 200
    # Another time changes nothing about the limit, and the owner may raise it.
    assert agent_does(house, f"/goals/{goal_id}/timetable", {"every": "2d"}).status_code == 200
    assert goal_of(house, goal_id)["spec"]["month_limit_micros"] == 1_000_000
    raised = house.by_token.post(f"/v1/base/goals/{goal_id}/timetable", json={"month_limit_micros": wish})
    assert raised.status_code == 200


def test_an_agent_may_set_a_limit_where_there_was_none(house: House) -> None:
    goal_id = a_series(house)
    assert agent_does(house, f"/goals/{goal_id}/timetable", {"month_limit_micros": 1}).status_code == 200


@pytest.mark.parametrize("wish", [{"month_limit_micros": 5_000_000}, {}])
def test_an_agent_starts_nothing_by_hand_past_a_timetable_or_a_months_limit(house: House, wish: dict[str, Any]) -> None:
    goal_id = a_series(house, **wish)
    house.by_token.post(f"/v1/base/goals/{goal_id}/timetable/pause")
    refused = agent_does(house, f"/goals/{goal_id}/cycles")
    assert (refused.status_code, refused.json()["detail"]) == (403, ONLY_IN_PERSON)
    assert house.by_token.post(f"/v1/base/goals/{goal_id}/cycles").status_code == 202


def test_what_the_owner_paused_stays_paused_whatever_an_agent_does(house: House) -> None:
    goal_id = a_series(house)
    house.by_token.post(f"/v1/base/goals/{goal_id}/timetable/pause")
    says = "The owner paused it, and only they in person let it go on. Ask them to."
    for path, body in (("unpause", None), ("", {"every": "1h"}), ("", {"every": None})):
        refused = agent_does(house, f"/goals/{goal_id}/timetable{f'/{path}' if path else ''}", body)
        assert (refused.status_code, refused.json()["detail"]) == (403, says)
    # Pausing it once more does not make the pause the agent's own.
    assert agent_does(house, f"/goals/{goal_id}/timetable/pause").status_code == 200
    assert goal_of(house, goal_id)["timetable_paused_reason"] == "The owner paused it."
    assert agent_does(house, f"/goals/{goal_id}/timetable/unpause").status_code == 403


def test_an_agent_undoes_its_own_pause(house: House) -> None:
    goal_id = a_series(house)
    assert agent_does(house, f"/goals/{goal_id}/timetable/pause").status_code == 200
    assert goal_of(house, goal_id)["timetable_paused_reason"] == "An agent (scout) paused it."
    assert not house.home()["needs_you"] and house.home()["planned"][0]["is_paused"]
    assert agent_does(house, f"/goals/{goal_id}/timetable/unpause").status_code == 200
    assert goal_of(house, goal_id)["timetable_paused_reason"] is None


# --- Everything is written down under the name of who did it


def entries(house: House) -> list[tuple[str, str, str]]:
    import asyncio

    from support.video_pipeline import WS

    assert house.env.runtime.record is not None
    found = asyncio.run(house.env.runtime.record.entries(WS))
    return [(one.kind, one.who, one.says) for one in found]


@pytest.mark.parametrize("headers, who, called", [(AGENT, "ai:scout", "An agent (scout)"), (OWNER, "owner", "The owner")])
def test_the_record_and_the_timeline_name_who_did_it(
    house: House, headers: dict[str, str], who: str, called: str
) -> None:
    def does(path: str, body: Any = None) -> Any:
        done = house.browser().post(f"/v1/base{path}", json=body, headers=headers)
        assert done.status_code < 300, done.text
        return done.json()

    goal_id = a_series(house)
    before = len(entries(house))
    does(f"/goals/{goal_id}/timetable", {"every": "2d"})
    does(f"/goals/{goal_id}/timetable/pause")
    does(f"/goals/{goal_id}/timetable/unpause")
    until = "2026-12-30T00:00:00+00:00"
    allowed = house.by_token.post(
        f"/v1/base/goals/{goal_id}/permissions", json={"gate": "create", "most_micros": 1, "uses": 1, "until": until}
    ).json()
    does(f"/permissions/{allowed['permission_id']}/take-back")
    told = entries(house)[before:]
    assert told[0] == ("timetable", who, "The timetable was changed. One starts every 2 days. It has no limit for a month.")
    assert told[1:3] == [("timetable", who, "The timetable was paused."), ("timetable", who, "The timetable goes on.")]
    assert [one[:2] for one in told[3:]] == [("permission", "owner"), ("permission", who)]

    house.env.pipeline.answers = [{}, {"state": "failed", "denial_reason": "The disk is full."}]
    held = house.start()["cycle"]
    assert held["state"] == "held"
    resumed = does(f"/cycles/{held['cycle_id']}/resume")
    assert f"{called} let it go on." in [line["summary"] for line in resumed["timeline"]]
    assert ("resume", who, f"{called} let it go on.") in entries(house)


def test_starting_a_stopped_goal_again_is_written_down(house: House) -> None:
    goal_id = a_series(house)
    house.by_token.post(f"/v1/base/goals/{goal_id}/stop")
    house.by_token.post(f"/v1/base/goals/{goal_id}/start")
    assert entries(house)[-1] == ("start", "owner", "The goal was started again.")


def test_a_series_that_an_agent_ordered_says_so(house: House) -> None:
    agent_does(house, "/videos", {"about": "Bees", "every": "1d"})
    assert entries(house)[-1] == ("start", "ai:scout", "“Bees” was ordered. One starts every day. It has no limit for a month.")


def test_a_dropped_change_names_who_wanted_it(house: House) -> None:
    import asyncio

    from salience.base.payloads import PendingChange

    def dropped(by: str) -> str:
        change = PendingChange(expected_revision=1, changes=[], changed_by=by, approval_id=None, state_before="held")
        (event,) = asyncio.run(house.env.orch._drop_change({"change": change}, "x"))
        return event.summary

    assert dropped("ai:scout") == "The last change to the video, by an agent (scout), was not carried out."
    assert dropped("owner") == "The owner's last change to the video was not carried out."
