"""One shot of a video, cut from its clip and kept.

A cut depends on its own shot alone. So changing, moving or joining other shots never makes it again.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from secrets import token_hex
from typing import Literal

from salience.studio.edit.ffmpeg import THREADS, FileRefused, Media
from salience.studio.edit.measure import SCENES, SHORT_SECONDS, ClipFacts, Track, scene_changes, stretch, track

# What a kept cut looks like. Another value makes every cut anew.
_MADE_AS = "cut-1 libx264 veryfast crf14"
_ENCODE = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-bf", "0", "-threads", str(THREADS)]
_KEPT = re.compile(r"[0-9a-f]{64}-(\d+)-(\d+)-(\d+)-(\d+)-([0-9a-f]{64})\.mp4")
# How a video's colours are marked, so that every player shows them alike.
HD_COLOURS = "setsar=1,setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    fps: int = 30

    def __post_init__(self) -> None:
        if min(self.width, self.height) < 2 or self.width % 2 or self.height % 2 or self.fps < 1:
            raise ValueError("a frame has an even width and height, and at least one picture a second")


@dataclass(frozen=True)
class CutShot:
    """A stretch of a clip as one shot. `frames` counts pictures of the video, and `focus` is what matters in the
    clip's picture, from (0, 0) at the top left to (1, 1). `join` is how the shot follows the one before.
    """

    clip: Path
    clip_sha256: str
    start_seconds: float
    frames: int
    focus: tuple[float, float] = (0.5, 0.5)
    join: Literal["cut", "crossfade", "dip"] = "cut"
    join_frames: int = 0

    def __post_init__(self) -> None:
        if self.start_seconds < 0 or self.frames < 1 or self.join_frames < 0:
            raise ValueError("a shot starts inside its clip, has at least one picture and cannot join for less than none")


@dataclass(frozen=True)
class Cut:
    """A kept file and what is in it, in pictures: some to skip, spare ones, the shot's own, and spare ones again.

    The spare pictures are the clip's own, from just before and after the shot. A crossfade is made of them.
    """

    path: Path
    skip: int
    before: int
    own: int  # may be a few less than the shot has, when the clip's picture ends early
    after: int
    reused: bool


async def cut_shot(
    media: Media, shot: CutShot, frame: Frame, cache: Path, on_progress: Callable[[float], None] | None = None
) -> Cut:
    """The shot at the video's size and rate, from `cache` when it is there. Raises FileRefused when the clip is unfit."""
    decides = [_MADE_AS, shot.clip_sha256, round(shot.start_seconds * 1e6), shot.frames, shot.focus]
    recipe = hashlib.sha256(json.dumps([*decides, frame.width, frame.height, frame.fps]).encode()).hexdigest()
    kept = await asyncio.to_thread(_kept, cache, recipe)
    if kept is not None:
        return kept
    if await asyncio.to_thread(file_sha256, shot.clip) != shot.clip_sha256:
        raise FileRefused("Its clip is not the file that was chosen.")
    clip = await track(media, shot.clip)
    made = cache / f".cut-{token_hex(8)}.mp4"
    try:
        try:
            before, pictures, said = await _cut(media, clip, shot, frame, frame.fps // 2, made, on_progress)
        except FileRefused:
            # The fault may lie in the spare pictures, which can be done without.
            before, pictures, said = await _cut(media, clip, shot, frame, 0, made, on_progress)
        own = min(shot.frames, pictures - before)
        missing = shot.frames - own
        if missing > SHORT_SECONDS * frame.fps:
            raise FileRefused(f"Its clip ends {missing / frame.fps:.1f} seconds before the shot does.")
        # Spare pictures of another scene would flash up in a crossfade.
        changes = [round(moment * frame.fps) for moment in scene_changes(said)]
        skip = max((at for at in changes if at <= before), default=0)
        after = min([pictures, *(at for at in changes if at >= before + own)]) - before - own
        digest = await asyncio.to_thread(file_sha256, made)
        path = cache / f"{recipe}-{skip}-{before - skip}-{own}-{after}-{digest}.mp4"
        made.replace(path)
        return Cut(path, skip, before - skip, own, after, reused=False)
    finally:
        made.unlink(missing_ok=True)


async def _cut(
    media: Media,
    clip: Track,
    shot: CutShot,
    frame: Frame,
    spare: int,
    out: Path,
    on_progress: Callable[[float], None] | None,
) -> tuple[int, int, tuple[str, ...]]:
    """Make the file. Gives how many spare pictures it starts with, how many it has in all, and what was said."""
    before = min(spare, int(shot.start_seconds * frame.fps + 1e-3))
    wanted = before + shot.frames + spare
    begins = shot.start_seconds - before / frame.fps
    inputs, stretched = stretch(clip, shot.clip, max(0.0, begins), wanted, frame.fps)
    size = f"scale={frame.width}:{frame.height}:flags=lanczos{clip.colours}:out_color_matrix=bt709:out_range=tv"
    look = f"{stretched},{_crop(clip.facts, frame, shot.focus)},{size},format=yuv420p,{HD_COLOURS},{SCENES}"
    hard = 120 + clip.facts.seconds + 30 * wanted / frame.fps
    save = ["-map", "0:V:0", "-vf", look, *_ENCODE, "-g", str(frame.fps), "-map_metadata", "-1", "-bitexact"]
    ran = await media.run(["-xerror", *inputs, *save, out], hard_seconds=hard, on_progress=on_progress)
    return before, ran.frames, ran.said


def _crop(clip: ClipFacts, frame: Frame, focus: tuple[float, float]) -> str:
    """The largest part of the clip's picture with the video's shape, as near to what matters as it can be."""
    wide = min(1.0, frame.width / frame.height * clip.height / clip.width)
    high = min(1.0, frame.height / frame.width * clip.width / clip.height)
    left = min(max(0.0, focus[0] - wide / 2), 1 - wide)
    top = min(max(0.0, focus[1] - high / 2), 1 - high)
    # In shares, because the stored picture can have other numbers than the shown one.
    return f"crop=iw*{wide:.6f}:ih*{high:.6f}:iw*{left:.6f}:ih*{top:.6f}"


def _kept(cache: Path, recipe: str) -> Cut | None:
    for path in sorted(cache.glob(f"{recipe}-*.mp4")):
        name = _KEPT.fullmatch(path.name)
        if name and file_sha256(path) == name[5]:
            skip, before, own, after = map(int, name.groups()[:4])
            return Cut(path, skip, before, own, after, reused=True)
        path.unlink(missing_ok=True)  # damaged since it was made
    return None


def file_sha256(path: Path) -> str:
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError:
        return ""
