"""Clips from Google's Gemini Omni Flash, against a stand-in built from its official pages. Nothing here costs anything."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from salience.studio.contracts import Character, Job, Option, PictureFile, ShotOrder, ToolBroken
from salience.studio.tools.omni import OmniVideo
from tests.support.studio_services import Omni, Reply
from tests.support.tool_contract import ToolCases, check_tool

CLIP = b"\0\0\0\x18ftypmp42" + b"m" * 5000
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40


def shot(wanted: str = "a robot arm welds a car door", **more: Any) -> ShotOrder:
    return ShotOrder(wanted=wanted, seconds=more.pop("seconds", 6), aspect=more.pop("aspect", "9:16"), **more)


def picture(folder: Path, name: str) -> PictureFile:
    file = folder / f"{name}.png"
    file.write_bytes(PNG + name.encode())
    return PictureFile(sha256=name.encode().hex().ljust(64, "0")[:64], path=file)


@pytest.fixture
def omni() -> Iterator[Omni]:
    with Omni() as running:
        running.clip = CLIP
        yield running


def tool_of(omni: Omni, key: str = Omni.KEY, **more: str) -> OmniVideo:
    return OmniVideo({"GEMINI_API_KEY": key, **more}, base_url=omni.url)


@pytest_asyncio.fixture
async def video(omni: Omni) -> AsyncIterator[OmniVideo]:
    tool = tool_of(omni)
    yield tool
    await tool.aclose()


async def first_option(tool: OmniVideo, order: ShotOrder, out_dir: Path) -> Option:
    plan = await tool.plan(order, out_dir)
    assert plan.why_not is None, plan.why_not
    return plan.options[0]


async def begun(tool: OmniVideo, out_dir: Path, order: ShotOrder | None = None, key: str = "take-1") -> Job:
    order = order or shot()
    return await tool.start(order, await first_option(tool, order, out_dir), key, out_dir)


@pytest.mark.asyncio
async def test_it_keeps_the_rules_for_every_tool(omni: Omni, tmp_path: Path) -> None:
    down = Omni.no(503, "service_unavailable")
    await check_tool(
        lambda: tool_of(omni),
        ToolCases(
            order=shot(),
            out_dir=tmp_path,
            started=lambda: len(omni.jobs),
            secrets={"GEMINI_API_KEY": Omni.KEY},
            run=lambda job_id: omni.move("in_progress", job_id),
            finish=lambda job_id: omni.move("completed", job_id),
            troubles=(
                lambda: omni.always(Reply(lost=True)),
                lambda: omni.always(Omni.no(401, "authentication")),
                lambda: omni.always(down),
                lambda: omni.always(Reply(lost=True), only="starts", after_handling=True),
                lambda: omni.always(down, only="starts", after_handling=True),
                lambda: omni.always(Reply(200, b"<html>"), only="starts", after_handling=True),
            ),
        ),
    )


@pytest.mark.asyncio
async def test_a_price_covers_the_clip_and_the_tokens_beside_it(video: OmniVideo, omni: Omni, tmp_path: Path) -> None:
    plan = await video.plan(shot(seconds=5.2), tmp_path)
    # 6 seconds of 8688, 5792 and 1931 tokens at $12 a million, and 7 cents for what is read and thought
    assert [one.price_micros for one in plan.options] == [695_536, 487_024, 209_032]
    assert plan.options[0].seconds == 6 and omni.jobs == {}


@pytest.mark.asyncio
async def test_what_it_cannot_do_is_refused_or_said_beforehand(video: OmniVideo, omni: Omni, tmp_path: Path) -> None:
    first, last = picture(tmp_path, "first"), picture(tmp_path, "last")
    shown = [picture(tmp_path, f"p{at}") for at in range(4)]

    def cast(*groups: list[PictureFile]) -> tuple[Character, ...]:
        return tuple(
            Character(character_id=f"c{at}", name=f"P{at}", looks="a coat", pictures=tuple(one.sha256 for one in group))
            for at, group in enumerate(groups)
        )

    for order, sentence in (
        (shot(seconds=16), "Gemini Omni 1.2 Flash makes clips of at most 15 seconds."),
        (
            shot(seconds=11, first_frame=first, last_frame=last),
            "From one given picture to another, Gemini Omni 1.2 Flash makes at most 10 seconds.",
        ),
        (
            shot(pictures=tuple(shown[:3]), characters=cast(shown[:1], shown[1:2], shown[2:3])),
            "Gemini Omni 1.2 Flash keeps the looks of at most 2 characters.",
        ),
        (
            shot(pictures=tuple(shown), characters=cast(shown)),
            "Gemini Omni 1.2 Flash takes at most 3 pictures of each character.",
        ),
    ):
        assert (await video.plan(order, tmp_path)).why_not == sentence
    assert (await video.plan(shot(seconds=15, first_frame=first), tmp_path)).why_not is None
    assert "It is made in the shape 16:9 and has to be cut to 1:1." in (
        await first_option(video, shot(aspect="1:1"), tmp_path)
    ).differs


@pytest.mark.asyncio
async def test_the_order_reaches_the_model_in_its_own_fields(video: OmniVideo, omni: Omni, tmp_path: Path) -> None:
    maya = Character(character_id="maya", name="Maya", looks="short black hair", pictures=("6d617961".ljust(64, "0"),))
    await begun(video, tmp_path, shot("Maya opens a door", characters=(maya,), pictures=(picture(tmp_path, "maya"),)))

    (job,) = omni.jobs.values()
    shown, words = job.body["input"]
    assert shown["mime_type"] == "image/png" and shown["data"].startswith("iVBORw0KGgo")
    # Left to itself it cuts between several shots.
    assert words["text"] == (
        "In a single continuous shot, with no scene cuts. Maya opens a door. Maya is shown in image 1: short black hair."
    )
    assert job.body["response_format"] == {
        "type": "video", "aspect_ratio": "9:16", "duration": "6s", "resolution": "1080p", "delivery": "uri",
    }  # fmt: skip
    assert job.body["generation_config"] == {"video_config": {"task": "reference_to_video"}}
    assert job.body["background"] is True and job.body["store"] is True


@pytest.mark.asyncio
async def test_a_clip_can_go_from_one_given_picture_to_another(video: OmniVideo, omni: Omni, tmp_path: Path) -> None:
    order = shot(first_frame=picture(tmp_path, "first"), last_frame=picture(tmp_path, "last"))
    option = await first_option(video, order, tmp_path)
    assert not any("shape" in one for one in option.differs)  # it makes the shape that it is told
    await video.start(order, option, "take-1", tmp_path)
    (job,) = omni.jobs.values()
    assert job.body["generation_config"]["video_config"]["task"] == "image_to_video"
    assert [one["type"] for one in job.body["input"]] == ["image", "image", "text"]


@pytest.mark.asyncio
@pytest.mark.parametrize("gives", ["data", "uri"])
async def test_a_started_clip_is_followed_to_its_file_and_says_what_it_cost(
    gives: str, video: OmniVideo, omni: Omni, tmp_path: Path
) -> None:
    omni.gives = gives
    job = await begun(video, tmp_path)
    assert (job.state, (await video.look(job.job_id, tmp_path)).state) == ("working", "working")
    omni.move("completed")

    done = await video.look(job.job_id, tmp_path)

    # 6 x 8688 tokens of video at $12 a million, 1000 read at $1.50 and 200 thought at $9
    assert (done.state, done.charged_micros) == ("done", 628_836)
    assert done.files[0].path.parent == tmp_path and done.files[0].path.read_bytes() == CLIP
    asked = len(omni.asked)
    assert await video.look(job.job_id, tmp_path) == done and len(omni.asked) == asked


@pytest.mark.asyncio
async def test_a_clip_that_was_held_back_is_said(video: OmniVideo, omni: Omni, tmp_path: Path) -> None:
    omni.gives = ""
    job = await begun(video, tmp_path)
    omni.move("completed", usage={"total_input_tokens": 1000, "total_output_tokens": 0})
    ended = await video.look(job.job_id, tmp_path)
    assert (ended.state, ended.reason) == ("failed", "Google says the clip is finished, but gave no file.")
    assert ended.charged_micros == 1500


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code", "says", "again"),
    [
        ("failed", "RESOURCE_EXHAUSTED", "Google is busy, or what this account may ask for in a day is used up.", "later"),
        ("failed", "PROHIBITED_CONTENT", "Google's own rules did not allow this clip.", "never"),
        ("failed", "safety", "Google's own rules did not allow this clip.", "never"),
        ("failed", "INTERNAL", "Google could not make this clip.", "later"),
        ("incomplete", "", "Google could not make this clip.", "later"),
    ],
)
async def test_a_failure_says_why(
    status: str, code: str, says: str, again: str, video: OmniVideo, omni: Omni, tmp_path: Path
) -> None:
    job = await begun(video, tmp_path)
    omni.move(status, errors=[{"code": code, "message": "Something in English."}])
    ended = await video.look(job.job_id, tmp_path)
    assert (ended.state, ended.reason, ended.again, ended.charged_micros) == ("failed", says, again, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "says", "again"),
    [
        (Omni.no(429, "quota_exceeded"), "Google is busy.", "later"),
        (Omni.no(402, "payment_required"), "There is not enough credit in the Google account.", "later"),
        (Omni.no(403, "permission_denied"), "The key for Google was refused.", "never"),
        (Omni.no(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key."), "The key for Google was refused.", "never"),
        (Omni.no(400, "failed_precondition"), "Google wants billing to be switched on for the project of this key.", "never"),
        (Omni.no(400, "prohibited_content"), "Google's own rules did not allow this clip.", "never"),
        (Omni.no(400, "invalid_request"), "Google did not accept this order.", "never"),
        (Omni.no(404, "model_not_found"), "Google does not offer this model to this account.", "never"),
    ],
)
async def test_a_clear_no_is_told_and_the_order_can_be_sent_anew(
    reply: Reply, says: str, again: str, video: OmniVideo, omni: Omni, tmp_path: Path
) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    omni.instead(reply, method="POST")
    refused = await video.start(order, option, "take-1", tmp_path)
    assert (refused.state, refused.reason, refused.again, refused.charged_micros) == ("failed", says, again, 0)
    assert (await video.start(order, option, "take-1", tmp_path)).state == "working" and len(omni.jobs) == 1


@pytest.mark.asyncio
async def test_an_order_whose_answer_was_lost_is_never_sent_again(video: OmniVideo, omni: Omni, tmp_path: Path) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    with omni.always(Reply(lost=True), only="starts", after_handling=True), pytest.raises(ToolBroken) as lost:
        await video.start(order, option, "take-1", tmp_path)
    assert lost.value.may_have_started
    again, seen = await video.start(order, option, "take-1", tmp_path), await video.look("take-1", tmp_path)
    assert again == seen and seen.state == "unknown" and len(omni.jobs) == 1
    with pytest.raises(ToolBroken, match="not known whether Google has this clip"):
        await video.cancel("take-1")


@pytest.mark.asyncio
async def test_a_running_clip_is_told_to_stop_and_no_money_is_promised(video: OmniVideo, omni: Omni, tmp_path: Path) -> None:
    job = await begun(video, tmp_path)
    assert (await video.cancel(job.job_id)).result == "asked"
    ended = await video.look(job.job_id, tmp_path)
    assert (ended.state, ended.charged_micros) == ("cancelled", None)
    assert (await video.cancel(job.job_id)).result == "too_late"
    assert omni.count("POST", "/cancel") == 1


@pytest.mark.asyncio
async def test_the_key_goes_nowhere_else_and_is_never_told(
    video: OmniVideo, omni: Omni, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    omni.gives, omni.moved_to = "uri", "https://files.example.com/clip.mp4"
    job = await begun(video, tmp_path)
    omni.move("completed")
    with pytest.raises(ToolBroken, match="file server that this tool does not know yet"):
        await video.look(job.job_id, tmp_path)
    assert Omni.KEY not in caplog.text + repr(video) + "".join(
        file.read_text("utf-8", "replace") for file in tmp_path.iterdir() if file.is_file()
    )


@pytest.mark.asyncio
async def test_a_clip_at_a_strange_address_is_not_asked_for_with_the_key(
    video: OmniVideo, omni: Omni, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await begun(video, tmp_path)
    omni.move("completed")
    told = omni._told

    def elsewhere(name: str, job: Any) -> dict[str, Any]:
        said = told(name, job)
        said["steps"][-1]["content"][0] = {"type": "video", "uri": "https://generativelanguage.googleapis.com.example.com/x"}
        return said

    monkeypatch.setattr(omni, "_told", elsewhere)
    asked = len(omni.asked)
    with pytest.raises(ToolBroken, match="file server that this tool does not know yet"):
        await video.look(job.job_id, tmp_path)
    assert len(omni.asked) == asked + 1


@pytest.mark.asyncio
async def test_an_unknown_model_and_a_missing_key_are_said(omni: Omni, tmp_path: Path) -> None:
    for tool, sentence in (
        (OmniVideo({}), "There is no key for Google."),
        (tool_of(omni, OMNI_MODEL="veo-3.1"), "Google has no model veo-3.1 that is known here."),
        (tool_of(omni, key="nonsense"), "The key for Google was refused."),
    ):
        assert await tool.check() == sentence
        assert (await tool.plan(shot(), tmp_path)).why_not == sentence
        await tool.aclose()
