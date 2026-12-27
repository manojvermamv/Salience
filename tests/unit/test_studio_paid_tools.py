"""The paid makers, against stand-ins built from their official documentation. Nothing here costs anything."""

import asyncio
import json
import logging
import socket
import wave
from datetime import date
from pathlib import Path

import pytest
import pytest_asyncio

from salience.studio.contracts import (
    Camera,
    Character,
    EarOrder,
    Job,
    MusicOrder,
    Option,
    PictureFile,
    ShotOrder,
    Spoken,
    ToolBroken,
    VoiceOrder,
)
from salience.studio.tools import BUILT_IN
from salience.studio.tools.elevenlabs import ElevenLabsMusic, ElevenLabsVoice
from salience.studio.tools.higgsfield import HiggsfieldVideo
from salience.studio.tools.http import no_room
from tests.support.studio_services import ElevenLabs, Higgsfield, Reply, json_reply
from tests.support.tool_contract import ToolCases, check_tool

CLIP = b"\0\0\0\x18ftypmp42" + b"m" * 5000
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40


def shot(wanted: str = "a robot arm welds a car door", **more) -> ShotOrder:
    return ShotOrder(wanted=wanted, seconds=more.pop("seconds", 6), aspect=more.pop("aspect", "9:16"), **more)


def picture(folder: Path, name: str) -> PictureFile:
    file = folder / f"{name}.png"
    file.write_bytes(PNG + name.encode())
    return PictureFile(sha256=name.encode().hex().ljust(64, "0")[:64], path=file)


@pytest.fixture(autouse=True)
def no_pauses(monkeypatch) -> None:
    monkeypatch.setattr("salience.studio.tools.higgsfield._CANCEL_PAUSES", (0.0, 0.0, 0.0))


@pytest.fixture
def higgsfield():
    with Higgsfield() as running:
        running.clip = CLIP
        yield running


@pytest.fixture
def elevenlabs():
    with ElevenLabs() as running:
        yield running


@pytest_asyncio.fixture
async def video(higgsfield):
    secrets = {"HIGGSFIELD_KEY_ID": Higgsfield.KEY_ID, "HIGGSFIELD_KEY_SECRET": Higgsfield.KEY_SECRET}
    tool = HiggsfieldVideo(secrets, base_url=higgsfield.url)
    yield tool
    await tool.aclose()


@pytest_asyncio.fixture
async def voice(elevenlabs):
    """With the older model. What the newest does is in test_studio_speech_tools.py."""
    settings = {"ELEVENLABS_API_KEY": ElevenLabs.KEY, "ELEVENLABS_VOICE_MODEL": "eleven_multilingual_v2"}
    tool = ElevenLabsVoice(settings, base_url=elevenlabs.url)
    yield tool
    await tool.aclose()


@pytest_asyncio.fixture
async def composer(elevenlabs):
    tool = ElevenLabsMusic({"ELEVENLABS_API_KEY": ElevenLabs.KEY}, base_url=elevenlabs.url)
    yield tool
    await tool.aclose()


async def first_option(tool, order, out_dir: Path) -> Option:
    plan = await tool.plan(order, out_dir)
    assert plan.why_not is None, plan.why_not
    return plan.options[0]


def full_disk(path: Path, content: bytes) -> None:
    raise no_room()


async def begun(tool: HiggsfieldVideo, out_dir: Path, order: ShotOrder | None = None, key: str = "take-1") -> Job:
    order = order or shot()
    return await tool.start(order, await first_option(tool, order, out_dir), key, out_dir)


# --- Every built-in tool


def test_the_built_in_tools_are_known_by_their_names() -> None:
    assert set(BUILT_IN) == {
        "wikimedia-footage",
        "wikimedia-music",
        "nasa-footage",
        "free-pictures",
        "three-scene",
        "drawn-graphic",
        "drawn-titles",
        "moving-titles",
        "composed-music",
        "edge-voice",
        "connected-writer",
        "connected-eye",
        "runway-video",
        "kling-video",
        "omni-video",
        "seedance-video",
        "higgsfield-video",
        "elevenlabs-voice",
        "elevenlabs-music",
        "elevenlabs-ear",
        "gemini-voice",
        "gemini-ear",
        "sarvam-voice",
        "sarvam-ear",
    }
    for name, make in BUILT_IN.items():
        card = make({}).card
        assert card.tool_id == name
        assert card == make({}).card
        assert card.free == (not card.secrets)
        drawn_here = ("three-scene", "drawn-graphic", "drawn-titles", "moving-titles", "composed-music")
        stays_here = (*drawn_here, "connected-writer", "connected-eye")
        assert bool(card.hosts) == (name not in stays_here)
        # Those are drawn here and reach nothing, or go where the owner's model is, which is nowhere yet.


@pytest.mark.asyncio
async def test_higgsfield_keeps_the_rules_for_every_tool(higgsfield, tmp_path) -> None:
    secrets = {"HIGGSFIELD_KEY_ID": Higgsfield.KEY_ID, "HIGGSFIELD_KEY_SECRET": Higgsfield.KEY_SECRET}
    await check_tool(
        lambda: HiggsfieldVideo(secrets, base_url=higgsfield.url),
        ToolCases(
            order=shot(),
            out_dir=tmp_path,
            started=lambda: len(higgsfield.jobs),
            secrets=secrets,
            run=lambda job_id: higgsfield.move("in_progress", json.loads(job_id)["request_id"]),
            finish=lambda job_id: higgsfield.move("completed", json.loads(job_id)["request_id"]),
            troubles=troubles(higgsfield),
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("make", [ElevenLabsVoice, ElevenLabsMusic])
async def test_elevenlabs_keeps_the_rules_for_every_tool(make, elevenlabs, tmp_path) -> None:
    secrets = {"ELEVENLABS_API_KEY": ElevenLabs.KEY}
    order = LINE if make is ElevenLabsVoice else MusicOrder(mood="calm", seconds=20)
    await check_tool(
        lambda: make(secrets, base_url=elevenlabs.url),
        ToolCases(
            order=order,
            out_dir=tmp_path,
            started=lambda: len(elevenlabs.paid),
            secrets=secrets,
            troubles=troubles(elevenlabs),
        ),
    )


def troubles(server):
    """Ways a paid service can fail: gone, refusing the key, and doing the work without saying so."""
    refused = json_reply({"detail": "Invalid credentials"}, 401)
    down = json_reply({"detail": "Service temporarily unavailable"}, 503)
    return (
        lambda: server.always(Reply(lost=True)),
        lambda: server.always(refused),
        lambda: server.always(down),
        lambda: server.always(Reply(lost=True), only="starts", after_handling=True),
        lambda: server.always(down, only="starts", after_handling=True),
        lambda: server.always(Reply(200, b"<html>"), only="starts", after_handling=True),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("runway-video", "There is no key for Runway."),
        ("kling-video", "There is no key for Kling."),
        ("omni-video", "There is no key for Google."),
        ("seedance-video", "There is no key for BytePlus."),
        ("higgsfield-video", "There is no key for Higgsfield."),
        ("elevenlabs-voice", "There is no key for ElevenLabs."),
        ("elevenlabs-music", "There is no key for ElevenLabs."),
        ("elevenlabs-ear", "There is no key for ElevenLabs."),
        ("gemini-voice", "There is no key for Google."),
        ("gemini-ear", "There is no key for Google."),
        ("sarvam-voice", "There is no key for Sarvam."),
        ("sarvam-ear", "There is no key for Sarvam."),
    ],
)
async def test_without_a_key_a_paid_tool_says_so_and_asks_nobody(name, said, tmp_path) -> None:
    orders = {
        "shot": shot(),
        "voice": VoiceOrder(text="Hello.", language="en"),
        "music": MusicOrder(mood="calm", seconds=20),
        "ear": EarOrder(sound=tmp_path / "line.wav", language="en"),
    }
    with wave.open(str(tmp_path / "line.wav"), "wb") as file:
        file.setparams((1, 2, 16_000, 0, "NONE", ""))
        file.writeframes(bytes(32_000))
    tool = BUILT_IN[name]({})
    assert await tool.check() == said
    plan = await tool.plan(orders[tool.card.ability], tmp_path)
    assert plan.why_not == said and not plan.ask_again
    await tool.aclose()


@pytest.mark.asyncio
async def test_a_wrong_key_is_named_as_such_everywhere(higgsfield, elevenlabs, video, voice, tmp_path) -> None:
    option = await first_option(video, shot(), tmp_path)
    say = VoiceOrder(text="Hello.", language="en")
    said = await first_option(voice, say, tmp_path)
    wrong_video = HiggsfieldVideo({"HIGGSFIELD_KEY_ID": "a", "HIGGSFIELD_KEY_SECRET": "b"}, base_url=higgsfield.url)
    wrong_voice = ElevenLabsVoice({"ELEVENLABS_API_KEY": "nonsense"}, base_url=elevenlabs.url)

    for tool, order, chosen, sentence in (
        (wrong_video, shot(), option, "The key for Higgsfield was refused."),
        (wrong_voice, say, said, "The key for ElevenLabs was refused."),
    ):
        assert await tool.check() == sentence
        plan = await tool.plan(order, tmp_path)
        assert (plan.why_not, plan.ask_again) == (sentence, False)
        job = await tool.start(order, chosen, "take-1", tmp_path)
        assert (job.state, job.reason, job.again, job.charged_micros) == ("failed", sentence, "never", 0)
        await tool.aclose()
    assert higgsfield.jobs == {} and elevenlabs.paid == []


@pytest.mark.asyncio
async def test_no_key_is_ever_kept_said_or_logged(video, voice, higgsfield, elevenlabs, tmp_path, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    maya = Character(character_id="maya", name="Maya", looks="short black hair", pictures=("0" * 64,))
    order = shot(characters=(maya,), pictures=(picture(tmp_path, "maya"),))
    job = await begun(video, tmp_path, order)
    higgsfield.move("completed")
    seen = await video.look(job.job_id, tmp_path)
    say = VoiceOrder(text="Hello.", language="en")
    spoken = await voice.start(say, await first_option(voice, say, tmp_path), "line-1", tmp_path)
    higgsfield.instead(Reply(lost=True))
    with pytest.raises(ToolBroken) as broken:
        await video.look(job.job_id, tmp_path / "other")

    said = "".join([job.model_dump_json(), seen.model_dump_json(), spoken.model_dump_json(), caplog.text])
    said += str(broken.value) + repr(broken.value) + repr(video) + repr(voice)
    said += "".join(file.read_text("utf-8", "replace") for file in tmp_path.iterdir() if file.is_file())
    for secret in (Higgsfield.KEY_ID, Higgsfield.KEY_SECRET, ElevenLabs.KEY, "signed-part"):
        assert secret not in said


# --- Higgsfield: planning


@pytest.mark.asyncio
async def test_a_clip_is_planned_at_the_price_the_service_gives(video, higgsfield, tmp_path) -> None:
    assert await video.check() is None
    plan = await video.plan(shot(seconds=5.2), tmp_path)

    sharp, softer = plan.options
    assert (sharp.price_micros, softer.price_micros) == (1_500_000, 600_000)  # 6 seconds at 0.25 and at 0.10 dollars
    assert sharp.seconds == softer.seconds == 6
    assert sharp.source is None
    assert "The clip is 6 seconds long, a little longer than asked." in sharp.differs
    assert "It is made with 720 lines, so it is a little softer." in softer.differs
    assert higgsfield.jobs == {}
    estimates = [asked.json() for asked in higgsfield.asked if asked.path.endswith("text-to-video")]
    assert estimates[-1]["generate_audio"] is False  # the studio lays its own sound
    assert estimates[-1]["aspect_ratio"] == "9:16"


@pytest.mark.asyncio
async def test_people_speak_only_where_the_order_has_words_for_them(video, higgsfield, tmp_path) -> None:
    maya = Character(character_id="maya", name="Maya", looks="short black hair")
    said = Spoken(speaker="maya", text="Hello!", start_seconds=0, seconds=1)
    await begun(video, tmp_path, shot(characters=(maya,), speech=(said,), language="en"))
    (job,) = higgsfield.jobs.values()
    assert job.body["generate_audio"] is True and "Maya says in English: “Hello!”" in job.body["prompt"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("usd", "micros"), [("0.0940001", 94_001), ("1", 1_000_000), ("0.0000001", 1)])
async def test_a_price_is_never_rounded_down(usd, micros, video, higgsfield, tmp_path) -> None:
    higgsfield.usd = usd
    assert (await first_option(video, shot(), tmp_path)).price_micros == micros


@pytest.mark.asyncio
@pytest.mark.parametrize("usd", ["", "about 2", "NaN", "Infinity", "-1", "0", "0.00"])
async def test_an_unreadable_price_is_unknown_and_not_zero(usd, video, higgsfield, tmp_path) -> None:
    higgsfield.usd = usd
    assert (await first_option(video, shot(), tmp_path)).price_micros is None


@pytest.mark.asyncio
async def test_what_the_model_cannot_do_is_refused_or_said_beforehand(video, higgsfield, tmp_path) -> None:
    last = picture(tmp_path, "last")
    refused = [
        (shot(seconds=31), "Higgsfield makes clips of at most 30 seconds."),
        (shot(last_frame=last), "Higgsfield can end on a given picture only when it also starts from one."),
        (shot(pictures=(last,) * 31), "Higgsfield takes at most 30 pictures of the characters."),
        (VoiceOrder(text="Hi", language="en"), "Higgsfield only makes video clips."),
    ]
    for order, sentence in refused:
        plan = await video.plan(order, tmp_path)
        assert (plan.why_not, plan.ask_again) == (sentence, False)
    assert higgsfield.asked == []

    short = await first_option(video, shot(seconds=2, seed=7, aspect="4:5"), tmp_path)
    assert short.seconds == 4
    assert short.differs == (
        "The clip is 4 seconds long, a little longer than asked.",
        "It is made in the shape 3:4 and has to be cut to 4:5.",
        "It takes no seed, so making it again gives another clip.",
    )


@pytest.mark.asyncio
async def test_a_service_that_is_busy_or_gone_may_be_asked_again(video, higgsfield, tmp_path) -> None:
    for reply in (Reply(429, headers={"Retry-After": "30"}), Reply(500), Reply(lost=True)):
        higgsfield.instead(reply)
        plan = await video.plan(shot(), tmp_path)
        assert plan.why_not is not None and plan.ask_again


# --- Higgsfield: starting


@pytest.mark.asyncio
async def test_a_started_clip_is_followed_to_its_file(video, higgsfield, tmp_path) -> None:
    job = await begun(video, tmp_path)
    assert (job.state, job.charged_micros) == ("working", None)
    assert (await video.look(job.job_id, tmp_path)).state == "working"
    higgsfield.move("in_progress")
    assert (await video.look(job.job_id, tmp_path)).state == "working"
    higgsfield.move("completed")

    done = await video.look(job.job_id, tmp_path)
    again = await video.look(job.job_id, tmp_path)

    assert done == again and done.state == "done"
    assert done.charged_micros is None  # the service never says what it took
    assert done.files[0].media_type == "video/mp4"
    assert done.files[0].path.parent == tmp_path and done.files[0].path.read_bytes() == CLIP
    assert higgsfield.count("GET", "/cdn/") == 1


@pytest.mark.asyncio
async def test_the_order_reaches_the_model_in_its_own_fields(video, higgsfield, tmp_path) -> None:
    order = shot(style="warm evening light", avoid="text", camera=Camera(framing="close", move="push_in"))
    await begun(video, tmp_path, order)

    (job,) = higgsfield.jobs.values()
    assert job.path == "/bytedance/seedance-2.5/text-to-video"
    assert job.body == {
        "prompt": "a robot arm welds a car door. One continuous shot without a cut. Style: warm evening light. "
        "Camera: close-up, slowly moving in. "
        "Do not show: text.",
        "duration": 6,
        "resolution": "1080p",
        "aspect_ratio": "9:16",
        "generate_audio": False,
    }


@pytest.mark.asyncio
async def test_characters_go_with_their_pictures(video, higgsfield, tmp_path) -> None:
    pictures = (picture(tmp_path, "maya-1"), picture(tmp_path, "maya-2"), picture(tmp_path, "tom"))
    shas = [one.sha256 for one in pictures]
    maya = Character(character_id="maya", name="Maya", looks="a woman with short black hair", pictures=shas[:2])
    tom = Character(character_id="tom", name="Tom", looks="a tall man", pictures=shas[2:])

    await begun(video, tmp_path, shot("Maya greets Tom", characters=(maya, tom), pictures=pictures))

    (job,) = higgsfield.jobs.values()
    assert job.path.endswith("reference-to-video")
    sent = [higgsfield.uploads[url.removeprefix(higgsfield.url)] for url in job.body["image_urls"]]
    assert sent == [one.path.read_bytes() for one in pictures]
    assert "Maya is shown in image 1 and image 2: a woman with short black hair." in job.body["prompt"]
    assert "Tom is shown in image 3: a tall man." in job.body["prompt"]


@pytest.mark.asyncio
async def test_a_given_first_and_last_picture_are_used(video, higgsfield, tmp_path) -> None:
    order = shot(first_frame=picture(tmp_path, "first"), last_frame=picture(tmp_path, "last"))
    option = await first_option(video, order, tmp_path)
    assert "Its shape is that of the first picture." in option.differs
    assert higgsfield.uploads == {}, "a picture left this machine before anyone agreed to the price"

    await video.start(order, option, "take-1", tmp_path)

    (job,) = higgsfield.jobs.values()
    assert job.path.endswith("image-to-video") and "aspect_ratio" not in job.body
    for name, file in (("image_url", order.first_frame), ("end_image_url", order.last_frame)):
        assert higgsfield.uploads[job.body[name].removeprefix(higgsfield.url)] == file.path.read_bytes()


@pytest.mark.asyncio
@pytest.mark.parametrize("with_picture", [False, True])
async def test_a_lost_answer_and_the_same_key_make_one_clip(with_picture, video, higgsfield, tmp_path) -> None:
    order = shot(first_frame=picture(tmp_path, "first")) if with_picture else shot()
    option = await first_option(video, order, tmp_path)
    higgsfield.instead(Reply(lost=True), header="idempotency-key", after_handling=True)

    with pytest.raises(ToolBroken) as lost:
        await video.start(order, option, "take-1", tmp_path)
    assert lost.value.may_have_started
    assert len(higgsfield.jobs) == 1

    job = await video.start(order, option, "take-1", tmp_path)

    assert job.state == "working" and len(higgsfield.jobs) == 1
    assert len(higgsfield.uploads) == int(with_picture)  # the very same request was sent again
    assert json.loads(job.job_id)["request_id"] in higgsfield.jobs
    asked_so_far = len(higgsfield.asked)
    assert await video.start(order, option, "take-1", tmp_path) == job
    assert len(higgsfield.asked) == asked_so_far, "a start whose answer is known was sent again"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 422, 429])
async def test_a_refusal_after_a_lost_answer_says_nothing_about_the_first_try(
    status, video, higgsfield, tmp_path
) -> None:
    option = await first_option(video, shot(), tmp_path)
    higgsfield.instead(Reply(lost=True), header="idempotency-key", after_handling=True)
    with pytest.raises(ToolBroken):
        await video.start(shot(), option, "take-1", tmp_path)
    higgsfield.instead(json_reply({"detail": [{"msg": "x"}]}, status), header="idempotency-key")

    refused = await video.start(shot(), option, "take-1", tmp_path)

    assert (refused.state, refused.charged_micros) == ("unknown", None)
    assert (await video.look(refused.job_id, tmp_path)).state == "unknown"
    # The kept request still brings the first clip back.
    assert (await video.start(shot(), option, "take-1", tmp_path)).state == "working"
    assert len(higgsfield.jobs) == 1


@pytest.mark.asyncio
async def test_two_workers_with_one_key_start_one_clip(video, higgsfield, tmp_path) -> None:
    order = shot(first_frame=picture(tmp_path, "first"))
    option = await first_option(video, order, tmp_path)

    one, other = await asyncio.gather(*(video.start(order, option, "take-1", tmp_path) for _ in range(2)))

    assert one.job_id == other.job_id
    assert len(higgsfield.jobs) == 1


@pytest.mark.asyncio
async def test_a_refusal_does_not_hide_what_another_worker_started(video, higgsfield, tmp_path) -> None:
    option = await first_option(video, shot(), tmp_path)
    busy = json_reply({"detail": "x"}, 429)
    higgsfield.instead(Reply(busy.status, busy.body, busy.headers, wait_seconds=0.3), header="idempotency-key")
    refused = asyncio.create_task(video.start(shot(), option, "take-1", tmp_path))
    while not list(tmp_path.glob("request-*.json")):
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    started = await video.start(shot(), option, "take-1", tmp_path)
    assert started.state == "working"
    assert await refused == started


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["late", "lost"])
async def test_a_refusal_is_no_zero_while_another_worker_may_have_a_clip(answer, video, higgsfield, tmp_path) -> None:
    order = shot(first_frame=picture(tmp_path, "first"))  # it gets another address if it is ever sent again
    option = await first_option(video, order, tmp_path)
    busy = json_reply({"detail": "x"}, 429)
    higgsfield.instead(Reply(busy.status, busy.body, busy.headers, wait_seconds=0.3), header="idempotency-key")
    first = asyncio.create_task(video.start(order, option, "take-1", tmp_path))
    while higgsfield.starts() < 1:
        await asyncio.sleep(0.01)
    late = Reply(lost=True, wait_seconds=1.0 if answer == "late" else 0.05)
    higgsfield.instead(late, header="idempotency-key", after_handling=True)
    second = asyncio.create_task(video.start(order, option, "take-1", tmp_path))

    refused = await first

    assert len(higgsfield.jobs) == 1
    assert (refused.state, refused.charged_micros) == ("unknown", None)
    with pytest.raises(ToolBroken):
        await second
    assert (await video.start(order, option, "take-1", tmp_path)).state == "working"
    assert len(higgsfield.jobs) == 1


@pytest.mark.asyncio
async def test_a_full_disk_does_not_turn_another_workers_clip_into_a_zero(
    video, higgsfield, tmp_path, monkeypatch
) -> None:
    option = await first_option(video, shot(), tmp_path)
    busy = json_reply({"detail": "x"}, 429)
    higgsfield.instead(Reply(busy.status, busy.body, busy.headers, wait_seconds=0.3), header="idempotency-key")
    first = asyncio.create_task(video.start(shot(), option, "take-1", tmp_path))
    while higgsfield.starts() < 1:
        await asyncio.sleep(0.01)
    higgsfield.instead(Reply(lost=True, wait_seconds=1.0), header="idempotency-key", after_handling=True)
    second = asyncio.create_task(video.start(shot(), option, "take-1", tmp_path))
    while higgsfield.starts() < 2:
        await asyncio.sleep(0.01)

    def full(*_: object) -> bool:
        raise no_room()

    with monkeypatch.context() as disk:
        disk.setattr("salience.studio.tools.higgsfield.save_first", full)
        refused = await first
        with pytest.raises(ToolBroken):
            await second

    assert (refused.state, refused.charged_micros) == ("unknown", None)
    # The kept request is gone, and by now the service asks for more than was agreed.
    dearer = option.model_copy(update={"price_micros": 1})
    later = await video.start(shot(), dearer, "take-1", tmp_path)
    assert (later.state, later.charged_micros) == ("unknown", None)
    assert len(higgsfield.jobs) == 1


@pytest.mark.asyncio
async def test_a_kept_request_that_vanishes_is_prepared_afresh(video, higgsfield, tmp_path, monkeypatch) -> None:
    option = await first_option(video, shot(), tmp_path)
    higgsfield.instead(Reply(lost=True), header="idempotency-key")
    with pytest.raises(ToolBroken):
        await video.start(shot(), option, "take-1", tmp_path)
    (kept,) = tmp_path.glob("request-*.json")
    read, gone = Path.read_bytes, []

    def vanishing(path: Path) -> bytes:
        if path == kept and not gone:  # another worker was refused, and deletes it just before it is read
            gone.append(path)
            path.unlink()
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", vanishing)
    higgsfield.instead(json_reply({"detail": "x"}, 429), header="idempotency-key")
    refused = await video.start(shot(), option, "take-1", tmp_path)
    assert gone and (refused.state, refused.charged_micros) == ("failed", 0)  # nobody else sent this one
    assert (await video.start(shot(), option, "take-1", tmp_path)).state == "working"


@pytest.mark.asyncio
async def test_a_full_disk_on_a_second_try_does_not_deny_the_first(video, higgsfield, tmp_path, monkeypatch) -> None:
    option = await first_option(video, shot(), tmp_path)
    higgsfield.instead(Reply(lost=True), header="idempotency-key", after_handling=True)
    with pytest.raises(ToolBroken):
        await video.start(shot(), option, "take-1", tmp_path)
    monkeypatch.setattr("salience.studio.tools.higgsfield.save", full_disk)
    with pytest.raises(ToolBroken) as full:
        await video.start(shot(), option, "take-1", tmp_path)
    assert full.value.may_have_started


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("detail", "state"),
    [
        ("This prompt is not supported by the model", "failed"),
        ("Invalid Idempotency-Key", "failed"),
        ([{"loc": ["body", "prompt"], "msg": "Field required"}], "failed"),
        ({"code": "prompt_rejected", "message": "No"}, "failed"),
        ("Idempotency-Key was already used with different request parameters", "unknown"),
        ({"code": "idempotency_key_reused", "message": "x"}, "unknown"),
    ],
)
async def test_only_a_used_key_makes_a_first_refusal_unclear(detail, state, video, higgsfield, tmp_path) -> None:
    option = await first_option(video, shot(), tmp_path)
    higgsfield.instead(json_reply({"detail": detail}, 422), header="idempotency-key")
    job = await video.start(shot(), option, "take-1", tmp_path)
    assert (job.state, job.charged_micros) == ((state, 0) if state == "failed" else (state, None))


@pytest.mark.asyncio
async def test_a_job_known_only_by_its_key_is_looked_after(video, higgsfield, tmp_path) -> None:
    option = await first_option(video, shot(), tmp_path)
    higgsfield.instead(Reply(lost=True), header="idempotency-key", after_handling=True)
    with pytest.raises(ToolBroken):
        await video.start(shot(), option, "take-1", tmp_path)

    seen = await video.look("take-1", tmp_path)
    assert (seen.state, seen.job_id) == ("unknown", "take-1")
    assert seen.reason == "It is not known what became of this order at Higgsfield."
    with pytest.raises(ToolBroken) as unclear:
        await video.cancel("take-1")
    assert str(unclear.value) == "It is not known whether Higgsfield stopped this clip."
    assert unclear.value.may_have_started

    # Once the same key has brought the clip back, its key is as good as its number.
    await video.start(shot(), option, "take-1", tmp_path)
    assert (await video.look("take-1", tmp_path)).state == "working"
    higgsfield.move("completed")
    done = await video.look("take-1", tmp_path)
    assert (done.state, done.job_id) == ("done", "take-1")


@pytest.mark.asyncio
async def test_a_key_the_service_would_not_take_is_replaced_the_same_way_each_time(video, higgsfield, tmp_path) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    await video.start(order, option, "shot 2, take 1 – é" * 30, tmp_path)
    (key,) = higgsfield.keys
    assert key.isascii() and " " not in key and len(key) <= 255


@pytest.mark.asyncio
async def test_a_clip_that_became_dearer_is_not_started(video, higgsfield, tmp_path) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    higgsfield.usd = "9.99"

    job = await video.start(order, option, "take-1", tmp_path)

    assert (job.state, job.charged_micros, job.again) == ("failed", 0, "now")
    assert job.reason == "Higgsfield now asks more for this clip than was agreed."
    assert higgsfield.jobs == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "again", "wait", "reason"),
    [
        (json_reply({"detail": "x"}, 403), "later", None, "There is not enough money in the Higgsfield account."),
        (json_reply({"detail": [{"msg": "x"}]}, 422), "never", None, "Higgsfield did not accept this order."),
        (json_reply({"detail": "x"}, 400), "never", None, "Higgsfield did not accept this order."),
        (json_reply({"detail": "x"}, 423), "later", None, "Higgsfield has switched this model off for now."),
        (
            json_reply({"detail": {"code": "account_queue_full"}}, 429, {"Retry-After": "30"}),
            "later",
            30,
            "Higgsfield is busy and asks to be left alone for 30 seconds.",
        ),
    ],
)
async def test_a_refused_start_costs_nothing_and_may_be_tried_afresh(
    reply, again, wait, reason, video, higgsfield, tmp_path
) -> None:
    order = shot()
    option = await first_option(video, order, tmp_path)
    higgsfield.instead(reply, header="idempotency-key")

    job = await video.start(order, option, "take-1", tmp_path)

    assert (job.state, job.charged_micros, job.again, job.wait_seconds) == ("failed", 0, again, wait)
    assert job.reason == reason
    assert (await video.start(order, option, "take-1", tmp_path)).state == "working"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        Reply(500),
        Reply(503),
        json_reply({"detail": "Service temporarily unavailable"}, 503),
        json_reply({"detail": {"code": "admission_control_unavailable", "retryable": True}}, 503),
        json_reply({"detail": "Bad gateway"}, 502),
        Reply(302, headers={"Location": "/elsewhere"}),
        Reply(200, b"<html>"),
        json_reply({"status": "queued"}),
        Reply(200, b'{"status": "queued", "request_id"', stop_after=10),
    ],
)
async def test_an_unclear_answer_to_a_start_is_not_taken_for_a_no(reply, video, higgsfield, tmp_path) -> None:
    order = shot(first_frame=picture(tmp_path, "first"))
    option = await first_option(video, order, tmp_path)
    higgsfield.instead(reply, header="idempotency-key", after_handling=True)
    with pytest.raises(ToolBroken) as unclear:
        await video.start(order, option, "take-1", tmp_path)
    assert unclear.value.may_have_started

    # The kept request brings the first clip back, and no second one.
    assert (await video.start(order, option, "take-1", tmp_path)).state == "working"
    assert len(higgsfield.jobs) == 1 and len(higgsfield.uploads) == 1


@pytest.mark.asyncio
async def test_a_key_that_was_used_before_means_that_there_is_a_clip(video, higgsfield, tmp_path) -> None:
    order = shot(first_frame=picture(tmp_path, "first"))
    option = await first_option(video, order, tmp_path)
    await video.start(order, option, "take-1", tmp_path)
    lost = tmp_path / "another folder"
    lost.mkdir()

    for _ in range(2):  # the picture has a new address, so the service takes it for another request
        job = await video.start(order, option, "take-1", lost)
        assert (job.state, job.charged_micros) == ("unknown", None)
        assert (await video.look(job.job_id, lost)).state == "unknown"
    assert len(higgsfield.jobs) == 1


@pytest.mark.asyncio
async def test_a_full_disk_after_the_start_does_not_hide_the_started_clip(
    video, higgsfield, tmp_path, monkeypatch
) -> None:
    option = await first_option(video, shot(), tmp_path)
    monkeypatch.setattr("salience.studio.tools.higgsfield.save", full_disk)
    job = await video.start(shot(), option, "take-1", tmp_path)
    assert job.state == "working"
    assert (await video.look(job.job_id, tmp_path)).state == "working"


@pytest.mark.asyncio
async def test_a_picture_that_cannot_be_read_starts_nothing(video, higgsfield, tmp_path) -> None:
    order = shot(first_frame=picture(tmp_path, "first"))
    option = await first_option(video, order, tmp_path)
    for spoil in (lambda path: path.write_bytes(b"no picture"), lambda path: path.unlink()):
        spoil(order.first_frame.path)
        job = await video.start(order, option, "take-1", tmp_path)
        assert (job.state, job.reason, job.charged_micros) == (
            "failed",
            "One of the given pictures cannot be used.",
            0,
        )
    assert higgsfield.jobs == {} and higgsfield.uploads == {}


@pytest.mark.asyncio
async def test_a_picture_that_cannot_be_sent_starts_nothing(video, higgsfield, tmp_path) -> None:
    order = shot(first_frame=picture(tmp_path, "first"))
    option = await first_option(video, order, tmp_path)
    higgsfield.files_at = "https://files.somewhere.example"

    job = await video.start(order, option, "take-1", tmp_path)

    assert (job.state, job.charged_micros) == ("failed", 0)
    assert job.reason == "Higgsfield pointed to an address this tool may not use."
    assert higgsfield.jobs == {}


# --- Higgsfield: how it ends


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "state", "again", "reason"),
    [
        ("failed", "failed", "now", "Higgsfield could not make this clip."),
        ("nsfw", "failed", "never", "Higgsfield's own rules did not allow this clip."),
        ("canceled", "cancelled", None, None),
    ],
)
async def test_a_clip_that_was_not_made_costs_nothing(
    status, state, again, reason, video, higgsfield, tmp_path
) -> None:
    job = await begun(video, tmp_path)
    higgsfield.move(status)
    ended = await video.look(job.job_id, tmp_path)
    assert (ended.state, ended.again, ended.reason, ended.charged_micros) == (state, again, reason, 0)


@pytest.mark.asyncio
async def test_a_look_that_gets_no_answer_says_nothing_about_the_job(video, higgsfield, tmp_path) -> None:
    job = await begun(video, tmp_path)
    for reply in (Reply(500), Reply(lost=True), json_reply({"detail": "Invalid credentials"}, 401), json_reply([])):
        higgsfield.instead(reply)
        with pytest.raises(ToolBroken) as unclear:
            await video.look(job.job_id, tmp_path)
        assert unclear.value.may_have_started
    assert (await video.look(job.job_id, tmp_path)).state == "working"

    higgsfield.jobs.clear()
    assert (await video.look(job.job_id, tmp_path)).state == "unknown"


@pytest.mark.asyncio
async def test_a_finished_clip_that_was_not_fetched_whole_is_fetched_again(video, higgsfield, tmp_path) -> None:
    job = await begun(video, tmp_path)
    higgsfield.move("completed")
    higgsfield.instead(Reply(200, CLIP, stop_after=100), path="/cdn/")
    with pytest.raises(ToolBroken) as cut:
        await video.look(job.job_id, tmp_path)
    assert cut.value.may_have_started
    assert not list(tmp_path.glob("clip*"))
    assert (await video.look(job.job_id, tmp_path)).state == "done"


@pytest.mark.asyncio
async def test_a_finished_file_that_is_no_video_is_a_failure_that_may_have_cost(video, higgsfield, tmp_path) -> None:
    job = await begun(video, tmp_path)
    higgsfield.move("completed")
    higgsfield.clip = b"<html>gone</html>"
    ended = await video.look(job.job_id, tmp_path)
    assert (ended.state, ended.again, ended.charged_micros) == ("failed", "now", None)
    assert ended.reason == "What Higgsfield sent is not a video."


@pytest.mark.asyncio
async def test_a_clip_that_was_deleted_is_not_waited_for(video, higgsfield, tmp_path) -> None:
    job = await begun(video, tmp_path)
    ended = {"status": "completed", "request_id": "x", "expires_at": "2026-01-01T00:00:00.000Z"}
    higgsfield.instead(json_reply(ended | {"video": {"url": higgsfield.url + "/cdn/clip.mp4"}}))
    gone = await video.look(job.job_id, tmp_path)
    assert (gone.state, gone.charged_micros, higgsfield.count("GET", "/cdn/")) == ("failed", None, 0)


@pytest.mark.asyncio
async def test_a_clip_on_an_unknown_file_server_is_not_given_up(video, higgsfield, tmp_path, caplog) -> None:
    job = await begun(video, tmp_path)
    higgsfield.move("completed")
    higgsfield.files_at = "https://files.somewhere.example"
    with pytest.raises(ToolBroken) as unknown:
        await video.look(job.job_id, tmp_path)
    assert str(unknown.value) == "The clip is finished, but it is on a file server that this tool does not know yet."
    assert "files.somewhere.example" in caplog.text  # so that an operator can add it


@pytest.mark.asyncio
async def test_a_started_clip_is_not_lost_when_its_addresses_are_elsewhere(video, higgsfield, tmp_path) -> None:
    option = await first_option(video, shot(), tmp_path)
    higgsfield.links_at = "https://eu.api.somewhere.example"
    job = await video.start(shot(), option, "take-1", tmp_path)
    assert (await video.look(job.job_id, tmp_path)).state == "working"
    assert (await video.cancel(job.job_id)).result == "cancelled"


@pytest.mark.asyncio
async def test_a_job_number_cannot_send_the_key_elsewhere(video, higgsfield, tmp_path) -> None:
    for job_id in ("nonsense", "{}", json.dumps({"request_id": "x", "status_url": "https://evil.example/status"})):
        with pytest.raises(ToolBroken):
            await video.look(job_id, tmp_path)
        with pytest.raises(ToolBroken):
            await video.cancel(job_id)
    assert higgsfield.asked == []


@pytest.mark.asyncio
async def test_the_key_is_not_sent_to_a_file_server(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("it tried to reach the file server"))
    tool = HiggsfieldVideo({"HIGGSFIELD_KEY_ID": "a", "HIGGSFIELD_KEY_SECRET": "b"})
    away = f"https://{tool.card.hosts[-1]}/requests/x"
    job_id = json.dumps({"request_id": "x", "status_url": away + "/status", "cancel_url": away + "/cancel"})
    with pytest.raises(ToolBroken, match="This is not a job of Higgsfield."):
        await tool.look(job_id, tmp_path)
    await tool.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "result"),
    [
        ("queued", "cancelled"),
        ("in_progress", "still_running"),
        ("completed", "too_late"),
        ("failed", "too_late"),
        ("nsfw", "too_late"),
        ("canceled", "cancelled"),
    ],
)
async def test_a_cancel_says_what_really_happened(status, result, video, higgsfield, tmp_path) -> None:
    job = await begun(video, tmp_path)
    higgsfield.move(status)
    assert (await video.cancel(job.job_id)).result == result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply", [Reply(500), Reply(502), Reply(lost=True), json_reply({"detail": "x"}, 429, {"Retry-After": "0"})]
)
async def test_a_cancel_without_a_clear_answer_is_tried_again(reply, video, higgsfield, tmp_path) -> None:
    job = await begun(video, tmp_path)
    higgsfield.instead(reply, path="/cancel")
    assert (await video.cancel(job.job_id)).result == "cancelled"
    assert [one.status for one in higgsfield.jobs.values()] == ["canceled"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply", [Reply(500), Reply(lost=True), json_reply({"detail": "x"}, 429), Reply(200, b"<html>"), Reply(204)]
)
async def test_a_cancel_that_stays_unclear_can_be_asked_for_again(reply, video, higgsfield, tmp_path) -> None:
    job = await begun(video, tmp_path)
    for _ in range(3):
        higgsfield.instead(reply, path="/cancel")
    with pytest.raises(ToolBroken) as unclear:
        await video.cancel(job.job_id)
    assert str(unclear.value) == "It is not known whether Higgsfield stopped this clip."
    assert unclear.value.may_have_started
    assert (await video.cancel(job.job_id)).result == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "result"), [("in_progress", "still_running"), ("completed", "too_late"), ("canceled", "cancelled")]
)
async def test_only_the_documented_yes_to_a_cancel_is_believed(status, result, video, higgsfield, tmp_path) -> None:
    job = await begun(video, tmp_path)
    higgsfield.move(status)
    higgsfield.instead(Reply(200, b"<html>Welcome</html>"), path="/cancel")
    assert (await video.cancel(job.job_id)).result == result


@pytest.mark.asyncio
async def test_a_cancel_whose_answer_is_lost_is_looked_up(video, higgsfield, tmp_path) -> None:
    job = await begun(video, tmp_path)
    higgsfield.instead(Reply(lost=True), path="/cancel", after_handling=True)
    assert (await video.cancel(job.job_id)).result == "cancelled"


# --- ElevenLabs: voice

LINE = VoiceOrder(text="Edge AI runs on the device – not in a “cloud”.", language="en-GB")


async def spoken(voice: ElevenLabsVoice, out_dir: Path, order: VoiceOrder = LINE, key: str = "line-1") -> Job:
    return await voice.start(order, await first_option(voice, order, out_dir), key, out_dir)


def test_prices_have_a_source_and_a_date() -> None:
    speech, tune = ElevenLabsVoice({}).card.charge, ElevenLabsMusic({}).card.charge
    assert (speech.kind, speech.micros) == ("per_1000_characters", 80_000)
    assert (tune.kind, tune.micros) == ("per_second", 2_500)
    for charge in (speech, tune):
        assert charge.source_url == "https://elevenlabs.io/pricing/api" and charge.checked_on == date(2026, 12, 23)


@pytest.mark.asyncio
async def test_a_line_is_planned_for_free_with_a_pinned_voice(voice, elevenlabs, tmp_path) -> None:
    assert await voice.check() is None
    option = await first_option(voice, LINE, tmp_path)
    assert option.price_micros == len(LINE.text) * 80
    assert option.settings["voice"] == "OwnDesign1"  # the only one in the account that nobody was copied for
    own = await first_option(voice, LINE.model_copy(update={"voice": "OwnDesign1"}), tmp_path)
    assert own.settings["voice"] == "OwnDesign1"
    assert elevenlabs.paid == []


NONE_READY = "Choose a voice for ElevenLabs: this account has none that is ready-made."


@pytest.mark.asyncio
async def test_without_a_named_voice_the_first_ready_made_one_of_the_account_speaks(
    voice, elevenlabs, tmp_path
) -> None:
    copies = {f"Copied{number}": {"category": "cloned", "is_owner": True} for number in range(2, 150)}
    dear = {"category": "generated", "is_owner": True, "sharing": {"fiat_rate": 0.2}}
    ready = {"category": "premade", "is_owner": False}
    elevenlabs.voices = {**copies, "Dear1": dear, "Ready1": ready, "Ready2": ready}

    options = [await first_option(voice, LINE, tmp_path) for _ in range(2)]

    assert [option.settings["voice"] for option in options] == ["Ready1", "Ready1"]
    assert options[0].price_micros == len(LINE.text) * 80
    pages = [asked.query for asked in elevenlabs.asked if asked.path == "/v2/voices"]
    assert len(pages) == 4 and "next_page_token" in pages[1]


@pytest.mark.asyncio
async def test_an_account_without_a_ready_made_voice_is_asked_to_choose(voice, elevenlabs, tmp_path) -> None:
    del elevenlabs.voices["OwnDesign1"]
    plan = await voice.plan(LINE, tmp_path)
    assert (plan.why_not, plan.ask_again) == (NONE_READY, False)
    elevenlabs.voices.clear()
    assert (await voice.plan(LINE, tmp_path)).why_not == NONE_READY


@pytest.mark.asyncio
async def test_a_list_of_voices_that_does_not_come_is_not_an_empty_one(voice, elevenlabs, tmp_path) -> None:
    for reply in (Reply(500), Reply(200, b"<html>"), json_reply({"voices": 7})):
        elevenlabs.instead(reply, path="/v2/voices")
        plan = await voice.plan(LINE, tmp_path)
        assert plan.why_not is not None and plan.why_not != NONE_READY and plan.ask_again


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sharing", "price"),
    [
        (None, 80_000),
        ({}, 80_000),
        ({"rate": None, "fiat_rate": None}, 80_000),
        ({"rate": 1}, 80_000),
        ({"rate": 2.0}, 160_000),
        ({"rate": 1.1}, 88_000),
        # What it comes to depends on the account's plan, or cannot be told.
        ({"rate": 2.0, "fiat_rate": 0.12}, None),
        ({"rate": 0.05}, None),
        ({"rate": 0}, None),
        ({"rate": "2x"}, None),
        ({"rate": True}, None),
        ("custom", None),
    ],
)
async def test_a_voice_that_costs_more_is_planned_at_its_own_rate(sharing, price, voice, elevenlabs, tmp_path) -> None:
    elevenlabs.voices["OwnDesign1"]["sharing"] = sharing
    order = VoiceOrder(text="x" * 1000, language="en", voice="OwnDesign1")
    assert (await first_option(voice, order, tmp_path)).price_micros == price


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "sentence"),
    [
        ({"voice": "Nobody1"}, "ElevenLabs does not have the voice that was asked for."),
        ({"voice": "../models"}, "ElevenLabs does not have the voice that was asked for."),
        *(
            ({"voice": voice}, "Only voices that ElevenLabs made itself, or that this account designed, may be used.")
            for voice in (
                ElevenLabs.LIBRARY_NARRATOR,
                "Copied1",
                "Studio1",
                "Library1",
                "Colleague1",
                "TheirDesign1",
                "Taken1",
                "Dressed1",
                "Unsaid1",
                "Odd1",
            )
        ),
        ({"language": "sw"}, "ElevenLabs does not speak this language with the model used here."),
        ({"speed": 1.5}, "ElevenLabs speaks between 0.7 and 1.2 times the normal speed."),
        ({"speed": 0.5}, "ElevenLabs speaks between 0.7 and 1.2 times the normal speed."),
    ],
)
async def test_what_the_voice_cannot_do_is_refused(change, sentence, voice, elevenlabs, tmp_path) -> None:
    plan = await voice.plan(LINE.model_copy(update=change), tmp_path)
    assert (plan.why_not, plan.ask_again) == (sentence, False)
    assert elevenlabs.paid == []


@pytest.mark.asyncio
async def test_a_malformed_voice_number_is_a_voice_it_does_not_have(voice, elevenlabs, tmp_path) -> None:
    elevenlabs.instead(json_reply({"detail": {"code": "invalid_voice_id"}}, 400), path="/v1/voices/")
    plan = await voice.plan(LINE.model_copy(update={"voice": "OwnDesign1"}), tmp_path)
    assert plan.why_not == "ElevenLabs does not have the voice that was asked for."


@pytest.mark.asyncio
async def test_a_wish_for_a_manner_is_said_to_be_left_out(voice, tmp_path) -> None:
    option = await first_option(voice, LINE.model_copy(update={"manner": "whispering"}), tmp_path)
    assert option.differs == ("It cannot be told how to speak, so that wish is left out.",)


@pytest.mark.asyncio
async def test_a_line_comes_with_its_sound_its_word_times_and_its_charge(voice, elevenlabs, tmp_path) -> None:
    order = LINE.model_copy(update={"before": "Listen.", "after": "That is all.", "seed": 5, "speed": 1.1})
    job = await spoken(voice, tmp_path, order)

    assert job.state == "done" and job.charged_micros == len(LINE.text) * 80
    assert job.files[0].media_type == "audio/mpeg" and job.files[0].path.read_bytes() == elevenlabs.sound
    assert [word.text for word in job.words] == "Edge AI runs on the device – not in a “cloud”.".split()
    assert (job.words[1].start_ms, job.words[1].end_ms) == (250, 350)
    assert elevenlabs.paid == [
        {
            "text": LINE.text,
            "model_id": "eleven_multilingual_v2",
            "voice_settings": {"speed": 1.1},
            "previous_text": "Listen.",
            "next_text": "That is all.",
            "seed": 5,
        }
    ]
    assert await voice.look(job.job_id, tmp_path) == job
    assert (await voice.cancel(job.job_id)).result == "too_late"


@pytest.mark.asyncio
async def test_one_key_never_pays_for_a_line_twice(voice, elevenlabs, tmp_path) -> None:
    job = await spoken(voice, tmp_path)
    assert await spoken(voice, tmp_path) == job
    assert len(elevenlabs.paid) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        Reply(lost=True),
        Reply(500),
        Reply(503),
        json_reply({"detail": {"code": "maintenance"}}, 503),
        json_reply({"detail": {"code": "already_processing"}}, 409),
        Reply(302, headers={"Location": "/elsewhere"}),
        Reply(200, b"<html>"),
        json_reply({"audio_base64": ""}),
        json_reply({"audio_base64": "PGh0bWw+"}),
        json_reply([]),
    ],
)
async def test_a_line_that_may_have_been_paid_for_is_never_sent_again(reply, voice, elevenlabs, tmp_path) -> None:
    option = await first_option(voice, LINE, tmp_path)
    elevenlabs.instead(reply, method="POST", after_handling=True)

    for _ in range(2):  # the second time nothing is sent, since nobody knows what became of the first
        with pytest.raises(ToolBroken) as lost:
            await voice.start(LINE, option, "line-1", tmp_path)
        assert lost.value.may_have_started
    assert len(elevenlabs.paid) == 1

    seen = await voice.look("line-1", tmp_path)
    assert (seen.state, seen.charged_micros) == ("unknown", None)


@pytest.mark.asyncio
async def test_nothing_is_made_at_a_price_nobody_knows(voice, composer, elevenlabs, tmp_path) -> None:
    tune = MusicOrder(mood="calm", seconds=20)
    for tool, order in ((voice, LINE), (composer, tune)):
        option = (await first_option(tool, order, tmp_path)).model_copy(update={"price_micros": None})
        job = await tool.start(order, option, "job-1", tmp_path)
        assert (job.state, job.charged_micros) == ("failed", 0)
        assert job.reason == "ElevenLabs did not say what this would cost."
    assert elevenlabs.paid == []


@pytest.mark.asyncio
async def test_no_later_trouble_makes_an_unclear_line_a_free_one(voice, elevenlabs, tmp_path, monkeypatch) -> None:
    option = await first_option(voice, LINE, tmp_path)
    elevenlabs.instead(Reply(lost=True), method="POST", after_handling=True)
    with pytest.raises(ToolBroken):
        await voice.start(LINE, option, "line-1", tmp_path)
    without_key = ElevenLabsVoice({}, base_url=elevenlabs.url)
    monkeypatch.setattr("salience.studio.tools.http.shutil.disk_usage", lambda _: (10**12, 10**12, 1000))
    for tool in (voice, without_key):  # no room any more, and no key any more
        with pytest.raises(ToolBroken) as unclear:
            await tool.start(LINE, option, "line-1", tmp_path)
        assert unclear.value.may_have_started
    await without_key.aclose()


@pytest.mark.asyncio
async def test_two_workers_with_one_line_pay_once(voice, elevenlabs, tmp_path) -> None:
    option = await first_option(voice, LINE, tmp_path)
    ends = await asyncio.gather(
        *(voice.start(LINE, option, "line-1", tmp_path) for _ in range(2)), return_exceptions=True
    )
    assert len(elevenlabs.paid) == 1
    assert sorted(type(end).__name__ for end in ends) == ["Job", "ToolBroken"]
    assert (await voice.look("line-1", tmp_path)).state == "done"


@pytest.mark.asyncio
async def test_a_start_that_is_stopped_halfway_is_known_to_be_unclear(voice, elevenlabs, tmp_path) -> None:
    option = await first_option(voice, LINE, tmp_path)
    elevenlabs.instead(Reply(wait_seconds=3), method="POST", after_handling=True)
    starting = asyncio.create_task(voice.start(LINE, option, "line-1", tmp_path))
    while not elevenlabs.paid:
        await asyncio.sleep(0.01)
    starting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await starting
    assert (await voice.look("line-1", tmp_path)).state == "unknown"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "code", "headers", "again", "wait", "reason"),
    [
        (402, "insufficient_credits", {}, "later", None, "There is not enough credit in the ElevenLabs account."),
        (403, "feature_not_available", {}, "never", None, "The ElevenLabs account may not use this."),
        (422, "text_too_long", {}, "never", None, "ElevenLabs did not accept this order."),
        (429, "system_busy", {}, "later", None, "ElevenLabs is busy."),
        (
            429,
            "rate_limit_exceeded",
            {"Retry-After": "7"},
            "later",
            7,
            "ElevenLabs is busy and asks to be left alone for 7 seconds.",
        ),
    ],
)
async def test_a_refused_line_costs_nothing_and_may_be_sent_later(
    status, code, headers, again, wait, reason, voice, elevenlabs, tmp_path
) -> None:
    option = await first_option(voice, LINE, tmp_path)
    elevenlabs.instead(json_reply({"detail": {"code": code}}, status, headers), method="POST")

    job = await voice.start(LINE, option, "line-1", tmp_path)

    assert (job.state, job.charged_micros, job.reason) == ("failed", 0, reason)
    assert (job.again, job.wait_seconds) == (again, wait)
    assert (await voice.start(LINE, option, "line-1", tmp_path)).state == "done"


@pytest.mark.asyncio
async def test_a_service_that_cannot_be_reached_was_not_paid(voice, elevenlabs, tmp_path) -> None:
    option = await first_option(voice, LINE, tmp_path)
    away = ElevenLabsVoice({"ELEVENLABS_API_KEY": ElevenLabs.KEY}, base_url="http://127.0.0.1:9")
    job = await away.start(LINE, option, "line-1", tmp_path)
    assert (job.state, job.again, job.charged_micros) == ("failed", "later", 0)
    assert job.reason == "ElevenLabs could not be reached."
    await away.aclose()
    assert (await voice.start(LINE, option, "line-1", tmp_path)).state == "done"


@pytest.mark.asyncio
async def test_a_line_is_not_paid_for_when_there_is_no_room_for_it(voice, elevenlabs, tmp_path, monkeypatch) -> None:
    option = await first_option(voice, LINE, tmp_path)
    monkeypatch.setattr("salience.studio.tools.http.shutil.disk_usage", lambda _: (10**12, 10**12, 1000))
    job = await voice.start(LINE, option, "line-1", tmp_path)
    assert (job.state, job.reason) == ("failed", "There is not enough room left on the disk.")
    assert elevenlabs.paid == []


@pytest.mark.asyncio
async def test_a_paid_line_that_cannot_be_kept_is_not_taken_for_an_unpaid_one(
    voice, elevenlabs, tmp_path, monkeypatch
) -> None:
    option = await first_option(voice, LINE, tmp_path)
    monkeypatch.setattr("salience.studio.tools.at_once.save", full_disk)
    with pytest.raises(ToolBroken) as full:
        await voice.start(LINE, option, "line-1", tmp_path)
    assert str(full.value) == "There is not enough room left on the disk." and full.value.may_have_started


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("starts", "ends"),
    [([0.0, 1.0], []), ([0.0], [float("inf")]), ([float("nan")], [1.0]), ([-1.0], [1.0]), (["a"], ["b"]), (7, None)],
)
async def test_missing_word_times_do_not_lose_the_line(starts, ends, voice, elevenlabs, tmp_path) -> None:
    option = await first_option(voice, LINE, tmp_path)
    broken = {"characters": ["a"], "character_start_times_seconds": starts, "character_end_times_seconds": ends}
    whole = {"audio_base64": "SUQzBAAA", "alignment": broken}
    elevenlabs.instead(json_reply(whole), method="POST")
    job = await voice.start(LINE, option, "line-1", tmp_path)
    assert job.state == "done" and job.words == () and job.charged_micros is None


# --- ElevenLabs: music


@pytest.mark.asyncio
async def test_a_tune_is_composed_to_length(composer, elevenlabs, tmp_path) -> None:
    order = MusicOrder(mood="calm, hopeful", search=("soft piano",), seconds=34.5)
    option = await first_option(composer, order, tmp_path)
    assert (option.price_micros, option.seconds) == (86_250, 34.5)
    assert elevenlabs.paid == []

    job = await composer.start(order, option, "music-1", tmp_path)

    assert job.state == "done" and job.files[0].media_type == "audio/mpeg"
    assert job.files[0].path.read_bytes() == elevenlabs.sound and job.charged_micros is None
    (body,) = elevenlabs.paid
    assert body["force_instrumental"] is True and body["music_length_ms"] == 34_500
    assert "calm, hopeful" in body["prompt"] and "soft piano" in body["prompt"]
    assert await composer.start(order, option, "music-1", tmp_path) == job
    assert len(elevenlabs.paid) == 1


@pytest.mark.asyncio
async def test_a_tune_has_a_shortest_and_a_longest_length(composer, tmp_path) -> None:
    long = await composer.plan(MusicOrder(mood="calm", seconds=301), tmp_path)
    assert long.why_not == "ElevenLabs makes music of at most 5 minutes."
    short = await first_option(composer, MusicOrder(mood="calm", seconds=1), tmp_path)
    assert (short.seconds, short.price_micros) == (3, 7_500)
    assert short.differs == ("The music is 3 seconds long, a little longer than asked.",)


@pytest.mark.asyncio
async def test_a_composer_that_is_down_may_be_asked_again(composer, elevenlabs, tmp_path) -> None:
    order = MusicOrder(mood="calm", seconds=20)
    for reply, ask_again in ((Reply(lost=True), True), (Reply(500), True), (Reply(429), True), (Reply(403), False)):
        elevenlabs.instead(reply)
        assert (await composer.plan(order, tmp_path)).ask_again == ask_again


@pytest.mark.asyncio
async def test_a_tune_that_may_have_been_paid_for_is_never_sent_again(composer, elevenlabs, tmp_path) -> None:
    order = MusicOrder(mood="calm", seconds=20)
    option = await first_option(composer, order, tmp_path)
    for number, reply in enumerate((Reply(200, elevenlabs.sound, stop_after=100), Reply(200, b"<html>"), Reply(503))):
        elevenlabs.instead(reply, method="POST", after_handling=True)
        for _ in range(2):
            with pytest.raises(ToolBroken) as lost:
                await composer.start(order, option, f"music-{number}", tmp_path)
            assert lost.value.may_have_started
        assert (await composer.look(f"music-{number}", tmp_path)).state == "unknown"
        assert len(elevenlabs.paid) == number + 1
