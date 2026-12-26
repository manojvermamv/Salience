"""A voice and an ear from Sarvam, made for the languages of India and for Hindi with English in it.

What they do is described at https://docs.sarvam.ai/api-reference/text-to-speech/convert.md and .../speech-to-text/transcribe,
read on 2026-12-26 with the pages on prices and errors. Four things shape this file:

- Hindi is written in its own letters and English in Latin ones, as our scripts have it. A text with both gets a voice that
  was made for both, and the ear writes both down in the same way.
- The ear takes 30 seconds at most, so a longer sound is cut where nobody speaks. Each piece is ordered once.
- Prices are in rupees and without India's tax on them. They are counted in dollars at a rate that stands below.
- Nothing free tells whether a key is right. That shows with the first order.

Not certain: whether the voices were copied from people. Its pages do not say. They are all its own, and a copy that
somebody made in their account has no such name, so it is refused here.
"""

from __future__ import annotations

import asyncio
import io
import math
import re
import wave
from collections.abc import Iterator, Mapping, Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from salience.studio.contracts import (
    Charge,
    EarAnswer,
    EarOrder,
    Job,
    Limits,
    Option,
    Order,
    Plan,
    ToolBroken,
    ToolCard,
    VoiceOrder,
    WordTime,
)
from salience.studio.edit.ffmpeg import EditFailed, Media, MediaMissing, find_media, reading
from salience.studio.tools.at_once import (
    NO_SOUND,
    AnswersAtOnce,
    as_form,
    heard_job,
    language_of,
    left_out,
    seconds_of,
    word_times,
)
from salience.studio.tools.filming import Refused, key_refused, no_credit, not_accepted, too_busy
from salience.studio.tools.http import IDENTITY, Answer, WebProblem, file_tag, save, save_first

SERVICE = "Sarvam"
KEY_NAME = "SARVAM_API_KEY"
_API = "https://api.sarvam.ai"
_PRICES = "https://docs.sarvam.ai/api/getting-started/pricing.md"
_READ_ON = date(2026, 12, 26)
# A dollar was 93.00 rupees on 2026-12-24. Fewer are counted, so that what is said in dollars is rather too much, also when
# the rupee rises a little.
_RUPEES_FOR_A_DOLLAR = 90
_NO_CREDIT = ("insufficient_quota_error", "seat_budget_exhausted_error")

# The voice.
_VOICE_MODEL = "bulbul:v4-flash"
_VOICE_MICROS = math.ceil(Decimal(2_000_000) / _RUPEES_FOR_A_DOLLAR)  # 2 rupees for 1,000 characters
_CHARACTERS = 2_500
# By language as the studio names it, with a voice that tells calmly. For those with None its list has no such voice.
_VOICES: Mapping[str, str | None] = {
    "hi": "anand_hi_documentary", "en": "shubh_en_narration", "kn": "chaitra_kn_narration", "mr": "mrunal_mr_narration",
    "or": "debasish_or_narration", "pa": "harpreet_pa_narration", "ta": "gokul_ta_narration", "te": "kavitha_te_narration",
    "bn": None, "gu": None, "ml": None,
}  # fmt: skip
_FOR_BOTH = "shubh_enhi_ads"  # for Hindi with English in it: the one that Sarvam takes itself when none is named
_A_VOICE = re.compile(r"[a-z]+_[a-z]{2,4}_[a-z_]{2,40}")
_ENGLISH_WORD = re.compile(r"[A-Za-z]{2,}")
_CODES = {"or": "od"}  # where Sarvam names a language in its own way

# The ear.
_EAR_MODEL = "saaras:v4"
_EAR_MINUTE_MICROS = Decimal(490_000) / _RUPEES_FOR_A_DOLLAR  # 0.49 rupees for a minute, billed by the second
_HEARS = tuple("hi bn kn ml mr or pa ta te en gu as ur ne kok ks sd sa sat mni brx mai doi".split())
_LONGEST = 29.0  # seconds of a piece; it takes 30
_SHORTEST = 10.0  # so that few are needed
_PAUSE = "silencedetect=noise=-38dB:duration=0.15"
_PAUSE_BEGINS, _PAUSE_ENDS = re.compile(r".*silence_start: (-?[\d.]+)"), re.compile(r".*silence_end: ([\d.]+)")
_RATE = 16_000


class _Sarvam(AnswersAtOnce):
    def __init__(self, card: ToolCard, secrets: Mapping[str, str], base_url: str | None, identity: str) -> None:
        super().__init__(card, SERVICE, secrets, api=_API, base_url=base_url, identity=identity)

    def _signed(self, key: str) -> dict[str, str]:
        return {"api-subscription-key": key}

    async def _ready(self) -> None:
        self._signature()

    def _refusal(self, answer: Answer) -> Refused | None:
        """By https://docs.sarvam.ai/api/getting-started/errors-troubleshooting.md"""
        said = answer.json()
        error = said.get("error") if isinstance(said, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        if answer.status in (401, 403):
            return key_refused(SERVICE)
        if answer.status == 402 or (answer.status == 429 and code in _NO_CREDIT):
            return no_credit(SERVICE)
        if answer.status == 429:
            return too_busy(SERVICE, answer)
        return not_accepted(SERVICE) if answer.status in (400, 404, 422) else None


def _code(language: str) -> str:
    return f"{_CODES.get(language, language)}-IN"


class SarvamVoice(_Sarvam):
    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        card = ToolCard(
            tool_id="sarvam-voice",
            version=f"1 with {_VOICE_MODEL}",
            name="Voice from Sarvam",
            ability="voice",
            limits=Limits(max_characters=_CHARACTERS, languages=tuple(_VOICES), speed=(0.5, 2.0)),
            charge=Charge(kind="per_1000_characters", micros=_VOICE_MICROS, source_url=_PRICES, checked_on=_READ_ON),
            cancel="never",
            same_key_same_job=False,
            quiet_seconds=180,
            secrets=(KEY_NAME,),
            hosts=("api.sarvam.ai",),
        )
        super().__init__(card, secrets, base_url, identity)

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, VoiceOrder):
            return Plan(why_not="This tool only makes speech.")
        why_not = self._beyond(order)
        voice = order.voice or _usual_voice(order)
        if why_not is None and voice is None:
            why_not = f"Choose a voice for {SERVICE}: none is chosen here for this language."
        try:
            self._signature()
        except Refused as refused:
            why_not = str(refused)
        if why_not is not None:
            return Plan(why_not=why_not)
        manner = ("It cannot be told how to speak, so that wish is left out.",) if order.manner else ()
        differs = (*manner, *left_out(order.model_copy(update={"speed": 1.0})))
        price = math.ceil(len(order.text) * Decimal(_VOICE_MICROS) / 1000)
        return Plan(options=(Option(settings={"model": _VOICE_MODEL, "voice": voice}, price_micros=price, differs=differs),))

    def _beyond(self, order: VoiceOrder) -> str | None:
        if language_of(order) not in _VOICES:
            return f"{SERVICE} speaks the languages of India and English, and not this one."
        if len(order.text) > _CHARACTERS:
            return f"{SERVICE} speaks at most {_CHARACTERS} characters at once."
        if order.voice is not None and not _A_VOICE.fullmatch(order.voice):
            return f"{SERVICE} does not have the voice that was asked for."
        return None

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        voice = option.settings.get("voice")
        if not isinstance(order, VoiceOrder) or not isinstance(voice, str) or not _A_VOICE.fullmatch(voice):
            raise ToolBroken("This plan was not made by this tool.")
        body: dict[str, Any] = {
            "text": order.text,
            "language_code": _code(language_of(order)),
            "model": _VOICE_MODEL,  # without it an older one speaks
            "speaker": voice,
            "output_audio_codec": "wav",
            "speech_sample_rate": 24_000,
        }
        if order.speed != 1.0:
            body["pace"] = order.speed
        return await self._pay_once(
            key, option.price_micros, out_dir, "/text-to-speech", keep=self._keep, json=body, seconds=150
        )

    def _keep(self, key: str, answer: Answer, out_dir: Path) -> Job:
        said = answer.json()
        sounds = said.get("audios") if isinstance(said, dict) else None
        # One text is one sound. If there were more, a part of the line would be missing in each.
        sound = sounds[0] if isinstance(sounds, list) and len(sounds) == 1 else None
        return self._sound(key, sound, out_dir, "audio/wav")


def _usual_voice(order: VoiceOrder) -> str | None:
    language = language_of(order)
    return _FOR_BOTH if language == "hi" and _ENGLISH_WORD.search(order.text) else _VOICES.get(language)


class SarvamEar(_Sarvam):
    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        card = ToolCard(
            tool_id="sarvam-ear",
            version=f"1 with {_EAR_MODEL}",
            name="Ear from Sarvam",
            ability="ear",
            limits=Limits(languages=_HEARS, word_times=True),
            charge=Charge(
                kind="per_second", micros=math.ceil(_EAR_MINUTE_MICROS / 60), source_url=_PRICES, checked_on=_READ_ON
            ),
            cancel="never",
            same_key_same_job=False,
            quiet_seconds=600,  # for several pieces, one after the other
            secrets=(KEY_NAME,),
            hosts=("api.sarvam.ai",),
        )
        super().__init__(card, secrets, base_url, identity)
        self._environment = dict(secrets)

    async def _ready(self) -> None:
        await super()._ready()
        self._media()

    def _media(self) -> Media:
        try:
            return find_media(self._environment)
        except MediaMissing as missing:
            raise Refused(str(missing), "never") from None

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, EarOrder):
            return Plan(why_not="This tool only listens to speech.")
        if language_of(order) not in _HEARS:
            return Plan(why_not=f"{SERVICE} hears the languages of India and English, and not this one.")
        seconds = seconds_of(order.sound)
        if seconds is None:
            return Plan(why_not=NO_SOUND)
        try:
            await self._ready()
        except Refused as refused:
            return Plan(why_not=str(refused))
        # Each piece is billed by its own seconds, and where it will be cut is not known yet.
        pieces = 1 if seconds <= _LONGEST else math.ceil(seconds / _SHORTEST)
        price = math.ceil((math.ceil(seconds) + pieces - 1) * _EAR_MINUTE_MICROS / 60)
        return Plan(options=(Option(settings={"model": _EAR_MODEL}, price_micros=price),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if not isinstance(order, EarOrder) or option.settings.get("model") != _EAR_MODEL:
            raise ToolBroken("This plan was not made by this tool.")
        whole = out_dir / f"heard-{file_tag(key)}.json"
        if whole.is_file():
            return Job.model_validate_json(whole.read_bytes())
        fields = {
            "model": _EAR_MODEL,
            "mode": "codemix",  # Hindi in its own letters and English in Latin ones, as the script has them
            "language_code": _code(language_of(order)),
            "timestamp_granularity": "word",
        }
        try:
            pieces = await self._pieces(order.sound, out_dir, key)
            save_first(self._begun(key, out_dir), b"{}")
        except Refused as refused:
            return await self._not_sent(key, out_dir, refused)
        except WebProblem as full:
            return await self._not_sent(key, out_dir, Refused(str(full), "later"))
        heard: list[tuple[float, EarAnswer]] = []
        for number, (begins, sound) in enumerate(pieces, 1):
            job = await self._pay_once(
                f"{key}/{number}", option.price_micros, out_dir, "/speech-to-text", keep=_keep_heard,
                content=as_form(fields, sound), seconds=60,
            )  # fmt: skip
            if job.state != "done":
                if not heard:
                    self._begun(key, out_dir).unlink(missing_ok=True)
                # Those before it were made and paid for, at a price that Sarvam does not say. They are kept for this key.
                return job.model_copy(update={"job_id": key, "charged_micros": None if heard else job.charged_micros})
            heard.append((begins, EarAnswer.model_validate(job.answer)))
        job = heard_job(key, " ".join(one.text for _, one in heard if one.text), _put_together(heard), None)
        try:
            save(whole, job.model_dump_json().encode())
        except WebProblem as full:
            raise ToolBroken(str(full), may_have_started=True) from None
        return job

    async def look(self, job_id: str, out_dir: Path) -> Job:
        whole = out_dir / f"heard-{file_tag(job_id)}.json"
        if whole.is_file():
            return Job.model_validate_json(whole.read_bytes())
        if self._begun(job_id, out_dir).is_file():
            return Job(job_id=job_id, state="unknown", reason=f"It is not known whether {SERVICE} listened to all of this.")
        return await super().look(job_id, out_dir)

    def _begun(self, key: str, out_dir: Path) -> Path:
        return out_dir / f"begun-{file_tag(key)}.json"

    async def _pieces(self, sound: Path, out_dir: Path, key: str) -> list[tuple[float, bytes]]:
        """The sound in pieces that are short enough, each as a WAV file with the second at which it begins. The same
        sound is always cut in the same way."""
        media, plain = self._media(), out_dir / f"plain-{file_tag(key)}.wav"
        change = ["-map", "0:a:0", "-ac", "1", "-ar", str(_RATE), "-c:a", "pcm_s16le"]
        try:
            await media.run([*reading(sound), *change, plain], hard_seconds=120)
            seconds = seconds_of(plain) or 0.0
            pauses: list[float] = []
            if seconds > _LONGEST:
                look = ["-map", "0:a:0", "-af", _PAUSE, "-f", "null", "-"]
                pauses = _middles((await media.run([*reading(plain), *look], hard_seconds=120)).said)
            return await asyncio.to_thread(_cut, plain, _cuts(seconds, pauses))
        except (EditFailed, OSError, wave.Error):
            raise Refused(NO_SOUND, "never") from None
        finally:
            plain.unlink(missing_ok=True)


def _keep_heard(key: str, answer: Answer, out_dir: Path) -> Job:
    said = answer.json()
    if not isinstance(said, dict) or not isinstance(said.get("transcript"), str):
        raise ToolBroken(f"{SERVICE} did not give a usable answer.", may_have_started=True)
    found = said.get("words")
    words = [one for one in found if isinstance(one, dict)] if isinstance(found, list) else []
    times = word_times((one.get("text"), one.get("start"), one.get("end")) for one in words)
    return heard_job(key, said["transcript"], times, None)


def _middles(said: Sequence[str]) -> list[float]:
    """The middle of every pause that FFmpeg found."""
    found, begins = [], None
    for line in said:
        if match := _PAUSE_BEGINS.match(line):
            begins = float(match[1])
        elif (match := _PAUSE_ENDS.match(line)) and begins is not None:
            found.append((max(0.0, begins) + float(match[1])) / 2)
            begins = None
    return found


def _cuts(seconds: float, pauses: Sequence[float]) -> Iterator[tuple[float, float]]:
    """From when to when each piece goes: up to the last pause that is near enough, or as long as one can be."""
    at = 0.0
    while seconds - at > _LONGEST:
        near = [pause for pause in pauses if at + _SHORTEST <= pause <= at + _LONGEST]
        end = max(near, default=at + _LONGEST)
        yield at, end
        at = end
    yield at, seconds


def _cut(sound: Path, parts: Iterator[tuple[float, float]]) -> list[tuple[float, bytes]]:
    pieces = []
    with wave.open(str(sound), "rb") as file:
        for begins, ends in parts:
            first, last = round(begins * _RATE), round(ends * _RATE)
            file.setpos(min(first, file.getnframes()))
            pieces.append((begins, _as_wav(file.readframes(last - first))))
    return pieces


def _as_wav(samples: bytes) -> bytes:
    held = io.BytesIO()
    with wave.open(held, "wb") as file:
        file.setparams((1, 2, _RATE, 0, "NONE", ""))
        file.writeframes(samples)
    return held.getvalue()


def _put_together(heard: Sequence[tuple[float, EarAnswer]]) -> tuple[WordTime, ...]:
    """The words of all pieces, counted from the start of the whole. None when a piece has words without times."""
    if any(one.text.strip() and not one.words for _, one in heard):
        return ()
    return tuple(
        WordTime(text=word.text, start_ms=word.start_ms + round(begins * 1000), end_ms=word.end_ms + round(begins * 1000))
        for begins, one in heard
        for word in one.words
    )
