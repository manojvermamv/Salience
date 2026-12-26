"""The slides as the browser of this computer draws them: real pictures, each word on them and in its place."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from salience.studio.browser import BrowserFailed, BrowserMissing, find_browser
from salience.base.pictures import picture_size
from salience.studio.slide_pictures import BrowserSlides
from salience.studio.slides import HEIGHT, LETTERS, WIDTH, Block, Slide, faults_seen
from tests.unit.test_studio_slides import World

pytestmark = pytest.mark.asyncio


def has_browser() -> bool:
    try:
        find_browser(os.environ)
    except BrowserMissing:
        return False
    return True


needs_browser = pytest.mark.skipif(not has_browser(), reason="Google Chrome is not installed here")
LONG = " ".join(["seventeen"] * 38 + ["bees", "dance."])
DECK = (
    Slide(kind="cover", heading="Why honeybees dance in the dark of the hive"),
    Slide(kind="claim", blocks=(Block(text="A hive holds up to 60,000 bees.", source="Hive Notes, 2026-05-21"),), figure="up to 60,000 bees"),
    Slide(kind="claim", blocks=(Block(text=LONG, source="According to the Journal of Experimental Beekeeping in May 2026"),)),
    Slide(kind="claim", blocks=(Block(text="The union says that Acme hid two accidents.", source="Weld News"), Block(text="Acme denies this.", source="Weld News"))),
    Slide(kind="sources", heading="Sources", lines=tuple(f"{n}. Hive Notes, 2026-05-21, hives.example/the-dance-of-the-bees-{n}" for n in range(2, 10))),
)  # fmt: skip


@needs_browser
async def test_every_word_stands_inside_the_margin_and_can_be_read(tmp_path: Path) -> None:
    drawn = await BrowserSlides(os.environ).draw(DECK)
    assert [faults_seen(number, slide, one) for number, (slide, one) in enumerate(zip(DECK, drawn, strict=True), 1)] == [()] * 5
    for number, one in enumerate(drawn):
        file = tmp_path / f"{number}.jpg"
        file.write_bytes(one.picture)
        assert picture_size(file) == (WIDTH, HEIGHT) and one.picture.startswith(b"\xff\xd8\xff")
        assert len(one.picture) < 1_000_000  # as the strictest network takes them
        assert all(before.bottom <= after.top for before, after in zip(one.letters, one.letters[1:], strict=False))
    assert drawn[0].letters[0].size > drawn[2].letters[0].size  # the hook is large


@needs_browser
async def test_the_same_slide_is_the_same_picture() -> None:
    drawer = BrowserSlides(os.environ)
    assert await drawer.draw(DECK[:2]) == await drawer.draw(DECK[:2])


@needs_browser
@pytest.mark.parametrize(
    "slide",
    [
        Slide(kind="cover", heading="Donaudampfschifffahrtselektrizitätenhauptbetriebswerkbauunterbeamtengesellschaft"),
        Slide(kind="claim", blocks=(Block(text=" ".join(["Rindfleischetikettierungsüberwachung"] * 30), source="A"),)),
        Slide(kind="sources", heading="Sources", lines=tuple(f"{n}. A publisher with a long name, 2026-05-21, {'long' * 14}.example" for n in range(20))),
    ],
)  # fmt: skip
async def test_what_does_not_fit_is_a_fault_and_is_neither_cut_nor_made_tiny(slide: Slide) -> None:
    (drawn,) = await BrowserSlides(os.environ).draw([slide])
    assert faults_seen(1, slide, drawn) == ("Slide 1 has more text than fits on it.",)
    assert all(one.size >= LETTERS[one.role].smallest for one in drawn.letters)
    assert "".join(one.text for one in drawn.letters).replace(" ", "") == "".join(text for _, text in slide.texts).replace(" ", "")


@needs_browser
async def test_the_studio_plans_a_deck_with_the_real_browser(tmp_path: Path) -> None:
    world = World(tmp_path)
    object.__setattr__(world.bench, "slides", BrowserSlides(os.environ))
    made = await world.begin()
    await world.maker.write(made)
    plan = await world.maker.price(made)
    assert len(plan["slides"]) == 5
    for one in plan["slides"]:
        assert picture_size(await made.kept_file(one["sha256"])) == (WIDTH, HEIGHT)


async def test_without_a_browser_it_says_so() -> None:
    drawer = BrowserSlides({"STUDIO_BROWSER": "/nowhere/chrome"})
    assert await drawer.check() == "STUDIO_BROWSER does not name a program that can be run."
    with pytest.raises(BrowserMissing):
        await drawer.draw(DECK)


async def test_a_browser_that_ends_is_told_as_a_sentence() -> None:
    with pytest.raises(BrowserFailed):
        await BrowserSlides({"STUDIO_BROWSER": "/usr/bin/true"}).draw(DECK)
