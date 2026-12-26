"""Voices and ears of services with a key, against stand-ins built from their own pages. Nothing here costs anything."""

from __future__ import annotations

import os
import wave
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from salience.studio.contracts import EarAnswer, EarOrder, Job, Option, Order, Tool, ToolBroken, VoiceOrder
from salience.studio.tools.elevenlabs import ElevenLabsEar, ElevenLabsVoice
from salience.studio.tools.google_speech import GeminiEar, GeminiVoice
from salience.studio.tools.sarvam import SarvamEar, SarvamVoice
from support.studio_clips import ffmpeg, needs_ffmpeg
from tests.support.studio_services import ElevenLabs, GoogleSpeech, Reply, Sarvam, StandIn, json_reply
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


# --- Google


@pytest.fixture
def google(tmp_path: Path) -> Iterator[GoogleSpeech]:
    with GoogleSpeech() as running:
        running.sound = silence(tmp_path / "given.wav", 2).read_bytes()
        yield running


@pytest.fixture
def in_december(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("salience.studio.tools.google_speech._today", lambda: date(2026, 12, 31))


def of_google[T: (GeminiVoice, GeminiEar)](make: type[T], server: GoogleSpeech) -> T:
    return make({"GEMINI_API_KEY": server.KEY}, base_url=server.url)


@pytest.mark.parametrize("make", [GeminiVoice, GeminiEar])
async def test_google_keeps_the_rules_for_every_tool(make: Any, google: GoogleSpeech, tmp_path: Path) -> None:
    order = HINDI if make is GeminiVoice else EarOrder(sound=silence(tmp_path / "line.wav"), language="hi")
    await check_tool(
        lambda: of_google(make, google),
        ToolCases(
            order=order, out_dir=tmp_path / "jobs", started=lambda: len(google.paid),
            secrets={"GEMINI_API_KEY": google.KEY}, troubles=troubles(google),
        ),
    )  # fmt: skip


async def test_google_speaks_in_a_manner_with_a_voice_of_its_own(
    google: GoogleSpeech, tmp_path: Path, in_december: None
) -> None:
    tool = of_google(GeminiVoice, google)
    job = await made(tool, VoiceOrder(text="It <the arm> welds.", language="en", manner="warm, and slow"), tmp_path)
    (body,) = google.paid
    ((said,),) = [turn["content"] for turn in body["input"]]
    assert said == {
        "type": "text", "text": "It (the arm) welds.",  # what stands in such brackets would be followed, not read
        "annotations": [{"type": "speech_metadata", "style": "warm, and slow"}],
    }  # fmt: skip
    assert body["generation_config"] == {"speech_config": [{"voice": "Charon"}]}
    assert body["store"] is False
    assert job.files[0].media_type == "audio/wav" and job.files[0].path.read_bytes() == google.sound
    assert job.words == () and not tool.card.limits.word_times
    assert job.charged_micros == 910  # 20 tokens at 0.50 and 100 at 9 dollars a million
    await tool.aclose()


async def test_a_voice_that_may_be_a_copy_of_somebody_is_refused(google: GoogleSpeech, tmp_path: Path) -> None:
    tool = of_google(GeminiVoice, google)
    assert (await option_of(tool, HINDI.model_copy(update={"voice": "Kore"}), tmp_path)).settings["voice"] == "Kore"
    for voice in ("voicekey_123", "voices/priya", "kore"):
        plan = await tool.plan(HINDI.model_copy(update={"voice": voice}), tmp_path)
        assert plan.why_not == "Only the 30 ready-made voices of Google may be used, such as Charon or Kore."
    assert google.paid == []
    await tool.aclose()


async def test_the_price_of_a_line_is_the_most_it_can_be_and_doubles_with_the_year(
    google: GoogleSpeech, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = of_google(GeminiVoice, google)
    order = VoiceOrder(text="x" * 120, language="en")
    prices = []
    for day in (date(2026, 12, 31), date(2027, 1, 1)):
        monkeypatch.setattr("salience.studio.tools.google_speech._today", lambda day=day: day)
        option = await option_of(tool, order, tmp_path)
        prices.append(option.price_micros or 0)
    # A slow speaker takes 11 seconds for it, with 41 tokens a second as they were measured.
    assert 11 * 41 * 9 < prices[0] < 25_000 and prices[1] == 2 * prices[0]
    monkeypatch.setattr("salience.studio.tools.google_speech._today", lambda: date(2027, 1, 1))
    assert (await tool.start(order, option, "new", tmp_path)).charged_micros == 1_820
    early = option.model_copy(update={"price_micros": prices[0]})
    late = await tool.start(order, early, "late", tmp_path)
    assert (late.state, late.again, late.charged_micros) == ("failed", "now", 0)
    assert late.reason == "Google has become dearer since this was planned, so it has to be planned again."
    assert len(google.paid) == 1
    await tool.aclose()


async def test_figures_take_longer_to_say_than_they_are_long(google: GoogleSpeech, tmp_path: Path) -> None:
    tool = of_google(GeminiVoice, google)
    plain, figures = [
        (await option_of(tool, VoiceOrder(text=text, language="en"), tmp_path)).price_micros or 0
        for text in ("a" * 20, "1" * 20)
    ]
    assert figures > 2 * plain
    await tool.aclose()


async def test_what_google_could_not_say_fails_with_what_it_cost(google: GoogleSpeech, tmp_path: Path) -> None:
    google.status, google.usage = "failed", None
    tool = of_google(GeminiVoice, google)
    job = await made(tool, HINDI, tmp_path)
    assert (job.state, job.reason, job.charged_micros) == ("failed", "Google could not make this.", None)
    await tool.aclose()


async def test_the_ear_of_google_finds_the_languages_itself(google: GoogleSpeech, tmp_path: Path) -> None:
    ear = of_google(GeminiEar, google)
    order = EarOrder(sound=silence(tmp_path / "line.wav", 25), language="hi")
    option = await option_of(ear, order, tmp_path)
    job = await ear.start(order, option, "one", tmp_path)
    config = google.paid[0]["generation_config"]["transcription_config"]
    assert config == {"mode": {"type": "verbatim", "timestamp_granularities": ["word"]}}
    heard = heard_in(job)
    assert heard.text == "It welds a car."
    assert [(word.text, word.start_ms, word.end_ms) for word in heard.words][1:3] == [("welds", 500, 900), ("a", 1000, 1400)]
    assert job.charged_micros == 775 and 775 <= (option.price_micros or 0) < 5_000
    google.heard = ""  # nobody speaks
    assert heard_in(await ear.start(order, option, "two", tmp_path)).text == ""
    await ear.aclose()


# --- Sarvam


@pytest.fixture
def sarvam(tmp_path: Path) -> Iterator[Sarvam]:
    with Sarvam() as running:
        running.sound = silence(tmp_path / "given.wav", 2).read_bytes()
        yield running


def of_sarvam[T: (SarvamVoice, SarvamEar)](make: type[T], server: Sarvam) -> T:
    return make({"SARVAM_API_KEY": server.KEY, "PATH": os.environ["PATH"]}, base_url=server.url)


@needs_ffmpeg
@pytest.mark.parametrize("make", [SarvamVoice, SarvamEar])
async def test_sarvam_keeps_the_rules_for_every_tool(make: Any, sarvam: Sarvam, tmp_path: Path) -> None:
    order = HINDI if make is SarvamVoice else EarOrder(sound=silence(tmp_path / "line.wav"), language="hi")
    await check_tool(
        lambda: of_sarvam(make, sarvam),
        ToolCases(
            order=order, out_dir=tmp_path / "jobs", started=lambda: len(sarvam.paid),
            secrets={"SARVAM_API_KEY": sarvam.KEY}, troubles=troubles(sarvam),
        ),
    )  # fmt: skip


async def test_sarvam_has_a_voice_for_hindi_and_one_for_hindi_with_english(sarvam: Sarvam, tmp_path: Path) -> None:
    tool = of_sarvam(SarvamVoice, sarvam)
    job = await made(tool, HINDI.model_copy(update={"speed": 1.1}), tmp_path)
    assert sarvam.paid == [{
        "text": HINDI.text, "language_code": "hi-IN", "model": "bulbul:v4-flash", "speaker": "shubh_enhi_ads",
        "pace": 1.1, "output_audio_codec": "wav", "speech_sample_rate": 24000,
    }]  # fmt: skip
    assert job.files[0].path.read_bytes() == sarvam.sound and job.words == ()
    voices = {}
    for language, text in (("hi", "यह चलता है।"), ("en-IN", "It moves."), ("or", "ଏହା"), ("ta", "இது")):
        option = await option_of(tool, VoiceOrder(text=text, language=language), tmp_path)
        voices[language] = option.settings["voice"]
    assert voices == {
        "hi": "anand_hi_documentary", "en-IN": "shubh_en_narration", "or": "debasish_or_narration", "ta": "gokul_ta_narration",
    }  # fmt: skip
    await tool.aclose()


@pytest.mark.parametrize(
    ("change", "sentence"),
    [
        ({"language": "de"}, "Sarvam speaks the languages of India and English, and not this one."),
        ({"language": "bn"}, "Choose a voice for Sarvam: none is chosen here for this language."),
        ({"voice": "../voices"}, "Sarvam does not have the voice that was asked for."),
        ({"text": "x" * 2501}, "Sarvam speaks at most 2500 characters at once."),
    ],
)
async def test_what_sarvam_cannot_say_is_refused(
    change: dict[str, Any], sentence: str, sarvam: Sarvam, tmp_path: Path
) -> None:
    tool = of_sarvam(SarvamVoice, sarvam)
    assert (await tool.plan(HINDI.model_copy(update=change), tmp_path)).why_not == sentence
    assert sarvam.asked == []
    await tool.aclose()


async def test_rupees_are_counted_in_dollars_and_rather_too_many(sarvam: Sarvam, tmp_path: Path) -> None:
    tool = of_sarvam(SarvamVoice, sarvam)
    option = await option_of(tool, VoiceOrder(text="x" * 1000, language="en"), tmp_path)
    assert 2 / 93 * 1_000_000 < (option.price_micros or 0) < 2 / 85 * 1_000_000
    assert option.price_micros == tool.card.charge.micros
    await tool.aclose()


@pytest.mark.parametrize(
    ("status", "code", "reason", "again"),
    [
        (402, "insufficient_quota_error", "There is not enough credit in the Sarvam account.", "later"),
        (429, "seat_budget_exhausted_error", "There is not enough credit in the Sarvam account.", "later"),
        (429, "rate_limit_exceeded_error", "Sarvam is busy.", "later"),
        (403, "invalid_api_key_error", "The key for Sarvam was refused.", "never"),
        (422, "unprocessable_entity_error", "Sarvam did not accept this order.", "never"),
    ],
)
async def test_a_clear_no_of_sarvam_costs_nothing(
    status: int, code: str, reason: str, again: str, sarvam: Sarvam, tmp_path: Path
) -> None:
    tool = of_sarvam(SarvamVoice, sarvam)
    sarvam.instead(Sarvam.no(status, code), method="POST")
    job = await made(tool, HINDI, tmp_path)
    assert (job.state, job.reason, job.again, job.charged_micros) == ("failed", reason, again, 0)
    await tool.aclose()


def speech(path: Path, seconds: float, *pauses: float) -> Path:
    """A tone with silences of 0.6 seconds that begin at `pauses`."""
    quiet = "+".join(f"between(t,{at},{at + 0.6})" for at in pauses) or "0"
    ffmpeg("-f", "lavfi", "-i", f"sine=300:d={seconds}:r=48000", "-af", f"volume=0:enable='{quiet}'", path)
    return path


@needs_ffmpeg
async def test_a_long_sound_is_cut_at_pauses_and_put_together_again(sarvam: Sarvam, tmp_path: Path) -> None:
    ear = of_sarvam(SarvamEar, sarvam)
    order = EarOrder(sound=speech(tmp_path / "line.wav", 40, 12, 26), language="hi")
    sarvam.hears = ["यह car है", "और चलती है"]
    option = await option_of(ear, order, tmp_path)
    job = await ear.start(order, option, "one", tmp_path)
    assert sarvam.lengths == [pytest.approx(26.3, abs=0.05), pytest.approx(13.7, abs=0.05)]
    heard = heard_in(job)
    assert heard.text == "यह car है और चलती है"
    assert [word.start_ms for word in heard.words] == pytest.approx([0, 500, 1000, 26_300, 26_800, 27_300], abs=50)
    assert {(asked["mode"], asked["language_code"]) for asked in sarvam.paid} == {("codemix", "hi-IN")}
    assert 40 * 0.49 / 60 / 93 * 1_000_000 < (option.price_micros or 0) < 5_000
    assert await ear.look("one", tmp_path) == job == await ear.start(order, option, "one", tmp_path)
    assert len(sarvam.paid) == 2
    await ear.aclose()


@needs_ffmpeg
async def test_a_sound_without_a_pause_is_cut_all_the_same(sarvam: Sarvam, tmp_path: Path) -> None:
    ear = of_sarvam(SarvamEar, sarvam)
    await made(ear, EarOrder(sound=speech(tmp_path / "line.wav", 40), language="hi"), tmp_path)
    assert max(sarvam.lengths) <= 30 and sum(sarvam.lengths) == pytest.approx(40, abs=0.05)
    await ear.aclose()


@needs_ffmpeg
async def test_no_piece_of_a_long_sound_is_ordered_twice(sarvam: Sarvam, tmp_path: Path) -> None:
    ear = of_sarvam(SarvamEar, sarvam)
    order = EarOrder(sound=speech(tmp_path / "line.wav", 40, 26), language="hi")
    option = await option_of(ear, order, tmp_path)
    sarvam.instead(Reply(lost=True), method="POST", after_handling=True)
    with pytest.raises(ToolBroken) as lost:
        await ear.start(order, option, "lost", tmp_path)
    assert lost.value.may_have_started and (await ear.look("lost", tmp_path)).state == "unknown"
    with pytest.raises(ToolBroken):
        await ear.start(order, option, "lost", tmp_path)
    assert len(sarvam.paid) == 1

    sarvam.hears = ["one", "two"]
    listen = sarvam.answer
    calls: list[int] = []

    def answer(asked: Any) -> Reply:
        calls.append(1)
        return sarvam.no(429, "rate_limit_exceeded_error") if len(calls) == 2 else listen(asked)

    sarvam.answer = answer  # type: ignore[method-assign]
    busy = await ear.start(order, option, "busy", tmp_path)
    # What the first piece did cost is not said by Sarvam, so it is not called nothing.
    assert (busy.state, busy.again, busy.charged_micros) == ("failed", "later", None)
    assert heard_in(await ear.start(order, option, "busy", tmp_path)).text == "one two"
    assert len(sarvam.paid) == 3
    await ear.aclose()


@needs_ffmpeg
async def test_an_ear_that_was_refused_at_once_was_not_begun(sarvam: Sarvam, tmp_path: Path) -> None:
    ear = of_sarvam(SarvamEar, sarvam)
    sarvam.instead(sarvam.no(402, "insufficient_quota_error"), method="POST")
    job = await made(ear, EarOrder(sound=silence(tmp_path / "line.wav"), language="hi"), tmp_path)
    assert (job.state, job.charged_micros) == ("failed", 0)
    assert (await ear.look("one", tmp_path)).charged_micros == 0
    await ear.aclose()


@needs_ffmpeg
async def test_a_word_without_a_time_leaves_out_all_times(sarvam: Sarvam, tmp_path: Path) -> None:
    ear = of_sarvam(SarvamEar, sarvam)
    sarvam.untimed = True
    heard = heard_in(await made(ear, EarOrder(sound=silence(tmp_path / "line.wav"), language="hi"), tmp_path))
    assert heard.text and heard.words == ()
    await ear.aclose()


async def test_the_ear_of_sarvam_says_when_it_cannot_cut(sarvam: Sarvam, tmp_path: Path) -> None:
    ear = SarvamEar({"SARVAM_API_KEY": sarvam.KEY, "PATH": ""}, base_url=sarvam.url)
    assert "FFmpeg" in (await ear.check() or "")
    await ear.aclose()
