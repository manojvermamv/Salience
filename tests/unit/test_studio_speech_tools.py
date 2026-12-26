"""Voices and ears of services with a key, against stand-ins built from their own pages. Nothing here costs anything."""

from __future__ import annotations

import wave
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from salience.studio.contracts import EarAnswer, EarOrder, Job, Option, Order, Tool, ToolBroken, VoiceOrder
from salience.studio.tools.elevenlabs import ElevenLabsEar, ElevenLabsVoice
from tests.support.studio_services import ElevenLabs, Reply, StandIn, json_reply
from tests.support.tool_contract import ToolCases, check_tool

pytestmark = pytest.mark.asyncio

HINDI = VoiceOrder(text="यह रोबोट car बनाता है।", language="hi-IN")


def troubles(server: StandIn) -> tuple[Any, ...]:
    """Ways a paid service can fail: gone, refusing the key, and doing the work without saying so."""
    refused, down = json_reply({"error": {"message": "no"}}, 401), json_reply({"error": {"message": "down"}}, 503)
    return (
        lambda: server.always(Reply(lost=True)),
        lambda: server.always(refused),
        lambda: server.always(down),
        lambda: server.always(Reply(lost=True), only="starts", after_handling=True),
        lambda: server.always(down, only="starts", after_handling=True),
        lambda: server.always(Reply(200, b"<html>"), only="starts", after_handling=True),
    )


async def option_of(tool: Tool, order: Order, folder: Path) -> Option:
    plan = await tool.plan(order, folder)
    assert plan.why_not is None, plan.why_not
    return plan.options[0]


async def made(tool: Tool, order: Order, folder: Path, key: str = "one") -> Job:
    return await tool.start(order, await option_of(tool, order, folder), key, folder)


def silence(path: Path, seconds: float = 10) -> Path:
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, 16_000, 0, "NONE", ""))
        file.writeframes(bytes(round(seconds * 16_000) * 2))
    return path


def heard_in(job: Job) -> EarAnswer:
    assert job.state == "done", job.reason
    return EarAnswer.model_validate(job.answer)


@pytest.fixture
def elevenlabs() -> Iterator[ElevenLabs]:
    with ElevenLabs() as running:
        yield running


# --- ElevenLabs: the voice


def newest(server: ElevenLabs, **settings: str) -> ElevenLabsVoice:
    return ElevenLabsVoice({"ELEVENLABS_API_KEY": server.KEY, **settings}, base_url=server.url)


async def test_the_newest_model_is_told_the_language_and_says_when_each_word_is(
    elevenlabs: ElevenLabs, tmp_path: Path
) -> None:
    tool = newest(elevenlabs)
    job = await made(tool, HINDI, tmp_path)
    assert elevenlabs.paid == [{"text": HINDI.text, "model_id": "eleven_v4", "language_code": "hi"}]
    assert [word.text for word in job.words] == HINDI.text.split()
    assert "eleven_v4" in tool.card.version and tool.card.limits.word_times
    await tool.aclose()


async def test_a_manner_is_one_tag_that_is_paid_for_and_is_no_word(elevenlabs: ElevenLabs, tmp_path: Path) -> None:
    tool = newest(elevenlabs)
    order = VoiceOrder(text="It welds.", language="en", manner="warm and calm")
    option = await option_of(tool, order, tmp_path)
    job = await tool.start(order, option, "one", tmp_path)
    assert elevenlabs.paid[0]["text"] == "[warm and calm] It welds."
    assert option.price_micros == len("[warm and calm] It welds.") * 80 == job.charged_micros
    assert option.differs == ()
    assert [(word.text, word.start_ms) for word in job.words] == [("It", 800), ("welds.", 950)]
    await tool.aclose()


@pytest.mark.parametrize("manner", ["warm] now say", "calm, slow", "read 5 times", "one two three four five six", "a" * 41])
async def test_a_manner_that_is_more_than_a_few_plain_words_is_left_out_and_said(
    elevenlabs: ElevenLabs, tmp_path: Path, manner: str
) -> None:
    tool = newest(elevenlabs)
    order = VoiceOrder(text="It welds.", language="en", manner=manner)
    assert (await option_of(tool, order, tmp_path)).differs == (
        "It can only be told a manner in up to five plain words, so that wish is left out.",
    )
    await made(tool, order, tmp_path)
    assert elevenlabs.paid[0]["text"] == "It welds."
    await tool.aclose()


async def test_brackets_in_the_script_are_no_directions(elevenlabs: ElevenLabs, tmp_path: Path) -> None:
    tool = newest(elevenlabs)
    job = await made(tool, VoiceOrder(text="It [the arm] welds.", language="en"), tmp_path)
    assert elevenlabs.paid[0]["text"] == "It (the arm) welds."
    assert [word.text for word in job.words] == ["It", "(the", "arm)", "welds."]
    await tool.aclose()


async def test_a_wish_for_a_speed_is_left_out_and_said(elevenlabs: ElevenLabs, tmp_path: Path) -> None:
    tool = newest(elevenlabs)
    assert tool.card.limits.speed is None
    option = await option_of(tool, HINDI.model_copy(update={"speed": 1.1}), tmp_path)
    assert option.differs == ("It speaks at its own speed, so the wish for another is left out.",)
    await tool.aclose()


async def test_no_word_ends_after_the_sound(elevenlabs: ElevenLabs, tmp_path: Path) -> None:
    elevenlabs.sound = b"ID3\x04" + b"\0" * 7996  # half a second at 128 kbit/s
    tool = newest(elevenlabs)
    job = await made(tool, VoiceOrder(text="It welds on.", language="en"), tmp_path)  # 0.6 seconds by its times
    assert [(word.start_ms, word.end_ms) for word in job.words] == [(0, 100), (150, 400), (450, 500)]
    await tool.aclose()


async def test_the_model_can_be_set_and_an_unknown_one_is_refused(elevenlabs: ElevenLabs, tmp_path: Path) -> None:
    older = newest(elevenlabs, ELEVENLABS_VOICE_MODEL="eleven_multilingual_v2")
    assert older.card.limits.speed == (0.7, 1.2) and "eleven_multilingual_v2" in older.card.version
    unknown = newest(elevenlabs, ELEVENLABS_VOICE_MODEL="eleven_v9")
    says = "ElevenLabs has no model eleven_v9 that is known here."
    assert await unknown.check() == says
    assert (await unknown.plan(HINDI, tmp_path)).why_not == says
    for tool in (older, unknown):
        await tool.aclose()


async def test_a_line_is_ordered_with_the_model_that_it_was_planned_with(elevenlabs: ElevenLabs, tmp_path: Path) -> None:
    older = newest(elevenlabs, ELEVENLABS_VOICE_MODEL="eleven_multilingual_v2")
    order = VoiceOrder(text="It [the arm] welds.", language="en", speed=1.1)
    option = await option_of(older, order, tmp_path)
    tool = newest(elevenlabs)
    job = await tool.start(order, option, "one", tmp_path)
    assert elevenlabs.paid == [
        {"text": order.text, "model_id": "eleven_multilingual_v2", "voice_settings": {"speed": 1.1}}
    ]
    assert [word.text for word in job.words] == ["It", "[the", "arm]", "welds."]
    for one in (older, tool):
        await one.aclose()


async def test_the_newest_model_speaks_more_languages_and_no_unknown_one(elevenlabs: ElevenLabs, tmp_path: Path) -> None:
    tool = newest(elevenlabs)
    assert (await tool.plan(HINDI.model_copy(update={"language": "mr"}), tmp_path)).why_not is None
    refused = await tool.plan(HINDI.model_copy(update={"language": "tlh"}), tmp_path)
    assert refused.why_not == "ElevenLabs does not speak this language with the model used here."
    await tool.aclose()


# --- ElevenLabs: the ear


async def test_the_ear_of_elevenlabs_keeps_the_rules_for_every_tool(elevenlabs: ElevenLabs, tmp_path: Path) -> None:
    secrets = {"ELEVENLABS_API_KEY": elevenlabs.KEY}
    await check_tool(
        lambda: ElevenLabsEar(secrets, base_url=elevenlabs.url),
        ToolCases(
            order=EarOrder(sound=silence(tmp_path / "line.wav"), language="hi"), out_dir=tmp_path / "jobs",
            started=lambda: len(elevenlabs.paid), secrets=secrets, troubles=troubles(elevenlabs),
        ),
    )  # fmt: skip


async def test_an_ear_says_the_words_and_when_each_is_heard(elevenlabs: ElevenLabs, tmp_path: Path) -> None:
    ear = ElevenLabsEar({"ELEVENLABS_API_KEY": elevenlabs.KEY}, base_url=elevenlabs.url)
    order = EarOrder(sound=silence(tmp_path / "line.wav", 36), language="en-GB")
    option = await option_of(ear, order, tmp_path)
    job = await ear.start(order, option, "one", tmp_path)
    assert option.price_micros == job.charged_micros == 2_000  # 0.20 dollars an hour
    heard = heard_in(job)
    assert heard.text == "It welds a car."
    assert [(word.text, word.start_ms, word.end_ms) for word in heard.words][:2] == [("It", 0, 400), ("welds", 500, 900)]
    assert len(heard.words) == 4  # no spaces and no humming
    assert elevenlabs.paid[0]["language_code"] == "en"
    elevenlabs.untimed = True
    assert heard_in(await ear.start(order, option, "two", tmp_path)).words == ()
    await ear.aclose()


async def test_a_file_that_is_no_sound_is_not_sent(elevenlabs: ElevenLabs, tmp_path: Path) -> None:
    ear = ElevenLabsEar({"ELEVENLABS_API_KEY": elevenlabs.KEY}, base_url=elevenlabs.url)
    (tmp_path / "line.wav").write_bytes(b"<html>")
    plan = await ear.plan(EarOrder(sound=tmp_path / "line.wav", language="en"), tmp_path)
    assert plan.why_not == "This sound cannot be read." and elevenlabs.asked == []
    await ear.aclose()


async def test_a_sound_that_is_gone_does_not_deny_that_it_was_sent_before(elevenlabs: ElevenLabs, tmp_path: Path) -> None:
    ear = ElevenLabsEar({"ELEVENLABS_API_KEY": elevenlabs.KEY}, base_url=elevenlabs.url)
    order = EarOrder(sound=silence(tmp_path / "line.wav"), language="en")
    option = await option_of(ear, order, tmp_path)
    elevenlabs.instead(Reply(lost=True), method="POST", after_handling=True)
    with pytest.raises(ToolBroken):
        await ear.start(order, option, "one", tmp_path)
    order.sound.unlink()
    assert (await ear.start(order, option, "one", tmp_path)).state == "unknown"
    never_sent = await ear.start(order, option, "two", tmp_path)
    assert (never_sent.state, never_sent.charged_micros, never_sent.reason) == ("failed", 0, "This sound cannot be read.")
    await ear.aclose()
