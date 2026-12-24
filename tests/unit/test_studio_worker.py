"""The worker's studio: only with tools, and never with one that does not work."""

from __future__ import annotations

import asyncio
import inspect
import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from temporalio import activity

from salience.base.store import utcnow
from salience.base.studio import configured_studio
from salience.config import ConfigurationError, Settings
from salience.studio.router import InMemoryRests
from salience.workflows import video
from salience.workflows.worker import open_studio, telling_tools
from support.studio_clips import needs_ffmpeg
from support.studio_tools import write_program

VOICE = """
card = {"tool_id": "my-voice", "version": "1", "name": "My voice", "ability": "voice", "charge": {"kind": "free"},
        "cancel": "never", "same_key_same_job": True, "secrets": ["MY_VOICE_KEY"]}
print(json.dumps(card if sys.argv[1] == "card" else {"why_not": None}))
"""


def settings(**values: str) -> Settings:
    return Settings.from_mapping({"CONTROL_PLANE_TOKEN": "t", "DATABASE_URL": "postgresql://nowhere/none", **values})


def test_without_tools_there_is_no_studio() -> None:
    assert (settings().studio_tools, settings().studio_files_dir) == ((), None)
    assert settings(STUDIO_TOOLS=" , ").studio_tools == ()
    assert settings(STUDIO_TOOLS=" none ").studio_tools == ()


def test_tools_are_listed_in_order_and_need_a_folder(tmp_path: Path) -> None:
    given = settings(STUDIO_TOOLS="wikimedia-footage, /opt/tools/voice ,", STUDIO_FILES_DIR=str(tmp_path))
    assert given.studio_tools == ("wikimedia-footage", "/opt/tools/voice")
    assert given.studio_files_dir == tmp_path
    with pytest.raises(ConfigurationError, match="STUDIO_FILES_DIR must name the folder"):
        settings(STUDIO_TOOLS="wikimedia-footage")
    with pytest.raises(ConfigurationError, match="STUDIO_FILES_DIR must be an absolute path"):
        settings(STUDIO_TOOLS="wikimedia-footage", STUDIO_FILES_DIR="videos")


@pytest.mark.asyncio
async def test_a_worker_without_tools_opens_nothing() -> None:
    assert await open_studio(settings(), {}) is None


@needs_ffmpeg
@pytest.mark.asyncio
async def test_every_listed_tool_is_opened_with_its_own_key(tmp_path: Path) -> None:
    voice = write_program(tmp_path, VOICE)
    given = settings(STUDIO_TOOLS=f"wikimedia-footage,{voice}", STUDIO_FILES_DIR=str(tmp_path / "studio"))
    studio = await open_studio(given, {"PATH": os.environ["PATH"], "MY_VOICE_KEY": "secret-value"})
    assert studio is not None
    toolbox = studio.maker.bench.toolbox
    assert await toolbox.get("my-voice").check() is None
    assert toolbox.get("wikimedia-footage").card.free
    assert studio.maker.bench.files.root == tmp_path / "studio" / "files"
    await toolbox.aclose()


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_worker_tells_the_api_which_of_its_tools_work(tmp_path: Path) -> None:
    given = settings(STUDIO_TOOLS=str(write_program(tmp_path, VOICE)), STUDIO_FILES_DIR=str(tmp_path / "studio"))
    with_the_key = {"PATH": os.environ["PATH"], "MY_VOICE_KEY": "secret-value"}
    worker = await open_studio(given, with_the_key)
    assert worker is not None
    worker.maker.bench = replace(worker.maker.bench, rests=InMemoryRests(utcnow))
    api = configured_studio("postgresql://nowhere/none", given.studio_tools, given.studio_files_dir)
    assert api is not None
    async with telling_tools(given, worker, with_the_key):
        async with asyncio.timeout(20):
            while not (tmp_path / "studio" / "tools.json").exists():
                await asyncio.sleep(0.05)
        (tool,) = await api.tools.states()
    assert (tool["tool_id"], tool["works"], tool["why_not"]) == ("my-voice", True, None)
    await worker.maker.bench.toolbox.aclose()


@needs_ffmpeg
@pytest.mark.parametrize(
    ("tools", "why"),
    [
        ("no-such-tool", "'no-such-tool' is neither a built-in tool nor the full path of a program"),
        ("{folder}/gone", "could not be run"),
        ("{folder}/silent", "gave an answer that could not be understood"),
    ],
)
@pytest.mark.asyncio
async def test_a_tool_that_cannot_be_loaded_stops_the_start_with_a_sentence(
    tmp_path: Path, tools: str, why: str
) -> None:
    write_program(tmp_path, "print('hello')", "silent")
    given = settings(STUDIO_TOOLS=tools.format(folder=tmp_path), STUDIO_FILES_DIR=str(tmp_path))
    with pytest.raises(ConfigurationError, match="The studio could not be opened. ") as stopped:
        await open_studio(given, {"PATH": os.environ["PATH"], "SOME_KEY": "secret-value"})
    assert why in str(stopped.value) and "secret-value" not in str(stopped.value)


@pytest.mark.asyncio
async def test_a_missing_ffmpeg_stops_the_start(tmp_path: Path) -> None:
    given = settings(STUDIO_TOOLS="wikimedia-footage", STUDIO_FILES_DIR=str(tmp_path))
    with pytest.raises(ConfigurationError, match="FFmpeg was not found"):
        await open_studio(given, {"PATH": str(tmp_path)})


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_worker_with_a_studio_takes_on_video_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from salience.workflows import worker

    built: dict[str, Any] = {}
    monkeypatch.setattr(worker, "Worker", lambda client, **given: built.update(given))
    voice = write_program(tmp_path, VOICE)
    given = settings(STUDIO_TOOLS=str(voice), STUDIO_FILES_DIR=str(tmp_path / "studio"))
    studio = await open_studio(given, {"PATH": os.environ["PATH"]})
    states: Any = {"task_queue": "q", "dummy_state": None, "intelligence_state": None}
    worker.build_deployable_worker(None, **states)  # type: ignore[arg-type]
    plain = {one.__name__ for one in built["workflows"]}
    worker.build_deployable_worker(None, **states, video_state=studio)  # type: ignore[arg-type]
    assert {one.__name__ for one in built["workflows"]} - plain == {"VideoWorkflow", "VideoFollowUpWorkflow"}
    # Every step that the runs ask for by its name, or they would wait for a worker that never comes.
    source = inspect.getsource(video)
    asked = set(re.findall(r'(?:_execute|_do)\(\s*"(\w+)"|"salience\.video\.(\w+)"|\("(shoot|music)", ', source))
    needed = {f"salience.video.{name}" for found in asked for name in found if name}
    steps = {activity._Definition.must_from_callable(one).name for one in built["activities"]}
    assert len(needed) == 14 and needed <= steps
