"""Speech, music and hearing from ElevenLabs, a paid service, as described at https://elevenlabs.io/docs."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, Decimal
from functools import partial
from pathlib import Path
from typing import Any

from salience.studio.contracts import (
    Cancelled,
    Charge,
    EarOrder,
    Job,
    Limits,
    MusicOrder,
    Option,
    Order,
    Plan,
    ToolBroken,
    ToolCard,
    VoiceOrder,
    WordTime,
)
from salience.studio.tools.at_once import (
    NO_SOUND,
    AnswersAtOnce,
    as_form,
    heard_job,
    held_inside,
    language_of,
    seconds_of,
    word_times,
)
from salience.studio.tools.filming import Refused, too_busy
from salience.studio.tools.http import IDENTITY, Answer

_SERVICE = "ElevenLabs"
_API = "https://api.elevenlabs.io"
_KEY_NAME = "ELEVENLABS_API_KEY"
_PRICES = "https://elevenlabs.io/pricing/api"
_CHECKED_ON = date(2026, 12, 23)

# Speech.
VOICE_MODEL = "ELEVENLABS_VOICE_MODEL"  # the setting that names another model than the first of `_SPEAKS`
_SPEECH_MICROS = 80_000  # for 1,000 characters, with either model
_VOICE_PAGES = 10  # of 100 voices each
_BYTES_A_SECOND = 16_000  # of the sound as it is ordered, at 128 kbit/s
_OWN_SPEED = "It speaks at its own speed, so the wish for another is left out."
_NO_MANNER = "It cannot be told how to speak, so that wish is left out."
_PLAIN_MANNER = "It can only be told a manner in up to five plain words, so that wish is left out."


@dataclass(frozen=True)
class _Speaks:
    """What a model for speech takes."""

    languages: tuple[str, ...]
    speeds: tuple[float, float] | None  # None where it keeps to its own. The studio makes speech faster by itself.
    tags: bool  # whether it is told the language, and reads words in square brackets as directions


_SPEAKS: Mapping[str, _Speaks] = {
    "eleven_v4": _Speaks(
        tuple(
            "ace af am gcf ar hy as ast az ban bci ba eu be bn bew bhb bik bs bg my yue ca ceb hr cs da doi nl en et ee "
            "fan fil fi fr ff gl ka de el gu ha he hi hu is ilo id ga it jam ja jv kab kam kn ks kk km rw kok ko ky lo lv "
            "lt lg luy lb mk mak mg ms ml mt zh mi mr mn mfe ne no oc or ryu pap ps fa pl pt pa ro ru sas sr sn sd si sk "
            "sl so ckb es suk su sw sv tg ta tt te th bo ti tn tr uk ur ug uz vi cy wo yo zza zu".split()
        ),
        speeds=None,
        tags=True,
    ),
    "eleven_multilingual_v2": _Speaks(
        tuple("en ja zh de hi fr ko pt it es id nl tr fil pl sv bg ro ar cs el fi hr ms sk da ta uk ru".split()),
        speeds=(0.7, 1.2),
        tags=False,
    ),
}

# Music. The oldest model, which is used when none is named, ends on 2027-01-31.
_MUSIC_MODEL = "music_v2_5"
_MUSIC_MICROS = 2_500  # for one second, from 0.15 dollars a minute
_MUSIC_SECONDS = (3, 300)  # the price list says 5 minutes, other pages say 10

# Hearing.
_EAR_MODEL = "scribe_v3"
_EAR_HOUR_MICROS = 200_000  # for an hour of sound, billed by the second
_EAR_CHECKED_ON = date(2026, 12, 26)


class _ElevenLabs(AnswersAtOnce):
    """What all its tools share."""

    def __init__(self, card: ToolCard, secrets: Mapping[str, str], base_url: str | None, identity: str) -> None:
        super().__init__(card, _SERVICE, secrets, api=_API, base_url=base_url, identity=identity)

    def _signed(self, key: str) -> dict[str, str]:
        return {"xi-api-key": key}

    async def _ready(self) -> None:
        await self._ask_free("/v1/models")

    def _refusal(self, answer: Answer) -> Refused | None:
        status = answer.status
        if status == 401:
            return Refused(f"The key for {_SERVICE} was refused.", "never")
        if status == 402:
            return Refused(f"There is not enough credit in the {_SERVICE} account.", "later")
        if status == 403:
            return Refused(f"The {_SERVICE} account may not use this.", "never")
        if status in (400, 404, 422):
            return _NotAccepted(f"{_SERVICE} did not accept this order.", "never")
        return too_busy(_SERVICE, answer) if status == 429 else None


class ElevenLabsVoice(_ElevenLabs):
    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        self._wanted = secrets.get(VOICE_MODEL, "").strip() or next(iter(_SPEAKS))
        self._model = self._wanted if self._wanted in _SPEAKS else next(iter(_SPEAKS))
        self._speaks = _SPEAKS[self._model]
        card = ToolCard(
            tool_id="elevenlabs-voice",
            version=f"1 with {self._model}",
            name="Voice from ElevenLabs",
            ability="voice",
            origin=None,
            limits=Limits(
                max_characters=10_000,
                languages=self._speaks.languages,
                seed=True,
                speed=self._speaks.speeds,
                word_times=True,
            ),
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

    async def _ready(self) -> None:
        self._know_the_model()
        await super()._ready()

    def _know_the_model(self) -> None:
        if self._wanted != self._model:
            raise Refused(f"{_SERVICE} has no model {self._wanted} that is known here.", "never")

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, VoiceOrder):
            return Plan(why_not="This tool only makes speech.")
        speeds = self._speaks.speeds
        if speeds is not None and not speeds[0] <= order.speed <= speeds[1]:
            return Plan(why_not=f"{_SERVICE} speaks between {speeds[0]} and {speeds[1]} times the normal speed.")
        if language_of(order) not in self._speaks.languages:
            return Plan(why_not=f"{_SERVICE} does not speak this language with the model used here.")
        try:
            self._know_the_model()
            about = await (self._first_ready() if order.voice is None else self._about(order.voice))
        except Refused as refused:
            return Plan(why_not=str(refused), ask_again=refused.passing)
        if about is None and order.voice is None:
            return Plan(why_not=f"Choose a voice for {_SERVICE}: this account has none that is ready-made.")
        if about is None:
            return Plan(why_not=f"{_SERVICE} does not have the voice that was asked for.")
        if not _is_nobodys_copy(about):
            only = f"Only voices that {_SERVICE} made itself, or that this account designed, may be used."
            return Plan(why_not=only)
        option = Option(
            settings={"model": self._model, "voice": order.voice or about["voice_id"]},
            price_micros=_speech_price(len(_sent(order, self._speaks)), _rate(about)),
            differs=tuple(self._left_out(order)),
        )
        return Plan(options=(option,))

    def _left_out(self, order: VoiceOrder) -> Iterator[str]:
        if order.manner and not self._speaks.tags:
            yield _NO_MANNER
        elif order.manner and _tag(order.manner) is None:
            yield _PLAIN_MANNER
        if order.speed != 1.0 and self._speaks.speeds is None:
            yield _OWN_SPEED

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
                raise self._unusable()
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
        # The planned model, even if another one was set since then: the price was for that one.
        voice, model = option.settings.get("voice"), str(option.settings.get("model"))
        speaks = _SPEAKS.get(model)
        if not isinstance(order, VoiceOrder) or not isinstance(voice, str) or not _is_voice(voice) or speaks is None:
            raise ToolBroken("This plan was not made by this tool.")
        body: dict[str, Any] = {"text": _sent(order, speaks), "model_id": model}
        if speaks.tags:
            body["language_code"] = language_of(order)
        if order.speed != 1.0 and speaks.speeds is not None:
            body["voice_settings"] = {"speed": order.speed}
        if order.before:
            body["previous_text"] = order.before
        if order.after:
            body["next_text"] = order.after
        if order.seed is not None:
            body["seed"] = order.seed
        path = f"/v1/text-to-speech/{voice}/with-timestamps"
        params = {"output_format": "mp3_44100_128"}
        return await self._pay_once(key, option.price_micros, out_dir, path, keep=partial(self._keep, speaks), json=body, params=params, seconds=150)

    def _keep(self, speaks: _Speaks, key: str, answer: Answer, out_dir: Path) -> Job:
        said = answer.json()
        said = said if isinstance(said, dict) else {}
        cost = answer.headers.get("character-cost", "")
        charged = _speech_price(int(cost)) if cost.isascii() and cost.isdigit() else None
        words = _words(said.get("alignment"), with_tags=speaks.tags)
        if speaks.tags and isinstance(said.get("audio_base64"), str):
            # Its last letter can end a little after the sound.
            words = held_inside(words, len(said["audio_base64"]) * 3 / 4 / _BYTES_A_SECOND)
        return self._sound(key, said.get("audio_base64"), out_dir, "audio/mpeg", words=words, charged=charged)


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
            await self._ready()
        except Refused as refused:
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
        return await self._pay_once(key, option.price_micros, out_dir, "/v1/music", keep=self._keep, json=body, seconds=400)

    def _keep(self, key: str, answer: Answer, out_dir: Path) -> Job:
        return self._finished(key, answer.body, out_dir, "audio/mpeg")


class ElevenLabsEar(_ElevenLabs):
    """Scribe, as https://elevenlabs.io/docs/api-reference/speech-to-text/convert describes it."""

    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        card = ToolCard(
            tool_id="elevenlabs-ear",
            version=f"1 with {_EAR_MODEL}",
            name="Ear from ElevenLabs",
            ability="ear",
            limits=Limits(word_times=True),
            charge=Charge(
                kind="per_second", micros=-(-_EAR_HOUR_MICROS // 3600), source_url=_PRICES, checked_on=_EAR_CHECKED_ON
            ),
            cancel="never",
            same_key_same_job=False,
            quiet_seconds=300,
            secrets=(_KEY_NAME,),
            hosts=("api.elevenlabs.io",),
        )
        super().__init__(card, secrets, base_url, identity)

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, EarOrder):
            return Plan(why_not="This tool only listens to speech.")
        seconds = seconds_of(order.sound)
        if seconds is None:
            return Plan(why_not=NO_SOUND)
        try:
            await self._ready()
        except Refused as refused:
            return Plan(why_not=str(refused), ask_again=refused.passing)
        return Plan(options=(Option(settings={"model": _EAR_MODEL}, price_micros=_ear_price(seconds)),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if not isinstance(order, EarOrder) or option.settings.get("model") != _EAR_MODEL:
            raise ToolBroken("This plan was not made by this tool.")
        fields = {
            "model_id": _EAR_MODEL,
            "language_code": language_of(order),
            "timestamps_granularity": "word",
            "tag_audio_events": "false",  # laughter in brackets would be compared with the script
        }
        try:
            content = as_form(fields, order.sound.read_bytes())
        except OSError:
            return await self._not_sent(key, out_dir, Refused(NO_SOUND, "never"))
        path = "/v1/speech-to-text"
        return await self._pay_once(
            key, option.price_micros, out_dir, path, keep=self._keep, content=content, seconds=240
        )

    def _keep(self, key: str, answer: Answer, out_dir: Path) -> Job:
        said = answer.json()
        if not isinstance(said, dict) or not isinstance(said.get("text"), str):
            raise ToolBroken(f"{_SERVICE} did not give a usable answer.", may_have_started=True)
        found = said.get("words")
        spoken = [one for one in found if isinstance(one, dict) and one.get("type") == "word"] if isinstance(found, list) else []
        seconds = said.get("audio_duration_secs")
        charged = _ear_price(seconds) if isinstance(seconds, int | float) and 0 < seconds < 100_000 else None
        words = word_times((one.get("text"), one.get("start"), one.get("end")) for one in spoken)
        return heard_job(key, said["text"], words, charged)


def _ear_price(seconds: float) -> int:
    return math.ceil(round(seconds * _EAR_HOUR_MICROS / 3600, 6))


class _NotAccepted(Refused):
    """What was asked for does not exist, or cannot be."""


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


def _sent(order: VoiceOrder, speaks: _Speaks) -> str:
    """The text as it is sent and paid for."""
    if not speaks.tags:
        return order.text
    # What stands in square brackets is not read aloud but followed, and a script gives no directions.
    text, tag = order.text.replace("[", "(").replace("]", ")"), _tag(order.manner)
    return text if tag is None else f"{tag} {text}"


def _tag(manner: str) -> str | None:
    """A manner as a direction: a few plain words. Anything else could be read as more than that, or read aloud."""
    words = manner.split()
    is_plain = 0 < len(words) <= 5 and all(word.isalpha() for word in words) and len(" ".join(words)) <= 40
    return f"[{' '.join(words)}]" if is_plain else None


def _words(alignment: object, *, with_tags: bool = False) -> tuple[WordTime, ...]:
    """Word times from the times of single characters. None at all rather than wrong ones. What stands in square brackets
    is a direction `with_tags`, and nobody says it."""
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
    is_tag = False
    try:
        for character, from_, to in [*zip(characters, starts, ends, strict=True), (" ", 0.0, 0.0)]:
            if with_tags and (is_tag or character == "["):
                is_tag = character != "]"
                continue
            if character.strip():
                start = start if text else float(from_)
                text, end = text + character, float(to)
            elif text:
                words.append(WordTime(text=text, start_ms=round(start * 1000), end_ms=round(end * 1000)))
                text = ""
    except (AttributeError, TypeError, ValueError, OverflowError):
        return ()
    return tuple(words)
