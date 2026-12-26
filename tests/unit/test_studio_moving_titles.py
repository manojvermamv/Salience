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
from salience.studio.safe import safe_area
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
        (lambda: headline("pop"), "captions light the word"),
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
@pytest.mark.parametrize("asked", [order(), headline("rise"), headline("slide"), headline("grow"), order(look="pop")])
async def test_a_picture_depends_on_its_number_alone(asked: MotionOrder) -> None:
    async def drawn(*numbers: int) -> dict[int, str]:
        async with open_page(find_browser(os.environ), seconds=60) as page:
            await set_up(page, asked)
            return {number: await page.js(f"pictureOf({number})") for number in numbers}

    forward, backward = await drawn(2, 11, 30, 58), await drawn(58, 30, 11, 2)
    assert forward == backward and len(set(forward.values())) > 1


def pop(text: str = "robots check\nevery weld", *, each: int = 400, **changes: Any) -> MotionOrder:
    fields: dict[str, Any] = {"look": "pop", "seconds": 2, "width": 1080, "height": 1920}
    return order(caption(text, end=1700, words=words(text, each=each)), **fields | changes)


Box = tuple[int, int, int, int]


async def spoken(asked: MotionOrder, *numbers: int) -> list[tuple[Box, Box, float]]:
    """Of these pictures, in pixels: the box of all that is drawn, that of the word that is lit, and how much of it."""
    look = """(async () => {
      stateOf(NUMBER) && await pictureOf(NUMBER);
      const { width, height } = paper, all = pen.getImageData(0, 0, width, height).data;
      const boxes = [[width, height, 0, 0], [width, height, 0, 0]];
      let count = 0;
      for (let at = 0; at < all.length; at += 4) {
        const x = (at / 4) % width, y = Math.floor(at / 4 / width);
        const isLit = all[at + 3] > 200 && all[at] > 200 && all[at + 1] > 140 && all[at + 2] < 110;
        count += isLit;
        for (const [box, is] of [[boxes[0], all[at + 3] > 60], [boxes[1], isLit]]) if (is) {
          [box[0], box[1]] = [Math.min(box[0], x), Math.min(box[1], y)];
          [box[2], box[3]] = [Math.max(box[2], x + 1), Math.max(box[3], y + 1)];
        }
      }
      return [...boxes, count];
    })()"""
    async with open_page(find_browser(os.environ), seconds=120) as page:
        await set_up(page, asked)
        return [tuple(await page.js(look.replace("NUMBER", str(number)))) for number in numbers]  # type: ignore[misc]


@needs_browser
@pytest.mark.asyncio
async def test_short_captions_are_large_and_the_spoken_word_is_lit_and_a_little_larger() -> None:
    # The first word is said from picture 0 on, the second from 12, the third from 24, the fourth from 36.
    landed, comes, second, early, third = await spoken(pop(), 9, 12, 21, 11, 33)

    letters = landed[1][3] - landed[1][1]  # of "robots", from its b to its foot
    assert 60 <= letters <= 80  # at 88 pixels, while the usual captions have 60
    assert comes[2] > second[2] * 1.05  # it comes a little too large and settles
    assert comes[1][2] - comes[1][0] > second[1][2] - second[1][0]
    # One after the other, from left to right and then on the next line.
    assert landed[1][2] < second[1][0] and second[1][3] < third[1][1] + 20
    # The next word shines two pictures before it is said, since light is noticed later than sound.
    assert early[1][0] > landed[1][2]


@needs_browser
@pytest.mark.asyncio
async def test_the_word_that_is_spoken_is_larger_than_when_it_is_not() -> None:
    told = """(() => { const wide = (number) => { const { runs } = stateOf(number); return runs.map((run) => run.scale ?? 1); };
      return [wide(9), wide(21), wide(2)]; })()"""
    async with open_page(find_browser(os.environ), seconds=60) as page:
        await set_up(page, pop())
        now, later, at_first = await page.js(told)
    # No word grows so far that it would touch the next one, so a long one grows by less than 6%.
    assert 1.03 < now[0] <= 1.06 and now[1:] == [1, 1, 1]
    assert 1.03 < later[1] <= 1.06 and later[0] == later[2] == later[3] == 1
    assert now[0] < at_first[0] <= 1.12


@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize(("width", "height"), [(1080, 1920), (1080, 1350)])
@pytest.mark.parametrize("text", ["robots check\nevery weld", "manufacturing\ndepartments", "ध्यान से देखता\nहै पुर्ज़े को"])
async def test_no_picture_of_a_short_caption_reaches_under_what_an_app_shows(width: int, height: int, text: str) -> None:
    area = safe_area(width, height)
    for whole, *_ in await spoken(pop(text, width=width, height=height), 1, 3, 13, 15, 27, 40):
        left, top, right, bottom = whole
        assert area.left <= left < right <= area.low_right and top > height / 2 and bottom <= area.bottom


@needs_browser
@pytest.mark.asyncio
async def test_hindi_words_are_lit_whole_and_letters_without_spaces_do_not_grow() -> None:
    text = "ध्यान से देखता\nहै पुर्ज़े को"
    async with open_page(find_browser(os.environ), seconds=60) as page:
        await set_up(page, pop(text, each=250))
        assert await page.js("shown[0].runs.map((run) => run.text)") == text.split()
        letters = tuple(MovingWord(text=one, start_ms=at * 200, end_ms=at * 200 + 200) for at, one in enumerate("小さなカメラ"))
    async with open_page(find_browser(os.environ), seconds=60) as page:
        await set_up(page, order(caption("小さなカメラ", words=letters), look="pop"))
        scales = await page.js("stateOf(20).runs.map((run) => run.scale ?? 1)")
    assert scales == [1] * 6  # each would lie over the one beside it


@needs_browser
@pytest.mark.asyncio
async def test_a_short_caption_beside_a_whole_picture_keeps_its_place() -> None:
    placed = order(
        caption("robots check", end=1700, words=words("robots check", each=800), place=Place(top=1050, bottom=1160, size=0.9)),
        look="pop", width=1080, height=1920,
    )  # fmt: skip
    (whole, _, _), *_ = await spoken(placed, 12)
    assert 1040 <= whole[1] < whole[3] <= 1180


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
