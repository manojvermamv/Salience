"""Videos through the API and the command line: what a person can see, fetch and change."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from salience.api.app import create_app
from salience.base.runtime import BaseRuntime, in_memory_runtime
from salience.base.store import InMemoryEvidence
from salience.base.studio import Studio, ToolShelf
from salience.base_cli import add_base_parser, run_base_command
from salience.sdk.base import BaseApiError, BaseClient
from salience.studio.contracts import ToolBroken
from salience.studio.files import StudioFiles
from salience.studio.production import recipe, shot_part
from salience.studio.router import InMemoryRests
from salience.studio.store import Ending, InMemoryStudioStore
from salience.studio.toolbox import Toolbox
from support.studio_productions import ORDER, card, intent, option
from support.studio_standins import Voice
from support.video_pipeline import PROG, WS, Clock, VideoPipeline

OWNER = {"Authorization": "Bearer t"}
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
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
        self.tools: Any = lambda: Toolbox([Voice()])

        async def load() -> Toolbox:
            return self.tools()

        studio = Studio(self.videos, self.files, ToolShelf(load, self.rests, clock=clock))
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
    (tool,) = here.http.get("/v1/base/tools").json()
    assert (tool["name"], tool["ability"], tool["free"], tool["works"], tool["why_not"]) == (
        "Stand-in voice", "voice", True, True, None
    )
    for _ in range(3):
        asyncio.run(here.rests.failed(tool["tool_id"], None))
    (tool,) = here.http.get("/v1/base/tools").json()
    assert not tool["works"] and tool["why_not"].startswith("It has been failing, so it is left alone until ")


def test_a_tool_that_breaks_when_asked_is_told_as_that(here: Here) -> None:
    class Broken(Voice):
        async def check(self) -> str | None:
            raise RuntimeError("secret-token-123")

    here.tools = lambda: Toolbox([Broken()])
    answer = here.http.get("/v1/base/tools")
    assert answer.json()[0]["why_not"] == "It stopped with an error when it was asked."
    assert "secret" not in answer.text


def test_tools_that_cannot_be_opened_are_a_sentence_and_are_tried_again(here: Here) -> None:
    good = here.tools

    def broken() -> Toolbox:
        raise ToolBroken("The program for speech gave no card.")

    here.tools = broken
    answer = here.http.get("/v1/base/tools")
    assert (answer.status_code, answer.json()["detail"]) == (503, "The program for speech gave no card.")
    here.tools = good
    assert len(here.http.get("/v1/base/tools").json()) == 1


# --- One video


def test_a_video_shows_its_words_shots_takes_and_file(here: Here) -> None:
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
    # Nobody inspected it here, and that is never a pass.
    assert view["file"]["is_ready"] is False and view["file"]["why_not"]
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
    assert here.http.get("/v1/base/tools", headers=ann).status_code == 200
    body = {"expected_revision": 2, "changes": [{"kind": "redo_shot", "shot_id": "shot-1"}]}
    assert here.http.post(f"{address}/changes", headers=ann, json=body).status_code == 403
    assert here.http.post("/v1/base/files", headers=ann, content=PNG).status_code == 403
    assert here.http.get(address, headers={"Authorization": ""}).status_code == 401


def test_a_characters_picture_is_kept_by_its_hash(here: Here) -> None:
    kept = here.http.post("/v1/base/files", content=PNG)
    assert kept.status_code == 201 and here.files.path(kept.json()["sha256"]).read_bytes() == PNG
    for content, status in ((b"GIF89a....", 415), (b"", 415), (PNG + b"0" * 20_000_001, 413)):
        refused = here.http.post("/v1/base/files", content=content)
        assert refused.status_code == status and refused.json()["detail"].endswith(".")
    assert [path for path in here.files.root.glob("**/*") if path.is_file()] == [
        here.files.path(kept.json()["sha256"])
    ]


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
    assert run("video", "save", video_id, "--to", str(out), "--take", take_id) == {"saved": [str(out)]}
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


def test_saving_a_video_brings_its_captions_and_credits(
    here: Here, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cycle = here.run()
    video_id, sha, captions = cycle["outputs"]["production_id"], here.keep(MP4), here.keep(b"WEBVTT\n", "c")

    async def render() -> None:
        video = await here.videos.get(video_id)
        await here.videos.add_render(
            video, file_sha256=sha, seconds=12, takes={}, captions_sha256=captions, credits=["Speech: X."]
        )

    asyncio.run(render())
    out = tmp_path / "robots.mp4"
    saved = command(here, monkeypatch, "video", "save", video_id, "--to", str(out))
    assert saved == {"saved": [str(out), str(tmp_path / "robots.vtt"), str(tmp_path / "robots.credits.txt")]}
    assert (tmp_path / "robots.credits.txt").read_text() == "Speech: X.\n"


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
        BaseClient("http://127.0.0.1:9", "t").save_video_file("x", out)
    assert list(tmp_path.iterdir()) == []
