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
from decimal import ROUND_CEILING, Decimal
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
_VOICE_PAGES = 10  # of 100 voices each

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

    async def _ask_free(self, path: str, params: Mapping[str, str] | None = None) -> Answer:
        if self._key is None:
            raise _Refused(f"There is no key for {_SERVICE}.", "never")
        try:
            answer = await self._web.ask("GET", self._api + path, params=params, headers=self._key)
        except WebProblem as problem:
            raise _not_reached(problem) from None
        if answer.status != 200:
            raise _refusal(answer) or _Refused(f"{_SERVICE} did not give a usable answer.", "later", passing=True)
        return answer

    async def _pay_once(
        self,
        key: str,
        option: Option,
        out_dir: Path,
        path: str,
        body: dict[str, Any],
        *,
        params: dict[str, str],
        seconds: float,
    ) -> Job:
        """Send a request that costs money, unless one was already sent under this key or its price is not known."""
        result, noted = _notes(key, out_dir)
        if result.is_file():
            return Job.model_validate_json(result.read_bytes())
        sent = ToolBroken(f"It is not known whether {_SERVICE} already made this.", may_have_started=True)
        if noted.is_file():
            raise sent  # before anything that could end as a refusal
        try:
            if self._key is None:
                raise _Refused(f"There is no key for {_SERVICE}.", "never")
            if option.price_micros is None:
                raise _Refused(f"{_SERVICE} did not say what this would cost.", "never")
            try:
                room_for(out_dir, _SOUND_BYTES)
            except WebProblem as full:
                raise _Refused(str(full), "later") from None
            if not save_first(noted, b"{}"):
                raise sent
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
        try:
            about = await (self._first_ready() if order.voice is None else self._about(order.voice))
        except _Refused as refused:
            return Plan(why_not=str(refused), ask_again=refused.passing)
        if about is None and order.voice is None:
            return Plan(why_not=f"Choose a voice for {_SERVICE}: this account has none that is ready-made.")
        if about is None:
            return Plan(why_not=f"{_SERVICE} does not have the voice that was asked for.")
        if not _is_nobodys_copy(about):
            only = f"Only voices that {_SERVICE} made itself, or that this account designed, may be used."
            return Plan(why_not=only)
        left_out = ("It cannot be told how to speak, so that wish is left out.",) if order.manner else ()
        option = Option(
            settings={"model": _SPEECH_MODEL, "voice": order.voice or about["voice_id"]},
            price_micros=_speech_price(len(order.text), _rate(about)),
            differs=left_out,
        )
        return Plan(options=(option,))

    async def _first_ready(self) -> dict[str, Any] | None:
        """What the service says of the account's first voice that may be used and whose price is known.

        No voice is built in: the service's old ready-made ones end on 2026-12-31, and the ones that follow them are
        in its library, among copies of real people. The oldest comes first, so that a new voice changes nothing.
        """
        question = {"page_size": "100", "sort": "created_at_unix", "sort_direction": "asc"}
        for _ in range(_VOICE_PAGES):
            page = (await self._ask_free("/v2/voices", question)).json()
            voices = page.get("voices") if isinstance(page, dict) else None
            if not isinstance(voices, list):
                raise _Refused(f"{_SERVICE} did not give a usable answer.", "later", passing=True)
            for about in voices:
                if isinstance(about, dict) and _is_voice(str(about.get("voice_id"))) and _is_nobodys_copy(about):
                    if _rate(about) is not None:
                        return about
            following = page.get("next_page_token")
            if page.get("has_more") is not True or not isinstance(following, str):
                break
            question["next_page_token"] = following
        return None

    async def _about(self, voice: str) -> dict[str, Any] | None:
        """What the service says of a voice, or None when it has no such voice."""
        if not _is_voice(voice):
            return None
        try:
            about = (await self._ask_free(f"/v1/voices/{voice}")).json()
        except _NotAccepted:
            return None
        return about if isinstance(about, dict) else {}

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
        params = {"output_format": "mp3_44100_128"}
        return await self._pay_once(key, option, out_dir, path, body, params=params, seconds=150)

    def _keep(self, key: str, answer: Answer, out_dir: Path) -> Job:
        said = answer.json()
        said = said if isinstance(said, dict) else {}
        try:
            sound = base64.b64decode(said.get("audio_base64") or "", validate=True)
        except (binascii.Error, TypeError, ValueError):
            sound = b""
        cost = answer.headers.get("character-cost", "")
        charged = _speech_price(int(cost)) if cost.isascii() and cost.isdigit() else None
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
            price_micros=-(-length * _MUSIC_MICROS // 1000),
            differs=(longer,) if order.seconds < shortest else (),
            seconds=length / 1000,
        )
        return Plan(options=(option,))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        prompt, length = option.settings.get("prompt"), option.settings.get("milliseconds")
        if not isinstance(prompt, str) or not isinstance(length, int):
            raise ToolBroken("This plan was not made by this tool.")
        body = {"prompt": prompt, "music_length_ms": length, "model_id": _MUSIC_MODEL, "force_instrumental": True}
        return await self._pay_once(key, option, out_dir, "/v1/music", body, params={}, seconds=400)

    def _keep(self, key: str, answer: Answer, out_dir: Path) -> Job:
        return _finished(key, answer.body, out_dir)


class _NotAccepted(_Refused):
    """What was asked for does not exist, or cannot be."""


def _refusal(answer: Answer) -> _Refused | None:
    """The clear no in an answer: those that the documentation gives for a request that was not accepted. None for any
    other, server errors above all, since the work may have been done and charged."""
    status = answer.status
    if status == 401:
        return _Refused(f"The key for {_SERVICE} was refused.", "never")
    if status == 402:
        return _Refused(f"There is not enough credit in the {_SERVICE} account.", "later")
    if status == 403:
        return _Refused(f"The {_SERVICE} account may not use this.", "never")
    if status in (400, 404, 422):
        return _NotAccepted(f"{_SERVICE} did not accept this order.", "never")
    if status == 429:
        wait = retry_after(answer.headers)
        return _Refused(str(busy(_SERVICE, wait)), "later", passing=True, wait=wait)
    return None


def _not_reached(problem: WebProblem) -> _Refused:
    if problem.kind == "not_allowed":
        return _Refused(str(problem), "never")
    return _Refused(str(problem), "later", passing=True, wait=problem.wait_seconds)


def _is_voice(voice: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9]{1,64}", voice) is not None


def _is_nobodys_copy(about: dict[str, Any]) -> bool:
    """Whether a voice is one of the service's ready-made ones, or was designed in this account from a description.

    Every other kind can be the copy of a real person's voice, or is shared by somebody who does not say so.
    """
    sharing = about.get("sharing")
    if isinstance(sharing, dict) and (
        str(sharing.get("status", "")).startswith("copied")
        or sharing.get("category") not in (None, "premade", "generated")
    ):
        return False
    kind = about.get("category")
    return kind == "premade" or (kind == "generated" and about.get("is_owner") is True)


def _rate(about: dict[str, Any]) -> Decimal | None:
    """How many times the listed price a voice costs, or None when that cannot be told.

    An owner could once set a rate for a shared voice. One in dollars turns into a multiplier that depends on the
    account's plan, which the service does not explain.
    """
    sharing = about.get("sharing")
    if sharing is None:
        return Decimal(1)
    if not isinstance(sharing, dict) or sharing.get("fiat_rate") is not None:
        return None
    rate = sharing.get("rate")
    if rate is None:
        return Decimal(1)
    if isinstance(rate, bool) or not isinstance(rate, int | float) or not 1 <= rate <= 1000:
        return None
    return Decimal(str(rate))


def _speech_price(characters: int, rate: Decimal | None = Decimal(1)) -> int | None:
    if rate is None:
        return None
    return int((characters * _SPEECH_MICROS * rate / 1000).to_integral_value(ROUND_CEILING))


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
    except (AttributeError, TypeError, ValueError, OverflowError):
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
        # It answered yes, so this was most likely paid for.
        raise ToolBroken(f"{_SERVICE} sent no usable sound.", may_have_started=True)
    files = (MadeFile(path=path, media_type=kind),)
    return Job(job_id=key, state="done", files=files, words=words, charged_micros=charged)


def _notes(key: str, out_dir: Path) -> tuple[Path, Path]:
    """Where the end of a job is kept, and the note that its request is being sent."""
    return out_dir / f"result-{file_tag(key)}.json", out_dir / f"sent-{file_tag(key)}.json"

