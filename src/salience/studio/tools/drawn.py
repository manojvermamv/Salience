"""Captions and plain graphics drawn with the browser of this computer, wherever it runs.

A Mac has its own tools for both. These are for Linux, and for whoever wants the same look on either. They are free and
ask nobody anything, and stand on the same stage as `three-scene`.
"""

from __future__ import annotations

import asyncio
import base64
import json
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from salience.studio.browser import BrowserFailed, BrowserMissing, find_browser, open_page
from salience.studio.contracts import (
    Camera,
    Cancelled,
    Charge,
    Job,
    MadeFile,
    Option,
    Order,
    Plan,
    ShotOrder,
    TitlesOrder,
    ToolCard,
)
from salience.studio.edit.editlist import Frame, frame_for
from salience.studio.placing import safe_lines
from salience.studio.tools.http import file_tag, save_first
from salience.studio.tools.recorded import job_failed
from salience.studio.tools.three_scene import LONGEST_SECONDS, ThreeScene, plain_order, side_of, stage_script

# Characters that leave nothing to see.
UNSEEN = frozenset({"Cc", "Cf", "Zs", "Zl", "Zp", "Mn", "Me"})
_START_SECONDS, _SECONDS_A_CARD = 45.0, 2.0


class DrawnGraphic(ThreeScene):
    """What is said, with who says it, on the stage of the scenes but with no scene on it."""

    @property
    def card(self) -> ToolCard:
        card = super().card
        limits = card.limits.model_copy(update={"scenes": ()})
        return card.model_copy(update={"tool_id": "drawn-graphic", "name": "A graphic from the browser", "limits": limits})

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, ShotOrder):
            return Plan(why_not=f"{self.card.name} cannot do this kind of work.")
        why = self.beyond(order)
        if why is not None:
            return Plan(why_not=why)
        differs = []
        if order.camera != Camera() or order.first_frame is not None or order.last_frame is not None:
            differs.append("A graphic has no camera and no given pictures, so what was asked of them is left out.")
        return Plan(options=(Option(settings={"graphic": True}, price_micros=0, differs=tuple(differs), seconds=order.seconds),))

    def beyond(self, order: ShotOrder) -> str | None:
        if order.words is None or not order.words.text.strip():
            return "Nothing is said over this shot that a graphic could show."
        if order.characters or order.pictures:
            return "A graphic cannot show the characters of this video."
        if order.seconds > LONGEST_SECONDS:
            return f"A graphic can last for at most {LONGEST_SECONDS:g} seconds."
        return None

    def stage(self, order: ShotOrder) -> dict[str, Any]:
        assert order.words is not None
        return plain_order(order.words, frame_for(order.aspect), order.seconds)


class DrawnTitles:
    def __init__(self, environment: Mapping[str, str]) -> None:
        self._environment = environment
        self._one = asyncio.Lock()

    @property
    def card(self) -> ToolCard:
        return ToolCard(
            tool_id="drawn-titles",
            version="1",
            name="Lettering from the browser",
            ability="titles",
            charge=Charge(kind="free"),
            cancel="never",
            same_key_same_job=True,
            quiet_seconds=900,
        )

    async def check(self) -> str | None:
        try:
            find_browser(self._environment)
        except BrowserMissing as missing:
            return str(missing)
        return None

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, TitlesOrder):
            return Plan(why_not=f"{self.card.name} cannot do this kind of work.")
        if any(all(unicodedata.category(letter) in UNSEEN for letter in card.text) for card in order.cards):
            return Plan(why_not="One of the cards has no text on it.")
        return Plan(options=(Option(settings={"look": "white with a soft dark outline"}, price_micros=0),))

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
        order = TitlesOrder.model_validate_json(_note(key, out_dir).read_bytes())
        files = [out_dir / f"titles-{file_tag(key)}-{number:03}.png" for number in range(1, len(order.cards) + 1)]
        async with self._one:
            if not all(file.is_file() for file in files):
                try:
                    why = await self._draw(order, files)
                except (BrowserMissing, BrowserFailed) as problem:
                    return job_failed(key, str(problem), "later")
                if why is not None:
                    return job_failed(key, why, "never")
        return Job(
            job_id=key, state="done", charged_micros=0,
            files=tuple(MadeFile(path=file, media_type="image/png") for file in files),
        )  # fmt: skip

    async def _draw(self, order: TitlesOrder, files: list[Path]) -> str | None:
        """Every card as a file, or why one cannot be. Nothing is kept unless all of them could be drawn."""
        safe = safe_area(order.width, order.height)
        drawn: list[bytes] = []
        seconds = _START_SECONDS + _SECONDS_A_CARD * len(order.cards)
        async with open_page(find_browser(self._environment), seconds=seconds) as page:
            await page.js(stage_script("titles.js"))
            for card in order.cards:
                text = "\n".join(line for line in (" ".join(one.split()) for one in card.text.splitlines()) if line)
                told = {"text": text, "role": card.role, "width": order.width, "height": order.height, "safe": safe}
                made = await page.js(f"lettered({json.dumps(told)})")
                if made is None:
                    return f"A text of {len(card.text)} characters does not fit in a picture this small."
                if "".join("".join(made["lines"]).split()) != "".join(text.split()):
                    raise BrowserFailed("The lettering did not come out with the words that were given.")
                drawn.append(base64.b64decode(made["file"]))
        for file, picture in zip(files, drawn, strict=True):
            save_first(file, picture)
        return None


def safe_area(width: int, height: int) -> dict[str, float]:
    """Where lettering may stand, since no phone app covers it there with its own buttons and text."""
    top, bottom = (
        safe_lines(Frame(width, height))
        if not (width % 2 or height % 2)
        else (round(height * 0.05), round(height * 0.95))
    )
    return {"top": top, "bottom": bottom, "side": side_of(width, height)}


def _note(key: str, out_dir: Path) -> Path:
    return out_dir / f"titles-{file_tag(key)}.json"
