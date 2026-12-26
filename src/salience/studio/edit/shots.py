"""One shot of a video, cut from its clip and kept.

A cut depends on its own shot alone. So changing, moving or joining other shots never makes it again.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from secrets import token_hex

from salience.studio.edit.editlist import CutShot, Frame
from salience.studio.edit.ffmpeg import THREADS, FileRefused, Media
from salience.studio.edit.measure import (
    SCENES,
    SHORT_SECONDS,
    ClipFacts,
    Track,
    mend_lines,
    scene_changes,
    stretch,
    track,
)

# What a kept cut looks like. Another value makes every cut anew. The version of FFmpeg is left out on purpose: a newer
# one would otherwise change every shot that nobody asked to change.
_MADE_AS = "cut-2 libx264 veryfast crf14"
_ENCODE = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-bf", "0", "-threads", str(THREADS)]
_KEPT = re.compile(r"[0-9a-f]{64}-(\d+)-(\d+)-(\d+)-(\d+)-([0-9a-f]{64})\.mp4")
# How a video's colours are marked, so that every player shows them alike.
HD_COLOURS = "setsar=1,setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"


_BLUR, _DARK = 0.05, 0.42  # of the copy behind a whole picture: a share of its width, and of its brightness


@dataclass(frozen=True)
class Cut:
    """A kept file and what is in it, in pictures: some to skip, spare ones, the shot's own, and spare ones again.

    The spare pictures are the clip's own, from just before and after the shot. A join in which both shots are seen is made of them.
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
    """The shot at the video's size and rate, from `cache` when it is there. Raises FileRefused for an unfit clip."""
    cut = await _cut_or_kept(media, shot, frame, cache, on_progress)
    if shot.proved is None:
        return cut
    begins, ends = shot.proved
    before = min(cut.before, max(0, int((shot.start_seconds - begins) * frame.fps + 1e-3)))
    after = min(cut.after, max(0, int((ends - shot.start_seconds) * frame.fps + 1e-3) - cut.own))
    return replace(cut, skip=cut.skip + cut.before - before, before=before, after=after)


async def _cut_or_kept(
    media: Media, shot: CutShot, frame: Frame, cache: Path, on_progress: Callable[[float], None] | None
) -> Cut:
    decides = [_MADE_AS, shot.clip_sha256, round(shot.start_seconds * 1e6), shot.frames]
    decides += [round(place * 1e6) for place in shot.focus]
    if shot.framing != "fill":  # so that cuts from before there were others stay valid
        decides += [shot.framing, *([shot.top] if shot.top is not None else [])]
        decides += [round(shot.share * 1e6)] if shot.share != 1 else []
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
    begins = max(0.0, shot.start_seconds - before / frame.fps)
    lines = await mend_lines(media, clip, shot.clip, begins, wanted / frame.fps)
    inputs, stretched = stretch(clip, shot.clip, begins, wanted, frame.fps, first=lines)
    shown = as_shown(clip, frame, shot.focus) if shot.framing == "fill" else shown_whole(clip, frame, shot.top, shot.share)
    look = f"{stretched},{shown},{SCENES}"
    hard = 120 + clip.facts.seconds + 30 * wanted / frame.fps
    save = ["-map", "0:V:0", "-vf", look, *_ENCODE, "-g", str(frame.fps), "-map_metadata", "-1", "-bitexact"]
    ran = await media.run(["-xerror", *inputs, *save, out], hard_seconds=hard, on_progress=on_progress)
    return before, ran.frames, ran.said


def kept_share(clip: ClipFacts, frame: Frame) -> tuple[float, float]:
    """How much of the clip's picture a video keeps, across and down: the largest part that has the video's shape."""
    wide = min(1.0, frame.width / frame.height * clip.height / clip.width)
    high = min(1.0, frame.height / frame.width * clip.width / clip.height)
    return wide, high


def as_shown(clip: Track, frame: Frame, focus: tuple[float, float]) -> str:
    """The filters that make a clip's picture into the video's: its part, its size and its colours. The eye is shown
    what these make too, in a smaller frame, so that it judges what will be seen."""
    return f"{crop_at(clip.facts, frame, focus)},{sized(clip, frame.width, frame.height)}"


def whole_size(clip: ClipFacts, frame: Frame, share: float = 1.0) -> tuple[int, int]:
    """How large all of a clip's picture is in a video that shows it whole, or shows it at a `share` of that size."""
    wide, high = kept_share(clip, frame)  # what does not fit across makes it less high, and the other way round
    return 2 * round(frame.width * high * share / 2), 2 * round(frame.height * wide * share / 2)


def sharp_part(
    clip: ClipFacts, frame: Frame, top: int | None = None, share: float = 1.0
) -> tuple[int, int, int, int]:
    """Where in the video `shown_whole` puts the picture itself: from which point across and down, how wide and high."""
    width, height = whole_size(clip, frame, share)
    return (frame.width - width) // 2, (frame.height - height) // 2 if top is None else top, width, height


def shown_whole(clip: Track, frame: Frame, top: int | None = None, share: float = 1.0) -> str:
    """The filters that show all of a clip's picture in the middle, or with its first line at `top`, over an enlarged,
    soft and dark copy of itself that fills the frame. So nothing is lost, and nothing but the picture itself draws
    the eye."""
    width, height = whole_size(clip.facts, frame, share)
    # The copy is blurred while it is small, which takes a fraction of the time and looks the same.
    small = Frame(max(2, 2 * round(frame.width / 16)), max(2, 2 * round(frame.height / 16)))
    fills = f"crop='min(iw,ih*{frame.width}/{frame.height})':'min(ih,iw*{frame.height}/{frame.width})'"
    soft = f"scale={small.width}:{small.height}:flags=area,gblur=sigma={_BLUR * small.width:.2f}"
    dark = f"lutyuv=y=16+(val-16)*{_DARK}"
    return (
        f"{sized(clip, width, height)},split[front][copy];"
        f"[copy]{fills},{soft},{dark},scale={frame.width}:{frame.height}:flags=bicubic,setsar=1[behind];"
        f"[behind][front]overlay=(W-w)/2:{'(H-h)/2' if top is None else top}:format=yuv420,format=yuv420p,{HD_COLOURS}"
    )


def sized(clip: Track, width: int, height: int) -> str:
    """The filters that give a clip's picture its size and the colours of the video, whatever it says of its own."""
    size = f"scale={width}:{height}:flags=lanczos{clip.colours}:out_color_matrix=bt709:out_range=tv"
    return f"{size},format=yuv420p,{HD_COLOURS}"


def crop_at(clip: ClipFacts, frame: Frame, focus: tuple[float, float]) -> str:
    """The filter for that part, as near to what matters as it can be."""
    wide, high = kept_share(clip, frame)
    left = min(max(0.0, focus[0] - wide / 2), 1 - wide)
    top = min(max(0.0, focus[1] - high / 2), 1 - high)
    # In shares, because the stored picture can have other numbers than the shown one.
    return f"crop=iw*{wide:.6f}:ih*{high:.6f}:iw*{left:.6f}:ih*{top:.6f}"


def _kept(cache: Path, recipe: str) -> Cut | None:
    for path in sorted(cache.glob(f"{recipe}-*.mp4")):
        name = _KEPT.fullmatch(path.name)
        with suppress(OSError):
            # When it was last used, for `clear_unused`. When it was made stays as it is.
            os.utime(path, ns=(time.time_ns(), path.stat().st_mtime_ns))
        if name and file_sha256(path) == name[5]:
            skip, before, own, after = map(int, name.groups()[:4])
            return Cut(path, skip, before, own, after, reused=True)
        path.unlink(missing_ok=True)  # damaged since it was made
    return None


def clear_unused(cache: Path, older_than_days: float = 30) -> int:
    """Remove the cuts that no video has used for that long, and nothing else. Gives how many."""
    removed = 0
    for path in cache.glob("*.mp4"):
        with suppress(OSError):
            known = path.stat()
            used = max(known.st_atime, known.st_mtime)
            if _KEPT.fullmatch(path.name) and time.time() - used > older_than_days * 24 * 3600:
                path.unlink()
                removed += 1
    return removed


def file_sha256(path: Path) -> str:
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError:
        return ""
