"""The command line for whoever starts: open the page, make a video from a few words, see and stop everything."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from salience import cli
from support.home_page import FROM_THE_PAGE, HERE, TOKEN, House


@pytest.fixture
def house(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> House:
    house = House(tmp_path)

    def forward(method: str, url: str, **kwargs: Any) -> Any:
        kwargs.pop("timeout")
        return house.browser().request(method, url, **kwargs)

    monkeypatch.setattr("salience.sdk.base.httpx.request", forward)
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    monkeypatch.setenv("SALIENCE_CONTROL_URL", HERE)
    return house


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    addresses: list[str] = []
    monkeypatch.setattr("webbrowser.open", lambda address: addresses.append(address) or True)
    return addresses


def run(capsys: pytest.CaptureFixture[str], *words: str) -> Any:
    cli.main(["base", *words])
    said = capsys.readouterr()
    assert TOKEN not in said.out + said.err
    return json.loads(said.out)


def fails(capsys: pytest.CaptureFixture[str], *words: str) -> str:
    with pytest.raises(SystemExit) as ended:
        cli.main(["base", *words])
    assert ended.value.code == 2
    said = capsys.readouterr()
    assert TOKEN not in said.out + said.err
    return said.err


def test_open_opens_the_page_with_a_code_that_works(
    house: House, opened: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    said = run(capsys, "open")
    (address,) = opened
    # After a #, which a browser sends to nobody and no server writes into a log.
    where, _, code = address.partition("#code=")
    assert where == f"{HERE}/" and code and TOKEN not in address
    assert said == {"opened": f"{HERE}/", "says": "The page is open in your browser. It stays signed in there for 30 days."}
    assert code not in json.dumps(said)
    assert house.browser().post("/v1/base/session", json={"code": code}, headers=FROM_THE_PAGE).status_code == 204


def test_open_gives_the_address_where_there_is_no_browser(
    house: House, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("webbrowser.open", lambda address: False)
    said = run(capsys, "open")
    assert said["address"].startswith(f"{HERE}/#code=")
    assert said["says"] == "No browser could be opened. Open this address within a minute; it works once."


def test_open_is_only_for_this_computer(
    house: House, opened: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SALIENCE_CONTROL_URL", "https://salience.example")
    assert "The page opens only on the computer on which the API runs" in fails(capsys, "open")
    assert opened == []


def test_a_few_words_make_a_video(house: House, capsys: pytest.CaptureFixture[str]) -> None:
    made = run(capsys, "make", "Robots that weld", "--seconds", "45")
    assert made["goal"]["spec"]["video_intent"]["duration_seconds"] == 45
    assert made["cycle"]["state"] == "ended_at_ceiling"
    asked = run(capsys, "make", "Robots that weld", "--ask-first", "--post-to", "own-page")
    assert asked["cycle"]["state"] == "waiting" and asked["goal"]["spec"]["mode"] == "approval"
    regular = run(capsys, "make", "Bees", "--every", "1d", "--at", "09:00", "--time-zone", "Europe/Berlin")
    assert regular["cycle"] is None and "every day at 09:00" in regular["goal"]["timetable"]
    assert "Say in a few words what the video should be about." in fails(capsys, "make", " ")


def test_status_and_stop_all_need_no_id(house: House, capsys: pytest.CaptureFixture[str]) -> None:
    run(capsys, "make", "Robots that weld", "--ask-first")
    status = run(capsys, "status")
    assert status["says"] == "1 thing needs you. Nothing is being made." and len(status["needs_you"]) == 1
    stopped = run(capsys, "stop-all")
    assert (stopped["goals_stopped"], stopped["cycles_stopped"], stopped["failures"]) == (1, 1, [])
    assert run(capsys, "status")["needs_you"] == []


def test_a_line_and_a_shot_are_changed_by_their_numbers(house: House, capsys: pytest.CaptureFixture[str]) -> None:
    video = run(capsys, "make", "Robots that weld")["cycle"]["outputs"]["production_id"]
    changed = run(capsys, "video", "set-line", video, "2", "Someone checks every seam.")
    assert changed["video"]["lines"][1]["text"] == "Someone checks every seam."
    changed = run(capsys, "video", "set-shot", video, "1", "A hand on a weld")
    assert changed["video"]["shots"][0]["what"] == "A hand on a weld"
    assert "this video has no line 9" in fails(capsys, "video", "set-line", video, "9", "x")
    assert "this video has no shot 9" in fails(capsys, "video", "set-shot", video, "9", "x")
    assert "say what it should be" in fails(capsys, "video", "set-line", video, "1", " ")


def test_help_says_what_to_do_first(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as ended:
        cli.main(["base", "--help"])
    assert ended.value.code == 0
    told = capsys.readouterr().out
    first = told[told.index("What to do first") :]
    for command in ("content base open", 'content base make "', "content base status", "content base stop-all", "content base mcp"):
        assert command in first


def test_a_missing_token_says_where_it_is(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("CONTROL_PLANE_TOKEN", raising=False)
    said = fails(capsys, "open")
    assert "Set CONTROL_PLANE_TOKEN to the owner or reviewer token." in said
    assert "export CONTROL_PLANE_TOKEN=$(cat ~/.local/share/salience/dev/token)" in said
