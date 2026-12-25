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
    assert cycle["timeline"][0]["summary"] == "An agent (scout) started a new cycle."
    video = browser.get(f"/v1/base/videos/{production_id}").json()
    change = {"kind": "redo_shot", "shot_id": "shot-1", "note": "closer"}
    body = {"expected_revision": video["revision"], "changes": [change]}
    changed = browser.post(f"/v1/base/videos/{production_id}/changes", json=body)
    assert changed.status_code == 202, changed.text
    assert changed.json()["video"]["changes"][-1]["changed_by"] == "ai:scout"
    told = [line["summary"] for line in changed.json()["cycle"]["timeline"]]
    assert "An agent changed the video, so it is planned again." in told
    waiting = browser.post("/v1/base/videos", json={"about": "Bees", "ask_first": True}).json()["cycle"]
    ended = browser.post(f"/v1/base/cycles/{waiting['cycle_id']}/end").json()
    assert ended["timeline"][-1]["summary"] == "An agent (scout) ended this cycle."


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
