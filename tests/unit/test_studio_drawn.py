"""Captions and plain graphics drawn with the browser, for a computer without a Mac's own tools."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from salience.studio.browser import find_browser, open_page
from salience.studio.contracts import GraphicWords, Job, ShotOrder, TitleCard, TitlesOrder
from salience.studio.edit.editlist import Frame, frame_for
from salience.studio.edit.ffmpeg import find_media
from salience.studio.lettering import _covered
from salience.studio.placing import drawn_rows, safe_lines
from salience.studio.tools import BUILT_IN
from salience.studio.tools.drawn import DrawnGraphic, DrawnTitles
from salience.studio.tools.three_scene import LABEL, prepared
from support.studio_clips import ffprobe, needs_ffmpeg
from support.tool_contract import ToolCases, check_tool
from test_studio_three_scene import needs_browser

WORDS = GraphicWords(text="Acme sold more than 60 million phones in 2025.", source="According to CIO in December 2026")
SHOT = ShotOrder(wanted="A phone", seconds=0.5, aspect="9:16", words=WORDS)


def titles(*cards: tuple[str, str], width: int = 1080, height: int = 1920) -> TitlesOrder:
    return TitlesOrder(cards=[TitleCard(text=text, role=role) for text, role in cards], width=width, height=height)


async def lettered(order: TitlesOrder, folder: Path) -> Job:
    folder.mkdir(exist_ok=True)
    tool = DrawnTitles(os.environ)
    plan = await tool.plan(order, folder)
    assert plan.options, plan.why_not
    return await tool.start(order, plan.options[0], "one", folder)


def test_they_are_free_and_reach_nothing() -> None:
    said = [BUILT_IN[name]({}).card for name in ("drawn-titles", "drawn-graphic")]
    assert [(card.ability, card.origin) for card in said] == [("titles", None), ("shot", "graphic")]
    assert all(card.free and not card.hosts and not card.secrets and not card.limits.scenes for card in said)


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["drawn-titles", "drawn-graphic"])
async def test_they_keep_the_rules_for_every_tool(name: str, tmp_path: Path) -> None:
    order = titles(("Once", "caption")) if name == "drawn-titles" else SHOT
    kind = "*.png" if name == "drawn-titles" else "*.mp4"
    cases = ToolCases(order=order, out_dir=tmp_path, started=lambda: len(list(tmp_path.rglob(kind))), wait_seconds=90)
    await check_tool(lambda: BUILT_IN[name](os.environ), cases)


# --- Lettering


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize(("width", "height"), [(1080, 1920), (1920, 1080)])
async def test_each_card_is_a_see_through_picture_with_its_text_where_no_app_covers_it(
    width: int, height: int, tmp_path: Path
) -> None:
    long = "A small camera checks every single part beside the line before anybody packs it"
    cards = [("Once", "caption"), (long, "caption"), ("Robots learn to weld", "headline"), ("Photo: NASA", "credit")]
    job = await lettered(titles(*cards, width=width, height=height), tmp_path)
    assert job.state == "done", job.reason
    media, (top, bottom) = find_media(os.environ), safe_lines(Frame(width, height))
    rows = []
    for file in job.files:
        fields = ffprobe(file.path, "stream=codec_name,width,height,pix_fmt")
        assert fields == ["png", str(width), str(height), "rgba"]
        assert 0 < await _covered(media, file.path, tmp_path) < 0.5
        rows.append(await drawn_rows(media, file.path, tmp_path))
    assert all(top <= first < last <= bottom for first, last in rows)
    once, more, headline, credit = rows
    assert more[1] - more[0] > 1.8 * (once[1] - once[0])  # it was broken into lines
    assert credit[0] < headline[0] < once[0]  # the credit stands above, the captions below


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
async def test_the_same_card_is_the_same_picture_and_every_script_is_drawn(tmp_path: Path) -> None:
    cards = [("Once", "caption"), ("小さなカメラがすべての部品を確認しています。ラインのすぐ横で動きます。", "caption"),
             ("كاميرا صغيرة تفحص كل قطعة", "caption"), ("x" * 90, "caption"), ("One\nTwo", "caption")]
    one, two = [await lettered(titles(*cards), tmp_path / name) for name in ("a", "b")]
    assert [f.path.read_bytes() for f in one.files] == [f.path.read_bytes() for f in two.files]
    assert len({f.path.read_bytes() for f in one.files}) == len(cards)


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [" \n ", "\u200b\ufeff"])
async def test_a_card_without_text_is_refused(text: str, tmp_path: Path) -> None:
    plan = await DrawnTitles(os.environ).plan(titles(("Fine", "caption"), (text, "caption")), tmp_path)
    assert plan.why_not == "One of the cards has no text on it."


@needs_browser
@pytest.mark.asyncio
async def test_a_text_that_nobody_could_read_is_refused(tmp_path: Path) -> None:
    job = await lettered(titles(("x" * 300, "caption"), width=40, height=40), tmp_path)
    assert (job.state, job.again) == ("failed", "never")
    assert job.reason == "A text of 300 characters does not fit in a picture this small."
    assert not list(tmp_path.glob("*.png"))


# --- The graphic


@needs_ffmpeg
@needs_browser
@pytest.mark.asyncio
async def test_a_graphic_is_as_long_and_large_as_ordered(tmp_path: Path) -> None:
    tool = DrawnGraphic(os.environ)
    plan = await tool.plan(SHOT, tmp_path)
    job = await tool.start(SHOT, plan.options[0], "one", tmp_path)
    assert job.state == "done", job.reason
    fields = "stream=width,height,nb_read_frames"
    assert ffprobe(job.files[0].path, fields, "-select_streams", "v", "-count_frames") == ["1080", "1920", "15"]


@needs_browser
@pytest.mark.asyncio
@pytest.mark.parametrize("aspect", ["9:16", "16:9", "1:1", "4:5"])
async def test_it_has_the_whole_words_and_leaves_the_captions_their_place(aspect: str) -> None:
    order = SHOT.model_copy(update={"aspect": aspect, "words": GraphicWords(text="word " * 110 + "60%", source="Me")})
    told = DrawnGraphic(os.environ).stage(order)
    top, bottom = safe_lines(frame_for(order.aspect))
    async with open_page(find_browser(os.environ), seconds=60) as page:
        await prepared(page, told)
        assert await page.js("stage.written") == [LABEL, " ".join(order.words.text.split()), "Me"]
        await page.js("stage.draw(120)")
        spots = await page.js("stage.quiet.map((one) => one.toArray())")
    assert all(top - 8 <= above < below <= bottom - 0.2 * (bottom - top) for _, above, _, below in spots)


@pytest.mark.asyncio
async def test_without_words_there_is_no_graphic(tmp_path: Path) -> None:
    plan = await DrawnGraphic(os.environ).plan(SHOT.model_copy(update={"words": None}), tmp_path)
    assert plan.why_not == "Nothing is said over this shot that a graphic could show."
