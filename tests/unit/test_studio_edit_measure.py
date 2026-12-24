from __future__ import annotations

import math
import re
from collections.abc import Callable
from pathlib import Path

import pytest

from salience.studio.contracts import Check
from salience.studio.edit.ffmpeg import EditFailed, Media
from salience.studio.edit.measure import (
    _slow_changes,
    check_clip,
    cuts,
    dissolves,
    facts,
    mend_lines,
    pictures,
    stretch,
    track,
)
from support.studio_clips import (
    FFMPEG,
    FFPROBE,
    H264,
    colour_at,
    ffmpeg,
    ffprobe,
    moving,
    moving_bar,
    needs_ffmpeg,
    numbered,
    numbers,
    seen_as,
)

pytestmark = [needs_ffmpeg, pytest.mark.asyncio]
MEDIA = Media(Path(str(FFMPEG)), Path(str(FFPROBE)))
VP9 = ("-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "1M", "-g", "60")
NAMES = ("plays", "long_enough", "large_enough", "not_black", "not_frozen", "no_cut_inside")


async def check(path: Path, start: float = 0, seconds: float = 2, *, needs_motion: bool = True) -> dict[str, Check]:
    found = await check_clip(MEDIA, path, start_seconds=start, seconds=seconds, needs_motion=needs_motion)
    assert tuple(item.name for item in found) == NAMES
    return {item.name: item for item in found}


def failed(found: dict[str, Check]) -> dict[str, str]:
    return {name: item.says for name, item in found.items() if item.status != "pass"}


# --- Facts


async def test_facts_of_a_plain_clip(tmp_path: Path) -> None:
    found = await facts(MEDIA, moving(tmp_path / "clip.mp4", seconds=1.5))

    assert (found.width, found.height, found.fps, found.has_sound, found.codec) == (640, 480, 30, False, "h264")
    assert found.seconds == pytest.approx(1.5)


@pytest.mark.parametrize(("fps", "expected"), [("25", 25), ("60000/1001", 59.94), ("24000/1001", 23.976)])
async def test_the_rate_is_the_clips_own(tmp_path: Path, fps: str, expected: float) -> None:
    found = await facts(MEDIA, moving(tmp_path / "clip.mp4", size="64x64", fps=fps, seconds=1))

    assert found.fps == pytest.approx(expected, abs=0.001)


async def test_a_clip_turned_by_a_tag_has_the_size_it_is_shown_in(tmp_path: Path) -> None:
    moving(tmp_path / "flat.mp4", size="640x360", seconds=1)
    ffmpeg("-display_rotation", "90", "-i", tmp_path / "flat.mp4", "-c", "copy", tmp_path / "turned.mp4")

    found = await facts(MEDIA, tmp_path / "turned.mp4")

    assert (found.width, found.height) == (360, 640)


async def test_pixels_that_are_not_square_are_counted_as_shown(tmp_path: Path) -> None:
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=720x576:r=25:d=1,setsar=64/45", *H264, tmp_path / "clip.mp4")

    found = await facts(MEDIA, tmp_path / "clip.mp4")

    assert (found.width, found.height) == (1024, 576)


@pytest.mark.parametrize("kind", ["mp4", "mkv", "webm"])
@pytest.mark.parametrize(("picture", "sound"), [(1.0, 1.4), (1.4, 1.0)])
async def test_the_length_is_the_pictures_not_the_sounds(
    tmp_path: Path, kind: str, picture: float, sound: float
) -> None:
    codec = VP9 if kind == "webm" else H264
    ffmpeg(
        *("-f", "lavfi", "-i", f"sine=d={sound}", "-f", "lavfi", "-i", f"testsrc2=s=64x64:r=30:d={picture}"),
        *("-map", "0", "-map", "1", *codec, tmp_path / f"clip.{kind}"),
    )

    found = await facts(MEDIA, tmp_path / f"clip.{kind}")

    assert found.has_sound
    assert found.seconds == pytest.approx(picture, abs=0.04)


async def test_the_length_is_counted_when_the_file_does_not_say_it(tmp_path: Path) -> None:
    clip = tmp_path / "live.webm"
    moving(clip, size="64x64", seconds=1.5, codec=(*VP9, "-f", "webm", "-live", "1"))
    assert ffprobe(clip, "format=duration") == ["N/A"]

    assert (await facts(MEDIA, clip)).seconds == pytest.approx(1.5, abs=0.04)


async def test_a_cover_picture_is_not_the_clip(tmp_path: Path) -> None:
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=300x300", "-frames:v", "1", tmp_path / "cover.jpg")
    moving(tmp_path / "clip.mp4", size="64x64", seconds=1)
    cover = ("-map", "0", "-map", "1", "-c", "copy", "-disposition:v:0", "attached_pic")
    ffmpeg("-i", tmp_path / "cover.jpg", "-i", tmp_path / "clip.mp4", *cover, tmp_path / "with-cover.mp4")

    found = await facts(MEDIA, tmp_path / "with-cover.mp4")

    assert (found.width, found.height, found.codec) == (64, 64, "h264")


async def test_a_song_with_a_cover_is_not_a_clip(tmp_path: Path) -> None:
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=300x300", "-frames:v", "1", tmp_path / "cover.jpg")
    song = ("-map", "0", "-map", "1", "-c:v", "copy", "-disposition:v:0", "attached_pic", "-t", "1")
    ffmpeg("-f", "lavfi", "-i", "sine", "-i", tmp_path / "cover.jpg", *song, tmp_path / "song.m4a")

    with pytest.raises(EditFailed, match="There is no moving picture in this file."):
        await facts(MEDIA, tmp_path / "song.m4a")


async def test_a_file_that_is_not_a_video_is_said_plainly(tmp_path: Path) -> None:
    (tmp_path / "clip.mp4").write_text("<html>Not found</html>")

    with pytest.raises(EditFailed) as refused:
        await facts(MEDIA, tmp_path / "clip.mp4")

    assert str(refused.value) == "This file could not be read as a video."


# --- Checking a stretch of a clip


@pytest.mark.parametrize("source", ["testsrc2=s=640x480:r=30", "mandelbrot=s=640x480:r=30", "life=s=640x480:r=30"])
async def test_a_good_clip_passes_every_check(tmp_path: Path, source: str) -> None:
    ffmpeg("-f", "lavfi", "-i", source, "-t", "2.5", *H264, tmp_path / "clip.mp4")

    found = await check(tmp_path / "clip.mp4", 0.3)

    assert failed(found) == {}
    assert all(item.by == "ffmpeg" for item in found.values())


async def test_black_is_found_only_in_the_stretch_that_is_used(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    black = "drawbox=c=black:t=fill:enable='between(n,30,33)'"
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=640x480:r=30:d=4,{black}", *H264, clip)

    assert failed(await check(clip, 0, 2))["not_black"] == "It is black for 0.1 of its 2.0 seconds."
    assert failed(await check(clip, 1.2, 2)) == {}


async def test_a_clip_that_ends_in_black_is_found(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    black = "drawbox=c=black:t=fill:enable='gte(n,57)'"
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=640x480:r=30:d=2,{black}", *H264, clip)

    assert "not_black" in failed(await check(clip))


def stands_still(path: Path, first: int, last: int, *, frames: int = 90) -> Path:
    """A moving clip that shows picture `first` until picture `last` is due."""
    hold = f"loop=loop={last - first - 1}:size=1:start={first}"
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=640x480:r=30,{hold}", "-frames:v", frames, *H264, path)
    return path


async def test_a_frozen_part_is_found_even_when_no_motion_is_needed(tmp_path: Path) -> None:
    clip = stands_still(tmp_path / "clip.mp4", 30, 55)

    for needs_motion in (True, False):
        found = await check(clip, 0, 3, needs_motion=needs_motion)
        assert list(failed(found)) == ["not_frozen"]
        assert re.match(r"It is still for 0\.[89] of its 3\.0 seconds\.", failed(found)["not_frozen"])


async def test_short_stops_count_only_when_motion_is_needed(tmp_path: Path) -> None:
    clip = stands_still(tmp_path / "clip.mp4", 30, 48)  # 0.6 of 3 seconds

    assert "not_frozen" in failed(await check(clip, 0, 3, needs_motion=True))
    assert failed(await check(clip, 0, 3, needs_motion=False)) == {}


@pytest.mark.parametrize("codec", [(*H264, "-crf", "36", "-g", "30"), VP9], ids=["h264", "vp9"])
async def test_a_picture_sold_as_a_clip_is_found_whatever_the_coding(tmp_path: Path, codec: tuple[str, ...]) -> None:
    # Coding makes a still picture shimmer a little, which must not count as motion.
    ffmpeg("-f", "lavfi", "-i", "mandelbrot=s=640x480:start_scale=0.3", "-frames:v", "1", tmp_path / "still.png")
    kind = "webm" if codec is VP9 else "mp4"
    clip = tmp_path / f"clip.{kind}"
    ffmpeg("-loop", "1", "-framerate", "30", "-i", tmp_path / "still.png", "-t", "2", *codec, clip)

    assert "not_frozen" in failed(await check(clip))


async def test_something_small_that_moves_is_not_a_still_picture(tmp_path: Path) -> None:
    ffmpeg("-f", "lavfi", "-i", "mandelbrot=s=1280x720:start_scale=0.3", "-frames:v", "1", tmp_path / "still.png")
    mover = "color=red:s=40x40:r=30[m];[0][m]overlay=x=100+90*t:y=300"
    still = ("-loop", "1", "-framerate", "30", "-i", tmp_path / "still.png")
    ffmpeg(*still, "-filter_complex", mover, "-t", "2", *H264, tmp_path / "clip.mp4")

    assert failed(await check(tmp_path / "clip.mp4")) == {}


GOOD = ("-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p")
WEAVE = "scale=2640:2040,crop=2560:1920:40+{0}*sin(n*{1}):60+{0}*cos(n*{1}*0.7):exact=1,scale=640:480"
SHIMMERS = {
    "grain": "noise=alls=14:allf=t",
    "strong grain": "noise=alls=28:allf=t",
    "flicker": "geq=lum='lum(X,Y)*(1+0.05*sin(N*1.7))+4*sin(N*0.9)':cb='cb(X,Y)':cr='cr(X,Y)'",
    "light that comes and goes": "geq=lum='lum(X,Y)*(0.85+0.15*sin(N*0.2))':cb='cb(X,Y)':cr='cr(X,Y)'",
    "quick weave": WEAVE.format(4, 1.1) + ",noise=alls=8:allf=t",
    "slow weave": WEAVE.format(4, 0.25) + ",noise=alls=8:allf=t",
}


def still_picture(path: Path, size: str = "640x480") -> tuple[object, ...]:
    ffmpeg("-f", "lavfi", "-i", f"mandelbrot=s={size}:start_scale=0.3", "-frames:v", "1", path)
    return ("-loop", "1", "-framerate", "30", "-i", path)


@pytest.mark.parametrize("name", SHIMMERS)
async def test_old_film_of_a_still_picture_is_not_motion(tmp_path: Path, name: str) -> None:
    ffmpeg(*still_picture(tmp_path / "still.png"), "-t", "2", "-vf", SHIMMERS[name], *GOOD, tmp_path / "clip.mp4")

    for needs_motion in (True, False):
        says = failed(await check(tmp_path / "clip.mp4", needs_motion=needs_motion))["not_frozen"]
        assert re.fullmatch(
            r"It is still for \d\.\d of its 2\.0 seconds\. No part of it changes by more than \d of 255 in that time\.",
            says,
        )


async def test_a_freeze_under_grain_is_found(tmp_path: Path) -> None:
    hold = "loop=loop=29:size=1:start=20,setpts=N/30/TB,noise=alls=14:allf=t"
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=640x480:r=30,{hold}", "-t", "3", *GOOD, tmp_path / "clip.mp4")

    says = failed(await check(tmp_path / "clip.mp4", 0, 3))["not_frozen"]

    assert re.match(r"It is still for 1\.[01] of its 3\.0 seconds\.", says)


@pytest.mark.parametrize("grain", [0, 14])
@pytest.mark.parametrize("what", ["a far walker", "a slow machine", "drifting clouds"])
async def test_slow_motion_is_motion(tmp_path: Path, what: str, grain: int) -> None:
    still = still_picture(tmp_path / "still.png", "1280x720")
    mover, over = {
        "a far walker": ("color=0xF0F0F0:s=10x30:r=30", "[0][1]overlay=x=60+20*t:y=300"),
        "a slow machine": (
            "color=0xE0E0E0:s=300x24:r=30,format=rgba",
            "[1]rotate=a=0.17*t:c=none:ow=300:oh=300[m];[0][m]overlay=x=40:y=200",
        ),
        "drifting clouds": (
            "mandelbrot=s=1600x900:start_scale=2:r=30",
            "[1]select='eq(n,0)',loop=-1:1:0,setpts=N/30/TB,gblur=sigma=20,crop=1280:360:10*t:100[m];[0][m]overlay",
        ),
    }[what]
    filters = f"{over},noise=alls={grain}:allf=t"
    ffmpeg(*still, "-f", "lavfi", "-i", mover, "-filter_complex", filters, "-t", "3", *GOOD, tmp_path / "clip.mp4")

    assert failed(await check(tmp_path / "clip.mp4", 0, 3)) == {}


def two_scenes(path: Path, *, codec: tuple[str, ...] = H264) -> Path:
    """One second of one thing, then two seconds of another."""
    scenes = "[0]trim=duration=1[a];[1]trim=duration=2[b];[a][b]concat=n=2"
    sources = ("-f", "lavfi", "-i", "testsrc2=s=640x480:r=30", "-f", "lavfi", "-i", "mandelbrot=s=640x480:r=30")
    ffmpeg(*sources, "-filter_complex", scenes, *codec, path)
    return path


async def test_a_change_of_scene_inside_the_stretch_is_found(tmp_path: Path) -> None:
    clip = two_scenes(tmp_path / "clip.mp4")

    assert failed(await check(clip, 0.2, 2)) == {"no_cut_inside": "The scene changes inside it, after 0.8 seconds."}
    assert failed(await check(clip, 1.0, 2)) == {}
    assert "no_cut_inside" not in failed(await check(clip, 0.0, 1.0))


async def test_a_stretch_past_the_end_is_too_short(tmp_path: Path) -> None:
    found = await check(moving(tmp_path / "clip.mp4", seconds=3), 1.5, 2)

    assert failed(found) == {"long_enough": "It has 1.5 of the 2.0 seconds that are needed."}


async def test_a_stretch_that_starts_after_the_end_has_nothing(tmp_path: Path) -> None:
    found = await check(moving(tmp_path / "clip.mp4", seconds=1), 5, 2)

    assert found["long_enough"].status == "fail"
    assert {found[name].status for name in ("not_black", "not_frozen", "no_cut_inside")} == {"not_checked"}


@pytest.mark.parametrize(("size", "passes"), [("640x480", True), ("480x640", True), ("360x640", False)])
async def test_the_shorter_side_decides_the_size(tmp_path: Path, size: str, passes: bool) -> None:
    found = await check(moving(tmp_path / "clip.mp4", size=size))

    assert (found["large_enough"].status == "pass") is passes


async def test_a_file_that_was_cut_short_does_not_pass(tmp_path: Path) -> None:
    whole = moving(tmp_path / "whole.mp4", seconds=4, codec=(*H264, "-movflags", "+faststart")).read_bytes()
    (tmp_path / "clip.mp4").write_bytes(whole[: len(whole) // 2])

    found = await check(tmp_path / "clip.mp4", 0, 4)

    assert found["plays"].status == "fail"
    assert found["large_enough"].status == "pass"
    others = {name: item.status for name, item in found.items() if name not in ("plays", "large_enough")}
    assert set(others.values()) == {"not_checked"}


async def test_a_file_with_a_torn_part_does_not_pass(tmp_path: Path) -> None:
    data = bytearray(moving(tmp_path / "whole.mp4", seconds=2, codec=(*H264, "-movflags", "+faststart")).read_bytes())
    data[len(data) // 2 : len(data) // 2 + 3000] = bytes(range(250)) * 12
    (tmp_path / "clip.mp4").write_bytes(data)

    assert "plays" in failed(await check(tmp_path / "clip.mp4"))


async def test_a_file_that_is_not_a_video_fails_and_leaves_the_rest_unchecked(tmp_path: Path) -> None:
    (tmp_path / "clip.mp4").write_text("<html>Not found</html>")

    found = await check(tmp_path / "clip.mp4")

    assert found["plays"].says == "This file could not be read as a video."
    assert [found[name].status for name in NAMES] == ["fail"] + ["not_checked"] * 5


async def test_a_full_disk_is_not_the_clips_fault(tmp_path: Path) -> None:
    clip = moving(tmp_path / "clip.mp4", size="64x64", seconds=1)
    full = Media(MEDIA.ffmpeg, MEDIA.ffprobe, disk_usage=lambda _: (100, 100, 0))

    with pytest.raises(EditFailed, match="disk"):
        await check_clip(full, clip, start_seconds=0, seconds=1, needs_motion=True)


# --- Old television

MARKED = (*H264, "-flags", "+ildct+ilme", "-x264opts", "tff=1")


@pytest.mark.parametrize("source", ["testsrc2=s=720x480:r=30", "mandelbrot=s=720x480:r=30", "life=s=720x480:r=30"])
async def test_whole_pictures_marked_as_old_television_are_left_alone(tmp_path: Path, source: str) -> None:
    # In the first of these, thin lines move up and down, which looks much like two moments in one picture.
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", source, "-t", "1.5", *MARKED, clip)
    assert ffprobe(clip, "stream=field_order") == ["tt"]

    assert await mend_lines(MEDIA, await track(MEDIA, clip), clip, 0, 1.2) == ""


@pytest.mark.parametrize("fields", ["tff", "bff"])
@pytest.mark.parametrize("grain", [0, 12])
async def test_two_moments_in_one_picture_are_found_without_a_mark(tmp_path: Path, fields: str, grain: int) -> None:
    whole = moving_bar(tmp_path / "whole.mp4", fields=fields)
    ffmpeg("-i", whole, "-vf", f"noise=alls={grain}:allf=t", *H264, tmp_path / "clip.mp4")

    mend = await mend_lines(MEDIA, await track(MEDIA, tmp_path / "clip.mp4"), tmp_path / "clip.mp4", 0.2, 1.2)

    assert f"parity={fields}" in mend


# --- Scenes and pictures


@pytest.mark.parametrize("kind", ["mp4", "ts"])
async def test_changes_of_scene_are_given_in_the_clips_own_time(tmp_path: Path, kind: str) -> None:
    # A transport stream's own clock does not start at zero.
    found = await cuts(MEDIA, two_scenes(tmp_path / f"clip.{kind}"))

    assert found == (pytest.approx(1.0, abs=0.001),)


async def test_a_clip_of_one_scene_has_no_changes(tmp_path: Path) -> None:
    assert await cuts(MEDIA, moving(tmp_path / "clip.mp4")) == ()


@pytest.mark.parametrize("kind", ["mp4", "webm", "ts", "mpg"])
async def test_pictures_show_the_asked_moments(tmp_path: Path, kind: str) -> None:
    codec = {"webm": VP9, "mpg": ("-c:v", "mpeg2video", "-q:v", "2")}.get(kind, (*H264, "-g", "48"))
    clip = numbered(tmp_path / f"clip.{kind}", frames=80, codec=codec)

    made = await pictures(MEDIA, clip, [2.0, 0.0, 1.3], tmp_path / "out")

    assert [picture.suffix for picture in made] == [".jpg"] * 3
    assert [numbers(picture)[0] for picture in made] == [60, 0, 39]


@pytest.mark.parametrize("kind", ["ts", "mpg", "ogv"])
async def test_a_late_part_of_a_long_file_is_reached_without_playing_all_before_it(tmp_path: Path, kind: str) -> None:
    codec = {"mpg": ("-c:v", "mpeg2video", "-q:v", "2"), "ogv": ("-c:v", "libvpx", "-b:v", "1M", "-g", "100")}
    long = numbered(tmp_path / f"long.{kind}", frames=1700, codec=codec.get(kind, (*H264, "-g", "250")))

    inputs, stretched = stretch(await track(MEDIA, long), long, 50.0, 40, 30)
    await MEDIA.run([*inputs, "-vf", stretched, *H264, tmp_path / "part.mp4"], hard_seconds=30)

    assert "-ss" in inputs
    assert numbers(tmp_path / "part.mp4") == [seen_as(at) for at in range(1500, 1540)]


async def test_pictures_have_the_asked_width_and_the_clips_shape(tmp_path: Path) -> None:
    clip = moving(tmp_path / "100% it's -odd.mp4", size="360x640", seconds=1)

    (made,) = await pictures(MEDIA, clip, [0.5], tmp_path / "out %d", width=128)

    assert ffprobe(made, "stream=codec_name,width,height") == ["mjpeg", "128", "228"]


async def test_a_moment_past_the_end_shows_the_last_picture(tmp_path: Path) -> None:
    clip = numbered(tmp_path / "clip.mp4", frames=45)

    made = await pictures(MEDIA, clip, [1.5, 9.0], tmp_path / "out")

    assert [numbers(picture)[0] for picture in made] == [44, 44]


async def test_colours_of_an_unmarked_hd_clip_stay_what_they_are(tmp_path: Path) -> None:
    colours = "color=0x2060C0:s=1280x720:r=30:d=1,format=gbrp,scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
    clip = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", f"{colours},setparams=colorspace=unknown", *H264, "-colorspace", "unknown", clip)

    (made,) = await pictures(MEDIA, clip, [0.5], tmp_path / "out")

    assert colour_at(made, 0.5, 0.5) == pytest.approx((0x20, 0x60, 0xC0), abs=4)


@pytest.mark.asyncio
async def test_a_slow_dissolve_is_found_and_a_moving_camera_is_none(tmp_path: Path) -> None:
    film, pan, cut = tmp_path / "film.mp4", tmp_path / "pan.mp4", tmp_path / "cut.mp4"
    scenes = "color=white:s=320x180:r=30:d=4[a];testsrc2=s=320x180:r=30:d=4[b]"
    ffmpeg("-f", "lavfi", "-i", f"{scenes};[a][b]xfade=duration=1:offset=3", *H264, film)
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1280x180:r=30:d=6,crop=320:180:160*t:0", *H264, pan)
    ffmpeg("-f", "lavfi", "-i", f"{scenes};[a][b]concat=n=2", *H264, cut)
    ((begins, ends),) = await dissolves(MEDIA, film)
    # It runs from 3 to 4 seconds. No more than a fifth of a second of what is clean goes with it.
    assert 2.8 <= begins <= 3.1 and 3.9 <= ends <= 4.2
    assert await dissolves(MEDIA, pan) == () and await dissolves(MEDIA, cut) == ()


def _light(at: Callable[[int], float], count: int) -> list[bytes]:
    """Small pictures of a soft slope whose light changes, ten a second."""
    return [bytes(round(at(one) * (40 + 6 * (spot % 24))) for spot in range(24 * 24)) for one in range(count)]


def test_what_lasts_longer_than_a_dissolve_is_movement() -> None:
    lamp = _light(lambda at: 0.3 + 0.7 * abs((at % 60) / 30 - 1), 90)  # on and off again, three seconds each way
    assert _slow_changes(lamp) == ()
    blinks = _light(lambda at: 0.6 + 0.35 * math.sin(2 * math.pi * at / 30), 90)  # each change is short by itself
    assert _slow_changes(blinks) == ()
    fade = _light(lambda at: min(1.0, max(0.1, (at - 20) / 20)), 60)
    ((begins, ends),) = _slow_changes(fade)
    assert 1.8 <= begins <= 2.4 and 3.8 <= ends <= 4.2


def test_a_slow_pan_over_large_soft_shapes_is_movement() -> None:
    def shape(x: float) -> int:
        return round(128 + 110 * math.sin(x / 9))

    pan = [bytes(shape(spot % 24 + one * 0.9) for spot in range(24 * 24)) for one in range(140)]
    assert sum(ends - begins for begins, ends in _slow_changes(pan)) <= 2.5
