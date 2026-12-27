"""Videos through the API and the command line: what a person can see, fetch and change."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from salience.api.app import create_app
from salience.base.runtime import BaseRuntime, in_memory_runtime
from salience.base.store_memory import InMemoryEvidence
from salience.base_cli import add_base_parser, run_base_command
from salience.sdk.base import BaseApiError, BaseClient
from salience.sdk.saving import Saving
from salience.studio.board import Studio, ToolBoard, ToolsTold
from salience.studio.contracts import Check
from salience.studio.files import StudioFiles
from salience.studio.accepting import ALWAYS, required
from salience.studio.production import recipe, shot_part
from salience.studio.router import InMemoryRests
from salience.studio.store import Ending, InMemoryStudioStore
from salience.studio.toolbox import Toolbox
from support.studio_productions import ORDER, card, intent, option
from support.studio_standins import Voice
from support.studio_tools import PAID
from support.video_pipeline import PROG, WS, Clock, VideoPipeline

OWNER = {"Authorization": "Bearer t"}
PNG = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (640).to_bytes(4) + (480).to_bytes(4) + b"\x08\x02\0\0\0" + b"0" * 40
JPEG = b"\xff\xd8\xff\xe0\0\x04JF\xff\xc0\0\x11\x08" + (480).to_bytes(2) + (640).to_bytes(2) + b"\x03" + b"0" * 20
WEBP = b"RIFF\0\0\0\0WEBPVP8X\x0a\0\0\0\0\0\0\0" + (639).to_bytes(3, "little") + (479).to_bytes(3, "little")
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"1" * 5000


class Here:
    def __init__(self, folder: Path) -> None:
        evidence, clock = InMemoryEvidence(), Clock()
        self.videos = InMemoryStudioStore(clock=clock)
        self.pipeline = VideoPipeline(evidence, self.videos)
        self.pipeline.stable_claims.add(evidence.add(WS, PROG, "The arm learned to weld in 40 hours.", supporting=2))
        self.pipeline.register(WS, PROG, "Robots that weld")
        self.files, self.folder = StudioFiles(folder / "files"), folder
        self.rests = InMemoryRests(clock)
        self.tools: list[Any] = [Voice()]
        self.clock, self.board = clock, folder / "tools.json"
        studio = Studio(self.videos, self.files, ToolBoard(self.board, clock=clock))
        self.runtime: BaseRuntime = in_memory_runtime(self.pipeline, evidence=evidence, studio=studio, clock=clock)
        app = create_app(control_token="t", control_plane=self.pipeline, base_runtime=self.runtime)
        self.http = TestClient(app, headers=OWNER)

    def keep(self, content: bytes, name: str = "f") -> str:
        path = self.folder / name
        path.write_bytes(content)
        return asyncio.run(self.files.keep(path))

    def run(self, **fields: Any) -> dict[str, Any]:
        body = {
            "workspace_id": WS, "content_program_id": PROG, "niche": "Robots that weld", "mode": "draft",
            "video_intent": intent().model_dump(mode="json"), **fields,
        }
        started = self.http.post("/v1/base/runs", json=body)
        assert started.status_code == 202, started.text
        cycle: dict[str, Any] = started.json()["cycle"]
        return cycle

    def video(self, cycle: dict[str, Any]) -> dict[str, Any]:
        shown = self.http.get(f"/v1/base/videos/{cycle['outputs']['production_id']}")
        assert shown.status_code == 200, shown.text
        view: dict[str, Any] = shown.json()
        return view

    def worker_tells(self, environment: dict[str, str] | None = None) -> None:
        """As a worker does once a minute."""
        told = ToolsTold(Toolbox(self.tools), self.rests, self.board, environment or {}, clock=self.clock)
        asyncio.run(told.tell())

    def add_file(self, production_id: str, content: bytes, *, passed: bool, captions: bytes | None = None) -> str:
        """Another finished file of the video as it is now. One that did not pass has no findings."""

        async def add() -> str:
            video = await self.videos.get(production_id)
            render = await self.videos.add_render(
                video, file_sha256=sha, seconds=12, takes={}, credits=["Speech: X."], captions_sha256=words
            )
            if passed:
                names = (*ALWAYS, *required(video))
                checks = [Check(name=name, status="pass", says="Fine.", by="t") for name in names]
                await self.videos.render_checked(render.render_id, checks)
            return sha

        words = self.keep(captions, "c") if captions is not None else None
        sha = self.keep(content)
        return asyncio.run(add())

    def add_take(self, production_id: str, sha256: str) -> str:
        async def add() -> str:
            video = await self.videos.get(production_id)
            part = shot_part("shot-1")
            take, _ = await self.videos.claim_take(
                production_id, part, recipe(video, part), try_number=1, card=card(), order=ORDER, option=option()
            )
            await self.videos.start_begun(take.take_id)
            await self.videos.job_started(take.take_id, "job")
            ending = Ending(state="ready", charged_micros=0, file_sha256=sha256, seconds=6)
            await self.videos.take_ended(take.take_id, ending, job_id="job")
            return take.take_id

        return asyncio.run(add())


@pytest.fixture
def here(tmp_path: Path) -> Iterator[Here]:
    yield Here(tmp_path)


# --- Tools


def test_the_tools_are_listed_with_whether_each_works(here: Here) -> None:
    here.worker_tells()
    (tool,) = here.http.get("/v1/base/tools").json()
    assert tool["checked_at"] == here.clock().isoformat()
    assert (tool["name"], tool["ability"], tool["free"], tool["works"], tool["why_not"]) == (
        "Stand-in voice", "voice", True, True, None
    )
    for _ in range(3):
        asyncio.run(here.rests.failed(tool["tool_id"], None))
    here.worker_tells()
    (tool,) = here.http.get("/v1/base/tools").json()
    assert not tool["works"] and tool["why_not"].startswith("It has been failing, so it is left alone until ")


def test_a_tool_that_breaks_when_asked_is_told_as_that(here: Here) -> None:
    class Broken(Voice):
        async def check(self) -> str | None:
            raise RuntimeError("secret-token-123")

    here.tools = [Broken()]
    here.worker_tells()
    answer = here.http.get("/v1/base/tools")
    assert answer.json()[0]["why_not"] == "It stopped with an error when it was asked."
    assert "secret" not in answer.text


def test_only_the_worker_knows_whether_a_key_is_there(here: Here) -> None:
    class Paid(Voice):
        said: str | None = "There is no key for it."

        async def check(self) -> str | None:
            return self.said

    here.tools = [Paid()]
    here.worker_tells()
    assert here.http.get("/v1/base/tools").json()[0]["why_not"] == "There is no key for it."
    here.tools[0].said = None
    here.worker_tells()
    assert here.http.get("/v1/base/tools").json()[0]["works"] is True


NO_WORD = (
    "No worker has said in the last 5 minutes which tools it has. "
    "Look whether the worker is running and has STUDIO_TOOLS set."
)


@pytest.mark.parametrize("board", [None, "old", "ahead", "{", "[]", '{"checked_at": "soon", "tools": []}'])
def test_without_a_fresh_word_from_a_worker_nothing_is_guessed(here: Here, board: str | None) -> None:
    if board in ("old", "ahead"):
        here.worker_tells()
        here.clock.pass_minutes(6 if board == "old" else -6)
    elif board is not None:
        here.board.write_text(board)
    answer = here.http.get("/v1/base/tools")
    assert (answer.status_code, answer.json()["detail"]) == (503, NO_WORD)


@pytest.mark.parametrize("free", [True, False])
def test_a_service_on_the_internet_is_asked_rarely(here: Here, free: bool) -> None:
    class Counted(Voice):
        asked = 0
        said: str | None = None

        async def check(self) -> str | None:
            self.asked += 1
            return self.said

    price: dict[str, Any] = {} if free else {"charge": PAID}
    away, local = Counted("far-away", hosts=("api.example.com",), **price), Counted("on-this-mac")
    here.tools = [away, local]
    settings = {"FAR_KEY": "one"}
    away.card = away.card.model_copy(update={"secrets": ("FAR_KEY",)})
    told = ToolsTold(Toolbox(here.tools), here.rests, here.board, settings, clock=here.clock)

    def minutes(number: int, every: int = 1) -> None:
        for _ in range(number // every):
            here.clock.pass_minutes(every)
            asyncio.run(told.tell())

    asyncio.run(told.tell())
    begun = here.clock().isoformat()
    minutes(6 * 60 - 1)
    assert (away.asked, local.asked) == (1, 360)
    # What it said is repeated with the time it was asked, and counts as fresh.
    shown = {tool["tool_id"]: tool for tool in here.http.get("/v1/base/tools").json()}
    assert shown["far-away"]["checked_at"] == begun and shown["on-this-mac"]["checked_at"] != begun
    minutes(1)
    assert away.asked == 2
    # Again after it failed at its work, when its rest is over, and when its settings are others.
    for _ in range(3):
        asyncio.run(here.rests.failed("far-away", None))
    asyncio.run(told.tell())
    assert away.asked == 2
    minutes(3)
    assert away.asked == 3
    settings["FAR_KEY"] = "two"
    minutes(5)
    assert away.asked == 4
    # One that says that it does not work is asked again sooner, so that an outage is not told for hours.
    away.said = "The service cannot be reached."
    minutes(6 * 60)
    assert away.asked == 5
    away.said = None
    minutes(25)  # it was asked 4 minutes ago
    assert away.asked == 5
    minutes(1)
    assert away.asked == 6


def test_a_key_is_never_written_down(here: Here) -> None:
    key = "sk-live-0123456789abcdef"

    class Leaky(Voice):
        async def check(self) -> str | None:
            return f"The service refused ...{key[-8:]}."

    here.tools = [Leaky(secrets=("LEAKY_KEY",))]
    here.worker_tells({"LEAKY_KEY": key, "OTHER": "x"})
    assert key[-8:] not in here.board.read_text()
    assert here.http.get("/v1/base/tools").json()[0]["why_not"] == "It gave an answer that cannot be shown."
    assert here.board.stat().st_mode & 0o777 == 0o600


def test_a_worker_that_stops_takes_its_word_back(here: Here) -> None:
    async def work() -> None:
        async with ToolsTold(Toolbox(here.tools), here.rests, here.board, {}, clock=here.clock):
            while not here.board.exists():
                await asyncio.sleep(0.01)

    asyncio.run(work())
    assert here.http.get("/v1/base/tools").status_code == 503


# --- One video


def test_a_video_shows_its_words_shots_takes_and_file(here: Here) -> None:
    here.pipeline.failed = {"plays": "It stops after a second."}
    cycle = here.run()
    assert set(cycle["outputs"]) >= {"plan_job_id", "production_id", "video_sha256", "creative_job_id"}
    sha = here.keep(MP4)
    take_id = here.add_take(cycle["outputs"]["production_id"], sha)
    view = here.video(cycle)
    assert (view["cycle_id"], view["revision"], view["topic"]) == (cycle["cycle_id"], 2, "Robots that weld")
    assert [line["text"] for line in view["lines"]][0] == "This arm learned to weld in 40 hours."
    shot = view["shots"][0]
    assert (shot["number"], shot["shot_id"], shot["what"]) == (1, "shot-1", "A robot arm welds a car door")
    assert [(take["take_id"], take["counts"], take["file_sha256"]) for take in shot["takes"]] == [(take_id, True, sha)]
    assert view["file"]["file_sha256"] == cycle["outputs"]["video_sha256"] and view["file"]["is_current"]
    assert view["file"]["is_ready"] is False and "It stops after a second." in view["file"]["why_not"]
    assert view["earlier_files"] == [] and view["spent_micros"] == 0


def test_files_are_given_out_only_for_their_own_video(here: Here) -> None:
    cycle, other = here.run(), here.run()
    video_id, sha = cycle["outputs"]["production_id"], here.keep(MP4)
    captions, stranger = here.keep(b"WEBVTT\n\n", "c"), here.keep(b"something else", "s")
    here.add_take(video_id, sha)

    async def render() -> None:
        video = await here.videos.get(video_id)
        await here.videos.add_render(
            video, file_sha256=sha, seconds=12, takes={}, captions_sha256=captions,
            credits=["Shot 1: “Arm” by Ada Example.", "Speech: made with Stand-in voice."],
        )

    asyncio.run(render())
    here.pipeline.videos._renders.pop(next(iter(here.pipeline.videos._renders)))
    file = here.http.get(f"/v1/base/videos/{video_id}/file")
    assert (file.content, file.headers["content-type"]) == (MP4, "video/mp4")
    shown = here.http.get(f"/v1/base/videos/{video_id}/captions")
    assert shown.text.startswith("WEBVTT") and shown.headers["content-type"].startswith("text/vtt")
    credits = here.http.get(f"/v1/base/videos/{video_id}/credits")
    assert credits.text == "Shot 1: “Arm” by Ada Example.\nSpeech: made with Stand-in voice.\n"
    # A take can be looked at before it is chosen. Any other file is not this video's.
    assert here.http.get(f"/v1/base/videos/{video_id}/file", params={"sha256": sha}).content == MP4
    assert here.http.get(f"/v1/base/videos/{video_id}/file", params={"sha256": stranger}).status_code == 404
    other_id = other["outputs"]["production_id"]
    assert here.http.get(f"/v1/base/videos/{other_id}/file", params={"sha256": sha}).status_code == 404
    lost = here.http.get(f"/v1/base/videos/{other_id}/file")
    assert (lost.status_code, lost.json()["detail"]) == (
        404, "A file of this video is missing from the studio's folder."
    )


def test_a_change_sends_the_cycle_back_and_answers_with_both(here: Here) -> None:
    cycle = here.run()
    before = here.video(cycle)
    address = f"/v1/base/videos/{before['production_id']}/changes"
    body = {"expected_revision": before["revision"], "changes": [{"kind": "redo_shot", "shot_id": "shot-1"}]}
    answer = here.http.post(address, json=body)
    assert answer.status_code == 202, answer.text
    after = answer.json()
    assert after["cycle"]["state"] == "ended_at_ceiling"
    assert after["cycle"]["outputs"]["video_sha256"] != cycle["outputs"]["video_sha256"]
    assert after["video"]["revision"] > before["revision"]
    assert [one["file_sha256"] for one in after["video"]["earlier_files"]] == [before["file"]["file_sha256"]]
    assert after["video"]["changes"][0]["change"]["kind"] == "redo_shot"
    assert after["video"]["changes"][0]["changed_by"] == "owner"
    # Sent once more, as after a lost answer, it is done already. Another change is about a video that is gone.
    again = here.http.post(address, json=body)
    assert again.status_code == 202 and again.json()["video"] == after["video"]
    other = body | {"changes": [{"kind": "redo_shot", "shot_id": "shot-2"}]}
    late = here.http.post(address, json=other)
    assert late.status_code == 409 and "changed in the meantime" in late.json()["detail"]


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ([], "There is nothing to change."),
        ([{"kind": "redo_shot", "shot_id": "nine"}], "There is no such shot in this video."),
        ([{"kind": "paint_it_blue"}], None),
    ],
)
def test_a_change_that_makes_no_sense_is_refused(here: Here, changes: list[Any], says: str | None) -> None:
    video = here.video(here.run())
    answer = here.http.post(
        f"/v1/base/videos/{video['production_id']}/changes",
        json={"expected_revision": video["revision"], "changes": changes},
    )
    assert answer.status_code == 422
    assert says is None or answer.json()["detail"] == says


def test_only_the_owner_changes_a_video_and_adds_files(here: Here) -> None:
    video = here.video(here.run())
    token = here.http.post("/v1/base/reviewers", json={"name": "Ann"}).json()["token"]
    ann = {"Authorization": f"Bearer {token}"}
    address = f"/v1/base/videos/{video['production_id']}"
    assert here.http.get(address, headers=ann).status_code == 200
    here.worker_tells()
    assert here.http.get("/v1/base/tools", headers=ann).status_code == 200
    body = {"expected_revision": 2, "changes": [{"kind": "redo_shot", "shot_id": "shot-1"}]}
    assert here.http.post(f"{address}/changes", headers=ann, json=body).status_code == 403
    assert here.http.post("/v1/base/files", headers=ann, content=PNG).status_code == 403
    assert here.http.get(address, headers={"Authorization": ""}).status_code == 401


def test_a_characters_picture_is_kept_by_its_hash(here: Here) -> None:
    kept = here.http.post("/v1/base/files", content=PNG)
    assert kept.status_code == 201 and here.files.path(kept.json()["sha256"]).read_bytes() == PNG
    for good in (JPEG, WEBP):
        assert here.http.post("/v1/base/files", content=good).status_code == 201
    script, flat = PNG[:8] + b"<script>alert(1)</script>", PNG.replace((640).to_bytes(4), bytes(4))
    no_pictures = (b"GIF89a....", b"", b"\xff\xd8\xff", script, flat)
    for content, status in (*((one, 415) for one in no_pictures), (PNG + b"0" * 20_000_001, 413)):
        refused = here.http.post("/v1/base/files", content=content)
        assert refused.status_code == status and refused.json()["detail"].endswith(".")
    assert len([path for path in here.files.root.glob("**/*") if path.is_file()]) == 3


STUDIO_FOLDER = "The studio's folder cannot be read or written here."


def test_a_folder_that_the_api_may_not_read_is_no_fault_of_the_person(
    here: Here, caplog: pytest.LogCaptureFixture
) -> None:
    video_id = here.run()["outputs"]["production_id"]
    here.add_file(video_id, MP4, passed=True, captions=b"WEBVTT\n")
    here.files._checked.clear()
    here.files.root.chmod(0)
    try:
        answers = [
            here.http.get(f"/v1/base/videos/{video_id}/file"),
            here.http.get(f"/v1/base/videos/{video_id}/captions"),
            here.http.post("/v1/base/files", content=PNG),
        ]
    finally:
        here.files.root.chmod(0o700)
    assert [(one.status_code, one.json()["detail"]) for one in answers] == [(503, STUDIO_FOLDER)] * 3
    assert "PermissionError" in caplog.text and str(here.folder) not in caplog.text


def test_unknown_videos_are_not_found_and_a_stack_without_tools_says_so(here: Here) -> None:
    for name in ("nonsense", "00000000-0000-4000-8000-00000000000f"):
        assert here.http.get(f"/v1/base/videos/{name}").status_code == 404
    here.runtime.studio = None
    assert here.http.get("/v1/base/tools").json() == []
    answer = here.http.get("/v1/base/videos/00000000-0000-4000-8000-00000000000f")
    assert (answer.status_code, answer.json()["detail"]) == (404, "This installation has no tools to make videos.")
    assert here.http.post("/v1/base/files", content=PNG).status_code == 404


# --- The command line


def command(here: Here, monkeypatch: pytest.MonkeyPatch, *words: str) -> Any:
    """The real parser, client and API; only the network between them is left out."""

    def request(method: str, url: str, **kwargs: Any) -> httpx.Response:
        kwargs.pop("timeout", None)
        return here.http.request(method, url.removeprefix("http://api"), **kwargs)

    def stream(method: str, url: str, **kwargs: Any) -> Any:
        kwargs.pop("timeout", None)
        return here.http.stream(method, url.removeprefix("http://api"), **kwargs)

    monkeypatch.setattr(httpx, "request", request)
    monkeypatch.setattr(httpx, "stream", stream)
    parser = argparse.ArgumentParser(prog="content base")
    add_base_parser(parser)
    return run_base_command(parser.parse_args(list(words)), BaseClient("http://api", "t"))


def test_the_command_line_shows_changes_and_saves_a_video(
    here: Here, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(*words: str) -> Any:
        return command(here, monkeypatch, *words)

    here.worker_tells()
    assert run("tools")[0]["works"] is True
    cycle = here.run()
    video_id = cycle["outputs"]["production_id"]
    shown = run("video", "show", video_id)
    assert shown["shots"][0]["what"] == "A robot arm welds a car door"
    after = run("video", "redo-shot", video_id, "shot-1", "--note", "closer")
    assert after["cycle"]["state"] == "ended_at_ceiling"
    assert after["video"]["shots"][0]["note"] == "closer"
    # Also by its number, as a person counts them.
    assert run("video", "redo-shot", video_id, "2")["video"]["changes"][-1]["change"]["shot_id"] == "shot-2"
    wishes = tmp_path / "changes.json"
    wishes.write_text(json.dumps([{"kind": "set_shot", "shot_id": "shot-2", "wanted": "A dog sleeps"}]))
    changed = run("video", "change", video_id, "--changes-json", str(wishes))
    assert changed["video"]["shots"][1]["what"] == "A dog sleeps"
    sha = here.keep(MP4)
    take_id = here.add_take(video_id, sha)
    chosen = run("video", "choose-take", video_id, take_id)
    assert chosen["video"]["shots"][0]["chosen_take_id"] == take_id
    out = tmp_path / "out.mp4"
    assert run("video", "save", video_id, "--to", str(out), "--take", take_id) ["saved"] == [str(out)]
    assert out.read_bytes() == MP4
    with pytest.raises(SystemExit):
        run("video", "save", video_id, "--to", str(out), "--take", take_id)
    assert "already" in capsys.readouterr().err
    picture = tmp_path / "maya.png"
    picture.write_bytes(PNG)
    assert len(run("video", "add-picture", str(picture))["sha256"]) == 64
    with pytest.raises(SystemExit):
        run("video", "redo-shot", video_id, "9")
    assert "no shot 9" in capsys.readouterr().err


@pytest.fixture
def run(here: Here, monkeypatch: pytest.MonkeyPatch) -> Any:
    return lambda *words: command(here, monkeypatch, *map(str, words))


def finished(here: Here) -> tuple[str, str]:
    video_id = here.run()["outputs"]["production_id"]
    return video_id, here.add_file(video_id, MP4, passed=True, captions=b"WEBVTT\n")


def test_saving_a_video_brings_its_captions_and_credits(here: Here, run: Any, tmp_path: Path) -> None:
    video_id, _ = finished(here)
    out = tmp_path / "robots.mp4"
    saved = run("video", "save", video_id, "--to", out)
    assert saved["saved"] == [str(out), str(tmp_path / "robots.vtt"), str(tmp_path / "robots.credits.txt")]
    assert (saved["is_ready"], saved["why_not"], saved["is_current"], saved["notes"]) == (True, None, True, [])
    assert (tmp_path / "robots.credits.txt").read_text() == "Speech: X.\n"
    assert out.read_bytes() == MP4


def test_a_video_that_did_not_pass_is_only_saved_when_that_is_asked_for(
    here: Here, run: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    video_id, good = finished(here)
    here.add_file(video_id, MP4 + b"worse", passed=False)
    out = tmp_path / "out.mp4"
    with pytest.raises(SystemExit):
        run("video", "save", video_id, "--to", out)
    said = capsys.readouterr().err
    spaced = tmp_path / "my video.mp4"
    with pytest.raises(SystemExit):
        run("video", "save", video_id, "--to", spaced)
    assert f"--to '{spaced}'" in capsys.readouterr().err
    assert "The video is not ready. Not everything in it was checked." in said and "--anyway" in said
    # The older file that passed is named, with the command that saves it.
    assert f"content base video save {video_id} --file {good} --to {out}" in said
    assert not out.exists()
    older = run("video", "save", video_id, "--file", good, "--to", out)
    assert (older["is_ready"], older["is_current"]) == (True, False) and out.read_bytes() == MP4
    assert (tmp_path / "out.vtt").read_text() == "WEBVTT\n"
    anyway = run("video", "save", video_id, "--anyway", "--to", tmp_path / "worse.mp4")
    assert anyway["is_ready"] is False and anyway["why_not"].startswith("The video is not ready.")
    assert (tmp_path / "worse.mp4").read_bytes() == MP4 + b"worse"


def test_a_video_that_was_changed_since_is_only_saved_when_that_is_asked_for(
    here: Here, run: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    video_id, _ = finished(here)
    here.pipeline.answers = [{"state": "denied", "denial_reason": "No tool could make a shot."}]
    run("video", "redo-shot", video_id, "1")
    with pytest.raises(SystemExit):
        run("video", "save", video_id, "--to", tmp_path / "out.mp4")
    assert "was changed after this file was made" in capsys.readouterr().err
    assert run("video", "save", video_id, "--anyway", "--to", tmp_path / "out.mp4")["is_current"] is False


@pytest.mark.parametrize("fault", ["captions", "file", "name"])
def test_a_save_that_fails_leaves_nothing_and_can_be_repeated(
    here: Here, run: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    video_id, sha = finished(here)
    folder = tmp_path / "mine"
    folder.mkdir()
    (folder / ".out.mp4.part").write_text("mine")
    words = asyncio.run(here.videos.renders(video_id))[-1].captions_sha256
    lost = here.files.path(sha if fault == "file" else str(words))
    content = lost.read_bytes()
    with monkeypatch.context() as patch, pytest.raises(SystemExit):
        if fault == "name":
            link = Path.hardlink_to

            def taken(self: Path, target: Any) -> None:
                if self.name.endswith(".txt"):
                    self.write_text("somebody else's")
                link(self, target)

            patch.setattr(Path, "hardlink_to", taken)
        else:
            lost.unlink()
        run("video", "save", video_id, "--to", folder / "out.mp4")
    there = {path.name: path.read_text() for path in folder.iterdir()}
    assert there == {".out.mp4.part": "mine"} | ({"out.credits.txt": "somebody else's"} if fault == "name" else {})
    lost.write_bytes(content)
    (folder / "out.credits.txt").unlink(missing_ok=True)
    assert len(run("video", "save", video_id, "--to", folder / "out.mp4")["saved"]) == 3
    assert (folder / ".out.mp4.part").read_text() == "mine"


@pytest.mark.parametrize("to", [".", "/", "..", "x.vtt", "x.VTT", "no/such/folder/x.mp4"])
def test_a_name_that_cannot_be_used_is_a_plain_error(
    here: Here, run: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, to: str, capsys: pytest.CaptureFixture[str]
) -> None:
    video_id, _ = finished(here)
    monkeypatch.chdir(tmp_path)
    before = sorted(tmp_path.rglob("*"))
    with pytest.raises(SystemExit):
        run("video", "save", video_id, "--to", to)
    assert "error:" in capsys.readouterr().err
    assert sorted(tmp_path.rglob("*")) == before


def test_files_get_their_names_also_on_a_disk_without_links(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def none(self: Path, target: Any) -> None:
        raise PermissionError("no links here")

    monkeypatch.setattr(Path, "hardlink_to", none)
    first, second = tmp_path / "a", tmp_path / "b"
    second.write_text("mine")
    for taken in (True, False):
        with Saving() as saving:
            saving.new(first).write_text("new")
            saving.new(second).write_text("new")
            if taken:
                with pytest.raises(FileExistsError):
                    saving.give_names()
                assert not first.exists() and second.read_text() == "mine"
                second.unlink()
                continue
            saving.give_names()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["a", "b"] and first.read_text() == "new"


def test_a_name_is_free_again_when_a_disk_without_links_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_links(self: Path, target: Any) -> None:
        raise PermissionError("no links here")

    def broken(*_: Any) -> None:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(Path, "hardlink_to", no_links)
    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(OSError, match="Input/output"), Saving() as saving:
        saving.new(tmp_path / "a").write_text("new")
        saving.give_names()
    assert list(tmp_path.iterdir()) == []


def test_a_later_save_tidies_up_only_what_is_surely_its_own_and_old(tmp_path: Path) -> None:
    killed, young = Saving().new(tmp_path / "a"), Saving().new(tmp_path / "b")
    theirs = [tmp_path / name for name in (".saving-mine", f".saving-{'a' * 32}", f"{killed.name}.mp4")]
    folder, link = Saving().new(tmp_path / "c"), Saving().new(tmp_path / "d")
    folder.unlink()
    folder.mkdir()
    link.unlink()
    link.symlink_to(theirs[0])
    for path in theirs:
        path.write_text("mine")
    long_ago = time.time() - 90_000
    for path in (killed, folder, *theirs):
        os.utime(path, (long_ago, long_ago))
    with Saving() as saving:
        saving.new(tmp_path / "video.mp4").write_text("new")
        saving.give_names()
    assert not killed.exists()
    left = {young, folder, link, *theirs, tmp_path / "video.mp4"}
    assert set(tmp_path.iterdir()) == left


def test_two_saves_to_one_name_never_mix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second begins while the first is still writing. One gets the name, whole, and the other is told."""
    contents = {hashlib.sha256(letter * 4000).hexdigest(): letter * 4000 for letter in (b"A", b"B")}
    first, second = contents
    client, out = BaseClient("http://api", "t"), tmp_path / "out.mp4"

    class Answer:
        status_code = 200

        def __init__(self, sha256: str) -> None:
            self.sha256 = sha256

        def __enter__(self) -> Any:
            return self

        def __exit__(self, *_: Any) -> None:
            pass

        def iter_bytes(self) -> Iterator[bytes]:
            whole = contents[self.sha256]
            yield whole[:1000]
            if self.sha256 == first:
                client.save_video_file("v", out, sha256=second)
            yield whole[1000:]

    monkeypatch.setattr(httpx, "stream", lambda *_, params, **__: Answer(params["sha256"]))
    with pytest.raises(FileExistsError):
        client.save_video_file("v", out, sha256=first)
    assert out.read_bytes() == contents[second] and list(tmp_path.iterdir()) == [out]


def test_a_file_that_comes_otherwise_than_it_was_kept_is_not_saved(
    tmp_path: Path, here: Here, run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    video_id, sha = finished(here)
    path, real = here.files.path(sha), here.files.path
    monkeypatch.setattr(here.files, "path", lambda name: path if name == sha else real(name))
    path.write_bytes(MP4[:100])
    with pytest.raises(SystemExit):
        run("video", "save", video_id, "--to", tmp_path / "out.mp4")
    assert not (tmp_path / "out.mp4").exists()


def test_a_goal_takes_its_video_settings_from_a_file(
    here: Here, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wish, settings = tmp_path / "intent.json", tmp_path / "video.json"
    wish.write_text(intent().model_dump_json())
    settings.write_text(json.dumps({"aspect": "1:1", "music": "none"}))
    ran = command(
        here, monkeypatch, "run", "--workspace-id", WS, "--program-id", PROG, "--niche", "Robots that weld",
        "--video-intent-json", str(wish), "--video-json", str(settings),
    )
    assert (ran["goal"]["spec"]["video"]["aspect"], ran["goal"]["spec"]["video"]["music"]) == ("1:1", "none")
    with pytest.raises(SystemExit):
        settings.write_text(json.dumps({"aspect": "2:1"}))
        command(
            here, monkeypatch, "run", "--workspace-id", WS, "--program-id", PROG, "--niche", "n",
            "--video-intent-json", str(wish), "--video-json", str(settings),
        )


def test_a_lost_connection_while_saving_leaves_no_half_file(tmp_path: Path) -> None:
    out = tmp_path / "out.mp4"
    with pytest.raises(BaseApiError, match="Could not reach"):
        BaseClient("http://127.0.0.1:9", "t").save_video_file("x", out, sha256="a" * 64)
    assert list(tmp_path.iterdir()) == []


def test_the_picture_can_be_looked_at_and_is_saved_beside_the_video(here: Here, run: Any, tmp_path: Path) -> None:
    async def made_file() -> tuple[str, dict[str, Any]]:
        return file, {}

    jpeg = b"\xff\xd8\xff\xe0 a picture"
    file, picture = here.keep(MP4), here.keep(jpeg, "p")
    here.pipeline.made_file = made_file  # type: ignore[method-assign]
    here.pipeline.picture_sha256 = picture
    cycle = here.run()
    video_id = cycle["outputs"]["production_id"]
    assert here.video(cycle)["file"]["picture_sha256"] == picture
    shown = here.http.get(f"/v1/base/videos/{video_id}/file", params={"sha256": picture})
    assert (shown.status_code, shown.content, shown.headers["content-type"]) == (200, jpeg, "image/jpeg")
    out = tmp_path / "robots.mp4"
    assert str(tmp_path / "robots.jpg") in run("video", "save", video_id, "--to", out)["saved"]
    assert (tmp_path / "robots.jpg").read_bytes() == jpeg and out.read_bytes() == MP4
    # It belongs to this video alone.
    here.pipeline.picture_sha256 = None
    other = here.run()
    assert here.video(other)["file"]["picture_sha256"] is None
    path = f"/v1/base/videos/{other['outputs']['production_id']}/file"
    assert here.http.get(path, params={"sha256": picture}).status_code == 404


def test_an_error_that_is_not_ours_tells_nothing_of_itself(here: Here, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*_: Any) -> Any:
        raise ValueError("invalid literal: 'sk-ABC'")

    monkeypatch.setattr(here.videos, "get", broken)
    said = here.http.get("/v1/base/videos/0b6ee1f4-6f3b-4a5e-9d4e-3a3c8b7f2d10")
    assert said.status_code == 422 and "sk-ABC" not in said.text
    assert "stopped with an error. It is in the log at" in said.json()["detail"]
