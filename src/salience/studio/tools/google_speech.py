"""A voice and an ear from Google, through the Gemini API and the key that its video model uses.

What they do is described at https://aistudio.google.com/docs/speech-generation and https://aistudio.google.com/docs/transcribe,
read on 2026-12-26 with the pages on prices and on giving files. Four things shape this file:

- Speech is billed by the tokens of its sound, and how many those are is known only afterwards. So a plan names the most
  that a slow speaker would take, and what a line did cost is counted from the tokens that the answer tells.
- The price of speech doubles on 2027-01-01.
- The voice says nothing of when each word is said. The ear does.
- Both find out by themselves which language is spoken, also where two are mixed.

Not certain: no page shows a sound that is given inside a request to the ear. It is sent as the page on giving files shows it
for other kinds. If Google refuses it, that is a clear no, and nothing is paid.
"""

from __future__ import annotations

import base64
import json
import math
import re
from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from salience.studio.contracts import (
    Charge,
    EarOrder,
    Job,
    Limits,
    Option,
    Order,
    Plan,
    ToolBroken,
    ToolCard,
    VoiceOrder,
)
from salience.studio.tools.at_once import (
    NO_SOUND,
    AnswersAtOnce,
    heard_job,
    left_out,
    seconds_of,
    word_times,
)
from salience.studio.tools.filming import Refused, against_rules, failed
from salience.studio.tools.http import IDENTITY, Answer
from salience.studio.tools.omni import API, BLOCKED, KEY_NAME, SERVICE, refusal, signed

_ORDERS = "/v1beta/interactions"

# The voice. Dollars for a million tokens of text in and of sound out, https://aistudio.google.com/docs/pricing
_VOICE_MODEL = "gemini-3.8-flash-tts"
_DEARER_FROM = date(2027, 1, 1)
_UNTIL_THEN, _FROM_THEN = (Decimal("0.5"), Decimal(9)), (Decimal(1), Decimal(18))
_MOST_TOKENS = 16_384  # of one answer
# Google says 25 for a second. Somebody who measured it found 37 to 41 (https://github.com/Sanyam35/hindi-voice-bench).
_TOKENS_A_SECOND = 41
_LETTERS_A_SECOND = 7  # of somebody who speaks slowly; usual are 12 to 16
_SECONDS_A_FIGURE = 1  # "2026" is said as four words
_SECONDS_BESIDES = 3  # for pauses
_VOICES = frozenset(
    "Zephyr Puck Charon Kore Fenrir Leda Orus Aoede Callirrhoe Autonoe Enceladus Iapetus Umbriel Algieba Despina Erinome "
    "Algenib Rasalgethi Laomedeia Achernar Alnilam Schedar Gacrux Pulcherrima Achird Zubenelgenubi Vindemiatrix Sadachbia "
    "Sadaltager Sulafat".split()
)
_USUAL_VOICE = "Charon"

# The ear. Dollars for a million tokens of sound in, which are 25 for a second, and of text out.
_EAR_MODEL = "gemini-transcribe-1"
_SOUND_IN, _TEXT_OUT, _SOUND_TOKENS = Decimal("1.25"), Decimal("7.5"), 25
# Google counts with 3 tokens of text for a second. Hindi has more of them, and so may a text with the times of its words.
_TEXT_TOKENS, _TEXT_BESIDES = 12, 100
_SOUND_BYTES = 70_000_000  # a request may have 100 MB, and as text a sound takes a third more
_OFFSET = re.compile(r"(\d+(?:\.\d+)?)s")


def _today() -> date:
    """The day by which an order is priced: here or at the null meridian, whichever is later."""
    return max(date.today(), datetime.now(UTC).date())


class _Google(AnswersAtOnce):
    _model: str

    def __init__(self, card: ToolCard, secrets: Mapping[str, str], base_url: str | None, identity: str) -> None:
        super().__init__(card, SERVICE, secrets, api=API, base_url=base_url, identity=identity)

    def _signed(self, key: str) -> dict[str, str]:
        return signed(key)

    async def _ready(self) -> None:
        await self._ask_free(f"/v1beta/models/{self._model}")

    def _refusal(self, answer: Answer) -> Refused | None:
        return refusal(answer, "order")

    def _told(self, key: str, answer: Answer, prices: tuple[Decimal, Decimal]) -> tuple[list[dict[str, Any]], int | None] | Job:
        """What the model gave, piece by piece, and what that cost. Or the job that failed."""
        said = answer.json()
        if not isinstance(said, dict) or not isinstance(said.get("status"), str):
            raise ToolBroken(f"{SERVICE} did not give a usable answer.", may_have_started=True)
        charged = _cost(said.get("usage"), prices)
        if said["status"] != "completed":
            is_blocked = any(one in json.dumps(said.get("errors")).lower() for one in BLOCKED)
            reason = str(against_rules(SERVICE, "order")) if is_blocked else f"{SERVICE} could not make this."
            return failed(key, reason, "never" if is_blocked else "later", charged)
        steps = said.get("steps")
        outputs = [one for one in steps if isinstance(one, dict)] if isinstance(steps, list) else []
        contents = [one["content"] for one in outputs if one.get("type") == "model_output" and isinstance(one.get("content"), list)]
        return [piece for content in contents for piece in content if isinstance(piece, dict)], charged


class GeminiVoice(_Google):
    _model = _VOICE_MODEL

    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        card = ToolCard(
            tool_id="gemini-voice",
            version=f"1 with {_VOICE_MODEL}",
            name="Voice from Google",
            ability="voice",
            limits=Limits(),  # more than 130 languages, which its page names in words only
            charge=Charge(kind="asked"),
            cancel="never",
            same_key_same_job=False,
            quiet_seconds=300,
            secrets=(KEY_NAME,),
            hosts=("generativelanguage.googleapis.com",),
        )
        super().__init__(card, secrets, base_url, identity)

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, VoiceOrder):
            return Plan(why_not="This tool only makes speech.")
        voice = order.voice or _USUAL_VOICE
        if voice not in _VOICES:  # any other can be made from a recording of somebody
            return Plan(why_not=f"Only the 30 ready-made voices of {SERVICE} may be used, such as Charon or Kore.")
        try:
            await self._ready()
        except Refused as refused:
            return Plan(why_not=str(refused), ask_again=refused.passing)
        option = Option(
            settings={"model": _VOICE_MODEL, "voice": voice}, price_micros=_most(order), differs=tuple(left_out(order))
        )
        return Plan(options=(option,))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        voice = option.settings.get("voice")
        if not isinstance(order, VoiceOrder) or voice not in _VOICES:
            raise ToolBroken("This plan was not made by this tool.")
        if option.price_micros is not None and option.price_micros < _most(order):
            dearer = f"{SERVICE} has become dearer since this was planned, so it has to be planned again."
            return await self._not_sent(key, out_dir, Refused(dearer, "now"))
        said: dict[str, Any] = {"type": "text", "text": _plain(order.text)}
        if order.manner:
            said["annotations"] = [{"type": "speech_metadata", "style": order.manner}]
        body = {
            "model": _VOICE_MODEL,
            "input": [{"type": "user_input", "content": [said]}],
            "response_format": {"type": "audio", "mime_type": "audio/wav", "sample_rate": 24_000},
            "generation_config": {"speech_config": [{"voice": voice}]},
            "store": False,  # nobody asks for it again
        }
        return await self._pay_once(key, option.price_micros, out_dir, _ORDERS, keep=self._keep, json=body, seconds=240)

    def _keep(self, key: str, answer: Answer, out_dir: Path) -> Job:
        told = self._told(key, answer, _prices())
        if isinstance(told, Job):
            return told
        pieces, charged = told
        sounds = [piece.get("data") for piece in pieces if piece.get("type") == "audio"]
        # The last one is the finished one, as the page says.
        return self._sound(key, sounds[-1] if sounds else None, out_dir, "audio/wav", charged=charged)


class GeminiEar(_Google):
    _model = _EAR_MODEL

    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        card = ToolCard(
            tool_id="gemini-ear",
            version=f"1 with {_EAR_MODEL}",
            name="Ear from Google",
            ability="ear",
            limits=Limits(word_times=True),
            charge=Charge(kind="asked"),
            cancel="never",
            same_key_same_job=False,
            quiet_seconds=300,
            secrets=(KEY_NAME,),
            hosts=("generativelanguage.googleapis.com",),
        )
        super().__init__(card, secrets, base_url, identity)

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, EarOrder):
            return Plan(why_not="This tool only listens to speech.")
        seconds = seconds_of(order.sound)
        if seconds is None:
            return Plan(why_not=NO_SOUND)
        if order.sound.stat().st_size > _SOUND_BYTES:
            return Plan(why_not=f"{SERVICE} takes sounds of at most {_SOUND_BYTES // 1_000_000} MB, and this one is larger.")
        try:
            await self._ready()
        except Refused as refused:
            return Plan(why_not=str(refused), ask_again=refused.passing)
        written = _TEXT_BESIDES + _TEXT_TOKENS * Decimal(seconds)
        price = math.ceil(_SOUND_TOKENS * Decimal(seconds) * _SOUND_IN + written * _TEXT_OUT)
        return Plan(options=(Option(settings={"model": _EAR_MODEL}, price_micros=price),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        if not isinstance(order, EarOrder) or option.settings.get("model") != _EAR_MODEL:
            raise ToolBroken("This plan was not made by this tool.")
        try:
            sound = base64.b64encode(order.sound.read_bytes()).decode()
        except OSError:
            return await self._not_sent(key, out_dir, Refused(NO_SOUND, "never"))
        listens = {"mode": {"type": "verbatim", "timestamp_granularities": ["word"]}}
        body = {
            "model": _EAR_MODEL,
            "input": [{"type": "audio", "data": sound, "mime_type": "audio/wav"}],
            "generation_config": {"transcription_config": listens},
            "store": False,
        }
        return await self._pay_once(key, option.price_micros, out_dir, _ORDERS, keep=self._keep, json=body, seconds=240)

    def _keep(self, key: str, answer: Answer, out_dir: Path) -> Job:
        told = self._told(key, answer, (_SOUND_IN, _TEXT_OUT))
        if isinstance(told, Job):
            return told
        pieces, charged = told
        texts = [piece for piece in pieces if piece.get("type") == "text" and isinstance(piece.get("text"), str)]
        return heard_job(key, " ".join(piece["text"] for piece in texts), word_times(_timed(texts)), charged)


def _timed(texts: list[dict[str, Any]]) -> Iterator[tuple[object, object, object]]:
    for piece in texts:
        found = piece.get("annotations")
        for one in found if isinstance(found, list) else []:
            if isinstance(one, dict) and one.get("type") == "word_info":
                yield one.get("text"), _seconds(one.get("start_offset")), _seconds(one.get("end_offset"))


def _seconds(offset: object) -> float | None:
    """The seconds in "0.400s"."""
    match = _OFFSET.fullmatch(offset) if isinstance(offset, str) else None
    return float(match[1]) if match else None


def _plain(text: str) -> str:
    """The text without anything that would be followed instead of read, such as "<laugh>"."""
    return re.sub(r"<([^<>]*)>", r"(\1)", text)


# --- Money


def _prices() -> tuple[Decimal, Decimal]:
    return _FROM_THEN if _today() >= _DEARER_FROM else _UNTIL_THEN


def _most(order: VoiceOrder) -> int:
    """The most that a line can cost, in micros, if it is spoken slowly."""
    figures = sum(one.isdigit() for one in order.text)
    seconds = _SECONDS_BESIDES + _SECONDS_A_FIGURE * figures + (len(order.text) - figures) / _LETTERS_A_SECOND
    sound = min(_MOST_TOKENS, math.ceil(seconds * _TOKENS_A_SECOND))
    # A token of text is never shorter than one byte.
    text = len(order.text.encode()) + len(order.manner.encode())
    into, out = _prices()
    return math.ceil(text * into + sound * out)


def _cost(usage: object, prices: tuple[Decimal, Decimal]) -> int | None:
    """What the tokens cost that an answer told of. None when it told of none."""
    if not isinstance(usage, dict):
        return None
    counts = [usage.get(name) for name in ("total_input_tokens", "total_output_tokens")]
    into, out = (one if isinstance(one, int) and one >= 0 else None for one in counts)
    if into is None or out is None:
        return None
    # A million tokens cost dollars, so one costs as many millionths of a dollar.
    return math.ceil(into * prices[0] + out * prices[1])
