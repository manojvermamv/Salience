"""Scenes in space, drawn with three.js by the Chrome of this computer, for shots that somebody chose one for.

It is free and asks nobody anything: three.js lies beside it, the browser is given an empty page and no way out, and the
only words in a picture are pieces of the ones that were checked. What may be shown is decided in
`salience.studio.scenes`; here it is only drawn. The same order gives the same pictures.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from functools import cache
from hashlib import sha256
from math import ceil
from pathlib import Path
from typing import Any

from salience.studio.browser import BrowserFailed, BrowserMissing, Page, find_browser, open_page
from salience.studio.contracts import (
    Camera,
    Cancelled,
    Charge,
    GraphicWords,
    Job,
    Limits,
    Option,
    Order,
    Plan,
    ShotOrder,
    ToolCard,
)
from salience.studio.edit.editlist import Frame, frame_for
from salience.studio.edit.ffmpeg import THREADS, EditFailed, Media, MediaMissing, find_media
from salience.studio.edit.shots import HD_COLOURS
from salience.studio.placing import safe_lines
from salience.studio.scenes import SCENES, CannotBeShown, Scene, drawn, why_not
from salience.studio.tools.http import file_tag, save_first
from salience.studio.tools.recorded import job_done, job_failed

LONGEST_SECONDS = 60.0
LABEL = "GRAPHIC"  # as on every other graphic
# What is drawn beside the words, where somebody could take it for more than it is.
_ALSO = {"object": "SIMPLE MODEL", "orbit": "NOT TO SCALE", "timeline": "NOT TO SCALE"}

_STAGE = Path(__file__).parent.parent / "stage"
_SCRIPTS = ("three-0.188.0.min.js", "stage.js", "scenes.js")
_AT_ONCE = 3  # pictures that the browser is asked for ahead: one is packed while the next one is drawn
_START_SECONDS, _SECONDS_A_SECOND = 45.0, 8.0  # many times what a quiet computer needs
# The pictures come as JPEG files, whose colours are described otherwise than those of a video.
_AS_VIDEO = (
    "scale=in_color_matrix=bt601:in_range=pc:out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,"
    f"format=yuv420p,{HD_COLOURS}"
)
_ENCODE = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-threads", str(THREADS)]


class ThreeScene:
    def __init__(self, environment: Mapping[str, str]) -> None:
        self._environment = environment
        self._one = asyncio.Lock()  # a browser takes several hundred MB, so there is never a second one

    @property
    def card(self) -> ToolCard:
        return ToolCard(
            tool_id="three-scene",
            version="1",
            name="Scenes in space",
            ability="shot",
            origin="graphic",
            limits=Limits(max_seconds=LONGEST_SECONDS, scenes=tuple(one.scene for one in SCENES)),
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
        if not isinstance(order, ShotOrder):
            return Plan(why_not=f"{self.card.name} cannot do this kind of work.")
        why = self.beyond(order)
        if why is not None:
            return Plan(why_not=why)
        assert order.scene is not None
        differs = []
        if order.camera != Camera():
            differs.append("A scene has a camera of its own, so the one that was asked for is left out.")
        if order.first_frame is not None or order.last_frame is not None:
            differs.append("A scene cannot begin or end on a given picture, so that is left out.")
        settings = {"graphic": True, "scene": order.scene.model_dump(mode="json")}
        return Plan(options=(Option(settings=settings, price_micros=0, differs=tuple(differs), seconds=order.seconds),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if not isinstance(order, ShotOrder):
            return job_failed(key, f"{self.card.name} cannot do this kind of work.", "never")
        why = self.beyond(order)
        if why is not None:
            return job_failed(key, why, "never")
        # The first order for a key is the one that counts, so a repeat cannot end in another clip.
        save_first(_note(key, out_dir), order.model_dump_json().encode())
        return await self._finish(key, out_dir)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        if not _note(job_id, out_dir).is_file():
            return job_failed(job_id, "This scene has not been drawn yet.", "now")
        return await self._finish(job_id, out_dir)

    async def cancel(self, job_id: str) -> Cancelled:
        return Cancelled(result="too_late")

    async def aclose(self) -> None:
        """Nothing is kept open between calls."""

    def beyond(self, order: ShotOrder) -> str | None:
        """Why this cannot be drawn, or None when it can."""
        if order.characters or order.pictures:
            return "A scene cannot show the characters of this video."
        if order.seconds > LONGEST_SECONDS:
            return f"A scene can last for at most {LONGEST_SECONDS:g} seconds."
        if order.scene is None:
            return "No scene was chosen for this shot."
        if order.words is None:
            return "Nothing is said over this shot that a scene could show."
        return why_not(order.scene, order.words.text)

    def stage(self, order: ShotOrder) -> dict[str, Any]:
        """All that the page is told. Raises CannotBeShown when the words do not allow the scene."""
        assert order.scene is not None and order.words is not None
        return stage_order(order.scene, order.words, frame_for(order.aspect), order.seconds)

    async def _finish(self, key: str, out_dir: Path) -> Job:
        """The clip of a job, made now unless it is there already."""
        clip = out_dir / f"scene-{file_tag(key)}.mp4"
        async with self._one:
            if clip.is_file():
                return job_done(key, clip, "video/mp4")
            order = ShotOrder.model_validate_json(_note(key, out_dir).read_bytes())
            try:
                media, browser = find_media(self._environment), find_browser(self._environment)
                await film(media, browser, self.stage(order), order.seconds, clip)
            except (CannotBeShown, BrowserMissing, BrowserFailed, MediaMissing, EditFailed) as problem:
                return job_failed(key, str(problem), "never" if isinstance(problem, CannotBeShown) else "later")
        return job_done(key, clip, "video/mp4")


async def film(media: Media, browser: Path, order: Mapping[str, Any], seconds: float, out: Path) -> None:
    """Draw what the stage is told picture by picture, and put them together."""
    media.require_space(out.parent, order["frames"] * 1_000_000)
    pictures = out.with_suffix(".mjpeg")
    try:
        async with open_page(browser, seconds=_START_SECONDS + _SECONDS_A_SECOND * seconds) as page:
            await prepared(page, order)
            with pictures.open("wb") as file:
                async for picture in drawn_ahead(page, [f"picture({number})" for number in range(order["frames"])]):
                    file.write(picture)
        kind = ["-protocol_whitelist", "file", "-f", "mjpeg", "-framerate", str(order["fps"])]
        save = ["-map_metadata", "-1", "-movflags", "+faststart", "-video_track_timescale", "15360"]
        await media.run([*kind, "-i", pictures, "-an", "-vf", _AS_VIDEO, *_ENCODE, *save, out], hard_seconds=60 + 6 * seconds)
    finally:
        pictures.unlink(missing_ok=True)


def stage_order(scene: Scene, words: GraphicWords, frame: Frame, seconds: float) -> dict[str, Any]:
    """All that the page is told about a scene."""
    label = " · ".join([LABEL, *([_ALSO[scene.scene]] if scene.scene in _ALSO else [])])
    text = " ".join(words.text.split())
    return plain_order(words, frame, seconds) | {
        "scene": scene.scene, "label": label, "drawn": drawn(scene, text), "plain": False,
    }  # fmt: skip


def side_of(width: int, height: int) -> float:
    """What is kept free at either side."""
    return width * (0.06 if height / width > 1.6 else 0.05)


def plain_order(words: GraphicWords, frame: Frame, seconds: float) -> dict[str, Any]:
    """What the page is told about the words alone, with no scene beside them."""
    top, bottom = safe_lines(frame)
    text, tag = " ".join(words.text.split()), sha256(words.text.encode()).hexdigest()[:24]
    turn = 0
    for letter in tag:
        turn = (turn * 31 + ord(letter)) % 1000
    return {
        "scene": "plain",
        "label": LABEL,
        "drawn": {},
        "plain": True,
        "words": {"text": text, "source": " ".join(words.source.split())},
        "width": frame.width,
        "height": frame.height,
        "fps": frame.fps,
        "frames": ceil(round(seconds * frame.fps, 6)),
        "hue": 0.52 + turn / 1000 * 0.12,  # the same for a text as on the Mac's own graphics
        "seed": int(tag[:8], 16),
        "safe": {"top": top, "bottom": bottom, "side": side_of(frame.width, frame.height)},
    }


async def prepared(page: Page, order: Mapping[str, Any]) -> None:
    """Set the scene up. Nothing may be written on it that is not in the words."""
    for name in _SCRIPTS:
        await page.js(stage_script(name))
    written = await page.js(f"prepare({json.dumps(order)})")
    text, source, label = order["words"]["text"], order["words"]["source"], order["label"]
    beside = [one for one in written if one not in (label, source) and one.casefold() not in text.casefold()]
    if beside or label not in written or text not in written or (source and source not in written):
        raise BrowserFailed("The scene did not come out with the words that were checked.")


async def drawn_ahead(page: Page, calls: Sequence[str]) -> AsyncIterator[bytes]:
    """The picture that each call of the page's script gives, in order. The next ones are asked for ahead."""
    waiting: list[asyncio.Task[Any]] = []
    try:
        for call in calls:
            waiting.append(asyncio.create_task(page.js(call)))
            if len(waiting) > _AT_ONCE:
                yield base64.b64decode(await waiting.pop(0))
        while waiting:
            yield base64.b64decode(await waiting.pop(0))
    finally:
        for one in waiting:
            one.cancel()
        await asyncio.gather(*waiting, return_exceptions=True)


@cache
def stage_script(name: str) -> str:
    return (_STAGE / name).read_text(encoding="utf-8")


def _note(key: str, out_dir: Path) -> Path:
    return out_dir / f"scene-{file_tag(key)}.json"
