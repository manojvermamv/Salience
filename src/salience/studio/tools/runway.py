"""Generated video clips from Runway: one key, and the models of many makers behind it.

What it does is described at https://docs.dev.runwayml.com. Three of its rules shape this file:

- It has nothing against the same order twice. So a mark is left before an order is sent, and when its answer is lost
  nobody sends it again: only the account itself can tell what became of it.
- To delete a task that runs gives no money back, and to delete a finished one loses the clip. So only one that still
  waits is told to stop.
- It says what a clip will cost only by its price list, which stands here with the day on which it was read. What a
  finished one did cost it says itself.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from salience.studio.contracts import Cancelled, Job, PictureFile, ShotOrder, SoundFile, ToolBroken
from salience.studio.tools import filming
from salience.studio.tools.filming import (
    FilmsOnce,
    Made,
    Maker,
    Refused,
    Speech,
    Way,
    as_data,
    cut_to,
    failed,
    key_refused,
    no_credit,
    not_accepted,
    not_offered,
    seconds_from,
    shape_of,
    too_busy,
    working,
)
from salience.studio.tools.http import IDENTITY, Answer, WebProblem, kind_of

SERVICE = "Runway"
KEY_NAME, MODEL_NAME = "RUNWAYML_API_SECRET", "RUNWAY_MODEL"
_API = "https://api.dev.runwayml.com"
_VERSION = "2024-11-06"
_MICROS_A_CREDIT = 10_000  # a credit is a cent


@dataclass(frozen=True)
class Quality(filming.Quality):
    sizes: Mapping[str, str]  # by the shape asked for, the closest that it makes
    framed: str  # what is asked for when the shape is that of a given picture

    @property
    def credits(self) -> Decimal:
        """For a second without sound."""
        return self.dollars * 100


@dataclass(frozen=True)
class Model(filming.Model[Quality]):
    """What one model takes, from Runway's API description and its price list."""

    least: int = 0  # credits that a clip costs, however short


_PORTRAIT = (
    "Photograph of one invented person who does not exist, an adult, from the chest up, facing the camera with a calm "
    "face, plain light grey background, soft even light, natural skin, nothing else in the picture. The person is"
)
_PORTRAIT_MODEL, _PORTRAIT_WORDS = "gen4_image", 1000
PORTRAIT_MICROS = 80_000
# These take one recording of all that is said. The others that speak go by the words alone.
_FROM_SOUND, _FROM_WORDS = Speech(recordings=1), Speech()
READ_ON = date(2026, 12, 26)
PAGE = "https://docs.dev.runwayml.com/guides/pricing/"
_UPRIGHT = {"9:16": "1080:1920", "16:9": "1920:1080", "1:1": "1440:1440", "4:5": "1248:1664"}
_SMALLER = {"9:16": "720:1280", "16:9": "1280:720", "1:1": "960:960", "4:5": "834:1112"}
_DRAFT = {"9:16": "480:854", "16:9": "854:480", "1:1": "640:640", "4:5": "560:752"}


def _made(lines: int, credits: str, sizes: Mapping[str, str], framed: str = "") -> Quality:
    return Quality(lines, Decimal(credits) / 100, sizes, framed or f"auto_{lines}p")


MODELS = (
    Model(
        "kling_4_5", "Kling 4.5", seconds_from(3, 45),
        (_made(1080, "24.6", _UPRIGHT), _made(480, "6.6", _DRAFT)), 52_000, mutes=False, least=20,
        speech=_FROM_WORDS,
    ),
    Model(
        "kling_4", "Kling 4.0", seconds_from(3, 30),
        (
            _made(1080, "23.5", {**_UPRIGHT, "4:5": "1080:1920"}),
            _made(720, "15.7", {"9:16": "720:1280", "16:9": "1280:720", "1:1": "940:940", "4:5": "720:1280"}),
        ),
        26_000, pictures=10, mutes=False,
    ),
    Model(
        "seedance2_5", "Seedance 2.5", seconds_from(4, 30),
        (
            _made(1080, "68", _UPRIGHT, "1080:1920"),
            _made(720, "30", _SMALLER, "720:1280"),
            _made(480, "20", _DRAFT, "480:854"),
        ),
        15_000, pictures=30, seed=True, least=80, speech=_FROM_SOUND,
    ),
    Model(
        "happywan", "HappyWan", seconds_from(2, 45),
        (_made(1080, "20", _UPRIGHT), _made(720, "10", _SMALLER), _made(480, "5", _DRAFT)), 25_000, pictures=50,
        speech=_FROM_SOUND,
    ),
    Model(
        "happywan_prime", "HappyWan Prime", seconds_from(2, 45),
        (_made(1080, "28", _UPRIGHT), _made(720, "14", _SMALLER), _made(480, "6.8", _DRAFT)), 25_000, pictures=50,
        speech=_FROM_SOUND,
    ),
    Model(
        "wan3", "WAN 3.0", seconds_from(2, 30),
        (
            _made(1080, "20", {**_UPRIGHT, "4:5": "1248:1648"}),
            _made(720, "10", {**_SMALLER, "4:5": "832:1104"}),
        ),
        20_000, pictures=10, speech=_FROM_SOUND,
    ),
    Model(
        "veo3.1", "Veo 3.1", (4, 6, 8),
        (_made(1080, "20", {"9:16": "1080:1920", "16:9": "1920:1080", "1:1": "1920:1080", "4:5": "1080:1920"}, "1080:1920"),),
        1000, seed=True, speech=Speech(dearer=Decimal(2)),
    ),
    Model(
        "veo3.1_fast", "Veo 3.1 Fast", (4, 6, 8),
        (_made(1080, "10", {"9:16": "1080:1920", "16:9": "1920:1080", "1:1": "1920:1080", "4:5": "1080:1920"}, "1080:1920"),),
        1000, seed=True, speech=Speech(dearer=Decimal("1.5")),
    ),
)  # fmt: skip


MAKER = Maker(
    service=SERVICE,
    tool_id="runway-video",
    named="{} at Runway",
    key_name=KEY_NAME,
    model_name=MODEL_NAME,
    models=MODELS,
    api=_API,
    # Finished clips lie behind addresses of this kind, by its page about outputs, each with a permission of its own in it.
    file_hosts=("*.cloudfront.net",),
    cancel="before_it_runs",
    keeps_files_hours=24,
    number=re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"),
    picture_kinds=("image/jpeg", "image/png", "image/webp"),
    # It takes files of up to 5 MB inside an order, counted after they were written as text, which makes them a third larger.
    picture_bytes=3_700_000,
)


class RunwayVideo(FilmsOnce[Model]):
    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        super().__init__(MAKER, secrets, base_url=base_url, identity=identity)
        self._stopped: set[str] = set()  # what this program told to stop, since Runway forgets those

    def _signed(self, key: str) -> dict[str, str]:
        return super()._signed(key) | {"X-Runway-Version": _VERSION}

    async def _ready(self) -> int:
        said = (await self._ask_api("GET", "/v1/organization")).json()
        left = said.get("creditBalance") if isinstance(said, dict) else None
        if not isinstance(left, int):
            raise Refused(f"{SERVICE} did not give a usable answer.", "later", passing=True)
        return left * _MICROS_A_CREDIT

    def _shape(self, order: ShotOrder, quality: Quality) -> str:
        return shape_of(*(int(side) for side in quality.sizes[order.aspect].split(":")))

    def _fields(self, order: ShotOrder, way: Way, words: str, seconds: int, quality: Quality) -> dict[str, Any]:
        size = quality.sizes[order.aspect] if way != "picture" else quality.framed
        fields: dict[str, Any] = {"model": self._model.name, "promptText": words, "duration": seconds, "ratio": size}
        if self._model.mutes:
            fields["audio"] = bool(order.speech)  # for the rest the studio lays its own sound
        if self._model.seed and order.seed is not None:
            fields["seed"] = order.seed
        return fields

    def _price(self, quality: Quality, seconds: int, times: Decimal) -> int:
        return max(self._model.least, math.ceil(quality.credits * times * seconds)) * _MICROS_A_CREDIT

    def _request(
        self, settings: Mapping[str, Any], way: Way, pictures: list[PictureFile], recording: SoundFile | None, key: str
    ) -> tuple[str, dict[str, Any]]:
        path = "/v1/image_to_video" if way == "picture" else "/v1/text_to_video"
        heard = {"referenceAudio": [{"type": "audio", "uri": as_data(recording)}]} if recording is not None else {}
        return path, {**settings["fields"], **_with_pictures(way == "picture", [as_data(one) for one in pictures]), **heard}

    def _number_in(self, said: dict[str, Any]) -> object:
        return said.get("id")

    async def _standing(self, number: str) -> Job | Made | None:
        task = await self._told(f"/v1/tasks/{number}")
        if task is None:
            return Job(job_id=number, state="cancelled") if number in self._stopped else None
        status, charged = task.get("status"), _cost(task)
        if status in ("PENDING", "THROTTLED", "RUNNING"):
            return working(number)
        if status == "CANCELLED":
            return Job(job_id=number, state="cancelled", charged_micros=charged)
        if status == "FAILED":
            return failed(number, *_why(task.get("failureCode")), charged)
        if status != "SUCCEEDED":
            raise self._unusable()
        made = task.get("output")
        url = made[0] if isinstance(made, list) and made else None
        return Made(url, charged) if isinstance(url, str) else self._no_file(number, charged)

    async def _stop(self, number: str) -> Cancelled:
        task = await self._told(f"/v1/tasks/{number}")
        if task is None or task.get("status") in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return Cancelled(result="too_late")
        if task.get("status") == "RUNNING":
            return Cancelled(result="still_running")  # it would cost the same, so its clip is rather waited for
        try:
            answer = await self._web.ask("DELETE", f"{self._api}/v1/tasks/{number}", headers=self._key, seconds=30)
        except WebProblem as problem:
            raise ToolBroken(str(problem), may_have_started=True) from None
        if answer.status not in (200, 202, 204, 404):
            raise ToolBroken(f"It is not known whether {SERVICE} stopped this clip.", may_have_started=True)
        self._stopped.add(number)
        return Cancelled(result="asked")

    async def portrait(self, looks: str, to: Path, *, pause: float = 3.0, rounds: int = 100) -> int:
        """One picture of an invented person, to go with every shot that they are in. Gives what it cost, in micros. Raises
        ToolBroken with a sentence, which says when it may have been paid for all the same."""
        words = cut_to(f"{_PORTRAIT} {looks.strip()}", _PORTRAIT_WORDS)
        body = {"model": _PORTRAIT_MODEL, "promptText": words, "ratio": "1080:1440"}
        try:
            accepted = (await self._ask_api("POST", "/v1/text_to_image", body, starts=True)).json()
        except Refused as refused:
            raise ToolBroken(str(refused)) from None
        number = accepted.get("id") if isinstance(accepted, dict) else None
        if not isinstance(number, str) or not MAKER.number.fullmatch(number):
            raise self._unusable()
        for _ in range(rounds):
            task = await self._told(f"/v1/tasks/{number}") or {}
            status, made = task.get("status"), task.get("output")
            if status == "SUCCEEDED" and isinstance(made, list) and made and isinstance(made[0], str):
                await self._web.fetch(made[0], to, limit=50_000_000)
                if kind_of(to) not in MAKER.picture_kinds:
                    to.unlink()
                    raise ToolBroken(f"What {SERVICE} sent is not a picture.", may_have_started=True)
                return _cost(task) or PORTRAIT_MICROS
            if status in ("FAILED", "CANCELLED"):
                raise ToolBroken(_why(task.get("failureCode"))[0].replace("clip", "picture"))
            await asyncio.sleep(pause)
        raise ToolBroken(f"{SERVICE} has not finished the picture. Look into the account there.", may_have_started=True)

    def _refusal(self, answer: Answer) -> Refused | None:
        if answer.status in (401, 403):
            return key_refused(SERVICE)
        if answer.status == 429:
            return too_busy(SERVICE, answer)
        if answer.status in (404, 405):
            return not_offered(SERVICE)
        if answer.status in (400, 402, 422):
            return no_credit(SERVICE) if "credit" in json.dumps(answer.json()).lower() else not_accepted(SERVICE)
        return None


# --- What an answer means


def _why(code: object) -> tuple[str, Literal["now", "later", "never"]]:
    """What a failed task says of itself, and whether to try again: https://docs.dev.runwayml.com/errors/task-failures"""
    code = code if isinstance(code, str) else ""
    if "SAFETY" in code:
        return f"{SERVICE}'s own rules did not allow this clip.", "never"
    if code.startswith("ASSET"):
        return f"{SERVICE} could not use one of the given files.", "never"
    if code.startswith("THIRD_PARTY"):
        return f"The maker of this model does not answer {SERVICE} at the moment.", "later"
    return f"{SERVICE} could not make this clip.", "now" if code.startswith("INTERNAL.BAD_OUTPUT") else "later"


def _cost(task: Mapping[str, Any]) -> int | None:
    cost = task.get("cost")
    credits = cost.get("credits") if isinstance(cost, dict) else None
    return math.ceil(credits * _MICROS_A_CREDIT) if isinstance(credits, int | float) and credits >= 0 else None


def _with_pictures(is_framed: bool, pictures: list[str]) -> dict[str, Any]:
    if is_framed:
        return {"promptImage": [{"uri": uri, "position": at} for uri, at in zip(pictures, ("first", "last"), strict=False)]}
    return {"references": [{"uri": uri} for uri in pictures]} if pictures else {}
