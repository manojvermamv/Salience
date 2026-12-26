"""Generated video clips from Google's Gemini Omni Flash, through the Gemini API.

It stands where Veo was meant to stand. Google switched Veo off in the Gemini API on 2026-10-22 and names this model as the
one to take instead. Veo is left on Google Cloud only, where a key of the Gemini API is not enough.

What it does is described at https://aistudio.google.com/docs/omni, read on 2026-12-26 with the pages on background
execution, API errors, billing, prices and the reference of the Interactions API. Four of its rules shape this file:

- It has nothing against the same order twice. So a mark is left before an order is sent, and when its answer is lost
  nobody sends it again.
- A clip is billed by tokens: a fixed number for each second of video, and a little for what is read and thought. Google
  gives no most for the thinking, so the price has seven cents for all of that. What a clip did cost is counted from the
  tokens that the job tells.
- One that runs can be told to stop, but nothing is said about its cost then. So no money back is promised.
- It cannot be told to make no sound.

Not certain: the page on background execution says "models such as" and does not name this one. If Google refuses it, that
is a clear no, and nothing is made or paid.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import re
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from salience.studio.contracts import Cancelled, Job, PictureFile, ShotOrder, SoundFile, ToolBroken
from salience.studio.tools.filming import (
    FilmsOnce,
    Made,
    Maker,
    Model,
    Quality,
    Refused,
    Speech,
    Way,
    against_rules,
    as_text,
    failed,
    key_refused,
    no_credit,
    not_accepted,
    not_offered,
    seconds_from,
    too_busy,
    working,
)
from salience.studio.tools.http import IDENTITY, Answer, WebProblem, kind_of

SERVICE = "Google"
KEY_NAME, MODEL_NAME = "GEMINI_API_KEY", "OMNI_MODEL"
_API = "https://generativelanguage.googleapis.com"
_REVISION = "2026-05-20"
# A finished clip comes inside the answer, written as text. This is far more than 15 seconds of it take.
_ANSWER_BYTES = 300_000_000

READ_ON = date(2026, 12, 26)
PAGE = "https://aistudio.google.com/docs/pricing#gemini-omni-1.2-flash"
# Dollars for one token.
_VIDEO, _THOUGHT, _READ = Decimal("0.000012"), Decimal("0.000009"), Decimal("0.0000015")
_BESIDES = Decimal("0.07")  # for the description, six pictures and about 4000 tokens of thinking
_BLOCKED = ("safety", "prohibited", "recitation", "blocklist", "content_blocked", "spii")
_USED_UP = ("resource_exhausted", "quota", "rate_limit", "too_many_requests")
_FRAMED_SECONDS, _CHARACTERS, _PICTURES_OF_ONE = 10, 2, 3


def _made(lines: int, tokens: int) -> Quality:
    return Quality(lines, tokens * _VIDEO)


MODELS = (
    Model(
        "gemini-omni-1.2-flash", "Gemini Omni 1.2 Flash", seconds_from(3, 15),
        (_made(1080, 8688), _made(720, 5792), _made(360, 1931)), 20_000,
        pictures=6, mutes=False,
        # It makes speech, also from the words of a dialogue. English is what Google vouches for, and others may work. It
        # takes no recordings.
        speech=Speech(languages=("en",)), besides=_BESIDES,
    ),
)  # fmt: skip
_SHAPES = {"9:16": "9:16", "16:9": "16:9", "1:1": "16:9", "4:5": "9:16"}
_TASKS: Mapping[Way, str] = {"text": "text_to_video", "picture": "image_to_video", "characters": "reference_to_video"}

MAKER = Maker(
    service=SERVICE,
    tool_id="omni-video",
    named="{} at Google",
    key_name=KEY_NAME,
    model_name=MODEL_NAME,
    models=MODELS,
    api=_API,
    file_hosts=(),
    cancel="any_time",
    keeps_files_hours=7 * 24,  # 55 days, unless the owner of the account chose less, and 7 is the least
    number=re.compile(r"[0-9A-Za-z_.-]{1,512}"),
    picture_kinds=("image/jpeg", "image/png", "image/webp"),
    picture_bytes=10_000_000,  # so that six of them stay below the 100 MB that one request may have
    follows_picture=False,
)


class OmniVideo(FilmsOnce[Model[Quality]]):
    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        super().__init__(MAKER, secrets, base_url=base_url, identity=identity)

    def _signed(self, key: str) -> dict[str, str]:
        return {"x-goog-api-key": key, "Api-Revision": _REVISION}

    async def _ready(self) -> None:
        await self._ask_api("GET", f"/v1beta/models/{self._model.name}")

    def _beyond(self, order: ShotOrder) -> str | None:
        label = self._model.label
        if order.last_frame is not None and order.first_frame is not None and order.seconds > _FRAMED_SECONDS:
            return f"From one given picture to another, {label} makes at most {_FRAMED_SECONDS} seconds."
        if order.first_frame is None:
            shown = [len(one.pictures) for one in order.characters if one.pictures]
            if len(shown) > _CHARACTERS:
                return f"{label} keeps the looks of at most {_CHARACTERS} characters."
            if max(shown, default=0) > _PICTURES_OF_ONE:
                return f"{label} takes at most {_PICTURES_OF_ONE} pictures of each character."
        return super()._beyond(order)

    def _shape(self, order: ShotOrder, quality: Quality) -> str:
        return _SHAPES[order.aspect]

    def _said(self, order: ShotOrder, way: Way) -> str:
        # Left to itself it cuts between several shots.
        return f"In a single continuous shot, with no scene cuts. {super()._said(order, way)}"

    def _fields(self, order: ShotOrder, way: Way, words: str, seconds: int, quality: Quality) -> dict[str, Any]:
        wanted = {
            "type": "video", "aspect_ratio": _SHAPES[order.aspect], "duration": f"{seconds}s",
            "resolution": f"{quality.lines}p", "delivery": "uri",
        }  # fmt: skip
        return {"model": self._model.name, "words": words, "response_format": wanted}

    def _request(
        self, settings: Mapping[str, Any], way: Way, pictures: list[PictureFile], recording: SoundFile | None, key: str
    ) -> tuple[str, dict[str, Any]]:
        fields = settings["fields"]
        shown = [{"type": "image", "data": as_text(one), "mime_type": kind_of(one.path)} for one in pictures]
        return "/v1beta/interactions", {
            "model": fields["model"],
            "input": [*shown, {"type": "text", "text": fields["words"]}],
            "response_format": fields["response_format"],
            "generation_config": {"video_config": {"task": _TASKS[way]}},
            "background": True,  # so that it goes on when nobody waits, and only its number has to arrive
            "store": True,
        }

    def _number_in(self, said: dict[str, Any]) -> object:
        return said.get("id")

    async def _standing(self, number: str) -> Job | Made | None:
        said = await self._told(f"/v1beta/interactions/{number}", limit=_ANSWER_BYTES, seconds=300)
        if said is None:
            return None
        status, charged = said.get("status"), _cost(said.get("usage"))
        if status == "in_progress":
            return working(number)
        if status == "cancelled":
            return Job(job_id=number, state="cancelled", charged_micros=charged)
        if status == "completed":
            made = _clip_in(said.get("steps"))
            made = await self._behind(made) if isinstance(made, str) else made
            return Made(made, charged) if made is not None else self._no_file(number, charged)
        if not isinstance(status, str):
            raise self._unusable()
        why = json.dumps(said.get("errors")).lower()
        if any(one in why for one in _BLOCKED):
            return failed(number, str(against_rules(SERVICE)), "never", charged)
        if any(one in why for one in _USED_UP):
            reason = f"{SERVICE} is busy, or what this account may ask for in a day is used up."
            return failed(number, reason, "later", charged)
        return failed(number, f"{SERVICE} could not make this clip.", "later", charged)

    async def _behind(self, address: str) -> bytes | str:
        """The clip behind an address of the service's own, which wants the key. Any other address is given back."""
        if not address.startswith(f"{self._api}/v1beta/files/"):
            return address
        try:
            answer = await self._web.ask("GET", address, headers=self._key, limit=_ANSWER_BYTES, seconds=300)
        except WebProblem as problem:
            raise ToolBroken(str(problem), may_have_started=True) from None
        if answer.status == 200:
            return answer.body
        if answer.status in (301, 302, 303, 307, 308) and answer.headers.get("Location"):
            return answer.headers["Location"]
        raise self._unusable()

    async def _stop(self, number: str) -> Cancelled:
        standing = await self._standing(number)
        if standing is None:
            raise self._not_known()
        if isinstance(standing, Made) or standing.state != "working":
            return Cancelled(result="too_late")
        try:
            address = f"{self._api}/v1beta/interactions/{number}/cancel"
            answer = await self._web.ask("POST", address, headers=self._key, seconds=30)
        except WebProblem as problem:
            raise ToolBroken(str(problem), may_have_started=True) from None
        if answer.status != 200:
            raise ToolBroken(f"It is not known whether {SERVICE} stopped this clip.", may_have_started=True)
        return Cancelled(result="asked")

    def _refusal(self, answer: Answer) -> Refused | None:
        """By the codes of https://aistudio.google.com/docs/api-errors"""
        said = json.dumps(answer.json()).lower()
        if answer.status in (401, 403) or (answer.status == 400 and "api key not valid" in said):
            return key_refused(SERVICE)
        if answer.status == 402:
            return no_credit(SERVICE)
        if answer.status == 404:
            return not_offered(SERVICE)
        if answer.status == 429:
            return too_busy(SERVICE, answer)
        if answer.status == 400 and "failed_precondition" in said:
            return Refused(f"{SERVICE} wants billing to be switched on for the project of this key.", "never")
        if answer.status == 400 and any(one in said for one in _BLOCKED):
            return against_rules(SERVICE)
        return not_accepted(SERVICE) if answer.status in (400, 413, 416) else None


def _clip_in(steps: object) -> bytes | str | None:
    """The clip in the steps of a finished job, or its address."""
    outputs = [one for one in steps if isinstance(one, dict)] if isinstance(steps, list) else []
    for step in outputs:
        content = step.get("content") if step.get("type") == "model_output" else None
        for made in content if isinstance(content, list) else []:
            if not isinstance(made, dict) or made.get("type") != "video":
                continue
            if isinstance(made.get("data"), str):
                try:
                    return base64.b64decode(made["data"], validate=True)
                except binascii.Error:
                    return None
            if isinstance(made.get("uri"), str):
                return str(made["uri"])
    return None


def _cost(usage: object) -> int | None:
    """What the tokens cost that a job told of. None when it told of none."""
    if not isinstance(usage, dict) or not isinstance(usage.get("total_output_tokens"), int):
        return None

    def tokens(name: str) -> int:
        said = usage.get(name)
        return said if isinstance(said, int) and said >= 0 else 0

    # All that comes out counts as video, which is the dearest of it.
    paid = tokens("total_output_tokens") * _VIDEO + tokens("total_thought_tokens") * _THOUGHT
    return math.ceil((paid + tokens("total_input_tokens") * _READ) * 1_000_000)
