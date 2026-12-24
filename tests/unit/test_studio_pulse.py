"""A step is stopped when nothing moves, and only then."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from salience.studio.edit.ffmpeg import find_media
from salience.studio.pulse import NothingMoved, Pulse, heard_by, watched
from support.studio_clips import needs_ffmpeg

pytestmark = pytest.mark.asyncio


async def test_a_step_that_goes_quiet_is_ended_before_the_failure_is_told() -> None:
    ended: list[str] = []

    async def hangs() -> None:
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.02)
            ended.append("ended")

    with pytest.raises(NothingMoved) as failure:
        await watched(hangs(), Pulse(quiet_seconds=0.05), beat=lambda: None, every=0.01)
    assert ended == ["ended"]
    assert "Nothing has moved" in str(failure.value)


async def test_a_step_that_moves_may_take_as_long_as_it_needs() -> None:
    pulse = Pulse(quiet_seconds=0.1)

    async def slow() -> str:
        for _ in range(10):
            await asyncio.sleep(0.03)
            pulse.moved()
        return "made"

    assert await watched(slow(), pulse, beat=lambda: None, every=0.01) == "made"


async def test_a_quiet_tool_gets_the_time_its_card_asks_for_and_no_one_else_does() -> None:
    pulse = Pulse(quiet_seconds=0.05)

    async def step(patient: bool) -> str:
        with pulse.patience(0.5 if patient else 0.01):
            await asyncio.sleep(0.2)
        return "made"

    assert await watched(step(True), pulse, beat=lambda: None, every=0.01) == "made"
    with pytest.raises(NothingMoved):
        await watched(step(False), pulse, beat=lambda: None, every=0.01)


async def test_the_clock_starts_anew_when_a_quiet_tool_has_answered() -> None:
    pulse = Pulse(quiet_seconds=0.1)

    async def step() -> str:
        with pulse.patience(0.5):
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.05)
        return "made"

    assert await watched(step(), pulse, beat=lambda: None, every=0.01) == "made"


async def test_it_beats_while_it_waits_and_stops_beating_with_the_step() -> None:
    beats: list[int] = []
    await watched(asyncio.sleep(0.1), Pulse(), beat=lambda: beats.append(1), every=0.01)
    told = len(beats)
    assert told >= 3
    await asyncio.sleep(0.05)
    assert len(beats) == told


async def test_a_stop_reaches_the_step_and_waits_until_it_has_ended() -> None:
    ended: list[str] = []

    async def step() -> None:
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.02)
            ended.append("ended")

    watching = asyncio.create_task(watched(step(), Pulse(), beat=lambda: None, every=0.01))
    await asyncio.sleep(0.03)
    watching.cancel()
    with pytest.raises(asyncio.CancelledError):
        await watching
    assert ended == ["ended"]


async def test_a_hard_limit_ends_even_a_step_that_moves() -> None:
    pulse = Pulse()

    async def endless() -> None:
        while True:
            pulse.moved()
            await asyncio.sleep(0.01)

    with pytest.raises(NothingMoved, match="longer than"):
        await watched(endless(), pulse, beat=lambda: None, every=0.01, hard_seconds=0.05)


async def test_what_is_being_done_is_told_and_counts_as_a_move() -> None:
    told: list[str] = []

    async def tell(sentence: str) -> None:
        told.append(sentence)

    pulse = Pulse(tell, quiet_seconds=0.1)

    async def step() -> None:
        for number in range(5):
            await asyncio.sleep(0.05)
            await pulse.doing(f"Making shot {number}.")

    await watched(step(), pulse, beat=lambda: None, every=0.01)
    assert told[-1] == "Making shot 4."


@needs_ffmpeg
async def test_every_run_of_ffmpeg_counts_as_moving(tmp_path: Path) -> None:
    pulse = Pulse()
    before = pulse.moves
    media = heard_by(find_media(os.environ), pulse)
    made = tmp_path / "clip.mp4"
    await media.run(["-f", "lavfi", "-i", "testsrc2=s=64x64:r=30:d=2", made], hard_seconds=30)
    assert made.is_file() and pulse.moves > before
