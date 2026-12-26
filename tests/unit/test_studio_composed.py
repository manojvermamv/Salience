"""Music made by calculation, the same piece on a Mac and on Linux."""

from __future__ import annotations

import time
import wave
from pathlib import Path

import numpy as np
import pytest

from salience.studio.contracts import Job, MusicOrder
from salience.studio.tools import BUILT_IN
from salience.studio.tools.composed import RATE, ComposedMusic, Feel, feel_of
from support.tool_contract import ToolCases, check_tool


async def made(seconds: float, key: str, folder: Path, mood: str = "calm") -> Job:
    folder.mkdir(parents=True, exist_ok=True)
    tool, order = ComposedMusic({}), MusicOrder(mood=mood, seconds=seconds)
    plan = await tool.plan(order, folder)
    assert plan.options, plan.why_not
    job = await tool.start(order, plan.options[0], key, folder)
    assert job.state == "done", job.reason
    return job


def heard(job: Job) -> np.ndarray:
    """The sound from -1 to 1, a row for each moment and a column for each side."""
    with wave.open(str(job.files[0].path), "rb") as file:
        assert (file.getnchannels(), file.getsampwidth(), file.getframerate()) == (2, 2, RATE)
        samples = np.frombuffer(file.readframes(file.getnframes()), dtype="<i2")
    return samples.reshape(-1, 2) / 32767


def test_it_is_free_generated_music_that_reaches_nothing() -> None:
    card = BUILT_IN["composed-music"]({}).card
    assert (card.tool_id, card.ability, card.origin, card.limits.max_seconds) == ("composed-music", "music", "generated", 600)
    assert card.free and not card.hosts and not card.secrets and card.same_key_same_job


@pytest.mark.asyncio
async def test_it_keeps_the_rules_for_every_tool(tmp_path: Path) -> None:
    cases = ToolCases(
        order=MusicOrder(mood="calm", seconds=2), out_dir=tmp_path, started=lambda: len(list(tmp_path.rglob("*.wav")))
    )
    await check_tool(lambda: BUILT_IN["composed-music"]({}), cases)


@pytest.mark.asyncio
async def test_the_same_name_gives_the_same_piece_and_another_name_another(tmp_path: Path) -> None:
    one, same, other = [await made(4, key, tmp_path / folder) for key, folder in (("a", "1"), ("a", "2"), ("b", "3"))]
    assert one.files[0].path.read_bytes() == same.files[0].path.read_bytes()
    assert one.files[0].path.read_bytes() != other.files[0].path.read_bytes()


@pytest.mark.asyncio
async def test_a_job_is_found_again_after_a_restart(tmp_path: Path) -> None:
    job = await made(1, "kept", tmp_path)
    again = await ComposedMusic({}).look("kept", tmp_path)
    assert (again.state, again.files) == ("done", job.files)
    assert (await ComposedMusic({}).look("never", tmp_path)).state == "failed"


@pytest.mark.parametrize(
    ("mood", "feel"),
    [
        ("calm", "calm"),
        ("Upbeat and modern", "lively"),
        ("dark, tense", "serious"),
        ("calm, a little sad", "calm"),
        ("Sad but playful", "serious"),
        ("something for a report", "calm"),
        ("funny", "calm"),  # only whole words count
    ],
)
def test_the_first_word_that_says_something_decides_the_feel(mood: str, feel: Feel) -> None:
    assert feel_of(mood) == feel


@pytest.mark.asyncio
async def test_the_three_feels_differ(tmp_path: Path) -> None:
    moods = ("calm", "lively", "serious")
    jobs = [await made(8, "one", tmp_path / mood, mood) for mood in moods]
    assert len({job.files[0].path.read_bytes() for job in jobs}) == 3
    # Only the lively one has a shaker, which is heard high up.
    high = [float(np.abs(np.diff(heard(job)[:, 0], n=2)).mean()) for job in jobs]
    assert high[1] > 2 * max(high[0], high[2])


@pytest.mark.asyncio
@pytest.mark.parametrize("seconds", [0.3, 2, 7.3])
async def test_it_is_as_long_as_ordered(seconds: float, tmp_path: Path) -> None:
    assert abs(len(heard(await made(seconds, "one", tmp_path))) - seconds * RATE) <= 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mood", ["calm", "lively", "serious"])
async def test_it_is_heard_on_both_sides_never_cut_off_and_ends_without_a_click(mood: str, tmp_path: Path) -> None:
    sound = heard(await made(12, "one", tmp_path, mood))
    loud = np.sqrt((sound**2).mean(axis=0))
    assert all(0.03 < side < 0.2 for side in loud)  # quiet enough to lie under speech
    assert 0.3 < np.abs(sound).max() < 0.9
    assert np.abs(sound[:48]).max() < 0.01 and np.abs(sound[-48:]).max() < 0.01
    assert np.abs(np.diff(sound, axis=0)).max() < 0.5  # no jump from one moment to the next
    assert np.abs(sound.mean(axis=0)).max() < 0.01


@pytest.mark.asyncio
async def test_a_minute_is_made_fast(tmp_path: Path) -> None:
    start = time.perf_counter()
    job = await made(60, "a-minute", tmp_path, "lively")
    assert time.perf_counter() - start < 20
    assert len(heard(job)) == 60 * RATE


@pytest.mark.asyncio
async def test_more_than_ten_minutes_is_refused(tmp_path: Path) -> None:
    tool, long = ComposedMusic({}), MusicOrder.model_construct(mood="calm", seconds=601.0)
    plan = await tool.plan(long, tmp_path)
    assert plan.why_not == "It can make at most 10 minutes of music."
    job = await tool.start(long, (await tool.plan(MusicOrder(mood="calm", seconds=1), tmp_path)).options[0], "long", tmp_path)
    assert (job.state, job.again) == ("failed", "never")
    assert not list(tmp_path.glob("*.wav"))
