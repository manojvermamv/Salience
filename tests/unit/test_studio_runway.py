"""Clips from Runway, against a stand-in built from its official description. Nothing here costs anything."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from salience.studio.contracts import Camera, Character, Job, Option, PictureFile, ShotOrder, SoundFile, Spoken, ToolBroken, VoiceOrder
from salience.studio.tools.runway import MODELS, RunwayVideo
from tests.support.studio_services import Reply, Runway, json_reply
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
def runway() -> Iterator[Runway]:
    with Runway() as running:
        running.clip = CLIP
        yield running


def tool_of(runway: Runway, model: str = "happywan", key: str = Runway.KEY) -> RunwayVideo:
    return RunwayVideo({"RUNWAYML_API_SECRET": key, "RUNWAY_MODEL": model}, base_url=runway.url)


@pytest_asyncio.fixture
async def video(runway: Runway) -> AsyncIterator[RunwayVideo]:
    tool = tool_of(runway)
    yield tool
    await tool.aclose()


async def first_option(tool: RunwayVideo, order: ShotOrder, out_dir: Path) -> Option:
    plan = await tool.plan(order, out_dir)
    assert plan.why_not is None, plan.why_not
    return plan.options[0]


async def begun(tool: RunwayVideo, out_dir: Path, order: ShotOrder | None = None, key: str = "take-1") -> Job:
    order = order or shot()
    return await tool.start(order, await first_option(tool, order, out_dir), key, out_dir)


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["happywan", "kling_4_5", "veo3.1_fast"])
async def test_it_keeps_the_rules_for_every_tool(model: str, runway: Runway, tmp_path: Path) -> None:
    down = json_reply({"error": "Service unavailable"}, 503)
    await check_tool(
        lambda: tool_of(runway, model),
        ToolCases(
            order=shot(),
            out_dir=tmp_path,
            started=lambda: len(runway.tasks),
            secrets={"RUNWAYML_API_SECRET": Runway.KEY},
            run=lambda job_id: runway.move("RUNNING", job_id),
            finish=lambda job_id: runway.move("SUCCEEDED", job_id),
            troubles=(
                lambda: runway.always(Reply(lost=True)),
                lambda: runway.always(json_reply({"error": "The API key is not valid."}, 401)),
                lambda: runway.always(down),
                lambda: runway.always(Reply(lost=True), only="starts", after_handling=True),
                lambda: runway.always(down, only="starts", after_handling=True),
                lambda: runway.always(Reply(200, b"<html>"), only="starts", after_handling=True),
            ),
        ),
    )


def test_every_model_has_a_price_and_a_size_for_each_quality() -> None:
    for model in MODELS:
        assert model.qualities, model.name
        for quality in model.qualities:
            assert quality.credits > 0 and set(quality.sizes) == {"9:16", "16:9", "1:1", "4:5"}, model.name
        assert list(model.qualities) == sorted(model.qualities, key=lambda one: -one.lines)


@pytest.mark.asyncio
async def test_a_clip_is_planned_at_the_price_of_the_list(video: RunwayVideo, runway: Runway, tmp_path: Path) -> None:
    sharp, softer, small = (await video.plan(shot(seconds=5.2), tmp_path)).options
    # 6 seconds at 20, 10 and 5 credits, each of them a cent
    assert [one.price_micros for one in (sharp, softer, small)] == [1_200_000, 600_000, 300_000]
    assert sharp.seconds == 6 and sharp.source is None
    assert "The clip is 6 seconds long, a little longer than asked." in sharp.differs
    assert "It is made with 720 lines, so it is a little softer." in softer.differs
    assert runway.tasks == {}


@pytest.mark.asyncio
async def test_a_model_with_fixed_lengths_gets_the_next_longer_one(runway: Runway, tmp_path: Path) -> None:
    tool = tool_of(runway, "veo3.1_fast")
    assert (await first_option(tool, shot(seconds=4.3), tmp_path)).seconds == 6
    assert (await tool.plan(shot(seconds=8.2), tmp_path)).why_not == "Veo 3.1 Fast makes clips of at most 8 seconds."
    await tool.aclose()


@pytest.mark.asyncio
async def test_an_account_without_enough_credit_is_told_before_anything_is_ordered(
    video: RunwayVideo, runway: Runway, tmp_path: Path
) -> None:
    runway.credits = 70  # enough for the softer clip of 6 seconds and not for the sharp one
    plan = await video.plan(shot(), tmp_path)
    assert [one.price_micros for one in plan.options] == [600_000, 300_000]
    runway.credits = 7
    plan = await video.plan(shot(), tmp_path)
    assert plan.why_not == "The Runway account has $0.07 left, and this clip takes $0.30." and plan.ask_again
    runway.credits = 0
    assert await video.check() == "There is no credit left in the Runway account."


@pytest.mark.asyncio
async def test_what_the_model_cannot_do_is_refused_or_said_beforehand(
    video: RunwayVideo, runway: Runway, tmp_path: Path
) -> None:
    last = picture(tmp_path, "last")
    large = picture(tmp_path, "large", PNG + b"\0" * 4_000_000)
    for order, sentence in (
        (shot(seconds=46), "HappyWan makes clips of at most 45 seconds."),
        (shot(last_frame=last), "Runway can end on a given picture only when it also starts from one."),
        (shot(first_frame=large), "Runway takes pictures of at most 3.7 MB, and one of these is larger."),
        (VoiceOrder(text="Hi", language="en"), "This tool only makes video clips."),
    ):
        plan = await video.plan(order, tmp_path)
        assert (plan.why_not, plan.ask_again) == (sentence, False)
    assert runway.asked == []
    option = await first_option(video, shot(seed=7), tmp_path)
    assert option.differs == ("It takes no seed, so making it again gives another clip.",)


@pytest.mark.asyncio
async def test_the_order_reaches_the_model_in_its_own_fields(video: RunwayVideo, runway: Runway, tmp_path: Path) -> None:
    maya = Character(character_id="maya", name="Maya", looks="short black hair", pictures=("6d617961".ljust(64, "0"),))
    order = shot(
        "Maya opens a door", style="warm evening light", avoid="text", characters=(maya,),
        pictures=(picture(tmp_path, "maya"),), camera=Camera(framing="close", move="push_in"),
    )  # fmt: skip
    await begun(video, tmp_path, order)

    (task,) = runway.tasks.values()
    assert (task.path, task.body["model"], task.body["ratio"]) == ("/v1/text_to_video", "happywan", "1080:1920")
    assert (task.body["duration"], task.body["audio"]) == (6, False)  # the studio lays its own sound
    assert len(task.body["references"]) == 1
    assert task.body["promptText"] == (
        "Maya opens a door. Maya is shown in image 1: short black hair. One continuous shot without a cut. Style: warm evening light. "
        "Camera: close-up, slowly moving in. Do not show: text."
    )


def talking(folder: Path, **more: Any) -> ShotOrder:
    recording = folder / "speech.wav"
    recording.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\0" * 600)
    maya = Character(character_id="maya", name="Maya", looks="short black hair")
    said = Spoken(speaker="maya", text="नमस्ते!", start_seconds=0.5, seconds=1.0)
    return shot(
        "Maya waves", characters=(maya,), speech=(said,), language="hi",
        speech_sound=SoundFile(sha256="a" * 64, path=recording), **more,
    )  # fmt: skip


@pytest.mark.asyncio
async def test_people_speak_as_they_are_heard_in_the_recording(video: RunwayVideo, runway: Runway, tmp_path: Path) -> None:
    assert video.card.limits.speech == "sound"
    await begun(video, tmp_path, talking(tmp_path))
    (task,) = runway.tasks.values()
    assert task.body["audio"] is True
    assert task.body["referenceAudio"][0]["uri"].startswith("data:audio/wav;base64,")
    assert "At second 0.5 Maya says in Hindi: “नमस्ते!”" in task.body["promptText"]
    assert "Audio 1 is the recording of all that is said" in task.body["promptText"]


@pytest.mark.asyncio
async def test_a_model_that_takes_no_recording_is_given_the_words_and_sound_can_cost_more(runway: Runway, tmp_path: Path) -> None:
    tool = tool_of(runway, "veo3.1_fast")
    silent, spoken = shot(seconds=4), talking(tmp_path, seconds=4)
    assert (await first_option(tool, silent, tmp_path)).price_micros == 400_000
    assert (await first_option(tool, spoken, tmp_path)).price_micros == 600_000
    await begun(tool, tmp_path, spoken)
    (task,) = runway.tasks.values()
    assert task.body["audio"] is True and "referenceAudio" not in task.body
    assert "Audio 1" not in task.body["promptText"]
    await tool.aclose()


@pytest.mark.asyncio
async def test_a_clip_can_go_from_one_given_picture_to_another(video: RunwayVideo, runway: Runway, tmp_path: Path) -> None:
    order = shot(first_frame=picture(tmp_path, "first"), last_frame=picture(tmp_path, "last"))
    option = await first_option(video, order, tmp_path)
    assert "Its shape is that of the first picture." in option.differs
    await video.start(order, option, "take-1", tmp_path)
    (task,) = runway.tasks.values()
    assert (task.path, task.body["ratio"]) == ("/v1/image_to_video", "auto_1080p")
    assert [one["position"] for one in task.body["promptImage"]] == ["first", "last"]


@pytest.mark.asyncio
async def test_a_description_that_is_too_long_is_cut_and_that_is_said(runway: Runway, tmp_path: Path) -> None:
    tool = tool_of(runway, "veo3.1_fast")
    cast = tuple(Character(character_id=f"c{n}", name=f"Person {n}", looks="a coat of many colours " * 20) for n in range(3))
    order = shot(characters=cast)
    option = await first_option(tool, order, tmp_path)
    assert "Its description is too long for this model, so the end of it is left out." in option.differs
    await tool.start(order, option, "take-1", tmp_path)
    (task,) = runway.tasks.values()
    assert len(task.body["promptText"]) <= 1000
    await tool.aclose()


@pytest.mark.asyncio
async def test_a_started_clip_is_followed_to_its_file_and_says_what_it_cost(
    video: RunwayVideo, runway: Runway, tmp_path: Path
) -> None:
    job = await begun(video, tmp_path)
    assert (job.state, job.charged_micros) == ("working", None)
    for state in ("THROTTLED", "RUNNING"):
        runway.move(state)
        assert (await video.look(job.job_id, tmp_path)).state == "working"
    runway.move("SUCCEEDED")

    done = await video.look(job.job_id, tmp_path)

    assert (done.state, done.charged_micros) == ("done", 600_000)
    assert done.files[0].path.parent == tmp_path and done.files[0].path.read_bytes() == CLIP
    assert await video.look(job.job_id, tmp_path) == done
    assert runway.count("GET", "/cdn/") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "says", "again"),
    [
        ("SAFETY.INPUT.TEXT", "Runway's own rules did not allow this clip.", "never"),
        ("INPUT_PREPROCESSING.SAFETY.TEXT", "Runway's own rules did not allow this clip.", "never"),
        ("ASSET.INVALID", "Runway could not use one of the given files.", "never"),
        ("THIRD_PARTY.UNAVAILABLE", "The maker of this model does not answer Runway at the moment.", "later"),
        ("INTERNAL.BAD_OUTPUT.01", "Runway could not make this clip.", "now"),
        (None, "Runway could not make this clip.", "later"),
    ],
)
async def test_a_failure_says_why_and_what_it_cost(
    code: str | None, says: str, again: str, video: RunwayVideo, runway: Runway, tmp_path: Path
) -> None:
    job = await begun(video, tmp_path)
    runway.move("FAILED", failure=code)
    for task in runway.tasks.values():
        task.credits = 0
    ended = await video.look(job.job_id, tmp_path)
    assert (ended.state, ended.reason, ended.again, ended.charged_micros) == ("failed", says, again, 0)


@pytest.mark.asyncio
async def test_an_order_whose_answer_was_lost_is_never_sent_again(
    video: RunwayVideo, runway: Runway, tmp_path: Path
) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    with runway.always(Reply(lost=True), only="starts", after_handling=True), pytest.raises(ToolBroken) as lost:
        await video.start(order, option, "take-1", tmp_path)
    assert lost.value.may_have_started
    later = tool_of(runway)

    again = await later.start(order, option, "take-1", tmp_path)
    seen = await later.look("take-1", tmp_path)

    assert again.state == seen.state == "unknown" and again == seen
    assert again.reason == "It is not known what became of this order at Runway. Look into the account there."
    assert len(runway.tasks) == 1
    await later.aclose()


@pytest.mark.asyncio
async def test_the_same_key_brings_the_same_clip_and_a_refused_order_can_be_sent_anew(
    video: RunwayVideo, runway: Runway, tmp_path: Path
) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    runway.instead(json_reply({"error": "Too many"}, 429, {"Retry-After": "7"}), method="POST")
    refused = await video.start(order, option, "take-1", tmp_path)
    assert (refused.state, refused.again, refused.wait_seconds, refused.charged_micros) == ("failed", "later", 7, 0)

    first = await video.start(order, option, "take-1", tmp_path)
    second = await video.start(order, option, "take-1", tmp_path)
    assert first == second and len(runway.tasks) == 1


@pytest.mark.asyncio
async def test_only_a_waiting_clip_is_cancelled_and_a_finished_one_is_never_deleted(
    video: RunwayVideo, runway: Runway, tmp_path: Path
) -> None:
    job = await begun(video, tmp_path)
    runway.move("RUNNING")
    assert (await video.cancel(job.job_id)).result == "still_running"  # stopping it would cost the same
    runway.move("SUCCEEDED")
    assert (await video.cancel(job.job_id)).result == "too_late"
    assert runway.gone == []
    runway.move("PENDING")
    assert (await video.cancel(job.job_id)).result == "asked"
    ended = await video.look(job.job_id, tmp_path)
    assert (ended.state, ended.charged_micros) == ("cancelled", None)  # it promises no money back


@pytest.mark.asyncio
async def test_the_key_goes_nowhere_else_and_is_never_told(
    video: RunwayVideo, runway: Runway, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    job = await begun(video, tmp_path)
    runway.files_at = "https://files.example.com"
    runway.move("SUCCEEDED")
    with pytest.raises(ToolBroken, match="file server that this tool does not know yet"):
        await video.look(job.job_id, tmp_path)
    assert Runway.KEY not in caplog.text + repr(video) + "".join(
        file.read_text("utf-8", "replace") for file in tmp_path.iterdir() if file.is_file()
    )


@pytest.mark.asyncio
async def test_an_unknown_model_and_a_missing_key_are_said(runway: Runway, tmp_path: Path) -> None:
    for tool, sentence in (
        (RunwayVideo({}), "There is no key for Runway."),
        (tool_of(runway, "kling_99"), "Runway has no model kling_99 that is known here."),
        (tool_of(runway, key="nonsense"), "The key for Runway was refused."),
    ):
        assert await tool.check() == sentence
        assert (await tool.plan(shot(), tmp_path)).why_not == sentence
        await tool.aclose()
