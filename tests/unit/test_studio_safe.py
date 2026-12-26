"""What a phone app lays its own buttons and words over, and that nothing which must be read stands there."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from salience.studio.browser import find_browser, open_page
from salience.studio.contracts import GraphicWords, TitleCard, TitlesOrder
from salience.studio.edit.captions import Cue
from salience.studio.edit.editlist import frame_for
from salience.studio.lettering import drawn_box, letter
from salience.studio.production import VideoSettings
from salience.studio.safe import is_upright, safe_area
from salience.studio.scenes import SCENES
from salience.studio.tools.drawn import DrawnTitles
from salience.studio.tools.three_scene import plain_order, prepared, stage_order
from support.studio_bench import bench, media, step
from support.studio_clips import needs_ffmpeg, png
from support.studio_productions import production
from support.studio_standins import Titles
from test_studio_three_scene import example, needs_browser

WHITE = (255, 255, 255, 255)
LONG = "A small camera checks every single part beside the line before anybody packs it into a box"


def test_an_upright_video_keeps_clear_of_the_buttons_and_the_words_of_the_apps() -> None:
    area = safe_area(1080, 1920)
    assert (area.left, area.top, area.right, area.bottom) == (120, 288, 888, 1248)
    assert (area.low, area.low_right) == (840, 780)  # from there on the buttons stand further to the left
    assert safe_area(270, 480).low_right == 195


def test_a_less_narrow_one_stands_in_the_middle_of_the_phone() -> None:
    area = safe_area(1080, 1350)  # with 285 lines of the phone above it and as many below
    assert (area.low, area.bottom, area.right, area.low_right) == (555, 963, 888, 780)
    assert area.top == 68  # and not at its very edge


@pytest.mark.parametrize(("width", "height"), [(1080, 1080), (1920, 1080), (40, 40)])
def test_other_shapes_have_the_same_margin_on_both_sides(width: int, height: int) -> None:
    area = safe_area(width, height)
    assert not is_upright(width, height)
    assert area.left == width - area.right == width - area.low_right and area.low == area.bottom


def assert_free(box: tuple[int, int, int, int], width: int, height: int, spare: int = 0) -> None:
    left, top, right, bottom = box
    area = safe_area(width, height)
    limit = area.low_right if bottom > area.low + spare else area.right
    assert area.left - spare <= left < right <= limit + spare, box
    assert area.top - spare <= top < bottom <= area.bottom + spare, box


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize(("width", "height"), [(1080, 1920), (1080, 1350)])
async def test_no_lettering_stands_under_what_an_app_shows(tmp_path: Path, width: int, height: int) -> None:
    cards = [TitleCard(text=text, role=role) for role in ("caption", "headline", "credit") for text in ("Once", LONG)]  # type: ignore[arg-type]
    order = TitlesOrder(cards=tuple(cards), width=width, height=height)
    tool = DrawnTitles(os.environ)
    job = await tool.start(order, (await tool.plan(order, tmp_path)).options[0], "one", tmp_path)
    assert job.state == "done", job.reason
    for file in job.files:
        assert_free(await drawn_box(media(), file.path, tmp_path), width, height)


class Careless(Titles):
    """Letters as the Mac's own tool does, which knows of no buttons: up to the margins, whatever stands there."""

    async def make(self, order: Any, option: Any, key: str, out_dir: Path) -> Any:
        job = await super().make(order, option, key, out_dir)
        for card, file in zip(order.cards, job.files, strict=True):
            wide, high = order.width, order.height
            top = round(high * (0.55 if card.role == "caption" else 0.35))
            box = (round(wide * 0.06), top, round(wide * 0.94), top + round(high * 0.1))
            png(file.path, wide, high, WHITE, box=box)
        return job


@needs_ffmpeg
@pytest.mark.asyncio
async def test_lettering_of_a_tool_that_knows_of_no_buttons_is_put_beside_them(tmp_path: Path) -> None:
    on = bench(tmp_path, [Careless()])
    settings = VideoSettings(aspect="9:16", captions="lines")
    video = await on.store.create(production(headline="A headline", lines=(), settings=settings, shots=()))
    shown = await letter(step(on, video), video, [Cue(0, 2000, "A caption")], frame_for("9:16"), tmp_path)
    boxes = [await drawn_box(media(), one.piece.picture, tmp_path) for one in shown]
    for box in boxes:
        assert_free(box, 1080, 1920, spare=1)
    headline, caption = boxes
    assert headline[3] <= 841 and headline[2] - headline[0] > 750  # above the buttons there is more room
    assert caption[2] - caption[0] > 645 and caption[3] > 1230  # as large as there is room, at the same lower end


@needs_ffmpeg
@pytest.mark.asyncio
async def test_what_stands_right_already_is_left_as_it_is(tmp_path: Path) -> None:
    on = bench(tmp_path, [Titles()])
    video = await on.store.create(production(headline="", lines=(), settings=VideoSettings(aspect="1:1"), shots=()))
    (one,) = await letter(step(on, video), video, [Cue(0, 2000, "A caption")], frame_for("1:1"), tmp_path)
    assert one.piece.picture.name.startswith("card-")


async def spots(order: dict[str, Any]) -> list[tuple[float, float, float, float]]:
    async with open_page(find_browser(os.environ), seconds=60) as page:
        await prepared(page, order)
        await page.js("stage.draw(120)")
        found: list[list[float]] = await page.js("stage.quiet.map((one) => one.toArray())")
    return [tuple(one) for one in found]  # type: ignore[misc]


@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["Acme sold 60 million phones.", LONG, "word " * 110 + "60%"])
@pytest.mark.parametrize("aspect", ["9:16", "4:5"])
async def test_the_words_of_a_graphic_stand_beside_the_buttons(aspect: Any, text: str) -> None:
    frame = frame_for(aspect)
    words = GraphicWords(text=text, source="According to CIO in December 2026")
    for box in await spots(plain_order(words, frame, 5)):
        assert_free(box, frame.width, frame.height, spare=8)  # type: ignore[arg-type]


@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize("card", SCENES, ids=lambda card: card.scene)
async def test_so_does_all_that_is_written_in_a_scene(card: Any) -> None:
    scene, words = example(card.scene)
    for aspect in ("9:16", "4:5"):
        frame = frame_for(aspect)  # type: ignore[arg-type]
        for box in await spots(stage_order(scene, words, frame, 5)):
            assert_free(box, frame.width, frame.height, spare=8)  # type: ignore[arg-type]


class OneLine(Titles):
    """Letters a caption as the usual size asks for: 6 of 100 of the picture's width high, and as wide as it has room."""

    async def make(self, order: Any, option: Any, key: str, out_dir: Path) -> Any:
        job = await super().make(order, option, key, out_dir)
        for card, file in zip(order.cards, job.files, strict=True):
            tall = round(0.06 * min(order.width, order.height))
            top = round(0.6 * order.height)
            left = order.width // 2 - 3 * tall
            png(file.path, order.width, order.height, WHITE, box=(left, top, left + 6 * tall, top + tall))
        return job


@needs_ffmpeg
@pytest.mark.asyncio
@pytest.mark.parametrize(("captions", "tall"), [("words", 65), ("pop", 94)])
async def test_short_captions_that_stand_still_are_as_large_as_those_that_move(tmp_path: Path, captions: Any, tall: int) -> None:
    """No lettering tool knows of them. So they are lettered for a larger picture, and not made larger afterwards."""
    tool = OneLine()
    on = bench(tmp_path, [tool])
    settings = VideoSettings(aspect="9:16", captions=captions)
    video = await on.store.create(production(headline="A headline", lines=(), settings=settings, shots=()))
    shown = await letter(step(on, video), video, [Cue(0, 900, "A few\nwords")], frame_for("9:16"), tmp_path)
    left, top, right, bottom = await drawn_box(media(), shown[1].piece.picture, tmp_path)
    assert bottom - top == pytest.approx(tall, abs=2) and right - left == pytest.approx(6 * tall, abs=8)
    assert_free((left, top, right, bottom), 1080, 1920, spare=1)
    sizes = {card.role: order.width for order in tool.orders for card in order.cards}
    assert sizes["headline"] == 1080 and (sizes["caption"] > 1500) == (captions == "pop")
