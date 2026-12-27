"""A free voice that is the same on a Mac and on Linux: the voices with which Microsoft Edge reads pages aloud.

They speak over the internet, through the library edge-tts, with no key and no model on this machine. Microsoft promises
nobody that this stays open to other programs. So a plan asks first whether the voices can be reached, and says when they
cannot, so that the next voice in the list is taken.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from salience.studio.contracts import (
    Cancelled,
    Charge,
    Job,
    Limits,
    MadeFile,
    Option,
    Order,
    Plan,
    ToolBroken,
    ToolCard,
    VoiceOrder,
    WordTime,
)
from salience.studio.tools.at_once import held_inside, language_of, left_out, refused_job, word_times
from salience.studio.tools.filming import LANGUAGES, Refused
from salience.studio.tools.http import WebProblem, file_tag, save
from salience.studio.tools.recorded import job_failed

logger = logging.getLogger(__name__)

# Speaks a text with a voice, and lists the voices, both as edge-tts gives them.
Speak = Callable[[str, str], AsyncIterator[Mapping[str, Any]]]
Voices = Callable[[], Awaitable[Sequence[Mapping[str, Any]]]]

_SERVICE = "Microsoft Edge"
_NOT_INSTALLED = "The Python package edge-tts is not installed."
_PAUSES = (1.0, 3.0)  # seconds before the second try and before the third
_SPEAK_SECONDS = 60.0  # for all tries together
_SILENT_SECONDS = 15  # of a connection, before a try counts as failed
_LIST_SECONDS = 8.0
_REMEMBERED_SECONDS = 600.0
_TICKS = 10_000_000  # of its clock in a second
_BYTES_A_SECOND = 6_000  # of its sound, which is always MP3 of 48,000 bits a second
_EDGE_NAME = re.compile(r"[a-z]{2,3}-[A-Za-z-]+-\w+Neural")

# The usual voice of a language, so that it does not change with the order of the service's list. All of them were in that
# list on 2026-12-27. It had none for Punjabi.
_USUAL = {
    "ar": "ar-SA-ZariyahNeural", "bn": "bn-IN-TanishaaNeural", "de": "de-DE-TanjaNeural", "en": "en-US-EmmaNeural",
    "es": "es-ES-ElviraNeural", "fr": "fr-FR-YvetteNeural", "gu": "gu-IN-DhwaniNeural", "hi": "hi-IN-SwaraNeural",
    "id": "id-ID-GadisNeural", "it": "it-IT-IsabellaNeural", "ja": "ja-JP-NanamiNeural", "kn": "kn-IN-SapnaNeural",
    "ko": "ko-KR-SunHiNeural", "ml": "ml-IN-SobhanaNeural", "mr": "mr-IN-AarohiNeural", "pt": "pt-BR-FranciscaNeural",
    "ru": "ru-RU-SvetlanaNeural", "ta": "ta-IN-PallaviNeural", "te": "te-IN-ShrutiNeural", "ur": "ur-PK-UzmaNeural",
    "zh": "zh-CN-XiaoxiaoNeural",
}  # fmt: skip


# The library is imported only when it is used, so that the studio runs without it too.


async def _speak(text: str, voice: str) -> AsyncIterator[Mapping[str, Any]]:
    import edge_tts

    # It would try again by itself. Here all tries are counted in one place.
    told = edge_tts.Communicate(text, voice, boundary="WordBoundary", receive_timeout=_SILENT_SECONDS, max_retries=0)
    async for piece in told.stream():
        yield piece


async def _voices() -> Sequence[Mapping[str, Any]]:
    import edge_tts

    return await edge_tts.list_voices()


class EdgeVoice:
    def __init__(self, environment: Mapping[str, str], *, speak: Speak = _speak, voices: Voices = _voices) -> None:
        self._speak, self._voices = speak, voices
        self._known: dict[str, str] = {}  # the locale of each voice by its name, in the order of the list
        self._known_until = 0.0
        self._one = asyncio.Lock()

    @property
    def card(self) -> ToolCard:
        return ToolCard(
            tool_id="edge-voice",
            version="1 with edge-tts",
            name="Voice from Microsoft Edge",
            ability="voice",
            limits=Limits(word_times=True),  # its languages are those of its list, which only the service knows
            charge=Charge(kind="free"),
            cancel="never",
            same_key_same_job=True,
            hosts=("speech.platform.bing.com",),
        )

    async def check(self) -> str | None:
        try:
            await self._list()
        except Refused as refused:
            return str(refused)
        return None

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, VoiceOrder):
            return Plan(why_not="This tool only makes speech.")
        if not any(one.isalnum() for one in order.text):
            return Plan(why_not="There is nothing in this text that can be spoken.")
        try:
            voice = _voice_for(order, await self._list())
        except Refused as refused:
            return Plan(why_not=str(refused), ask_again=refused.passing)
        return Plan(options=(Option(settings={"voice": voice}, price_micros=0, differs=tuple(_differs(order, voice))),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        voice = option.settings.get("voice")
        if not isinstance(order, VoiceOrder) or not isinstance(voice, str):
            raise ToolBroken("This plan was not made by this tool.")
        # One line at a time, since the service is free and shuts out whoever asks too much.
        async with self._one:
            kept = _result(key, out_dir)
            if kept.is_file():
                return Job.model_validate_json(kept.read_bytes())
            try:
                sound, words = await self._spoken(_plain(order.text), voice)
                file = out_dir / f"sound-{file_tag(key)}.mp3"
                save(file, sound)
                files = (MadeFile(path=file, media_type="audio/mpeg"),)
                job = Job(job_id=key, state="done", files=files, words=words, charged_micros=0)
                save(kept, job.model_dump_json().encode())
            except Refused as refused:
                return refused_job(key, refused)
            except WebProblem as full:
                return job_failed(key, str(full), "later")
        return job

    async def look(self, job_id: str, out_dir: Path) -> Job:
        kept = _result(job_id, out_dir)
        if kept.is_file():
            return Job.model_validate_json(kept.read_bytes())
        return job_failed(job_id, "This job was not finished. Making it again costs nothing.", "now")

    async def cancel(self, job_id: str) -> Cancelled:
        return Cancelled(result="too_late")

    async def aclose(self) -> None:
        """Nothing is kept open between calls."""

    # --- Talking to it

    async def _list(self) -> Mapping[str, str]:
        """The voices that there are. Raises Refused when they cannot be reached now."""
        if time.monotonic() < self._known_until:
            return self._known
        try:
            async with asyncio.timeout(_LIST_SECONDS):
                self._known = {str(one["ShortName"]): str(one["Locale"]) for one in await self._voices()}
        except Exception as error:
            raise _refused(error) from None
        self._known_until = time.monotonic() + _REMEMBERED_SECONDS
        return self._known

    async def _spoken(self, text: str, voice: str) -> tuple[bytes, tuple[WordTime, ...]]:
        """The sound of a text and when each word is said. Raises Refused when no try went well."""
        try:
            async with asyncio.timeout(_SPEAK_SECONDS):
                for pause in _PAUSES:
                    try:
                        return await self._once(text, voice)
                    except ImportError:
                        raise
                    except Exception as error:
                        logger.info("a try to speak with %s failed: %s", _SERVICE, type(error).__name__)
                    await asyncio.sleep(pause)
                return await self._once(text, voice)
        except Exception as error:
            self._known_until = 0.0  # so that the next plan finds out whether it is still there
            raise _refused(error) from None

    async def _once(self, text: str, voice: str) -> tuple[bytes, tuple[WordTime, ...]]:
        sound = bytearray()
        said: list[tuple[object, object, object]] = []
        async for piece in self._speak(text, voice):
            if piece["type"] == "audio":
                sound += piece["data"]
            elif piece["type"] == "WordBoundary":
                start = piece["offset"] / _TICKS
                said.append((piece["text"], start, start + piece["duration"] / _TICKS))
        if not sound:
            raise ValueError("no sound came")
        return bytes(sound), held_inside(word_times(said), len(sound) / _BYTES_A_SECOND)


def _refused(error: Exception) -> Refused:
    """What went wrong, with the kind of the error and never its text, which can hold an address."""
    if isinstance(error, ImportError):
        return Refused(_NOT_INSTALLED, "never")
    status = getattr(error, "status", None)
    kind = type(error).__name__ + (f", status {status}" if status else "")
    return Refused(f"The voices of {_SERVICE} cannot be used now ({kind}).", "later", passing=True)


def _voice_for(order: VoiceOrder, known: Mapping[str, str]) -> str:
    """The voice that was named, or else one for the country, the usual one of the language, or any that speaks it."""
    if order.voice in known:
        return str(order.voice)
    if order.voice and _EDGE_NAME.fullmatch(order.voice):  # another one would be heard in the middle of a video
        raise Refused(f"{_SERVICE} has no voice called {order.voice}.", "never")
    language, wanted = language_of(order), order.language.replace("_", "-").lower()
    usual = _USUAL.get(language)
    speaking = [name for name, locale in known.items() if locale.split("-")[0].lower() == language]
    if usual in speaking:
        speaking.insert(0, str(usual))
    if not speaking:
        named = LANGUAGES.get(language, f"the language {order.language}")
        raise Refused(f"{_SERVICE} has no voice for {named}.", "never")
    return next((name for name in speaking if known[name].lower() == wanted), speaking[0])


def _differs(order: VoiceOrder, voice: str) -> Iterator[str]:
    if order.voice and order.voice != voice:
        yield f"{order.voice} is no voice of {_SERVICE}, so {voice} speaks."
    if order.manner:
        yield "It cannot change its manner of speaking, so that is left out."
    yield from left_out(order)


def _plain(text: str) -> str:
    """The text without anything that looks like markup, which would be read out sign by sign."""
    return re.sub(r"<([^<>]*)>", r"(\1)", text)


def _result(key: str, out_dir: Path) -> Path:
    return out_dir / f"result-{file_tag(key)}.json"
