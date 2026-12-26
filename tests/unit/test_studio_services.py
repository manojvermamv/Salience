"""Connecting artists: keys, choices, the limit of a day, and tools that follow a change without a restart."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from salience.minds.connections import Connections
from salience.studio.connected_tool import ConnectedTool
from salience.studio.contracts import Job, Option, Plan, ShotOrder, VoiceOrder
from salience.studio.services import SERVICES, Artists, NotChosen
from salience.studio.services_cli import add_artist_parser, run_artist_command
from salience.studio.toolbox import ARTISTS, load_toolbox
from salience.studio.tools import BUILT_IN
from salience.studio.tools.runway import RunwayVideo
from support.studio_clips import needs_ffmpeg
from support.studio_tools import ScriptedTool
from tests.support.studio_services import Runway

KEY = "key_typed_by_the_owner_99"


@pytest.fixture
def artists(tmp_path: Path) -> Artists:
    return Artists(tmp_path / "connections", {})


def shot(**more: Any) -> ShotOrder:
    return ShotOrder(wanted="a red kite in the sky", seconds=6, aspect="9:16", **more)


# --- What there is


def test_every_service_names_tools_that_are_there_and_the_keys_that_they_ask_for() -> None:
    for service in SERVICES.values():
        assert service.page.startswith("https://")
        for ability, tool_id in service.tools.items():
            card = BUILT_IN[tool_id]({}).card
            assert card.ability == ability and not card.free
            assert set(card.secrets) == {name for name, _ in service.keys}
        assert {model.ability for model in service.models} <= set(service.tools)


# --- Keys and choices


def test_a_key_is_the_owners_only_and_lies_beside_those_of_the_models(tmp_path: Path) -> None:
    folder = tmp_path / "connections"
    Connections(folder, {}).keep_key("anthropic", "sk-model")
    artists = Artists(folder, {"RUNWAYML_API_SECRET": "from the environment"})
    assert artists.is_connected("runway") and not artists.is_connected("higgsfield")
    artists.keep_key("RUNWAYML_API_SECRET", KEY)
    assert artists.settings_for("runway")["RUNWAYML_API_SECRET"] == KEY  # a typed one comes first
    assert Connections(folder, {}).key("anthropic") == "sk-model"
    assert (folder / "keys.json").stat().st_mode & 0o777 == 0o600


def test_a_choice_names_a_service_and_a_model_that_are_known(artists: Artists) -> None:
    assert artists.use("runway/happywan").chosen == {"shot": "runway/happywan"}
    assert artists.use("elevenlabs/voice").chosen == {"shot": "runway/happywan", "voice": "elevenlabs/voice"}
    assert artists.settings_for("runway")["RUNWAY_MODEL"] == "happywan"
    assert artists.tools() == {"shot": "runway-video", "voice": "elevenlabs-voice"}
    assert artists.leave("shot").chosen == {"voice": "elevenlabs/voice"}
    for wrong, says in (("runway", "PROVIDER/MODEL"), ("runway/x", "no model x"), ("sora/x", "No artist is called sora")):
        with pytest.raises(NotChosen, match=says):
            artists.use(wrong)


def test_a_broken_file_stops_and_is_not_taken_for_nothing(artists: Artists) -> None:
    artists.use("runway/happywan")
    for name in ("artists.json", "artists-spent.json"):
        (artists.folder / name).write_text("{")
        with pytest.raises(NotChosen):
            artists.choices() if name == "artists.json" else artists.spent_today()
        (artists.folder / name).unlink()


# --- The limit of a day


def test_what_was_ordered_counts_until_its_real_cost_is_known(artists: Artists) -> None:
    artists.limit(2)
    assert artists.take("clip-1", 1_500_000) is None
    assert artists.take("clip-1", 1_500_000) is None  # the same order again takes nothing more
    refused = artists.take("clip-2", 600_000)
    assert refused == "This would cost $0.60, and $0.50 is left of the $2.00 a day for artists. It goes on tomorrow."
    artists.known_as("clip-1", "number-1")
    artists.settle("number-1", 900_000)
    assert artists.spent_today() == 900_000
    assert artists.take("clip-2", 600_000) is None
    artists.settle("clip-2", 0)
    assert artists.spent_today() == 900_000


def test_another_day_begins_with_nothing_spent_and_old_days_go(artists: Artists, monkeypatch: pytest.MonkeyPatch) -> None:
    class Day(date):
        now = date(2026, 12, 1)

        @classmethod
        def today(cls) -> date:  # type: ignore[override]
            return cls.now

    monkeypatch.setattr("salience.studio.services.date", Day)
    artists.take("old", 1_000_000)
    Day.now = date(2026, 12, 2)
    assert artists.spent_today() == 0
    artists.settle("old", 400_000)  # a clip can end on the day after it was ordered
    assert artists.spent_today() == 0
    Day.now = date(2027, 3, 1)
    artists.take("new", 1)
    assert list(json.loads((artists.folder / "artists-spent.json").read_text())) == ["2027-03-01"]


# --- A tool that follows what the owner does


class _Paid(ScriptedTool):
    """Makes clips for money, and says at the end what each took."""

    made: list[dict[str, str]] = []

    def __init__(self, settings: Any) -> None:
        super().__init__("runway-video")
        self.settings = dict(settings)
        self.started: list[str] = []
        self.closed = False
        _Paid.made.append(self.settings)

    async def plan(self, order: Any, out_dir: Path) -> Plan:
        return Plan(options=(Option(settings={}, price_micros=1_000_000),))

    async def start(self, order: Any, option: Option, key: str, out_dir: Path) -> Job:
        self.started.append(key)
        return Job(job_id=f"number-of-{key}", state="working")

    async def look(self, job_id: str, out_dir: Path) -> Job:
        return Job(job_id=job_id, state="cancelled", charged_micros=250_000)

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def paid() -> Iterator[list[dict[str, str]]]:
    _Paid.made = []
    yield _Paid.made


@pytest.mark.asyncio
async def test_a_new_key_or_model_counts_at_once(artists: Artists, paid: list[dict[str, str]], tmp_path: Path) -> None:
    tool = ConnectedTool(_Paid, "runway", artists)
    assert not tool.is_connected
    artists.keep_key("RUNWAYML_API_SECRET", KEY)
    assert tool.is_connected and tool.card is tool.card
    assert paid[-1]["RUNWAYML_API_SECRET"] == KEY and len(paid) == 2
    artists.use("runway/happywan")
    await tool.check()
    await tool.check()
    assert paid[-1]["RUNWAY_MODEL"] == "happywan" and len(paid) == 3
    await tool.aclose()


@pytest.mark.asyncio
async def test_nothing_is_ordered_above_the_limit_of_the_day(
    artists: Artists, paid: list[dict[str, str]], tmp_path: Path
) -> None:
    artists.keep_key("RUNWAYML_API_SECRET", KEY)
    artists.limit(1.5)
    tool = ConnectedTool(_Paid, "runway", artists)
    (option,) = (await tool.plan(shot(), tmp_path)).options

    first = await tool.start(shot(), option, "a", tmp_path)
    second = await tool.start(shot(), option, "b", tmp_path)

    assert first.state == "working"
    assert (second.state, second.again, second.charged_micros) == ("failed", "later", 0)
    assert "is left of the $1.50 a day for artists" in (second.reason or "")
    assert tool.tool.started == ["a"]  # type: ignore[attr-defined]
    await tool.look(first.job_id, tmp_path)
    assert artists.spent_today() == 250_000
    assert (await tool.start(shot(), option, "b", tmp_path)).state == "working"
    await tool.aclose()


@pytest.mark.asyncio
async def test_an_artist_is_in_the_studio_from_the_moment_it_is_connected(tmp_path: Path) -> None:
    environment = {"MODEL_CONNECTIONS_DIR": str(tmp_path / "connections")}
    toolbox = await load_toolbox(["drawn-titles", ARTISTS], environment)
    assert toolbox.with_ability("shot") == () and toolbox.with_ability("voice") == ()
    with pytest.raises(KeyError):
        toolbox.get("runway-video")

    Artists.usual(environment).keep_key("RUNWAYML_API_SECRET", KEY)

    assert [tool.card.tool_id for tool in toolbox.with_ability("shot")] == ["runway-video"]
    assert toolbox.get("runway-video").card.free is False
    await toolbox.aclose()


@pytest.mark.asyncio
async def test_one_that_is_listed_by_its_name_is_there_without_a_key_and_says_so(tmp_path: Path) -> None:
    toolbox = await load_toolbox(["runway-video", ARTISTS], {"MODEL_CONNECTIONS_DIR": str(tmp_path)})
    (tool,) = toolbox.with_ability("shot")
    assert await tool.check() == "There is no key for Runway."
    await toolbox.aclose()


# --- The commands


def run(folder: Path, *words: str) -> Any:
    parser = argparse.ArgumentParser()
    add_artist_parser(parser)
    return run_artist_command(parser.parse_args(words), Artists(folder, {}))


def test_the_owner_connects_chooses_and_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    typed = iter([KEY])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda _: next(typed))

    connected = run(tmp_path, "connect", "runway")
    # One key, and it does every job that it can and that nobody does yet.
    assert connected["now does"] == {"video": "runway/kling_4_5"}  # the first in its list
    assert connected["next"] == "content artist list runway shows its other models; content artist status shows who does what"
    assert run(tmp_path, "use", "none")["video"].startswith("nobody chosen")
    listed = run(tmp_path, "list", "runway")
    assert listed["runway/happywan"] == "video: 2 to 45 seconds, $0.20 a second at 1080 lines, $0.05 at 480"
    # A price is never told lower than it is.
    assert listed["runway/kling_4"] == "video: 3 to 30 seconds, $0.235 a second at 1080 lines, $0.157 at 720"
    google = run(tmp_path, "list", "google")["google/gemini-omni-1.2-flash"]
    assert google == "video: 3 to 15 seconds, $0.105 a second at 1080 lines, $0.024 at 360, and up to $0.07 for each clip"
    assert run(tmp_path, "list")["runway"] == "connected: video"
    assert "make a key at https://" in run(tmp_path, "list")["higgsfield"]
    status = run(tmp_path, "use", "runway/happywan")
    assert status["video"] == "runway/happywan" and status["audio"]["voice"].startswith("nobody chosen")
    assert run(tmp_path, "limit", "3")["most_a_day_usd"] == 3
    assert run(tmp_path, "use", "none", "--for", "video")["video"].startswith("nobody chosen")
    assert run(tmp_path, "disconnect", "runway")["connected"] == []
    assert KEY not in capsys.readouterr().out + json.dumps([connected, listed, status])


def test_the_owner_chooses_who_speaks_and_who_hears(tmp_path: Path) -> None:
    listed = {name: run(tmp_path, "list", name) for name in ("elevenlabs", "google", "sarvam")}
    for name, offers in listed.items():
        assert offers[f"{name}/voice"].startswith("voice: ") and offers[f"{name}/hearing"].startswith("check: ")
        status = run(tmp_path, "use", f"{name}/hearing")
        assert status["check"] == {"ear": f"{name}/hearing"} and status["audio"]["voice"].startswith("nobody chosen")
    assert run(tmp_path, "list")["sarvam"].startswith("audio (voice, no music), and an ear that checks; make a key at https://")
    assert run(tmp_path, "list")["elevenlabs"].startswith("audio (voice and music), and an ear that checks; ")
    assert run(tmp_path, "list")["google"].startswith("video, audio (voice, no music), and an ear that checks; ")
    assert run(tmp_path, "use", "none", "--for", "check")["check"]["ear"].startswith("nobody chosen")


# --- Two parts: video and audio


def test_the_owner_sees_two_parts_and_the_ear_as_a_check(tmp_path: Path) -> None:
    status = run(tmp_path, "status")
    nobody = "nobody chosen, so only what is free"
    assert list(status)[:3] == ["video", "audio", "check"]
    assert (status["video"], status["audio"], status["check"]) == (nobody, {"voice": nobody, "music": nobody}, {"ear": nobody})
    assert not {"films", "speaks", "plays", "hears"} & set(status)


def test_one_service_does_every_job_that_it_can(tmp_path: Path) -> None:
    status = run(tmp_path, "use", "google")
    assert status["video"] == "google/gemini-omni-1.2-flash"
    assert status["audio"] == {"voice": "google/voice", "music": "nobody chosen, so only what is free"}
    # The ear costs a little in every video, also in a free one, so it is chosen by name only.
    assert status["check"]["ear"].startswith("nobody chosen")
    assert status["missing"] == [
        "music: Google makes none. elevenlabs does: content artist use elevenlabs --for music",
    ]


def test_a_second_service_is_added_only_for_the_job_that_is_missing(tmp_path: Path) -> None:
    run(tmp_path, "use", "google")
    status = run(tmp_path, "use", "elevenlabs", "--for", "music")
    assert status["video"] == "google/gemini-omni-1.2-flash"
    assert status["audio"] == {"voice": "google/voice", "music": "elevenlabs/music"}
    assert status["missing"] == []


def test_audio_is_chosen_as_one_part_and_left_as_one(tmp_path: Path) -> None:
    status = run(tmp_path, "use", "elevenlabs", "--for", "audio")
    assert status["audio"] == {"voice": "elevenlabs/voice", "music": "elevenlabs/music"}
    assert status["video"].startswith("nobody chosen")
    assert status["missing"][0].startswith("video: ElevenLabs makes none. ")
    assert run(tmp_path, "use", "sarvam", "--for", "audio")["audio"] == {"voice": "sarvam/voice", "music": "elevenlabs/music"}
    left = run(tmp_path, "use", "none", "--for", "audio")
    assert all(one.startswith("nobody chosen") for one in left["audio"].values())


def test_a_service_is_not_chosen_for_what_it_cannot_do(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for words, says in (
        (("use", "sarvam", "--for", "video"), "Sarvam makes no video. It can do: voice and check."),
        (("use", "runway", "--for", "audio"), "Runway makes no audio. It can do: video."),
        (("use", "runway/happywan", "--for", "audio"), "runway/happywan is for video, not for audio."),
    ):
        with pytest.raises(SystemExit):
            run(tmp_path, *words)
        assert says in capsys.readouterr().err
    assert run(tmp_path, "status")["video"].startswith("nobody chosen")


def test_the_older_words_for_the_jobs_still_work(tmp_path: Path) -> None:
    run(tmp_path, "use", "elevenlabs")
    assert run(tmp_path, "use", "none", "--for", "plays")["audio"]["music"].startswith("nobody chosen")
    assert run(tmp_path, "use", "none", "--for", "speaks")["audio"]["voice"].startswith("nobody chosen")
    assert run(tmp_path, "use", "elevenlabs", "--for", "hears")["check"]["ear"] == "elevenlabs/hearing"


@needs_ffmpeg
def test_a_key_that_no_free_question_can_prove_is_not_called_right(tmp_path: Path) -> None:
    artists = Artists(tmp_path, {"PATH": os.environ["PATH"]})  # its ear needs FFmpeg
    artists.keep_key("SARVAM_API_KEY", KEY)
    parser = argparse.ArgumentParser()
    add_artist_parser(parser)
    said = run_artist_command(parser.parse_args(["test"]), artists)
    says = "its key is here, and the first order shows whether it is right, since Sarvam has no free question"
    assert said == {"sarvam-voice": says, "sarvam-ear": says, "it cost": "nothing"}


def test_a_key_is_typed_and_never_taken_from_a_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit):
        run(tmp_path, "connect", "runway")
    assert "typed in by you in a terminal" in capsys.readouterr().err


def test_a_try_asks_whether_the_key_works_and_makes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with Runway() as runway:
        artists = Artists(tmp_path, {})
        artists.keep_key("RUNWAYML_API_SECRET", Runway.KEY)
        artists.use("runway/happywan")
        monkeypatch.setitem(BUILT_IN, "runway-video", lambda given: _at(given, runway.url))  # type: ignore[index]
        assert run(tmp_path, "test") == {"runway-video": "works", "it cost": "nothing"}
        assert runway.tasks == {}


def test_a_portrait_is_made_only_after_a_yes_to_its_price(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    said = iter(["", "y"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda asked: next(said) if "$0.08" in asked else "")
    with Runway() as runway:
        runway.clip = b"there"
        artists = Artists(tmp_path, {})
        artists.keep_key("RUNWAYML_API_SECRET", Runway.KEY)
        monkeypatch.setattr("salience.studio.services_cli.runway.RunwayVideo", lambda given: _at(given, runway.url))
        face = tmp_path / "priya.png"
        with pytest.raises(SystemExit):
            run(tmp_path, "portrait", "a woman of 28", "--to", str(face))
        assert "nothing was paid" in capsys.readouterr().err and runway.tasks == {}
        made = run(tmp_path, "portrait", "a woman of 28", "--to", str(face))
        assert made["it_cost_usd"] == 0.08 and face.read_bytes().startswith(b"\xff\xd8\xff")
        assert artists.spent_today() == 80_000
        (task,) = runway.tasks.values()
        assert "invented person who does not exist, an adult" in task.body["promptText"]
        assert task.body["promptText"].endswith("a woman of 28")


def _at(given: Any, url: str) -> Any:
    return RunwayVideo(given, base_url=url)


def test_the_words_of_an_order_for_a_voice_stay_as_they_are() -> None:
    assert VoiceOrder(text="नमस्ते", language="hi").text == "नमस्ते"
