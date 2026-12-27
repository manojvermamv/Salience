"""Timetables, what is allowed ahead of time, the record and the stop, through the API and the command line."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Coroutine
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from salience.api.app import create_app
from salience.base.contracts import GoalSpec
from salience.base_cli import add_base_parser, run_base_command
from salience.sdk.base import BaseApiError, BaseClient
from salience.shared.clock import utcnow
from support.places import ScriptedPlace
from support.posting_pipeline import OwnPaper, PostingEnv
from support.steady import FEED_DOWN, Env
from support.studio_productions import intent
from support.video_pipeline import BUDGET, PROG, WS

OWNER = {"Authorization": "Bearer t"}


class Here:
    """The API over the base in memory, its client, and the command line over that client."""

    def __init__(self, env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        self.env = env
        app = create_app(control_token="t", control_plane=env.pipeline, base_runtime=env.runtime)
        self.http = TestClient(app, headers=OWNER, base_url="http://127.0.0.1")

        def forward(method: str, url: str, **kwargs: Any) -> httpx.Response:
            kwargs.pop("timeout")
            return self.http.request(method, url, **kwargs)

        monkeypatch.setattr("salience.sdk.base.httpx.request", forward)
        self.client = BaseClient("http://127.0.0.1", "t")

    def do(self, *argv: str) -> Any:
        parser = argparse.ArgumentParser(prog="base")
        add_base_parser(parser)
        return run_base_command(parser.parse_args(list(argv)), self.client)

    def goal(self, *more: str) -> str:
        made = self.do("goal", "create", "--workspace-id", WS, "--program-id", PROG, "--niche", "n", *more)
        return str(made["goal_id"])

    def later(self, rounds: int = 1, **time: float) -> None:
        async def one() -> None:
            await self.env.runtime.starts.start_due(self.env.clock())
            await self.env.orch.tick()

        for _ in range(rounds):
            self.env.clock.forward(**time)
            run(one())


def run(work: Coroutine[Any, Any, Any]) -> Any:
    return asyncio.run(work)


@pytest.fixture
def here(monkeypatch: pytest.MonkeyPatch) -> Here:
    return Here(Env(), monkeypatch)


def test_a_goal_is_put_on_a_timetable_paused_and_let_go_on(here: Here) -> None:
    goal_id = here.goal()
    made = here.do("goal", "every", goal_id, "1h", "--month-limit-micros", "5000000")
    assert (made["spec"]["every"], made["spec"]["month_limit_micros"]) == ("1h", 5_000_000)
    here.later()
    here.later(3, hours=1, seconds=1)
    shown = here.do("goal", "show", goal_id)
    assert len(here.do("goal", "cycles", goal_id)) == 3
    assert [one["result"] for one in shown["last_starts"]] == ["result", "result", "unfinished"]
    assert datetime.fromisoformat(shown["next_start_at"]) > here.env.clock()
    assert here.do("goal", "pause", goal_id)["timetable_paused_reason"] == "The owner paused it."
    here.later(3, hours=1, seconds=1)
    assert len(here.do("goal", "cycles", goal_id)) == 3
    assert here.do("goal", "unpause", goal_id)["timetable_paused_reason"] is None
    here.later()
    here.later(hours=1, seconds=1)
    assert len(here.do("goal", "cycles", goal_id)) == 4
    assert here.do("goal", "every", goal_id, "never")["spec"]["every"] is None


def test_only_what_is_given_changes_and_the_answer_shows_the_limit_that_stands(here: Here) -> None:
    goal_id = here.goal("--every", "1d", "--at", "09:00", "--time-zone", "Europe/Berlin", "--month-limit-micros", "5000000")
    made = here.do("goal", "every", goal_id, "1h")
    spec = made["spec"]
    assert (spec["every"], spec["at"], spec["month_limit_micros"]) == ("1h", None, 5_000_000)
    assert "$5.00" in made["timetable"]
    assert here.do("goal", "every", goal_id, "never")["spec"]["month_limit_micros"] == 5_000_000
    made = here.do("goal", "every", goal_id, "2h", "--no-month-limit")
    assert made["spec"]["month_limit_micros"] is None and "no limit" in made["timetable"].lower()


@pytest.mark.parametrize("days", ["nan", "1e12", "0", "-1", "inf"])
def test_a_number_of_days_that_makes_no_sense_is_refused_plainly(here: Here, days: str, capsys: Any) -> None:
    with pytest.raises(SystemExit):
        here.do("allow", here.goal(), "create", "--most-micros", "5", "--times", "1", f"--days={days}")
    assert "90 days at most" in capsys.readouterr().err


def test_a_goal_can_be_made_with_its_timetable(here: Here) -> None:
    goal_id = here.goal("--every", "1d", "--at", "09:00", "--time-zone", "Europe/Berlin")
    spec = here.client.get_goal(goal_id).spec
    assert (spec["every"], spec["at"], spec["time_zone"]) == ("1d", "09:00", "Europe/Berlin")


@pytest.mark.parametrize("wrong", [["5m"], ["1h", "--at", "09:00", "--time-zone", "UTC"], ["1d", "--at", "09:00", "--time-zone", "Mars/Base"]])
def test_a_wrong_timetable_is_refused_with_a_sentence(here: Here, wrong: list[str], capsys: Any) -> None:
    with pytest.raises(SystemExit):
        here.do("goal", "every", here.goal(), *wrong)
    assert "422: " in capsys.readouterr().err
    with pytest.raises(BaseApiError, match="has no timetable"):
        here.client.pause_timetable(here.goal())


def test_a_held_cycle_says_why_when_it_is_tried_again_and_what_the_owner_can_do(here: Here) -> None:
    here.env.pipeline.research = [FEED_DOWN] * 4
    cycle = here.client.start_cycle(here.goal())
    assert (cycle.state, cycle.hold_cause) == ("held", "passing") and cycle.retry_at and cycle.answers == []
    status = here.do("status", "--workspace-id", WS)
    assert status["held_by_cause"] == {"passing": 1}
    assert status["working"][0]["sentence"].endswith("It is tried again by itself in 1 minute.")
    for minutes in (1, 10, 60):
        here.later(minutes=minutes, seconds=1)
    shown = here.do("cycle", "show", cycle.cycle_id)
    assert (shown["hold_cause"], shown["retry_at"]) == ("needs_owner", None)
    assert shown["answers"] == [
        f"content base cycle resume {cycle.cycle_id}", f"content base cycle end {cycle.cycle_id}",
    ]


def test_the_record_is_checked_and_compared_with_what_was_noted(here: Here) -> None:
    with pytest.raises(BaseApiError, match="has no goals"):  # as with an id that was mistyped
        here.client.check_record(WS)
    asyncio.run(here.env.runtime.store.create_goal(GoalSpec(workspace_id=WS, content_program_id=PROG, niche="n")))
    empty = here.do("record", "check", "--workspace-id", WS)
    assert (empty["fits"], empty["newest"]) == (True, None) and "Nothing is in the record yet." == empty["says"]
    here.goal()
    good = here.do("record", "check", "--workspace-id", WS)
    assert good["fits"] and good["newest"]["seq"] == 1 and good["says"] == "The record fits together, up to entry 1."
    noted = ["--seq", "1", "--sha256", good["newest"]["sha256"]]
    assert here.do("record", "check", "--workspace-id", WS, *noted)["fits"]
    record = here.env.runtime.record
    from dataclasses import replace

    record._chains[WS][0] = replace(record._chains[WS][0], who="checks")
    bad = here.do("record", "check", "--workspace-id", WS)
    assert not bad["fits"] and bad["says"] == "Entry 1 was changed after it was written."


def test_only_the_owner_allows_and_changes(here: Here) -> None:
    goal_id = here.goal()
    token = here.client.add_reviewer("robin").token
    reviewer = {"Authorization": f"Bearer {token}"}
    for path, body in (
        ("timetable", {"every": "1h"}), ("timetable/pause", None), ("timetable/unpause", None),
        ("permissions", {"gate": "create", "most_micros": 1, "uses": 1, "until": "2027-01-01T00:00:00Z"}),
    ):
        assert here.http.post(f"/v1/base/goals/{goal_id}/{path}", json=body, headers=reviewer).status_code == 403
    assert here.http.get(f"/v1/base/goals/{goal_id}/permissions", headers=reviewer).status_code == 200


# --- Allowing ahead of time


@pytest.fixture
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Here:
    env = PostingEnv(
        tmp_path, {"own-page": OwnPaper(), "paper": ScriptedPlace()}, goal_budgets={BUDGET: 50_000_000}
    )
    env.clock.now = utcnow()  # the command line counts the days from now
    env.pipeline.shot_micros = 100_000
    return Here(env, monkeypatch)


def paid_goal(here: Here, *places: str) -> str:
    body = {
        "workspace_id": WS, "content_program_id": PROG, "niche": "Robots that weld", "mode": "autonomous" if places else "draft",
        "video_intent": intent().model_dump(mode="json"), "max_cycle_spend_micros": 1_000_000,
        "creative_budget_id": BUDGET, "places": [{"place_id": place} for place in places],
    }
    return here.client.create_goal(body).goal_id


def test_what_is_allowed_ahead_is_used_shown_and_taken_back(studio: Here) -> None:
    goal_id = paid_goal(studio)
    given = studio.do("allow", goal_id, "create", "--most-micros", "600000", "--times", "3", "--days", "7")
    assert (given["used"], given["uses"], given["stands"]) == (0, 3, True)
    cycle = studio.client.start_cycle(goal_id)
    assert cycle.state == "ended_at_ceiling"
    (shown,) = studio.do("allowed", goal_id)
    assert shown["used"] == 1
    assert studio.do("take-back", shown["permission_id"])["stands"] is False
    studio.env.find_more()
    assert studio.client.start_cycle(goal_id).state == "waiting"
    assert studio.do("record", "check", "--workspace-id", WS)["fits"]


def test_places_and_dates_past_the_limits_are_refused(studio: Here, capsys: Any) -> None:
    goal_id = paid_goal(studio, "paper")
    for wrong, says in (
        (["publish", "--times", "1", "--days", "7", "--place", "own-page"], "does not post to own-page"),
        (["publish", "--times", "1", "--days", "7"], "Name the places"),
        (["create", "--times", "1", "--days", "91", "--most-micros", "5"], "90 days at most"),
        (["create", "--times", "0", "--days", "1", "--most-micros", "5"], "at least once"),
        (["create", "--times", "1", "--days", "1"], "Say the most"),
    ):
        with pytest.raises(SystemExit):
            studio.do("allow", goal_id, *wrong)
        assert says in capsys.readouterr().err
    assert studio.do("allow", goal_id, "publish", "--times", "1", "--days", "7", "--place", "paper")["places"] == ["paper"]


def test_a_stop_lists_each_piece_of_work(studio: Here) -> None:
    studio.env.pipeline.answers = [{}, {"state": "running"}]
    studio.env.pipeline.slow_cancel = True
    goal_id = paid_goal(studio)
    studio.do("allow", goal_id, "create", "--most-micros", "600000", "--times", "1", "--days", "7")
    assert studio.client.start_cycle(goal_id).state == "running"
    stopped = studio.do("stop-all", "--workspace-id", WS, "--reason", "Enough")
    (work,) = stopped["stopped"]["work"]
    assert work["state"] == "asked" and "has not said yet that it stopped" in work["says"]
    assert stopped["status"]["all_quiet"] is False and stopped["status"]["work"] == [work]


@pytest.mark.parametrize(
    ("body", "says"),
    [
        ({"every": "5m"}, "Say how often as a number of hours or days, from 1h to 720h or from 1d to 31d, such as 6h or 1d."),
        ({"every": "1d", "at": "9", "time_zone": "UTC"}, "Give the time of day as hours and minutes, such as 09:00."),
        ({"every": "1h", "at": "09:00", "time_zone": "UTC"}, "A time of day goes only with days, such as every 1d at 09:00."),
        ({"every": "1d", "at": "09:00", "time_zone": "Mars/Base"}, "Give a time zone by its name, such as Europe/Berlin."),
    ],
)
def test_a_wrong_timetable_is_told_in_plain_words_alone(here: Here, body: dict[str, str], says: str, capsys: Any) -> None:
    goal_id = here.goal()
    answer = here.http.post(f"/v1/base/goals/{goal_id}/timetable", json=body)
    assert (answer.status_code, answer.json()["detail"]) == (422, says)
    words = [word for key, value in body.items() for word in (f"--{key.replace('_', '-')}", value)]
    with pytest.raises(SystemExit):  # the same, when it comes with a new goal
        here.goal(*words)
    assert f"422: {says}" in capsys.readouterr().err
