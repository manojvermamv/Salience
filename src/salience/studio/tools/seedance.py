"""Generated video clips from Seedance, which its maker ByteDance offers through BytePlus ModelArk.

What it does is described at https://docs.byteplus.com/en/docs/ModelArk/1520757 and the pages beside it, read on
2026-12-26. Five of its rules shape this file:

- It has nothing against the same order twice. So a mark is left before an order is sent, and when its answer is lost
  nobody sends it again.
- A clip is billed by tokens, which are the pictures in it times their size. The table counts the most that a second can
  have. Only a clip that was made is paid for, and a finished job says how many tokens it took.
- Only a job that still waits can be cancelled. To delete a finished one would lose the clip, so that is never done.
- It does not take pictures that show the face of a real person. A picture of an invented one that looks real can be
  refused for that too.
- An account needs $30 in it, or a plan, before these models can be switched on.

At 1080 lines all but 2.0 give 10 bits for each colour in H.265, which some players cannot show.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from salience.studio.contracts import Cancelled, Job, PictureFile, ShotOrder, SoundFile, ToolBroken
from salience.studio.tools import filming
from salience.studio.tools.filming import (
    FilmsOnce,
    Made,
    Maker,
    Refused,
    Speech,
    Way,
    against_rules,
    as_data,
    failed,
    key_refused,
    no_credit,
    not_accepted,
    not_offered,
    seconds_from,
    too_busy,
    working,
)
from salience.studio.tools.http import IDENTITY, Answer, WebProblem

SERVICE = "BytePlus"
KEY_NAME, MODEL_NAME = "ARK_API_KEY", "SEEDANCE_MODEL"
_API = "https://ark.ap-southeast.bytepluses.com"
_TASKS = "/api/v3/contents/generations/tasks"


@dataclass(frozen=True)
class Quality(filming.Quality):
    token: Decimal  # dollars for one


@dataclass(frozen=True)
class Model(filming.Model[Quality]):
    """What one model takes, from ModelArk's API description, its tutorial and its price list."""

    hears_alone: bool = True  # whether it takes a recording without a picture beside it
    known_as: str = ""  # its name at the service, with the day of its version


READ_ON = date(2026, 12, 26)
PAGE = "https://docs.byteplus.com/en/docs/modelark/model-pricing"
# The dots of the largest shape at each number of lines, with sides rounded up to 16, as they are counted: an example on
# its own page has 246,840 tokens for 5 seconds, which is 121 pictures of 1920 by 1088.
_DOTS = {480: 992 * 432, 720: 1120 * 848, 1080: 2208 * 960}
_PICTURES_A_SECOND = Decimal("24.25")  # 24 and one more for the whole clip, which has 4 seconds or more
_SHAPES = {"9:16": "9:16", "16:9": "16:9", "1:1": "1:1", "4:5": "3:4"}


def _costs(lines: int, a_million: str) -> Quality:
    token = Decimal(a_million) / 1_000_000
    return Quality(lines, _DOTS[lines] * _PICTURES_A_SECOND / 1024 * token, token)


# All of them speak when a dialogue stands in the description, and take recordings of voices as WAV or MP3: together at
# most 30 seconds, and 15 for 2.0, which wants a picture beside them.
_LEAST_HEARD = 2  # seconds that a recording has to have
_ELEVEN = ("zh", "en", "es", "id", "ms", "th", "ar", "pt", "vi", "ja", "ko")
_SIX = ("zh", "en", "es", "id", "pt", "ja")
# Prices are those of the list. 2.6 Flash costs a fifth less until some day in January 2027, which is not counted on.
MODELS = (
    Model(
        "seedance-2.6", "Seedance 2.6", seconds_from(4, 30), (_costs(1080, "12.80"), _costs(720, "11.70")), 15_000,
        pictures=30, seed=True, speech=Speech(_ELEVEN, recordings=10), known_as="dreamina-seedance-2-6-261215",
    ),
    Model(
        "seedance-2.6-flash", "Seedance 2.6 Flash", seconds_from(4, 30),
        (_costs(1080, "4.20"), _costs(720, "4.70"), _costs(480, "5.20")), 15_000,
        pictures=10, seed=True, speech=Speech(_ELEVEN, recordings=5), known_as="dreamina-seedance-2-6-flash-261215",
    ),
    Model(
        "seedance-2.5", "Seedance 2.5", seconds_from(4, 30),
        (_costs(1080, "11.70"), _costs(720, "10.70"), _costs(480, "10.70")), 15_000,
        pictures=30, seed=True, speech=Speech(_ELEVEN, recordings=10), known_as="dreamina-seedance-2-5-260628",
    ),
    Model(
        "seedance-2.5-flash", "Seedance 2.5 Flash", seconds_from(4, 30), (_costs(720, "7.00"), _costs(480, "7.00")), 15_000,
        pictures=10, seed=True, speech=Speech(_ELEVEN, recordings=5), known_as="dreamina-seedance-2-5-flash-261115",
    ),
    Model(
        "seedance-2.0", "Seedance 2.0", seconds_from(4, 15),
        (_costs(1080, "7.70"), _costs(720, "7.00"), _costs(480, "7.00")), 15_000,
        pictures=9, seed=True, speech=Speech(_SIX, recordings=3), hears_alone=False, known_as="dreamina-seedance-2-0-260128",
    ),
    Model(
        "seedance-2.0-fast", "Seedance 2.0 Fast", seconds_from(4, 15), (_costs(720, "5.60"), _costs(480, "5.60")), 15_000,
        pictures=9, seed=True, speech=Speech(_SIX, recordings=3), hears_alone=False, known_as="dreamina-seedance-2-0-fast-260128",
    ),
    Model(
        "seedance-2.0-mini", "Seedance 2.0 Mini", seconds_from(4, 15), (_costs(720, "3.50"), _costs(480, "3.50")), 15_000,
        pictures=9, seed=True, speech=Speech(_SIX, recordings=3), hears_alone=False, known_as="dreamina-seedance-2-0-mini-260615",
    ),
)  # fmt: skip

MAKER = Maker(
    service=SERVICE,
    tool_id="seedance-video",
    named="{} at BytePlus",
    key_name=KEY_NAME,
    model_name=MODEL_NAME,
    models=MODELS,
    api=_API,
    # An example answer has a clip on ark-content-generation-ap-southeast-1.tos-ap-southeast-1.volces.com. The first part
    # is the name of a store, which it does not promise to keep.
    file_hosts=("*.tos-ap-southeast-1.volces.com",),
    cancel="before_it_runs",
    keeps_files_hours=24,
    number=re.compile(r"[0-9A-Za-z_-]{1,128}"),
    picture_kinds=("image/jpeg", "image/png", "image/webp"),
    picture_bytes=29_000_000,  # it takes less than 30 MB
    bytes_in_all=42_000_000,  # a request may have 64 MB, all becomes a third larger in it, and a recording has up to 6
    image="Image {}",
)


class SeedanceVideo(FilmsOnce[Model]):
    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        super().__init__(MAKER, secrets, base_url=base_url, identity=identity)

    async def _ready(self) -> None:
        await self._ask_api("GET", _TASKS, params={"page_num": "1", "page_size": "1"})

    def _shape(self, order: ShotOrder, quality: Quality) -> str:
        return _SHAPES[order.aspect]

    def _recording(self, order: ShotOrder, way: Way) -> SoundFile | None:
        is_taken = order.seconds >= _LEAST_HEARD and (self._model.hears_alone or way == "characters")
        return super()._recording(order, way) if is_taken else None

    def _fields(self, order: ShotOrder, way: Way, words: str, seconds: int, quality: Quality) -> dict[str, Any]:
        wanted: dict[str, Any] = {
            "model": self._model.known_as, "resolution": f"{quality.lines}p", "duration": seconds,
            "ratio": "adaptive" if way == "picture" else _SHAPES[order.aspect],
            "generate_audio": bool(order.speech),  # for the rest the studio lays its own sound
            "watermark": False,
        }  # fmt: skip
        if order.seed is not None:
            wanted["seed"] = order.seed
        return {"words": words, "wanted": wanted}

    def _request(
        self, settings: Mapping[str, Any], way: Way, pictures: list[PictureFile], recording: SoundFile | None, key: str
    ) -> tuple[str, dict[str, Any]]:
        fields = settings["fields"]
        roles = ("first_frame", "last_frame") if way == "picture" else ("reference_image",) * len(pictures)
        shown = [
            {"type": "image_url", "image_url": {"url": as_data(one)}, "role": role}
            for one, role in zip(pictures, roles, strict=False)
        ]
        if recording is not None:
            shown.append({"type": "audio_url", "audio_url": {"url": as_data(recording)}, "role": "reference_audio"})
        return _TASKS, {**fields["wanted"], "content": [{"type": "text", "text": fields["words"]}, *shown]}

    def _number_in(self, said: dict[str, Any]) -> object:
        return said.get("id")

    async def _standing(self, number: str) -> Job | Made | None:
        task = await self._told(f"{_TASKS}/{number}")
        if task is None:
            return None
        status = task.get("status")
        if status in ("queued", "running"):
            return working(number)
        if status == "cancelled":
            return Job(job_id=number, state="cancelled", charged_micros=0)
        if status == "expired":
            return failed(number, f"{SERVICE} did not get to this clip in time.", "later", 0)
        if status == "failed":
            refused = _why(_code(task))
            return failed(number, str(refused), refused.again, 0)
        if status != "succeeded":
            raise self._unusable()
        content, charged = task.get("content"), _cost(task)
        url = content.get("video_url") if isinstance(content, dict) else None
        return Made(url, charged) if isinstance(url, str) else self._no_file(number, charged)

    async def _stop(self, number: str) -> Cancelled:
        path = f"{_TASKS}/{number}"
        task = await self._told(path)
        if task is not None and task.get("status") == "queued":
            try:
                await self._web.ask("DELETE", self._api + path, headers=self._key, seconds=30)
            except WebProblem as problem:
                raise ToolBroken(str(problem), may_have_started=True) from None
            # It may have begun to run in the meantime, so only its own state says what became of it.
            task = await self._told(path)
            if task is None or task.get("status") == "queued":
                raise ToolBroken(f"It is not known whether {SERVICE} stopped this clip.", may_have_started=True)
            if task.get("status") == "cancelled":
                return Cancelled(result="cancelled")
        if task is None:
            raise self._not_known()
        return Cancelled(result="still_running" if task.get("status") == "running" else "too_late")

    def _refusal(self, answer: Answer) -> Refused | None:
        """By the codes of https://docs.byteplus.com/en/docs/modelark/error-codes"""
        said = answer.json()
        code = _code(said) if isinstance(said, dict) else ""
        if answer.status == 401:
            return key_refused(SERVICE)
        if answer.status == 429:
            return too_busy(SERVICE, answer)
        if answer.status == 403 and "Overdue" in code:
            return no_credit(SERVICE)
        if answer.status in (403, 404) and "NotOpen" in code:
            return Refused(f"This model has to be switched on in the {SERVICE} account first.", "never")
        if answer.status in (403, 404):
            return not_offered(SERVICE)
        if answer.status == 400 and "Sensitive" in code:
            return _why(code)
        return not_accepted(SERVICE) if answer.status in (400, 413) else None


# --- What an answer means


def _code(said: Mapping[str, Any]) -> str:
    error = said.get("error")
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) else ""


def _why(code: str) -> Refused:
    """What a failed task says of itself, and whether to try again."""
    if code == "InputImageSensitiveContentDetected.PrivacyInformation":
        return Refused(f"{SERVICE} takes one of the given pictures for that of a real person, and does not use those.", "never")
    if "Sensitive" in code:
        return against_rules(SERVICE)
    if code.startswith("InvalidParameter"):
        return Refused(f"{SERVICE} could not make this clip from this order.", "never")
    return Refused(f"{SERVICE} could not make this clip.", "later")


def _cost(task: Mapping[str, Any]) -> int | None:
    """By the tokens that it took, and the price of the model that it names, which may not be the one chosen now."""
    usage = task.get("usage")
    tokens = usage.get("completion_tokens") if isinstance(usage, dict) else None
    qualities = next((model.qualities for model in MODELS if model.known_as == task.get("model")), ())
    made = next((one for one in qualities if f"{one.lines}p" == task.get("resolution")), None)
    return math.ceil(tokens * made.token * 1_000_000) if isinstance(tokens, int) and tokens >= 0 and made else None
