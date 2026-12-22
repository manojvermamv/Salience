"""Speech and music from ElevenLabs, a paid service, as described at https://elevenlabs.io/docs.

It answers a request with the finished sound, and has no way to ask for the same sound again without paying again. So
a request is noted before it is sent. If its answer is lost, nothing is ever sent again under the same key, and the
job is reported as unknown.
"""

from __future__ import annotations

import base64
import binascii
import math
import re
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any, Literal

from salience.studio.contracts import (
    Cancelled,
    Charge,
    Job,
    Limits,
    MadeFile,
    MusicOrder,
    Option,
    Order,
    Plan,
    ToolBroken,
    ToolCard,
    VoiceOrder,
    WordTime,
)
from salience.studio.tools.http import (
    IDENTITY,
    Answer,
    Web,
    WebProblem,
    busy,
    file_tag,
    kind_of,
    retry_after,
    room_for,
    save,
    save_first,
    secret,
)

_SERVICE = "ElevenLabs"
_API = "https://api.elevenlabs.io"
_KEY_NAME = "ELEVENLABS_API_KEY"
_PRICES = "https://elevenlabs.io/pricing/api"
_CHECKED_ON = date(2026, 12, 23)

# Speech. The newer models ignore the wish for a speed, which the studio needs to fit words to a video.
_SPEECH_MODEL = "eleven_multilingual_v2"
_SPEECH_MICROS = 80_000  # for 1,000 characters
_SPEEDS = (0.7, 1.2)
_LANGUAGES = tuple("en ja zh de hi fr ko pt it es id nl tr fil pl sv bg ro ar cs el fi hr ms sk da ta uk ru".split())
# "Elara - Crisp Pro Narrator". It is one of the voices the service promises to keep; its older default voices end on
# 2026-12-31.
_NARRATOR = "WQP7cQUF5aAS6Axh5yaa"

# Music. The oldest model, which is used when none is named, ends on 2027-01-31.
_MUSIC_MODEL = "music_v2_5"
_MUSIC_MICROS = 2_500  # for one second, from 0.15 dollars a minute
_MUSIC_SECONDS = (3, 300)  # the price list says 5 minutes, other pages say 10

_SOUND_BYTES = 60_000_000


class _Refused(Exception):
    """The service said no, or was not reached, so nothing was made or charged."""

    def __init__(
        self, sentence: str, again: Literal["later", "never"], *, passing: bool = False, wait: float | None = None
    ) -> None:
        super().__init__(sentence)
        self.again = again
        self.passing = passing  # it is busy or down, and nobody has to change anything
        self.wait = wait


class _ElevenLabs:
    """What speech and music share: the key, what refusals mean, and paying at most once for a key."""

    def __init__(self, card: ToolCard, secrets: Mapping[str, str], base_url: str | None, identity: str) -> None:
        self._card = card
        key = secret(secrets, _KEY_NAME)
        self._key = {"xi-api-key": key} if key else None
        self._api = base_url or _API
        self._web = Web(_SERVICE, card.hosts, test_url=base_url, identity=identity)

    @property
    def card(self) -> ToolCard:
        return self._card

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> str | None:
        try:
            await self._ask_free("/v1/models")
        except _Refused as refused:
            return str(refused)
        return None

    async def look(self, job_id: str, out_dir: Path) -> Job:
        result, noted = _notes(job_id, out_dir)
        if result.is_file():
            return Job.model_validate_json(result.read_bytes())
        if noted.is_file():
            return Job(job_id=job_id, state="unknown", reason=f"It is not known whether {_SERVICE} made this.")
        return Job(
            job_id=job_id,
            state="failed",
            charged_micros=0,
            reason=f"This was not sent to {_SERVICE} yet.",
            again="now",
        )

    async def cancel(self, job_id: str) -> Cancelled:
        # There is a job number only once the answer has come.
        return Cancelled(result="too_late")

    async def _ask_free(self, path: str) -> Answer:
        if self._key is None:
            raise _Refused(f"There is no key for {_SERVICE}.", "never")
        try:
            answer = await self._web.ask("GET", self._api + path, headers=self._key)
        except WebProblem as problem:
            raise _not_reached(problem) from None
        if answer.status != 200:
            raise _refusal(answer) or _Refused(f"{_SERVICE} did not give a usable answer.", "later", passing=True)
        return answer

    async def _pay_once(
        self, key: str, out_dir: Path, path: str, body: dict[str, Any], *, params: dict[str, str], seconds: float
    ) -> Job:
        """Send a request that costs money, unless one was already sent under this key."""
        result, noted = _notes(key, out_dir)
        if result.is_file():
            return Job.model_validate_json(result.read_bytes())
        try:
            if self._key is None:
                raise _Refused(f"There is no key for {_SERVICE}.", "never")
            try:
                room_for(out_dir, _SOUND_BYTES)
            except WebProblem as full:
                raise _Refused(str(full), "later") from None
            if not save_first(noted, b"{}"):
                raise ToolBroken(f"It is not known whether {_SERVICE} already made this.", may_have_started=True)
            try:
                answer = await self._web.ask(
                    "POST",
                    self._api + path,
                    params=params,
                    headers=self._key,
                    json=body,
                    limit=_SOUND_BYTES,
                    seconds=seconds,
                )
            except WebProblem as problem:
                if problem.sent:
                    raise ToolBroken(str(problem), may_have_started=True) from None
                noted.unlink()
                raise _not_reached(problem) from None
            if answer.status != 200:
                refused = _refusal(answer)
                if refused is None:
                    raise ToolBroken(f"{_SERVICE} did not give a usable answer.", may_have_started=True)
                noted.unlink()
                raise refused
        except _Refused as refused:
            return Job(
                job_id=key,
                state="failed",
                charged_micros=0,
                reason=str(refused),
                again=refused.again,
                wait_seconds=refused.wait,
            )
        try:
            job = self._keep(key, answer, out_dir)
            save(result, job.model_dump_json().encode())
        except WebProblem as full:
            raise ToolBroken(str(full), may_have_started=True) from None  # made and paid for, but not kept
        return job

    def _keep(self, key: str, answer: Answer, out_dir: Path) -> Job:
        raise NotImplementedError


class ElevenLabsVoice(_ElevenLabs):
    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        card = ToolCard(
            tool_id="elevenlabs-voice",
            version=f"1 with {_SPEECH_MODEL}",
            name="Voice from ElevenLabs",
            ability="voice",
            origin=None,
            limits=Limits(max_characters=10_000, languages=_LANGUAGES, seed=True, speed=_SPEEDS, word_times=True),
            charge=Charge(
                kind="per_1000_characters", micros=_SPEECH_MICROS, source_url=_PRICES, checked_on=_CHECKED_ON
            ),
            cancel="never",
            same_key_same_job=False,
            quiet_seconds=180,
            secrets=(_KEY_NAME,),
            hosts=("api.elevenlabs.io",),
        )
        super().__init__(card, secrets, base_url, identity)

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, VoiceOrder):
            return Plan(why_not="This tool only makes speech.")
        slowest, fastest = _SPEEDS
        if not slowest <= order.speed <= fastest:
            return Plan(why_not=f"{_SERVICE} speaks between {slowest} and {fastest} times the normal speed.")
        if re.split("[-_]", order.language.lower())[0] not in _LANGUAGES:
            return Plan(why_not=f"{_SERVICE} does not speak this language with the model used here.")
        voice = order.voice or _NARRATOR
        try:
            why_not = await self._why_not_this(voice)
        except _Refused as refused:
            return Plan(why_not=str(refused), ask_again=refused.passing)
        if why_not is not None:
            return Plan(why_not=why_not)
        left_out = ("It cannot be told how to speak, so that wish is left out.",) if order.manner else ()
        option = Option(
            settings={"model": _SPEECH_MODEL, "voice": voice},
            price_micros=math.ceil(len(order.text) * _SPEECH_MICROS / 1000),
            differs=left_out,
        )
        return Plan(options=(option,))

    async def _why_not_this(self, voice: str) -> str | None:
        unknown = f"{_SERVICE} does not have the voice that was asked for."
        if not _is_voice(voice):
            return unknown
        try:
            about = (await self._ask_free(f"/v1/voices/{voice}")).json()
        except _Refused as refused:
            if isinstance(refused, _NotFound):
                return unknown
            raise
        about = about if isinstance(about, dict) else {}
        # A person's own copied voice is "cloned", or "professional" and theirs. The library's professional voices
        # are licensed to the service by those who spoke them.
        kind, own = about.get("category"), about.get("is_owner") is True
        if kind in ("cloned", "famous") or (kind == "professional" and own):
            return "This voice is a copy of a real person's voice, which is not allowed here."
        return None

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        voice = option.settings.get("voice")
        if not isinstance(order, VoiceOrder) or not isinstance(voice, str) or not _is_voice(voice):
            raise ToolBroken("This plan was not made by this tool.")
        body: dict[str, Any] = {"text": order.text, "model_id": _SPEECH_MODEL}
        if order.speed != 1.0:
            body["voice_settings"] = {"speed": order.speed}
        if order.before:
            body["previous_text"] = order.before
        if order.after:
            body["next_text"] = order.after
        if order.seed is not None:
            body["seed"] = order.seed
        path = f"/v1/text-to-speech/{voice}/with-timestamps"
        return await self._pay_once(key, out_dir, path, body, params={"output_format": "mp3_44100_128"}, seconds=150)

    def _keep(self, key: str, answer: Answer, out_dir: Path) -> Job:
        said = answer.json()
        said = said if isinstance(said, dict) else {}
        try:
            sound = base64.b64decode(said.get("audio_base64") or "", validate=True)
        except (binascii.Error, TypeError, ValueError):
            sound = b""
        cost = answer.headers.get("character-cost", "")
        charged = math.ceil(int(cost) * _SPEECH_MICROS / 1000) if cost.isascii() and cost.isdigit() else None
        return _finished(key, sound, out_dir, words=_words(said.get("alignment")), charged=charged)


class ElevenLabsMusic(_ElevenLabs):
    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        card = ToolCard(
            tool_id="elevenlabs-music",
            version=f"1 with {_MUSIC_MODEL}",
            name="Music from ElevenLabs",
            ability="music",
            origin="generated",
            limits=Limits(max_seconds=_MUSIC_SECONDS[1]),
            charge=Charge(kind="per_second", micros=_MUSIC_MICROS, source_url=_PRICES, checked_on=_CHECKED_ON),
            cancel="never",
            same_key_same_job=False,
            quiet_seconds=420,
            secrets=(_KEY_NAME,),
            hosts=("api.elevenlabs.io",),
        )
        super().__init__(card, secrets, base_url, identity)

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, MusicOrder):
            return Plan(why_not="This tool only makes music.")
        shortest, longest = _MUSIC_SECONDS
        if order.seconds > longest:
            return Plan(why_not=f"{_SERVICE} makes music of at most {longest // 60} minutes.")
        try:
            await self._ask_free("/v1/models")
        except _Refused as refused:
            return Plan(why_not=str(refused), ask_again=refused.passing)
        length = math.ceil(max(shortest, order.seconds) * 1000)
        longer = f"The music is {shortest} seconds long, a little longer than asked."
        wishes = ", ".join([order.mood.strip().rstrip("."), *order.search])
        option = Option(
            settings={
                "model": _MUSIC_MODEL,
                "prompt": f"{wishes}. Instrumental background music that leaves room for a speaking voice.",
                "milliseconds": length,
            },
            price_micros=math.ceil(length * _MUSIC_MICROS / 1000),
            differs=(longer,) if order.seconds < shortest else (),
            seconds=length / 1000,
        )
        return Plan(options=(option,))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        prompt, length = option.settings.get("prompt"), option.settings.get("milliseconds")
        if not isinstance(prompt, str) or not isinstance(length, int):
            raise ToolBroken("This plan was not made by this tool.")
        body = {"prompt": prompt, "music_length_ms": length, "model_id": _MUSIC_MODEL, "force_instrumental": True}
        return await self._pay_once(key, out_dir, "/v1/music", body, params={}, seconds=400)

    def _keep(self, key: str, answer: Answer, out_dir: Path) -> Job:
        return _finished(key, answer.body, out_dir)


class _NotFound(_Refused):
    pass


def _refusal(answer: Answer) -> _Refused | None:
    """The clear no in an answer, or None when the work may have been done all the same."""
    status = answer.status
    if status == 401:
        return _Refused(f"The key for {_SERVICE} was refused.", "never")
    if status == 402:
        return _Refused(f"There is not enough credit in the {_SERVICE} account.", "later")
    if status == 403:
        return _Refused(f"The {_SERVICE} account may not use this.", "never")
    if status == 404:
        return _NotFound(f"{_SERVICE} did not accept this order.", "never")
    if status in (400, 422):
        return _Refused(f"{_SERVICE} did not accept this order.", "never")
    said = answer.json()
    detail = said.get("detail") if isinstance(said, dict) else None
    code = detail.get("code") if isinstance(detail, dict) else None
    if status == 429 or (status == 503 and code in ("service_unavailable", "maintenance")):
        wait = retry_after(answer.headers)
        return _Refused(str(busy(_SERVICE, wait)), "later", passing=True, wait=wait)
    return None


def _not_reached(problem: WebProblem) -> _Refused:
    if problem.kind == "not_allowed":
        return _Refused(str(problem), "never")
    return _Refused(str(problem), "later", passing=True, wait=problem.wait_seconds)


def _is_voice(voice: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9]{1,64}", voice) is not None


def _words(alignment: object) -> tuple[WordTime, ...]:
    """Word times from the times of single characters. None at all rather than wrong ones."""
    if not isinstance(alignment, dict):
        return ()
    names = ("characters", "character_start_times_seconds", "character_end_times_seconds")
    characters, starts, ends = (alignment.get(name) for name in names)
    if not isinstance(characters, list) or not isinstance(starts, list) or not isinstance(ends, list):
        return ()
    if not len(characters) == len(starts) == len(ends):
        return ()
    words: list[WordTime] = []
    text, start, end = "", 0.0, 0.0
    try:
        for character, from_, to in [*zip(characters, starts, ends, strict=True), (" ", 0.0, 0.0)]:
            if character.strip():
                start = start if text else float(from_)
                text, end = text + character, float(to)
            elif text:
                words.append(WordTime(text=text, start_ms=round(start * 1000), end_ms=round(end * 1000)))
                text = ""
    except (AttributeError, TypeError, ValueError):
        return ()
    return tuple(words)


def _finished(
    key: str, sound: bytes, out_dir: Path, *, words: tuple[WordTime, ...] = (), charged: int | None = None
) -> Job:
    path = out_dir / f"sound-{file_tag(key)}.mp3"
    save(path, sound)
    kind = kind_of(path)
    if kind != "audio/mpeg":
        path.unlink()
        reason = f"{_SERVICE} sent no usable sound."
        return Job(job_id=key, state="failed", reason=reason, again="now", charged_micros=charged)
    files = (MadeFile(path=path, media_type=kind),)
    return Job(job_id=key, state="done", files=files, words=words, charged_micros=charged)


def _notes(key: str, out_dir: Path) -> tuple[Path, Path]:
    """Where the end of a job is kept, and the note that its request is being sent."""
    return out_dir / f"result-{file_tag(key)}.json", out_dir / f"sent-{file_tag(key)}.json"

