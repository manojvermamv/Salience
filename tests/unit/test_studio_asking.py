"""How the studio waits for a tool on this machine that has too much to do just now."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Trouble
from salience.studio.contracts import EyeOrder, Job, PictureFile
from support.studio_bench import bench, step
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


async def test_a_tool_that_breaks_is_not_waited_for(tmp_path: Path) -> None:
    with pytest.raises(Trouble, match="It is too busy."):
        await asked(tmp_path, busy=3, again="now")
