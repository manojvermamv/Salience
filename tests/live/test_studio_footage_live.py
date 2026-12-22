"""Real listings from Wikimedia Commons and NASA. Reads listings and small pictures; it never fetches a video."""

import pytest

from salience.studio.contracts import MusicOrder, Option, ShotOrder
from salience.studio.tools.http import kind_of
from salience.studio.tools.nasa import NasaFootage
from salience.studio.tools.wikimedia import WikimediaFootage, WikimediaMusic

pytestmark = pytest.mark.live


def _show(words: str, option: Option) -> None:
    source = option.source
    assert source is not None
    print(
        f"{words} | {source.title[:90]} | {source.author[:60]} | {source.licence} | {option.seconds:.0f} s | "
        f"{len(option.previews)} pictures{' | warning' if source.warnings else ''} | {source.page_url}"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["industrial robot", "people walking", "circuit board"])
async def test_the_free_sources_have_something_for_everyday_words(words, tmp_path) -> None:
    order = ShotOrder(wanted=words, search=(words,), seconds=6, aspect="9:16")
    usable = []
    for make in (WikimediaFootage, NasaFootage):
        tool = make({})
        try:
            assert await tool.check() is None
            plan = await tool.plan(order, tmp_path)
        finally:
            await tool.aclose()
        for option in plan.options:
            _show(words, option)
            assert option.source is not None and option.seconds is not None
            assert option.price_micros == 0 and 6 <= option.seconds <= 900
            assert option.source.licence in order.licences
            assert all(kind_of(picture) == "image/jpeg" for picture in option.previews)
            if option.previews and not option.source.warnings:
                usable.append(option)
    assert len(usable) >= 3


@pytest.mark.asyncio
async def test_there_is_free_music(tmp_path) -> None:
    tool = WikimediaMusic({})
    try:
        plan = await tool.plan(MusicOrder(mood="calm piano", search=("calm piano",), seconds=35), tmp_path)
    finally:
        await tool.aclose()
    for option in plan.options:
        _show("calm piano", option)
    assert len(plan.options) >= 3
