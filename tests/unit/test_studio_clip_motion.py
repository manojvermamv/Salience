"""How much moves in a clip by itself, apart from the camera, measured the same way on every system."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from salience.studio.clip_motion import clip_motion
from salience.studio.contracts import SeenMotion
from salience.studio.edit.ffmpeg import FileRefused, find_media
from salience.studio.eyes import MOVES
from support.studio_clips import H264, ffmpeg, needs_ffmpeg

pytestmark = [needs_ffmpeg, pytest.mark.asyncio]

SIZE = "640:360"
PAN = "x='100+4*n':y='40+n'"  # 4 to the right and 1 down with each picture
STAYS = "x=100:y=40"
ZOOMS = "scale=w='2*trunc(640*(1+0.004*n))':h='2*trunc(360*(1+0.004*n))':eval=frame,crop=640:360"


def scene(folder: Path) -> Path:
    """A photograph of nothing: soft light and dark patches, larger than the clips that are cut from it."""
    patches = np.random.default_rng(7).integers(30, 226, (45, 80), dtype=np.uint8)
    path = folder / "scene.pgm"
    path.write_bytes(b"P5\n80 45\n255\n" + patches.tobytes())
    return path


def clip(folder: Path, name: str, camera: str, *, block: str = "", seconds: float = 2, look: str = "") -> Path:
    """A clip of the photograph as a camera that stays, pans or zooms shows it. With `block`, a white square moves
    over it, by that many pixels with each picture."""
    cut = look or f"crop={SIZE}:{camera}"
    shown = f"[0]scale=1280:720:flags=bicubic,{cut}[back]"
    if block:
        shown += f";color=white:s=80x80:r=30[block];[back][block]overlay=x='60+{block}*n':y=140:shortest=1[seen]"
    last = "[seen]" if block else "[back]"
    path = folder / name
    ffmpeg(
        *("-loop", "1", "-framerate", "30", "-t", seconds, "-i", scene(folder)),
        *("-filter_complex", f"{shown};{last}format=yuv420p", "-r", "30", *H264, path),
    )  # fmt: skip
    return path


async def measured(path: Path) -> SeenMotion:
    return await clip_motion(find_media(os.environ), path)


async def test_nothing_moves_in_a_clip_that_stands_still(tmp_path: Path) -> None:
    found = await measured(clip(tmp_path, "still.mp4", STAYS))
    assert found.by_itself <= 0.0005 and found.camera <= 0.005


async def test_a_camera_that_pans_over_a_photograph_moves_nothing_by_itself(tmp_path: Path) -> None:
    found = await measured(clip(tmp_path, "pan.mp4", PAN))
    assert found.by_itself < MOVES / 2
    # 120 pixels to the right and 30 down in a second, of 640.
    assert found.camera == pytest.approx(0.193, abs=0.02)


async def test_a_camera_that_zooms_into_a_photograph_moves_nothing_by_itself(tmp_path: Path) -> None:
    found = await measured(clip(tmp_path, "zoom.mp4", "", look=ZOOMS))
    assert found.by_itself < MOVES / 2 and found.camera > 0.01


async def test_a_block_that_moves_over_a_still_picture_is_seen(tmp_path: Path) -> None:
    still = await measured(clip(tmp_path, "still.mp4", STAYS))
    pan = await measured(clip(tmp_path, "pan.mp4", PAN))
    found = await measured(clip(tmp_path, "block.mp4", STAYS, block="5"))
    # In a fifth of a second the block uncovers 30 by 80 pixels and covers as many, of 640 by 360.
    assert found.by_itself == pytest.approx(0.0208, abs=0.008)
    assert found.by_itself > 2 * MOVES and found.by_itself > 4 * max(still.by_itself, pan.by_itself)
    assert found.camera <= 0.005


async def test_a_block_that_moves_while_the_camera_pans_is_still_seen(tmp_path: Path) -> None:
    found = await measured(clip(tmp_path, "both.mp4", PAN, block="3"))
    assert found.by_itself > 2 * MOVES
    assert found.camera == pytest.approx(0.193, abs=0.02)


async def test_a_file_that_is_no_clip_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "no.mp4"
    path.write_bytes(b"This is not a video.")
    with pytest.raises(FileRefused, match="could not be read"):
        await measured(path)
    with pytest.raises(FileRefused):
        await measured(tmp_path / "missing.mp4")


async def test_a_clip_that_is_too_short_to_tell_is_refused(tmp_path: Path) -> None:
    with pytest.raises(FileRefused, match="too short"):
        await measured(clip(tmp_path, "short.mp4", STAYS, seconds=0.2))


async def test_the_same_clip_measures_the_same_twice(tmp_path: Path) -> None:
    path = clip(tmp_path, "both.mp4", PAN, block="3")
    assert await measured(path) == await measured(path)
