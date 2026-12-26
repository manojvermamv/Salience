"""Draws slides with the browser of this computer, on macOS and Linux alike. It is free and asks nobody anything."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Mapping, Sequence
from hashlib import sha256
from typing import Any

from salience.studio.browser import BrowserFailed, BrowserMissing, find_browser, open_page
from salience.studio.slides import HEIGHT, LETTERS, MARGIN, WIDTH, Drawn, Slide
from salience.studio.tools.three_scene import stage_script

_START_SECONDS, _SECONDS_A_SLIDE = 45.0, 3.0  # many times what a quiet computer needs


class BrowserSlides:
    def __init__(self, environment: Mapping[str, str]) -> None:
        self._environment = environment
        self._one = asyncio.Lock()  # a browser takes several hundred MB, so there is never a second one for slides

    async def check(self) -> str | None:
        try:
            find_browser(self._environment)
        except BrowserMissing as missing:
            return str(missing)
        return None

    async def draw(self, slides: Sequence[Slide]) -> tuple[Drawn, ...]:
        browser, drawn = find_browser(self._environment), []
        hue = _hue(slides[0].says)
        seconds = _START_SECONDS + _SECONDS_A_SLIDE * len(slides)
        async with self._one, open_page(browser, seconds=seconds) as page:
            await page.js(stage_script("slides.js"))
            for number, one in enumerate(slides, 1):
                made = await page.js(f"slide({json.dumps(_told(one, number, len(slides), hue))})")
                if not isinstance(made, dict) or not made.get("file"):
                    raise BrowserFailed("The browser could not draw this.")
                drawn.append(Drawn(picture=base64.b64decode(made["file"]), letters=made["letters"]))
        return tuple(drawn)


def _told(slide: Slide, number: int, count: int, hue: float) -> dict[str, Any]:
    return {
        "kind": slide.kind,
        "texts": [{"role": role, "text": text} for role, text in slide.texts],
        "number": number,
        "count": count,
        "width": WIDTH,
        "height": HEIGHT,
        "margin": MARGIN,
        "sizes": {role: letters._asdict() for role, letters in LETTERS.items()},
        "hue": hue,
    }


def _hue(words: str) -> float:
    """One colour for a whole deck, the same each time, out of those that the graphics have."""
    return 0.52 + int(sha256(words.encode()).hexdigest()[:6], 16) / 0xFFFFFF * 0.12
