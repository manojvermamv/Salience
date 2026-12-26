"""A still picture made into a clip that moves gently and says whose it is."""

from __future__ import annotations

import struct
from functools import partial
from pathlib import Path

import pytest

from salience.studio.edit.editlist import Frame, frame_for
from salience.studio.edit.ffmpeg import EditFailed, FileRefused, Media
from salience.studio.safe import safe_area
from salience.studio.stills import beside_credit, enlarged, moving_picture, picture_size
from support.studio_clips import FFMPEG, FFPROBE, ffmpeg, ffprobe, needs_ffmpeg, png

pytestmark = needs_ffmpeg

TALL = frame_for("9:16")


def media() -> Media:
    assert FFMPEG is not None and FFPROBE is not None
    return Media(Path(FFMPEG), Path(FFPROBE))


def picture(path: Path, width: int, height: int, graph: str = "") -> Path:
    look = graph or f"testsrc2=s={width}x{height}"
    ffmpeg("-f", "lavfi", "-i", look, "-frames:v", 1, "-update", 1, path)
    return path


def credit(path: Path, frame: Frame, lines: int = 1) -> Path:
    """White bars where a lettering tool puts a credit: at the top of the safe area, on a see-through picture."""
    top = round(frame.height * (0.14 if frame.height / frame.width > 1.6 else 0.05)) + 8
    size = f"s={frame.width}x{frame.height}"
    graph = (
        f"color=black:{size},drawbox=x=200:y={top}:w=400:h={34 * lines}:c=white:t=fill,format=gray[mask];"
        f"color=white:{size}[white];[white][mask]alphamerge"
    )
    ffmpeg("-f", "lavfi", "-i", graph, "-frames:v", 1, "-update", 1, path)
    return path


def greys(clip: Path, look: str, size: int) -> list[bytes]:
    raw = clip.with_suffix(".raw")
    ffmpeg("-i", clip, "-vf", f"{look},format=gray", "-f", "rawvideo", raw)
    every = raw.read_bytes()
    return [every[at : at + size] for at in range(0, len(every), size)]


def change(one: bytes, other: bytes) -> float:
    return sum(abs(a - b) for a, b in zip(one, other, strict=True)) / len(one)


async def made(tmp_path: Path, source: Path, frame: Frame = TALL, seconds: float = 2, **more) -> Path:
    out = tmp_path / "clip.mp4"
    await moving_picture(media(), source, credit(tmp_path / "credit.png", frame), frame, seconds, out, **more)
    return out


@pytest.mark.asyncio
@pytest.mark.parametrize("aspect", ["9:16", "16:9", "1:1", "4:5"])
async def test_the_clip_has_the_videos_size_and_rate_and_exactly_its_length(tmp_path: Path, aspect) -> None:
    frame = frame_for(aspect)
    clip = await made(tmp_path, picture(tmp_path / "a.jpg", 1600, 1200), frame, seconds=1.5)
    asked = "stream=width,height,avg_frame_rate,nb_frames,pix_fmt"
    assert ffprobe(clip, asked) == [str(frame.width), str(frame.height), "yuv420p", "30/1", "45"]


@pytest.mark.asyncio
@pytest.mark.parametrize("outward", [False, True])
@pytest.mark.parametrize("size", [(1200, 1600), (1600, 1200)])
async def test_it_moves_all_the_time_gently_and_evenly(tmp_path: Path, size, outward) -> None:
    noise = f"color=gray:s={size[0]}x{size[1]},noise=alls=100:all_seed=5,gblur=sigma=6,eq=contrast=6"
    clip = await made(tmp_path, picture(tmp_path / "a.png", *size, noise), outward=outward)
    # A part beside the middle, where the push is seen and nothing else is drawn.
    seen = greys(clip, "crop=300:300:100:500", 300 * 300)
    steps = [change(one, two) for one, two in zip(seen, seen[1:], strict=False)]
    assert min(steps) > 0.1, "it stood still"
    # A jump of whole pixels would show as pictures that stay and then hop.
    assert max(steps) < 1.8 * min(steps), steps
    assert change(seen[0], seen[-1]) > 3 * max(steps)


@pytest.mark.asyncio
async def test_a_picture_of_about_the_right_shape_fills_the_frame(tmp_path: Path) -> None:
    clip = await made(tmp_path, picture(tmp_path / "a.png", 1200, 1600, "color=white:s=1200x1600"))
    first = greys(clip, "crop=1080:1000:0:0,scale=1:1:flags=area", 1)[0]
    assert first[0] > 225


@pytest.mark.asyncio
async def test_a_wide_picture_is_shown_nearly_whole_over_a_dark_copy_of_itself(tmp_path: Path) -> None:
    ends = "color=white:s=1600x1200,drawbox=x=0:y=0:w=200:h=1200:c=black:t=fill"
    clip = await made(tmp_path, picture(tmp_path / "a.png", 1600, 1200, ends))
    rows = greys(clip, "crop=300:1920:700:0,scale=1:1920:flags=area", 1920)[0]  # beside the credit
    bright = [row for row, level in enumerate(rows) if level > 180]
    assert 780 <= bright[-1] - bright[0] <= 820  # all of its height
    assert bright[-1] < 1074, "captions of two lines would lie on it"
    assert max(rows[bright[-1] + 20 :]) < 130 and max(rows[: bright[0] - 20]) < 130
    across = greys(clip, f"crop=1080:200:0:{bright[0] + 300},scale=1080:1:flags=area", 1080)[0]
    assert 100 < sum(level < 60 for level in across) < 145  # its black edge is there too


@pytest.mark.asyncio
@pytest.mark.parametrize("aspect", ["9:16", "16:9", "1:1", "4:5"])
async def test_the_credit_stands_where_neither_an_app_nor_a_caption_covers_it_and_does_not_move(tmp_path: Path, aspect) -> None:
    frame = frame_for(aspect)
    clip = await made(tmp_path, picture(tmp_path / "a.png", 1200, 1600, "color=0x202020:s=1200x1600"), frame)
    area = safe_area(frame.width, frame.height)
    # At the top of an upright video, since its app writes under the captions. In others right under them.
    begins = area.top if aspect in ("9:16", "4:5") else area.bottom
    first, last = beside_credit(frame)
    for grey in (greys(clip, f"crop=200:{frame.height}:300:0,scale=1:{frame.height}:flags=area", frame.height))[::59]:
        lit = [row for row, level in enumerate(grey) if level > 200]
        assert len(lit) in (33, 34, 35)
        assert begins <= lit[0] and lit[-1] < min(frame.height - 2, begins + 0.05 * frame.height)
        # Whoever looks for somebody else's lettering is shown nothing of ours, and nearly all of the rest.
        assert first % 2 == last % 2 == 0 and (last <= lit[0] or lit[-1] < first)
        assert last - first > 0.7 * frame.height


@pytest.mark.asyncio
async def test_a_credit_that_reaches_too_far_to_the_side_is_made_as_much_smaller(tmp_path: Path) -> None:
    """The Mac's own lettering goes up to margins of 6%, where the apps have something of theirs."""
    wide = tmp_path / "wide.png"
    png(wide, 1080, 1920, (255, 255, 255, 255), box=(65, 280, 1015, 314))
    clip = tmp_path / "clip.mp4"
    source = picture(tmp_path / "a.png", 1200, 1600, "color=0x202020:s=1200x1600")
    await moving_picture(media(), source, wide, TALL, 0.1, clip)
    across = greys(clip, "crop=1080:16:0:300,scale=1080:1:flags=area", 1080)[0]
    lit = [column for column, level in enumerate(across) if level > 200]
    assert 118 <= lit[0] < 125 and 883 < lit[-1] <= 890


@pytest.mark.asyncio
async def test_the_credit_can_be_read_on_a_bright_picture_too(tmp_path: Path) -> None:
    clip = await made(tmp_path, picture(tmp_path / "a.png", 1200, 1600, "color=white:s=1200x1600"), seconds=0.1)
    beside = greys(clip, "crop=100:24:700:298,scale=1:1:flags=area", 1)[0]
    below = greys(clip, "crop=100:30:700:400,scale=1:1:flags=area", 1)[0]
    assert beside[0] < 130 < 225 < below[0]


@pytest.mark.asyncio
async def test_a_credit_too_tall_for_the_room_under_the_captions_is_refused(tmp_path: Path) -> None:
    frame = frame_for("1:1")
    source = picture(tmp_path / "a.png", 1200, 1200)
    tall = credit(tmp_path / "tall.png", frame, lines=3)
    with pytest.raises(EditFailed, match="credit"):
        await moving_picture(media(), source, tall, frame, 1, tmp_path / "clip.mp4")
    assert not (tmp_path / "clip.mp4").exists()


@pytest.mark.asyncio
async def test_the_tails_of_a_few_letters_are_not_cut_off(tmp_path: Path) -> None:
    size = "s=1080x1920"
    letters = "drawbox=x=200:y=277:w=400:h=34:c=white:t=fill,drawbox=x=300:y=277:w=3:h=44:c=white:t=fill"
    lettered = tmp_path / "tails.png"
    graph = f"color=black:{size},{letters},format=gray[mask];color=white:{size}[white];[white][mask]alphamerge"
    ffmpeg("-f", "lavfi", "-i", graph, "-frames:v", 1, "-update", 1, lettered)
    source, clip = picture(tmp_path / "a.png", 1200, 1600, "color=0x202020:s=1200x1600"), tmp_path / "clip.mp4"
    await moving_picture(media(), source, lettered, TALL, 0.1, clip)
    tail = greys(clip, "crop=2:1920:300:0,scale=1:1920:flags=area", 1920)[0]
    assert sum(level > 150 for level in tail) >= 43


def turned(path: Path, tag: int) -> Path:
    """The same JPEG with a note that it was taken with the camera on its side."""
    plain = path.read_bytes()
    note = b"Exif\0\0MM\0*\0\0\0\x08" + struct.pack(">HHHIHH", 1, 0x112, 3, 1, tag, 0) + b"\0\0\0\0"
    path.write_bytes(plain[:2] + b"\xff\xe1" + struct.pack(">H", len(note) + 2) + note + plain[2:])
    return path


@pytest.mark.asyncio
async def test_a_picture_taken_with_the_camera_on_its_side_is_turned(tmp_path: Path) -> None:
    source = turned(picture(tmp_path / "a.jpg", 1600, 1200), 6)
    assert await picture_size(media(), source) == (1200, 1600)
    assert await picture_size(media(), picture(tmp_path / "b.png", 1600, 1200)) == (1600, 1200)


@pytest.mark.asyncio
async def test_what_is_no_picture_is_refused(tmp_path: Path) -> None:
    (tmp_path / "a.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"\0" * 60)
    with pytest.raises(FileRefused):
        await picture_size(media(), tmp_path / "a.jpg")


def test_how_much_larger_a_picture_is_shown_than_it_is() -> None:
    approx = partial(pytest.approx, abs=0.002)
    assert enlarged(1200, 1600, TALL) == approx(1.2)  # its middle, 900 wide, fills the frame
    assert enlarged(3000, 4000, TALL) == approx(0.48)
    assert enlarged(1600, 1200, TALL) == approx(0.675)  # shown whole
    assert enlarged(1024, 683, TALL) == approx(1.185)  # its ends are cut off, to four by three
    assert enlarged(1000, 1000, TALL) == approx(1.08)  # too much of it would be lost, so it is shown whole
    assert enlarged(900, 1200, TALL) == approx(1.2)  # to fill the frame it would be enlarged too much, so it is whole
    assert enlarged(1200, 1600, frame_for("16:9")) == approx(0.675)
