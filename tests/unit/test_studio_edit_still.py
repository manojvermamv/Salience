"""The picture that stands for a video before it plays."""

from __future__ import annotations

from pathlib import Path

import pytest

from salience.studio.edit.ffmpeg import EditFailed, Media
from salience.studio.edit.still import HEADLINE_SECONDS, still_of
from salience.studio.lettering import _HEADLINE_MS
from support.studio_clips import FFMPEG, FFPROBE, H264, colour_at, ffmpeg, ffprobe, needs_ffmpeg

pytestmark = needs_ffmpeg

GRID = "drawgrid=w=40:h=40:t=10:c=black"


def media() -> Media:
    assert FFMPEG is not None and FFPROBE is not None
    return Media(Path(FFMPEG), Path(FFPROBE))


def film(path: Path, graph: str, seconds: float = 5) -> Path:
    ffmpeg("-f", "lavfi", "-i", graph, "-t", seconds, *H264, path)
    return path


def colour(name: str, seconds: float, more: str = GRID) -> str:
    return f"color={name}:s=360x640:r=30:d={seconds},{more}"


async def picked(tmp_path: Path, graph: str, until: float = HEADLINE_SECONDS) -> Path | None:
    return await still_of(media(), film(tmp_path / "film.mp4", graph), tmp_path / "work", until=until)


def seen(picture: Path, x: float, y: float) -> tuple[int, int, int]:
    clip = picture.with_suffix(".mp4")
    ffmpeg("-loop", "1", "-i", picture, "-t", "0.5", *H264, clip)
    return colour_at(clip, x, y)


def is_red(picture: Path) -> bool:
    red, green, blue = seen(picture, 0.53, 0.53)
    return red > 180 and green < 60 and blue < 60


def test_the_headline_shows_as_long_as_the_studio_letters_it() -> None:
    assert HEADLINE_SECONDS == _HEADLINE_MS / 1000


@pytest.mark.asyncio
async def test_it_is_a_jpeg_of_the_first_shot_and_never_black(tmp_path: Path) -> None:
    # It begins black, and what comes after the cut has far more to see.
    graph = f"{colour('red', 5)},drawbox=c=black:t=fill:enable='lt(t,0.8)'[a];{colour('white', 5, 'noise=alls=90')}[b];"
    picture = await picked(tmp_path, f"{graph}[a]trim=end=1.6[a1];[a1][b]concat")
    assert picture is not None and is_red(picture) and picture.read_bytes()[:3] == b"\xff\xd8\xff"
    assert ffprobe(picture, "stream=width,height") == ["360", "640"]


@pytest.mark.asyncio
async def test_it_is_never_in_a_dissolve_nor_after_it(tmp_path: Path) -> None:
    graph = f"{colour('red', 1.8)}[a];{colour('white', 5, 'noise=alls=90')}[b];"
    picture = await picked(tmp_path, f"{graph}[a][b]xfade=duration=0.6:offset=1.2")
    assert picture is not None and is_red(picture)


@pytest.mark.asyncio
async def test_it_is_the_clearest_moment(tmp_path: Path) -> None:
    # Blurred for the first 1.5 seconds: the thin lines are gone then.
    thin = "drawgrid=w=40:h=40:t=2:c=black"
    picture = await picked(tmp_path, f"{colour('red', 5, thin)},boxblur=10:enable='lt(t,1.5)'")
    assert picture is not None and is_red(picture)
    assert int(picture.stem.removeprefix("at-")) >= 1500  # its moment, in thousandths of a second


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["", ",drawbox=x=40:y=80:w=280:h=40:c=white:t=fill"])
async def test_a_first_shot_that_is_black_gives_none_even_with_a_headline(tmp_path: Path, words: str) -> None:
    assert await picked(tmp_path, f"{colour('black', 5)}{words}") is None


@pytest.mark.asyncio
async def test_only_the_first_shot_as_it_was_planned_is_looked_at(tmp_path: Path) -> None:
    graph = f"{colour('red', 5)},drawbox=c=black:t=fill:enable='lt(t,2)'"
    assert await picked(tmp_path, graph, until=1.5) is None


@pytest.mark.asyncio
async def test_a_file_that_is_no_video_is_said(tmp_path: Path) -> None:
    (tmp_path / "film.mp4").write_text("no video")
    with pytest.raises(EditFailed):
        await still_of(media(), tmp_path / "film.mp4", tmp_path / "work", until=2)


@pytest.mark.asyncio
async def test_a_headline_that_moves_is_shown_when_it_stands(tmp_path: Path) -> None:
    # The first and the last moments have more to see, but there the headline only comes or leaves.
    more = "noise=alls=60:enable='lt(t,0.5)+gt(t,2.2)'"
    picture = await picked(tmp_path, colour("red", 5, f"{GRID},{more}"))
    assert picture is not None and 600 <= int(picture.stem.removeprefix("at-")) <= 2150
    # Of a shot that is too short for that there is a picture all the same.
    short = await picked(tmp_path, colour("red", 5), until=0.7)
    assert short is not None and is_red(short)
