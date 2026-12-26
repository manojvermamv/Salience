"""Clips from Kling itself, against a stand-in built from its official pages. Nothing here costs anything."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from salience.studio.contracts import Camera, Character, Job, Option, PictureFile, ShotOrder, SoundFile, Spoken, ToolBroken
from salience.studio.tools.kling import MODELS, KlingVideo
from tests.support.studio_services import Kling, Reply, json_reply
from tests.support.tool_contract import ToolCases, check_tool

CLIP = b"\0\0\0\x18ftypmp42" + b"m" * 5000
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40


def shot(wanted: str = "a robot arm welds a car door", **more: Any) -> ShotOrder:
    return ShotOrder(wanted=wanted, seconds=more.pop("seconds", 6), aspect=more.pop("aspect", "9:16"), **more)


def picture(folder: Path, name: str, content: bytes | None = None) -> PictureFile:
    file = folder / f"{name}.png"
    file.write_bytes(content or PNG + name.encode())
    return PictureFile(sha256=name.encode().hex().ljust(64, "0")[:64], path=file)


@pytest.fixture
def kling() -> Iterator[Kling]:
    with Kling() as running:
        running.clip = CLIP
        yield running


def tool_of(kling: Kling, model: str = "kling-4.0", key: str = Kling.KEY) -> KlingVideo:
    return KlingVideo({"KLING_API_KEY": key, "KLING_MODEL": model}, base_url=kling.url)


@pytest_asyncio.fixture
async def video(kling: Kling) -> AsyncIterator[KlingVideo]:
    tool = tool_of(kling)
    yield tool
    await tool.aclose()


async def first_option(tool: KlingVideo, order: ShotOrder, out_dir: Path) -> Option:
    plan = await tool.plan(order, out_dir)
    assert plan.why_not is None, plan.why_not
    return plan.options[0]


async def begun(tool: KlingVideo, out_dir: Path, order: ShotOrder | None = None, key: str = "take-1") -> Job:
    order = order or shot()
    return await tool.start(order, await first_option(tool, order, out_dir), key, out_dir)


@pytest.mark.asyncio
@pytest.mark.parametrize("model", [model.name for model in MODELS])
async def test_it_keeps_the_rules_for_every_tool(model: str, kling: Kling, tmp_path: Path) -> None:
    down = Kling.no(503, 5001, "Server temporarily unavailable")
    await check_tool(
        lambda: tool_of(kling, model),
        ToolCases(
            order=shot(),
            out_dir=tmp_path,
            started=lambda: len(kling.tasks),
            secrets={"KLING_API_KEY": Kling.KEY},
            run=lambda job_id: kling.move("processing", job_id),
            finish=lambda job_id: kling.move("succeeded", job_id),
            troubles=(
                lambda: kling.always(Reply(lost=True)),
                lambda: kling.always(Kling.no(401, 1002, "Authorization is invalid")),
                lambda: kling.always(down),
                lambda: kling.always(Reply(lost=True), only="starts", after_handling=True),
                lambda: kling.always(down, only="starts", after_handling=True),
                lambda: kling.always(Reply(200, b"<html>"), only="starts", after_handling=True),
            ),
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "prices"),
    [
        # 6 seconds. A unit of the newer models is told as $0.157 and is a little less, so this is never too low.
        ("kling-4.0", [1_413_000, 942_000]),
        ("kling-4.5-preview", [1_478_940, 395_640]),
        ("kling-4.0-flash", [565_200]),
        ("kling-3.0-turbo", [840_000, 672_000]),
        ("kling-3.0", [672_000, 504_000]),
    ],
)
async def test_a_clip_is_planned_at_the_price_of_the_list(model: str, prices: list[int], kling: Kling, tmp_path: Path) -> None:
    tool = tool_of(kling, model)
    plan = await tool.plan(shot(seconds=5.2), tmp_path)
    assert [one.price_micros for one in plan.options] == prices
    assert plan.options[0].seconds == 6 and kling.tasks == {}
    await tool.aclose()


@pytest.mark.asyncio
async def test_the_closest_shape_is_taken_and_said(kling: Kling, tmp_path: Path) -> None:
    for model, shape in (("kling-4.0", "3:4"), ("kling-3.0", "1:1")):
        tool = tool_of(kling, model)
        option = await first_option(tool, shot(aspect="4:5"), tmp_path)
        assert f"It is made in the shape {shape} and has to be cut to 4:5." in option.differs
        assert option.settings["fields"]["settings"]["aspect_ratio"] == shape
        await tool.aclose()


@pytest.mark.asyncio
async def test_the_order_reaches_the_model_in_its_own_fields(video: KlingVideo, kling: Kling, tmp_path: Path) -> None:
    maya = Character(character_id="maya", name="Maya", looks="short black hair", pictures=("6d617961".ljust(64, "0"),))
    order = shot(
        "Maya opens a door", style="warm evening light", avoid="text", characters=(maya,),
        pictures=(picture(tmp_path, "maya"),), camera=Camera(framing="close", move="push_in"),
    )  # fmt: skip
    await begun(video, tmp_path, order)

    (task,) = kling.tasks.values()
    assert task.path == "/omni-video/kling-4.0"
    words, shown = task.body["contents"]
    assert words["text"] == (
        "Maya opens a door. Maya is shown in @image_1: short black hair. One continuous shot without a cut. Style: warm evening light. "
        "Camera: close-up, slowly moving in. Do not show: text."
    )
    assert (shown["type"], shown["id"]) == ("refer_image", "image_1") and shown["url"].startswith("iVBORw0KGgo")
    assert task.body["settings"] == {"resolution": "1080p", "duration": 6, "aspect_ratio": "9:16"}


@pytest.mark.asyncio
async def test_a_clip_can_go_from_one_given_picture_to_another(video: KlingVideo, kling: Kling, tmp_path: Path) -> None:
    order = shot(first_frame=picture(tmp_path, "first"), last_frame=picture(tmp_path, "last"))
    option = await first_option(video, order, tmp_path)
    assert "Its shape is that of the first picture." in option.differs
    await video.start(order, option, "take-1", tmp_path)
    (task,) = kling.tasks.values()
    assert task.path == "/image-to-video/kling-4.0" and "aspect_ratio" not in task.body["settings"]
    assert [one["type"] for one in task.body["contents"]] == ["prompt", "first_frame", "last_frame"]

    flash = tool_of(kling, "kling-4.0-flash")
    why_not = (await flash.plan(order, tmp_path)).why_not
    assert why_not == "Kling 4.0 Flash can start from a given picture, but not end on one."
    await flash.aclose()


@pytest.mark.asyncio
async def test_a_model_that_can_be_silent_is_told_to_be_and_to_stay_in_one_shot(kling: Kling, tmp_path: Path) -> None:
    for model, order in (
        ("kling-3.0", shot()),
        ("kling-3.0", shot(first_frame=picture(tmp_path, "first"))),
        ("kling-3.0", shot(pictures=(picture(tmp_path, "one"),))),
    ):
        tool = tool_of(kling, model)
        await begun(tool, tmp_path, order, key=f"{model}-{len(kling.tasks)}")
        *_, task = kling.tasks.values()
        assert task.path.startswith("/omni-video/kling-3.0-omni" if order.pictures else ("/text-to-video", "/image-to-video"))
        assert (task.body["settings"]["audio"], task.body["settings"]["multi_shot"]) == ("off", False)
        await tool.aclose()


@pytest.mark.asyncio
async def test_a_started_clip_is_followed_to_its_file_and_says_what_it_cost(
    video: KlingVideo, kling: Kling, tmp_path: Path
) -> None:
    job = await begun(video, tmp_path)
    assert (job.state, job.charged_micros) == ("working", None)
    kling.move("processing")
    assert (await video.look(job.job_id, tmp_path)).state == "working"
    paid = [
        {"charge_type": "cash", "cash_type": "balance", "amount": "1.0000001", "currency": "USD"},
        {"charge_type": "cash", "cash_type": "test_balance", "amount": "0.25", "currency": "USD"},
    ]
    kling.move("succeeded", billing=paid)

    done = await video.look(job.job_id, tmp_path)

    assert (done.state, done.charged_micros) == ("done", 1_250_001)
    assert done.files[0].path.parent == tmp_path and done.files[0].path.read_bytes() == CLIP
    assert await video.look(job.job_id, tmp_path) == done
    assert kling.count("GET", "/cdn/") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "billing",
    [
        None,
        [],
        [{"charge_type": "unit", "amount": "9", "package_type": "video"}],
        [{"charge_type": "cash", "amount": "9", "currency": "CNY"}],
        [{"charge_type": "cash", "amount": "nonsense", "currency": "USD"}],
    ],
)
async def test_a_cost_that_is_not_told_in_dollars_is_not_guessed(
    billing: Any, video: KlingVideo, kling: Kling, tmp_path: Path
) -> None:
    job = await begun(video, tmp_path)
    kling.move("succeeded", billing=billing)
    done = await video.look(job.job_id, tmp_path)
    assert (done.state, done.charged_micros) == ("done", None)


@pytest.mark.asyncio
async def test_a_failure_says_why(video: KlingVideo, kling: Kling, tmp_path: Path) -> None:
    job = await begun(video, tmp_path)
    for message, says, again in (
        ("Failure to pass the risk control system", "Kling's own rules did not allow this clip.", "never"),
        ("Something else", "Kling could not make this clip.", "later"),
    ):
        kling.move("failed", message=message)
        ended = await video.look(job.job_id, tmp_path)
        # It promises nowhere that a failed one is free, so nothing is said of its cost.
        assert (ended.state, ended.reason, ended.again, ended.charged_micros) == ("failed", says, again, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code", "says", "again"),
    [
        (429, 1303, "Kling is busy.", "later"),
        (429, 1101, "There is not enough credit in the Kling account.", "later"),
        (429, 1102, "There is not enough credit in the Kling account.", "later"),
        (429, 1100, "Kling says that something is wrong with this account.", "never"),
        (403, 1103, "Kling does not offer this model to this account.", "never"),
        (403, 1305, "The Kling account lets this key be used only from other addresses.", "never"),
        (400, 1301, "Kling's own rules did not allow this clip.", "never"),
        (400, 1201, "Kling did not accept this order.", "never"),
    ],
)
async def test_a_clear_no_is_told_and_the_order_can_be_sent_anew(
    status: int, code: int, says: str, again: str, video: KlingVideo, kling: Kling, tmp_path: Path
) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    kling.instead(Kling.no(status, code, "Something in English."), method="POST")
    refused = await video.start(order, option, "take-1", tmp_path)
    assert (refused.state, refused.reason, refused.again, refused.charged_micros) == ("failed", says, again, 0)
    assert (await video.start(order, option, "take-1", tmp_path)).state == "working" and len(kling.tasks) == 1


@pytest.mark.asyncio
async def test_an_order_whose_answer_was_lost_is_found_by_our_own_name_and_never_sent_again(
    video: KlingVideo, kling: Kling, tmp_path: Path
) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    with kling.always(Reply(lost=True), only="starts", after_handling=True), pytest.raises(ToolBroken) as lost:
        await video.start(order, option, "take-1", tmp_path)
    assert lost.value.may_have_started
    later = tool_of(kling)
    seen = await later.look("take-1", tmp_path)
    again = await later.start(order, option, "take-1", tmp_path)
    assert (seen.state, seen.job_id, again.state) == ("working", "take-1", "working")
    assert again.job_id in kling.tasks and len(kling.tasks) == 1
    await later.aclose()


@pytest.mark.asyncio
async def test_an_order_that_kling_does_not_know_stays_unknown(video: KlingVideo, kling: Kling, tmp_path: Path) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    kling.instead(Reply(lost=True), method="POST")
    with pytest.raises(ToolBroken):
        await video.start(order, option, "take-1", tmp_path)
    again, seen = await video.start(order, option, "take-1", tmp_path), await video.look("take-1", tmp_path)
    assert again == seen and seen.state == "unknown"
    assert seen.reason == "It is not known what became of this order at Kling. Look into the account there."
    assert kling.tasks == {}
    with pytest.raises(ToolBroken, match="not known whether Kling has this clip"):
        await video.cancel("take-1")


@pytest.mark.asyncio
async def test_nothing_is_told_to_kling_about_the_job_but_a_name_without_meaning(
    video: KlingVideo, kling: Kling, tmp_path: Path
) -> None:
    await begun(video, tmp_path, key="project-of-somebody/shot-3")
    (task,) = kling.tasks.values()
    assert "somebody" not in str(task.body)


@pytest.mark.asyncio
async def test_a_clip_cannot_be_stopped_and_that_is_said(video: KlingVideo, kling: Kling, tmp_path: Path) -> None:
    job = await begun(video, tmp_path)
    assert video.card.cancel == "never"
    assert (await video.cancel(job.job_id)).result == "still_running"
    kling.move("succeeded")
    assert (await video.cancel(job.job_id)).result == "too_late"


@pytest.mark.asyncio
async def test_the_key_goes_nowhere_else_and_is_never_told(
    video: KlingVideo, kling: Kling, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    job = await begun(video, tmp_path)
    kling.files_at = "https://files.example.com"
    kling.move("succeeded")
    with pytest.raises(ToolBroken, match="file server that this tool does not know yet"):
        await video.look(job.job_id, tmp_path)
    assert Kling.KEY not in caplog.text + repr(video) + "".join(
        file.read_text("utf-8", "replace") for file in tmp_path.iterdir() if file.is_file()
    )


@pytest.mark.asyncio
async def test_an_unknown_model_and_a_missing_key_are_said(kling: Kling, tmp_path: Path) -> None:
    for tool, sentence in (
        (KlingVideo({}), "There is no key for Kling."),
        (tool_of(kling, "kling-99"), "Kling has no model kling-99 that is known here."),
        (tool_of(kling, key="nonsense"), "The key for Kling was refused."),
    ):
        assert await tool.check() == sentence
        assert (await tool.plan(shot(), tmp_path)).why_not == sentence
        await tool.aclose()


@pytest.mark.asyncio
async def test_an_answer_that_says_no_with_a_yes_is_not_taken_for_a_job(
    video: KlingVideo, kling: Kling, tmp_path: Path
) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    kling.instead(json_reply({"code": 5000, "message": "Internal", "data": None}), method="POST")
    with pytest.raises(ToolBroken) as unclear:
        await video.start(order, option, "take-1", tmp_path)
    assert unclear.value.may_have_started


def talking(folder: Path, **more: Any) -> ShotOrder:
    recording = folder / "speech.wav"
    recording.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\0" * 600)
    maya = Character(character_id="maya", name="Maya", looks="short black hair", pictures=more.pop("looks", ()))
    said = Spoken(speaker="maya", text="नमस्ते!", start_seconds=0.5, seconds=1.0)
    return shot(
        "Maya waves", characters=(maya,), speech=(said,), language="hi",
        speech_sound=SoundFile(sha256="a" * 64, path=recording), **more,
    )  # fmt: skip


@pytest.mark.asyncio
async def test_people_speak_from_the_words_and_sound_costs_more_where_the_list_says_so(kling: Kling, tmp_path: Path) -> None:
    tool = tool_of(kling, "kling-3.0")
    assert tool.card.limits.speech == "words"
    assert [one.price_micros for one in (await tool.plan(talking(tmp_path, seconds=5), tmp_path)).options] == [840_000, 630_000]
    await begun(tool, tmp_path, talking(tmp_path))
    (task,) = kling.tasks.values()
    assert task.body["settings"]["audio"] == "native"
    assert "Maya says in Hindi: “नमस्ते!”" in task.body["prompt"] and "Audio 1" not in task.body["prompt"]
    await tool.aclose()
