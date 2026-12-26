"""What the tools that order clips share: the words of an order, and orders that are never sent twice by themselves."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from salience.studio.contracts import Cancelled, Character, Job, Option, PictureFile, ShotOrder, SoundFile, Spoken, ToolBroken
from salience.studio.tools.filming import FilmsOnce, Made, Maker, Model, Quality, Refused, Speech, Way, in_words, key_refused
from salience.studio.tools.http import Answer
from tests.support.studio_services import Asked, Reply, StandIn, json_reply

CLIP = b"\0\0\0\x18ftypmp42" + b"m" * 500
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40


class Small(StandIn):
    """The least that a video service does."""

    def __init__(self) -> None:
        super().__init__()
        self.orders: list[Any] = []

    def starts_a_job(self, asked: Asked) -> bool:
        return asked.method == "POST"

    def answer(self, asked: Asked) -> Reply:
        if asked.headers.get("authorization") != "Bearer right-key":
            return Reply(401)
        if asked.method == "POST":
            self.orders.append(asked.json())
            return json_reply({"id": f"n-{len(self.orders)}"})
        return json_reply({})


class SmallTool(FilmsOnce[Model[Quality]]):
    MAKER = Maker(
        service="Small", tool_id="small-video", named="{} at Small", key_name="SMALL_KEY", model_name="SMALL_MODEL",
        models=(Model("one", "One", (4, 8), (Quality(720, Decimal("0.105")),), 500, pictures=1, last_frame=False),),
        api="https://api.example.com", file_hosts=(), cancel="never", keeps_files_hours=24,
        number=re.compile(r"n-\d+"), picture_kinds=("image/png",), picture_bytes=100, bytes_in_all=150,
    )  # fmt: skip

    def _shape(self, order: ShotOrder, quality: Quality) -> str:
        return "9:16"

    def _fields(self, order: ShotOrder, way: Way, words: str, seconds: int, quality: Quality) -> dict[str, Any]:
        return {"words": words}

    def _request(
        self, settings: Any, way: Way, pictures: list[PictureFile], recording: SoundFile | None, key: str
    ) -> tuple[str, dict[str, Any]]:
        return "/clips", settings["fields"]

    def _number_in(self, said: dict[str, Any]) -> object:
        return said.get("id")

    async def _standing(self, number: str) -> Job | Made | None:
        return Made(CLIP, 5)

    async def _stop(self, number: str) -> Cancelled:
        return Cancelled(result="too_late")

    async def _ready(self) -> None:
        await self._ask_api("GET", "/me")

    def _refusal(self, answer: Answer) -> Refused | None:
        return key_refused("Small") if answer.status == 401 else None


@pytest.fixture
def small() -> Iterator[Small]:
    with Small() as running:
        yield running


def tool_of(small: Small, key: str = "right-key") -> SmallTool:
    return SmallTool(SmallTool.MAKER, {"SMALL_KEY": key}, base_url=small.url)


def shot(**more: Any) -> ShotOrder:
    return ShotOrder(**{"wanted": "a kite", "seconds": 5, "aspect": "9:16", **more})


def picture(folder: Path, name: str, size: int = 0) -> PictureFile:
    file = folder / f"{name}.png"
    file.write_bytes(PNG + b"\0" * size)
    return PictureFile(sha256=name.encode().hex().ljust(64, "0"), path=file)


def test_a_service_can_have_its_own_way_to_point_to_a_picture(tmp_path: Path) -> None:
    maya = Character(character_id="maya", name="Maya", looks="short hair", pictures=("6d617961".ljust(64, "0"),))
    order = shot(characters=(maya,), pictures=(picture(tmp_path, "maya"),))
    assert "Maya is shown in image 1: short hair." in in_words(order, "characters")
    assert "Maya is shown in @image_1: short hair." in in_words(order, "characters", "@image_{}")


@pytest.mark.asyncio
async def test_a_price_is_rounded_up_and_what_the_model_cannot_do_is_refused(small: Small, tmp_path: Path) -> None:
    tool = tool_of(small)
    (option,) = (await tool.plan(shot(), tmp_path)).options
    assert (option.price_micros, option.seconds) == (840_000, 8)
    first, last, large = picture(tmp_path, "a"), picture(tmp_path, "b"), picture(tmp_path, "c", 80)
    for order, sentence in (
        (shot(seconds=9), "One makes clips of at most 8 seconds."),
        (shot(pictures=(first, last)), "One takes at most 1 picture of the characters."),
        (shot(first_frame=first, last_frame=last), "One can start from a given picture, but not end on one."),
        (shot(last_frame=last), "Small can end on a given picture only when it also starts from one."),
        (shot(first_frame=large), "Small takes pictures of at most 0.0001 MB, and one of these is larger."),
    ):
        assert (await tool.plan(order, tmp_path)).why_not == sentence
    await tool.aclose()


@pytest.mark.asyncio
async def test_speech_costs_what_it_costs_and_a_language_that_its_maker_does_not_name_is_told(small: Small, tmp_path: Path) -> None:
    said = Spoken(speaker="maya", text="Hello!", start_seconds=0, seconds=1)
    order = shot(speech=(said,), language="hi-IN")

    async def planned(speech: Speech | None) -> tuple[str | None, Option]:
        models = (replace(SmallTool.MAKER.models[0], speech=speech),)
        tool = SmallTool(replace(SmallTool.MAKER, models=models), {"SMALL_KEY": "right-key"}, base_url=small.url)
        (option,) = (await tool.plan(order, tmp_path)).options
        await tool.aclose()
        return tool.card.limits.speech, option

    told = "Its maker does not name Hindi among the languages that it speaks, so listen closely."
    speaks, option = await planned(Speech(languages=("en",), dearer=Decimal(2)))
    assert speaks == "words" and option.price_micros == 1_680_000 and told in option.differs
    speaks, option = await planned(Speech(languages=("en", "hi"), recordings=1))
    assert speaks == "sound" and option.price_micros == 840_000 and told not in option.differs
    speaks, option = await planned(None)
    assert speaks is None and "Hello!" not in option.settings["fields"]["words"]


@pytest.mark.asyncio
async def test_pictures_that_are_too_large_together_are_refused(small: Small, tmp_path: Path) -> None:
    tool = tool_of(small)
    many = [picture(tmp_path, name, 40) for name in ("a", "b")]
    assert tool._unfit(many) == "The given pictures are too large together for one order at Small."
    await tool.aclose()


@pytest.mark.asyncio
async def test_a_lost_answer_leaves_a_mark_that_stops_a_second_order(small: Small, tmp_path: Path) -> None:
    tool, order = tool_of(small), shot()
    option = Option(settings={"model": "one", "fields": {"words": "a kite"}}, price_micros=1)
    with small.always(Reply(lost=True), only="starts", after_handling=True), pytest.raises(ToolBroken) as lost:
        await tool.start(order, option, "take", tmp_path)
    assert lost.value.may_have_started
    assert (await tool.start(order, option, "take", tmp_path)).state == "unknown"
    assert (await tool.look("take", tmp_path)).state == "unknown"
    assert len(small.orders) == 1

    other = await tool.start(order, option, "other", tmp_path)
    done = await tool.look(other.job_id, tmp_path)
    assert (done.state, done.charged_micros, done.files[0].path.read_bytes()) == ("done", 5, CLIP)
    await tool.aclose()


@pytest.mark.asyncio
async def test_a_refused_order_leaves_no_mark(small: Small, tmp_path: Path) -> None:
    wrong, right = tool_of(small, "wrong"), tool_of(small)
    option = Option(settings={"model": "one", "fields": {"words": "a kite"}}, price_micros=1)
    refused = await wrong.start(shot(), option, "take", tmp_path)
    assert (refused.state, refused.reason, refused.charged_micros) == ("failed", "The key for Small was refused.", 0)
    assert (await right.start(shot(), option, "take", tmp_path)).state == "working"
    await wrong.aclose()
    await right.aclose()
