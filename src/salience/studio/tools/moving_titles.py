"""Lettering that moves, drawn with the browser of this computer: captions in which the word that is spoken now is lit,
and headlines that come and leave.

It is free and asks nobody anything. Only the pictures that differ from the one before are drawn, and each is worked out
from its number alone, so the same order gives the same clip.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from math import ceil
from pathlib import Path
from typing import Any

from salience.studio.browser import BrowserFailed, BrowserMissing, Page, find_browser, open_page
from salience.studio.contracts import Cancelled, Charge, Job, MotionOrder, MovingText, Option, Order, Plan, ToolCard
from salience.studio.edit.ffmpeg import EditFailed, Media, MediaMissing, find_media
from salience.studio.tools.drawn import UNSEEN
from salience.studio.safe import safe_area
from salience.studio.tools.http import file_tag, save_first
from salience.studio.tools.recorded import job_done, job_failed
from salience.studio.tools.three_scene import drawn_ahead, stage_script

_SCRIPTS = ("titles.js", "moving.js")
_START_SECONDS, _SECONDS_A_SECOND = 45.0, 6.0  # many times what a quiet computer needs
_BYTES_A_PICTURE = 200_000


class _TooSmall(ValueError):
    """`str()` is a sentence for a person."""


class MovingTitles:
    def __init__(self, environment: Mapping[str, str]) -> None:
        self._environment = environment
        self._one = asyncio.Lock()

    @property
    def card(self) -> ToolCard:
        return ToolCard(
            tool_id="moving-titles",
            version="1",
            name="Moving lettering from the browser",
            ability="motion",
            charge=Charge(kind="free"),
            cancel="never",
            same_key_same_job=True,
            quiet_seconds=900,
        )

    async def check(self) -> str | None:
        try:
            find_media(self._environment)
            find_browser(self._environment)
        except (MediaMissing, BrowserMissing) as missing:
            return str(missing)
        return None

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, MotionOrder):
            return Plan(why_not=f"{self.card.name} cannot do this kind of work.")
        if any(all(unicodedata.category(letter) in UNSEEN for letter in one.text) for one in order.texts):
            return Plan(why_not="One of the texts has nothing to see.")
        return Plan(options=(Option(settings={"look": order.look}, price_micros=0, seconds=order.seconds),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        plan = await self.plan(order, out_dir)
        if plan.why_not is not None:
            return job_failed(key, plan.why_not, "never")
        # The first order for a key is the one that counts.
        save_first(_note(key, out_dir), order.model_dump_json().encode())
        return await self._finish(key, out_dir)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        if not _note(job_id, out_dir).is_file():
            return job_failed(job_id, "This lettering has not been drawn yet.", "now")
        return await self._finish(job_id, out_dir)

    async def cancel(self, job_id: str) -> Cancelled:
        return Cancelled(result="too_late")

    async def aclose(self) -> None:
        """Nothing is kept open between calls."""

    async def _finish(self, key: str, out_dir: Path) -> Job:
        clip = out_dir / f"moving-{file_tag(key)}.mov"
        async with self._one:
            if not clip.is_file():
                order = MotionOrder.model_validate_json(_note(key, out_dir).read_bytes())
                try:
                    await _film(find_media(self._environment), find_browser(self._environment), order, clip)
                except _TooSmall as why:
                    return job_failed(key, str(why), "never")
                except (BrowserMissing, BrowserFailed, MediaMissing, EditFailed) as problem:
                    return job_failed(key, str(problem), "later")
        return job_done(key, clip, "video/quicktime")


def told(order: MotionOrder) -> dict[str, Any]:
    """All that the page is told. The pictures that a text is on are counted as the edit counts them."""

    def text_of(one: MovingText) -> dict[str, Any]:
        first = round(one.start_ms * order.fps / 1000)
        return one.model_dump(mode="json", include={"words", "place"}) | {
            "text": "\n".join(line for line in (" ".join(part.split()) for part in one.text.splitlines()) if line),
            "first": first,
            "end": max(first + 1, round(one.end_ms * order.fps / 1000)),
        }

    return {
        **order.model_dump(mode="json", include={"role", "look", "width", "height", "fps"}),
        "frames": ceil(round(order.seconds * order.fps, 6)),
        "safe": asdict(safe_area(order.width, order.height)),
        "texts": [text_of(one) for one in order.texts],
    }


async def set_up(page: Page, order: MotionOrder) -> list[list[str]]:
    """Lay every text out, and give back its lines. They have to have the words that were given and no others."""
    for name in _SCRIPTS:
        await page.js(stage_script(name))
    lines: list[list[str] | None] = await page.js(f"arrange({json.dumps(told(order))})")
    for one, found in zip(order.texts, lines, strict=True):
        if found is None:
            raise _TooSmall(f"A text of {len(one.text)} characters does not fit in a picture this small.")
        if "".join("".join(found).split()) != "".join(one.text.split()):
            raise BrowserFailed("The lettering did not come out with the words that were given.")
    return [found for found in lines if found is not None]


async def _film(media: Media, browser: Path, order: MotionOrder, out: Path) -> None:
    """Draw the pictures that differ, and put them together as they are, each for as long as it stays."""
    frames = told(order)["frames"]
    with tempfile.TemporaryDirectory(prefix="moving-") as made_in:
        folder = Path(made_in)
        async with open_page(browser, seconds=_START_SECONDS + _SECONDS_A_SECOND * order.seconds) as page:
            await set_up(page, order)
            numbers: list[int] = await page.js("changes()")
            media.require_space(folder, 2 * len(numbers) * _BYTES_A_PICTURE)
            at = 0
            async for picture in drawn_ahead(page, [f"pictureOf({number})" for number in numbers]):
                (folder / f"{at}.png").write_bytes(picture)
                at += 1
        listed = folder / "list.ffconcat"
        listed.write_text(_list(numbers, frames, order.fps), encoding="ascii")
        given: list[str | Path] = ["-f", "concat", "-safe", "0", "-protocol_whitelist", "file", "-i", listed]
        save = ["-map", "0:v:0", "-c", "copy", "-map_metadata", "-1", "-video_track_timescale", str(512 * order.fps)]
        await media.run([*given, *save, out], hard_seconds=60 + 6 * order.seconds)


def _list(numbers: Sequence[int], frames: int, fps: int) -> str:
    lines = ["ffconcat version 1.0"]
    for at, (number, following) in enumerate(zip(numbers, [*numbers[1:], frames], strict=True)):
        lines += [f"file {at}.png", f"option framerate {fps}", f"duration {(following - number) / fps:.6f}"]
    return "\n".join(lines) + "\n"


def _note(key: str, out_dir: Path) -> Path:
    return out_dir / f"moving-{file_tag(key)}.json"
