"""Clips from Seedance at BytePlus, against a stand-in built from its official pages. Nothing here costs anything."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from salience.studio.contracts import Character, Job, Option, PictureFile, ShotOrder, SoundFile, Spoken, ToolBroken
from salience.studio.tools.seedance import MODELS, SeedanceVideo
from tests.support.studio_services import Reply, Seedance
from tests.support.tool_contract import ToolCases, check_tool

CLIP = b"\0\0\0\x18ftypmp42" + b"m" * 5000
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40


def shot(wanted: str = "a robot arm welds a car door", **more: Any) -> ShotOrder:
    return ShotOrder(wanted=wanted, seconds=more.pop("seconds", 6), aspect=more.pop("aspect", "9:16"), **more)


def picture(folder: Path, name: str, size: int = 0) -> PictureFile:
    file = folder / f"{name}.png"
    file.write_bytes(PNG + name.encode() + b"\0" * size)
    return PictureFile(sha256=name.encode().hex().ljust(64, "0")[:64], path=file)


@pytest.fixture
def seedance() -> Iterator[Seedance]:
    with Seedance() as running:
        running.clip = CLIP
        yield running


def tool_of(seedance: Seedance, model: str = "seedance-2.6", key: str = Seedance.KEY) -> SeedanceVideo:
    return SeedanceVideo({"ARK_API_KEY": key, "SEEDANCE_MODEL": model}, base_url=seedance.url)


@pytest_asyncio.fixture
async def video(seedance: Seedance) -> AsyncIterator[SeedanceVideo]:
    tool = tool_of(seedance)
    yield tool
    await tool.aclose()


async def first_option(tool: SeedanceVideo, order: ShotOrder, out_dir: Path) -> Option:
    plan = await tool.plan(order, out_dir)
    assert plan.why_not is None, plan.why_not
    return plan.options[0]


async def begun(tool: SeedanceVideo, out_dir: Path, order: ShotOrder | None = None, key: str = "take-1") -> Job:
    order = order or shot()
    return await tool.start(order, await first_option(tool, order, out_dir), key, out_dir)


@pytest.mark.asyncio
@pytest.mark.parametrize("model", [model.name for model in MODELS])
async def test_it_keeps_the_rules_for_every_tool(model: str, seedance: Seedance, tmp_path: Path) -> None:
    down = Seedance.no(503, "ServiceUnavailable")
    await check_tool(
        lambda: tool_of(seedance, model),
        ToolCases(
            order=shot(),
            out_dir=tmp_path,
            started=lambda: len(seedance.tasks),
            secrets={"ARK_API_KEY": Seedance.KEY},
            run=lambda job_id: seedance.move("running", job_id),
            finish=lambda job_id: seedance.move("succeeded", job_id),
            troubles=(
                lambda: seedance.always(Reply(lost=True)),
                lambda: seedance.always(Seedance.no(401, "AuthenticationError")),
                lambda: seedance.always(down),
                lambda: seedance.always(Reply(lost=True), only="starts", after_handling=True),
                lambda: seedance.always(down, only="starts", after_handling=True),
                lambda: seedance.always(Reply(200, b"<html>"), only="starts", after_handling=True),
            ),
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("model", [model.name for model in MODELS])
@pytest.mark.parametrize("seconds", [4, 5, 15])
async def test_no_clip_costs_more_than_was_said_nor_much_less(
    model: str, seconds: int, seedance: Seedance, tmp_path: Path
) -> None:
    tool = tool_of(seedance, model)
    for at, option in enumerate((await tool.plan(shot(seconds=seconds), tmp_path)).options):
        job = await tool.start(shot(seconds=seconds), option, f"take-{at}", tmp_path)
        seedance.move("succeeded")
        done = await tool.look(job.job_id, tmp_path)
        assert done.charged_micros is not None and option.price_micros is not None
        assert 0.9 * option.price_micros < done.charged_micros <= option.price_micros
    await tool.aclose()


@pytest.mark.asyncio
async def test_the_makers_own_example_costs_no_more_than_the_plan(video: SeedanceVideo, tmp_path: Path) -> None:
    sharp, softer = (await video.plan(shot(seconds=5), tmp_path)).options
    # Its page gives $3.110 and $1.264 for these, and an example answer has 246,840 tokens, at $12.80 a million.
    assert 3_159_552 <= (sharp.price_micros or 0) <= 3_260_000
    assert 1_264_000 <= (softer.price_micros or 0) <= 1_320_000


@pytest.mark.asyncio
async def test_the_order_reaches_the_model_in_its_own_fields(
    video: SeedanceVideo, seedance: Seedance, tmp_path: Path
) -> None:
    maya = Character(character_id="maya", name="Maya", looks="short black hair", pictures=("6d617961".ljust(64, "0"),))
    order = shot("Maya opens a door", aspect="4:5", seed=7, characters=(maya,), pictures=(picture(tmp_path, "maya"),))
    option = await first_option(video, order, tmp_path)
    assert option.differs == ("It is made in the shape 3:4 and has to be cut to 4:5.",)
    await video.start(order, option, "take-1", tmp_path)

    (task,) = seedance.tasks.values()
    words, shown = task.body.pop("content")
    assert words == {"type": "text", "text": "Maya opens a door. Maya is shown in Image 1: short black hair. One continuous shot without a cut."}
    assert (shown["type"], shown["role"]) == ("image_url", "reference_image")
    assert task.body == {
        "model": "dreamina-seedance-2-6-261215", "resolution": "1080p", "ratio": "3:4", "duration": 6,
        "generate_audio": False, "watermark": False, "seed": 7,
    }  # fmt: skip


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["seedance-2.6", "seedance-2.0"])
async def test_a_clip_can_go_from_one_given_picture_to_another(model: str, seedance: Seedance, tmp_path: Path) -> None:
    tool = tool_of(seedance, model)
    order = shot(first_frame=picture(tmp_path, "first"), last_frame=picture(tmp_path, "last"))
    option = await first_option(tool, order, tmp_path)
    assert "Its shape is that of the first picture." in option.differs
    await tool.start(order, option, "take-1", tmp_path)
    (task,) = seedance.tasks.values()
    assert task.body["ratio"] == "adaptive"
    assert [one.get("role") for one in task.body["content"]] == [None, "first_frame", "last_frame"]
    await tool.aclose()


@pytest.mark.asyncio
async def test_pictures_that_do_not_fit_into_one_order_are_refused(video: SeedanceVideo, tmp_path: Path) -> None:
    many = tuple(picture(tmp_path, f"p{at}", 25_000_000) for at in range(2))
    why_not = (await video.plan(shot(pictures=many), tmp_path)).why_not
    assert why_not == "The given pictures are too large together for one order at BytePlus."


@pytest.mark.asyncio
async def test_a_started_clip_is_followed_to_its_file_and_says_what_it_cost(
    video: SeedanceVideo, seedance: Seedance, tmp_path: Path
) -> None:
    job = await begun(video, tmp_path, shot(seconds=5))
    seedance.move("running")
    assert (await video.look(job.job_id, tmp_path)).state == "working"
    seedance.move("succeeded")

    # By another model than the one that made it, as after the owner chose anew.
    other = tool_of(seedance, "seedance-2.0-mini")
    done = await other.look(job.job_id, tmp_path)

    assert (done.state, done.charged_micros) == ("done", 3_159_552)
    assert done.files[0].path.parent == tmp_path and done.files[0].path.read_bytes() == CLIP
    assert await video.look(job.job_id, tmp_path) == done
    assert seedance.count("GET", "/cdn/") == 1
    await other.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code", "says", "again"),
    [
        ("failed", "OutputVideoSensitiveContentDetected", "BytePlus's own rules did not allow this clip.", "never"),
        (
            "failed", "InputImageSensitiveContentDetected.PrivacyInformation",
            "BytePlus takes one of the given pictures for that of a real person, and does not use those.", "never",
        ),
        ("failed", "InvalidParameter.TaskTypeConstraint", "BytePlus could not make this clip from this order.", "never"),
        ("failed", "InternalServiceError", "BytePlus could not make this clip.", "later"),
        ("expired", "", "BytePlus did not get to this clip in time.", "later"),
    ],
)  # fmt: skip
async def test_a_failure_says_why_and_costs_nothing(
    status: str, code: str, says: str, again: str, video: SeedanceVideo, seedance: Seedance, tmp_path: Path
) -> None:
    job = await begun(video, tmp_path)
    seedance.move(status, error={"code": code, "message": "Something in English."} if code else None)
    ended = await video.look(job.job_id, tmp_path)
    assert (ended.state, ended.reason, ended.again, ended.charged_micros) == ("failed", says, again, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code", "says", "again"),
    [
        (429, "AccountRateLimitExceeded", "BytePlus is busy.", "later"),
        (403, "AccountOverdueError", "There is not enough credit in the BytePlus account.", "later"),
        (403, "OperationDenied.ServiceOverdue", "There is not enough credit in the BytePlus account.", "later"),
        (403, "AccessDenied", "BytePlus does not offer this model to this account.", "never"),
        (404, "ModelNotOpen", "This model has to be switched on in the BytePlus account first.", "never"),
        (403, "OperationDenied.ServiceNotOpen", "This model has to be switched on in the BytePlus account first.", "never"),
        (400, "InputTextSensitiveContentDetected", "BytePlus's own rules did not allow this clip.", "never"),
        (
            400, "InputImageSensitiveContentDetected.PrivacyInformation",
            "BytePlus takes one of the given pictures for that of a real person, and does not use those.", "never",
        ),
        (400, "InvalidParameter", "BytePlus did not accept this order.", "never"),
        (413, "RequestBodyTooLarge", "BytePlus did not accept this order.", "never"),
    ],
)  # fmt: skip
async def test_a_clear_no_is_told_and_the_order_can_be_sent_anew(
    status: int, code: str, says: str, again: str, video: SeedanceVideo, seedance: Seedance, tmp_path: Path
) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    seedance.instead(Seedance.no(status, code), method="POST")
    refused = await video.start(order, option, "take-1", tmp_path)
    assert (refused.state, refused.reason, refused.again, refused.charged_micros) == ("failed", says, again, 0)
    assert (await video.start(order, option, "take-1", tmp_path)).state == "working" and len(seedance.tasks) == 1


@pytest.mark.asyncio
async def test_an_order_whose_answer_was_lost_is_never_sent_again(
    video: SeedanceVideo, seedance: Seedance, tmp_path: Path
) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    with seedance.always(Reply(lost=True), only="starts", after_handling=True), pytest.raises(ToolBroken) as lost:
        await video.start(order, option, "take-1", tmp_path)
    assert lost.value.may_have_started
    again, seen = await video.start(order, option, "take-1", tmp_path), await video.look("take-1", tmp_path)
    assert again == seen and seen.state == "unknown" and len(seedance.tasks) == 1
    assert seen.reason == "It is not known what became of this order at BytePlus. Look into the account there."
    with pytest.raises(ToolBroken, match="not known whether BytePlus has this clip"):
        await video.cancel("take-1")


@pytest.mark.asyncio
async def test_only_a_waiting_clip_is_cancelled_and_a_finished_one_is_never_deleted(
    video: SeedanceVideo, seedance: Seedance, tmp_path: Path
) -> None:
    job = await begun(video, tmp_path)
    seedance.move("running")
    assert (await video.cancel(job.job_id)).result == "still_running"
    seedance.move("succeeded")
    assert (await video.cancel(job.job_id)).result == "too_late"
    assert seedance.gone == [] and seedance.count("DELETE") == 0
    seedance.move("queued")
    assert (await video.cancel(job.job_id)).result == "cancelled"
    ended = await video.look(job.job_id, tmp_path)
    assert (ended.state, ended.charged_micros) == ("cancelled", 0)


@pytest.mark.asyncio
async def test_a_clip_that_began_to_be_made_while_it_was_cancelled_goes_on(
    video: SeedanceVideo, seedance: Seedance, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await begun(video, tmp_path)
    told = seedance._told

    def then_it_runs(name: str, task: Any) -> dict[str, Any]:
        said = told(name, task)
        seedance.move("running")
        return said

    monkeypatch.setattr(seedance, "_told", then_it_runs)
    assert (await video.cancel(job.job_id)).result == "still_running"


@pytest.mark.asyncio
async def test_the_key_goes_nowhere_else_and_is_never_told(
    video: SeedanceVideo, seedance: Seedance, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    job = await begun(video, tmp_path)
    seedance.files_at = "https://files.example.com"
    seedance.move("succeeded")
    with pytest.raises(ToolBroken, match="file server that this tool does not know yet"):
        await video.look(job.job_id, tmp_path)
    assert Seedance.KEY not in caplog.text + repr(video) + "".join(
        file.read_text("utf-8", "replace") for file in tmp_path.iterdir() if file.is_file()
    )


@pytest.mark.asyncio
async def test_an_unknown_model_and_a_missing_key_are_said(seedance: Seedance, tmp_path: Path) -> None:
    for tool, sentence in (
        (SeedanceVideo({}), "There is no key for BytePlus."),
        (tool_of(seedance, "seedance-9"), "BytePlus has no model seedance-9 that is known here."),
        (tool_of(seedance, key="nonsense"), "The key for BytePlus was refused."),
    ):
        assert await tool.check() == sentence
        assert (await tool.plan(shot(), tmp_path)).why_not == sentence
        await tool.aclose()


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
async def test_people_speak_as_they_are_heard_in_the_recording(video: SeedanceVideo, seedance: Seedance, tmp_path: Path) -> None:
    assert video.card.limits.speech == "sound"
    silent, spoken = shot(), talking(tmp_path)
    assert (await first_option(video, silent, tmp_path)).price_micros == (await first_option(video, spoken, tmp_path)).price_micros
    await begun(video, tmp_path, spoken)
    (task,) = seedance.tasks.values()
    words, heard = task.body["content"]
    assert task.body["generate_audio"] is True
    assert "At second 0.5 Maya says in Hindi: “नमस्ते!”" in words["text"] and "Audio 1 is the recording" in words["text"]
    assert (heard["type"], heard["role"]) == ("audio_url", "reference_audio")
    assert heard["audio_url"]["url"].startswith("data:audio/wav;base64,")


@pytest.mark.asyncio
async def test_a_recording_that_the_model_would_not_take_stays_here_and_the_words_go(seedance: Seedance, tmp_path: Path) -> None:
    maya = picture(tmp_path, "maya")
    shown = {"looks": (maya.sha256,), "pictures": (maya,)}
    for model, more, is_sent in (
        ("seedance-2.6", {"seconds": 1.5}, False),  # it takes none that is shorter than two seconds
        ("seedance-2.0", {}, False),  # and this one takes none without a picture
        ("seedance-2.0", shown, True),
        ("seedance-2.6", {"first_frame": maya}, False),
    ):
        tool = tool_of(seedance, model)
        await begun(tool, tmp_path, talking(tmp_path, **more), key=f"{model}-{len(seedance.tasks)}")
        body = list(seedance.tasks.values())[-1].body
        assert body["generate_audio"] is True and "Maya says in Hindi" in body["content"][0]["text"]
        assert any(one["type"] == "audio_url" for one in body["content"]) is is_sent
        assert ("Audio 1" in body["content"][0]["text"]) is is_sent
        await tool.aclose()
