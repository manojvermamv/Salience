"""How the studio waits for a tool on this machine that has too much to do just now."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Trouble
from salience.studio.contracts import EyeOrder, Job, PictureFile
from salience.studio.eyes import look_at
from support.studio_bench import NO_WAITS, bench, step
from support.studio_productions import production
from support.studio_standins import Eye

pytestmark = pytest.mark.asyncio


async def asked(folder: Path, busy: int, **answer: Any) -> tuple[Eye, Any, Job]:
    eye = Eye()

    async def hook(_: Any) -> Job | None:
        if len(eye.orders) > busy:
            return None
        return Job(job_id="x", **{"state": "failed", "reason": "It is too busy.", "again": "later"} | answer)

    eye.hook = hook
    on = bench(folder, [eye])
    video = await on.store.create(production())
    picture = PictureFile(sha256="a" * 64, path=folder / "a.jpg")
    job = await step(on, video).ask(EyeOrder(pictures=(picture,), wanted="A robot"), video.settings, folder)
    return eye, on, job


async def test_a_busy_tool_is_waited_for_and_not_called_broken(tmp_path: Path) -> None:
    eye, on, job = await asked(tmp_path, busy=5)
    assert job.state == "done" and len(eye.orders) == 6
    assert await on.rests.resting_until(eye.card.tool_id) is None


async def test_a_tool_that_stays_busy_is_said_to_be(tmp_path: Path) -> None:
    with pytest.raises(Trouble, match="It is too busy."):
        await asked(tmp_path, busy=99)


async def test_others_may_ask_the_eye_while_one_waits_for_it(tmp_path: Path) -> None:
    """A pause can last for minutes, and the eye has nothing to do in it."""
    eye = Eye()
    on = bench(tmp_path, [eye], waits=replace(NO_WAITS, busy_here=(0.3,)))
    video = await on.store.create(production())
    ended: list[str] = []
    picture = tmp_path / "a.jpg"
    picture.write_bytes(b"a picture")

    async def hook(order: Any) -> Job | None:
        is_first_try = order.wanted == "slow" and len([one for one in eye.orders if one.wanted == "slow"]) == 1
        return Job(job_id="x", state="failed", reason="Busy.", again="later") if is_first_try else None

    async def ask(wanted: str, after: float) -> None:
        await asyncio.sleep(after)
        await look_at(step(on, video), video, picture, wanted, tmp_path)
        ended.append(wanted)

    eye.hook = hook
    await asyncio.gather(ask("slow", 0), ask("quick", 0.05))
    assert ended == ["quick", "slow"] and not on.eye.locked()


@pytest.mark.parametrize("resting", [False, True])
async def test_no_wait_goes_beyond_the_time_of_its_step(tmp_path: Path, resting: bool) -> None:
    eye = Eye()

    async def busy(_: Any) -> Job:
        return Job(job_id="x", state="failed", reason="It is too busy.", again="later")

    eye.hook = busy
    on = bench(tmp_path, [eye], waits=replace(NO_WAITS, busy=(300.0,), busy_here=(300.0,)))
    if resting:
        await on.rests.failed(eye.card.tool_id, 3600)
    video = await on.store.create(production())
    at = step(on, video)
    at.ends = time.monotonic() + 120
    order = EyeOrder(pictures=(PictureFile(sha256="a" * 64, path=tmp_path / "a.jpg"),), wanted="A robot")
    async with asyncio.timeout(5):
        with pytest.raises(Trouble):
            await at.ask(order, video.settings, tmp_path)


async def test_a_turn_with_the_eye_is_not_waited_for_beyond_that_time_either(tmp_path: Path) -> None:
    on = bench(tmp_path, [Eye()])
    video = await on.store.create(production())
    at = step(on, video)
    at.ends = time.monotonic() + 60.2
    order = EyeOrder(pictures=(PictureFile(sha256="a" * 64, path=tmp_path / "a.jpg"),), wanted="A robot")
    async with on.eye, asyncio.timeout(5):
        with pytest.raises(Trouble, match="busy with another"):
            await at.ask(order, video.settings, tmp_path)


async def test_a_tool_that_breaks_is_not_waited_for(tmp_path: Path) -> None:
    with pytest.raises(Trouble, match="It is too busy."):
        await asked(tmp_path, busy=3, again="now")
