"""Lettering that moves, as one see-through clip: what may be ordered, and what the browser of this computer draws."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from salience.studio.browser import find_browser, open_page
from salience.studio.contracts import Job, MotionOrder, MovingText, MovingWord, Place
from salience.studio.tools import BUILT_IN
from salience.studio.tools.moving_titles import MovingTitles, set_up
from support.studio_clips import FFMPEG, ffprobe, needs_ffmpeg
from support.tool_contract import ToolCases, check_tool
from test_studio_three_scene import needs_browser

WIDTH, HEIGHT, FPS = 540, 960, 30


def words(text: str, begins: int = 0, each: int = 300) -> tuple[MovingWord, ...]:
    return tuple(
        MovingWord(text=word, start_ms=begins + at * each, end_ms=begins + (at + 1) * each)
        for at, word in enumerate(text.split())
    )


def caption(text: str = "A small camera\nsees every crack", start: int = 0, end: int = 2000, **more: Any) -> MovingText:
    return MovingText(text=text, start_ms=start, end_ms=end, **{"words": words(text, start), **more})


def order(*texts: MovingText, **changes: Any) -> MotionOrder:
    fields: dict[str, Any] = {
        "role": "caption", "look": "lit", "texts": texts or (caption(),), "width": WIDTH, "height": HEIGHT,
        "seconds": 2, "fps": FPS,
    }  # fmt: skip
    return MotionOrder(**fields | changes)


def headline(look: str, text: str = "Robots learn to weld", end: int = 2000, **changes: Any) -> MotionOrder:
    return order(MovingText(text=text, start_ms=0, end_ms=end), role="headline", look=look, **changes)


async def made(asked: MotionOrder, folder: Path) -> Job:
    folder.mkdir(exist_ok=True)
    tool = MovingTitles(os.environ)
    plan = await tool.plan(asked, folder)
    assert plan.options, plan.why_not
    return await tool.start(asked, plan.options[0], "one", folder)


def seen(clip: Path, number: int, width: int = WIDTH, height: int = HEIGHT) -> list[tuple[int, int, int, int]]:
    """One picture of a clip at a quarter of its size, as red, green, blue and how solid, for each point."""
    small = f"fps={FPS},select='eq(n,{number})',format=rgba,scale={width // 4}:{height // 4}:flags=neighbor"
    done = subprocess.run(
        [str(FFMPEG), "-v", "error", "-i", str(clip), "-vf", small, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt",
         "rgba", "-"], capture_output=True, check=True, timeout=60,
    )  # fmt: skip
    return [tuple(done.stdout[at : at + 4]) for at in range(0, len(done.stdout), 4)]  # type: ignore[misc]


def lit(picture: list[tuple[int, int, int, int]]) -> list[tuple[int, int]]:
    """Where the points are that shine in the colour of the word that is spoken: across and down."""
    across = WIDTH // 4
    return [
        (at % across, at // across)
        for at, (red, green, blue, solid) in enumerate(picture)
        if solid > 200 and red > 200 and blue < 110 and green > 140
    ]


# --- What may be ordered


@pytest.mark.parametrize(
    ("wrong", "says"),
    [
        (lambda: caption(start=500, end=500), "shown from one moment to a later one"),
        (lambda: caption(words=words("A small camera")), "words together are not the text"),
        (lambda: order(caption(start=0, end=900), caption(start=800, end=1500)), "one after the other"),
        (lambda: order(caption(end=2100)), "ends after the clip"),
        (lambda: order(look="rise"), "captions light the word"),
        (lambda: headline("lit"), "captions light the word"),
        (lambda: Place(top=50, bottom=50), "above its last"),
        (lambda: order(caption(place=Place(top=0, bottom=HEIGHT + 1))), "outside the picture"),
    ],
)
def test_an_order_that_makes_no_sense_cannot_be_given(wrong: Any, says: str) -> None:
    with pytest.raises(ValidationError, match=says):
        wrong()


# --- The tool


def test_it_is_free_and_reaches_nothing() -> None:
    card = BUILT_IN["moving-titles"]({}).card
    assert (card.tool_id, card.ability, card.free) == ("moving-titles", "motion", True)
    assert not card.hosts and not card.secrets


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
async def test_it_keeps_the_rules_for_every_tool(tmp_path: Path) -> None:
    cases = ToolCases(
        order=order(caption("Once", end=500), seconds=0.5),
        out_dir=tmp_path,
        started=lambda: len(list(tmp_path.rglob("*.mov"))),
        wait_seconds=90,
    )
    await check_tool(lambda: BUILT_IN["moving-titles"](os.environ), cases)


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
async def test_the_word_that_is_spoken_is_lit_and_the_caption_stays_where_it_is(tmp_path: Path) -> None:
    job = await made(order(caption(end=1800)), tmp_path)

    assert job.state == "done", job.reason
    (file,) = job.files
    entries = "stream=width,height,pix_fmt:format=duration"
    width, height, kind, length = ffprobe(file.path, entries)
    assert (width, height, kind) == (str(WIDTH), str(HEIGHT), "rgba")
    assert float(length) == pytest.approx(2, abs=0.01)
    # In the middle of each of the first three words, which stand on one line.
    pictures = [seen(file.path, number) for number in (5, 14, 23)]
    where = [lit(picture) for picture in pictures]
    assert all(len(points) > 5 for points in where)
    middles = [sum(x for x, _ in points) / len(points) for points in where]
    assert middles == sorted(middles) and middles[2] - middles[0] > WIDTH / 4 * 0.2
    assert [[solid for *_, solid in picture] for picture in pictures[1:]] == [[p[3] for p in pictures[0]]] * 2
    # The fourth is the first of the second line.
    below = lit(seen(file.path, 32))
    assert min(y for _, y in below) > max(y for _, y in where[0])
    # Before and after there is nothing.
    assert not any(solid for *_, solid in seen(file.path, 57))


@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize("asked", [order(), headline("rise"), headline("slide"), headline("grow")])
async def test_a_picture_depends_on_its_number_alone(asked: MotionOrder) -> None:
    async def drawn(*numbers: int) -> dict[int, str]:
        async with open_page(find_browser(os.environ), seconds=60) as page:
            await set_up(page, asked)
            return {number: await page.js(f"pictureOf({number})") for number in numbers}

    forward, backward = await drawn(2, 11, 30, 58), await drawn(58, 30, 11, 2)
    assert forward == backward and len(set(forward.values())) > 1


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
async def test_a_place_that_is_given_is_kept(tmp_path: Path) -> None:
    place = Place(top=700, bottom=760, size=0.8)
    asked = order(caption("One small line", place=place), caption("Two small\nlines here", 2000, 4000), seconds=4)
    job = await made(asked, tmp_path)
    assert job.state == "done", job.reason

    def rows(number: int) -> tuple[int, int]:
        drawn = [at // (WIDTH // 4) for at, (*_, solid) in enumerate(seen(job.files[0].path, number)) if solid > 60]
        return 4 * min(drawn), 4 * max(drawn) + 4

    top, bottom = rows(30)
    assert 690 <= top < bottom <= 775
    assert rows(90)[1] < 700  # the usual place, above what an app covers


@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text", ["छोटा कैमरा हर एक\nपुर्ज़े को देखता है।", "كاميرا صغيرة تفحص Acme Corp اليوم", "小さなカメラが確認。", "See " + "x" * 60]
)
async def test_every_script_is_drawn_whole(text: str) -> None:
    asked = order(caption(text))
    async with open_page(find_browser(os.environ), seconds=60) as page:
        lines = await set_up(page, asked)
        runs = await page.js("shown[0].runs.map((run) => run.text)")
    assert "".join("".join(lines[0]).split()) == "".join(text.split())
    assert sorted("".join("".join(runs).split())) == sorted("".join(text.split()))


@pytest.mark.asyncio
async def test_a_text_without_letters_is_refused(tmp_path: Path) -> None:
    plan = await MovingTitles(os.environ).plan(order(caption("\u200b", words=())), tmp_path)
    assert plan.why_not == "One of the texts has nothing to see."


@needs_browser
@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_text_that_nobody_could_read_is_refused(tmp_path: Path) -> None:
    job = await made(order(caption("x" * 300), width=40, height=40), tmp_path)
    assert (job.state, job.again) == ("failed", "never")
    assert job.reason == "A text of 300 characters does not fit in a picture this small."
    assert not list(tmp_path.glob("*.mov"))
