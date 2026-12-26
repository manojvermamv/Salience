"""Generated video clips from Kling itself, through its developer API.

What it does is described at https://kling.ai/document-api, read on 2026-12-26. Four of its rules shape this file:

- Each order carries a name of ours that has to be unique in the account, and a job can be asked for by it. So an order
  whose answer was lost can be found again. What happens to a second order with the same name is not described, so none
  is sent.
- A job cannot be cancelled. There is nothing for it in the API.
- What a clip will cost is known by the price list, which stands here with the day on which it was read. A finished job
  says what was taken from the account's money. Of a prepaid pack it gives units and no dollars. It is not said
  anywhere that a failed clip is free, so nothing is claimed here either.
- Since 2026-06-17 a single API key is enough. The older pair of keys, with a token signed from it, works only
  for the older addresses, which are not used here.

Not certain: Kling does not name the servers on which finished clips lie. Its own pages have their videos on hosts under
klingai.com, so these are allowed, and any other is refused and written to the log. The clip stays there for 30 days.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from salience.studio.contracts import Cancelled, Job, PictureFile, ShotOrder, SoundFile
from salience.studio.tools import filming
from salience.studio.tools.filming import (
    FilmsOnce,
    Made,
    Maker,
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
from salience.studio.tools.http import IDENTITY, Answer

SERVICE = "Kling"
KEY_NAME, MODEL_NAME = "KLING_API_KEY", "KLING_MODEL"
_API = "https://api-singapore.klingai.com"


@dataclass(frozen=True)
class Model(filming.Model[Quality]):
    """What one model takes, from its own pages. The shapes are by the one asked for."""

    paths: Mapping[Way, str] = filming.NOTHING
    shapes: Mapping[str, str] = filming.NOTHING


READ_ON = date(2026, 12, 26)
PAGE = "https://kling.ai/document-api/pricing/base/video"
# The price list counts in units and rounds the dollars beside them. From 4.0 on a unit is told as $0.157, though the
# other amounts in the list come out of a little less, so what is counted here is never too low.
_UNIT, _OLDER_UNIT = Decimal("0.157"), Decimal("0.14")
_MANY = {"9:16": "9:16", "16:9": "16:9", "1:1": "1:1", "4:5": "3:4"}
_THREE = {"9:16": "9:16", "16:9": "16:9", "1:1": "1:1", "4:5": "1:1"}
_WORDS, _FRAMES, _OMNI = "/text-to-video/", "/image-to-video/", "/omni-video/"
# By the user guide of 4.0 and 4.0 Flash, which also names dialects and accents.
_SPOKEN = Speech(languages=("zh", "en", "ja", "ko", "es", "pt", "de", "fr", "hi"))


# 3.0 costs half as much again with sound, by its price list, and with pictures of characters a little less than that.
_AT_ITS_DEAREST = Speech(dearer=Decimal("1.5"))


def _costs(lines: int, units: str, unit: Decimal = _UNIT) -> Quality:
    return Quality(lines, Decimal(units) * unit)


# All of them make sound of their own, speech too. None takes a recording with an order. The nearest to it is a voice that
# is made beforehand from 5 to 30 seconds of somebody's speech, of which 4.0 takes three.
# How many letters a description may have depends on the script for the newer ones, so the smaller number stands here.
MODELS = (
    Model(
        "kling-4.0", "Kling 4.0", seconds_from(3, 30), (_costs(1080, "1.5"), _costs(720, "1.0")), 11_000,
        pictures=10, mutes=False, speech=_SPOKEN, shapes=_MANY,
        paths={"text": _WORDS + "kling-4.0", "picture": _FRAMES + "kling-4.0", "characters": _OMNI + "kling-4.0"},
    ),
    # It takes pictures of characters too, but by its own page these may be seen for a moment at the beginning of the clip.
    Model(
        "kling-4.5-preview", "Kling 4.5 Preview", seconds_from(3, 45), (_costs(1080, "1.57"), _costs(480, "0.42")), 22_000,
        mutes=False, speech=Speech(), shapes=_MANY,
        paths={"text": _WORDS + "kling-4.5-preview", "picture": _FRAMES + "kling-4.5-preview"},
    ),
    Model(
        "kling-4.0-flash", "Kling 4.0 Flash", seconds_from(3, 20), (_costs(720, "0.6"),), 11_000,
        pictures=10, last_frame=False, mutes=False, speech=_SPOKEN, shapes=_MANY,
        paths={
            "text": _WORDS + "kling-4.0-flash",
            "picture": _FRAMES + "kling-4.0-flash",
            "characters": _OMNI + "kling-4.0-flash",
        },
    ),
    # With pictures of characters it is its sister 3.0 Omni, at the same price.
    Model(
        "kling-3.0", "Kling 3.0", seconds_from(3, 15),
        (_costs(1080, "0.8", _OLDER_UNIT), _costs(720, "0.6", _OLDER_UNIT)), 3072,
        pictures=7, speech=_AT_ITS_DEAREST, shapes=_THREE,
        paths={"text": _WORDS + "kling-3.0", "picture": _FRAMES + "kling-3.0", "characters": _OMNI + "kling-3.0-omni"},
    ),
    Model(
        "kling-3.0-turbo", "Kling 3.0 Turbo", seconds_from(3, 15),
        (_costs(1080, "1.0", _OLDER_UNIT), _costs(720, "0.8", _OLDER_UNIT)), 2500,
        last_frame=False, mutes=False, speech=Speech(), shapes=_THREE,
        paths={"text": _WORDS + "kling-3.0-turbo", "picture": _FRAMES + "kling-3.0-turbo"},
    ),
)  # fmt: skip

MAKER = Maker(
    service=SERVICE,
    tool_id="kling-video",
    named="{}",
    key_name=KEY_NAME,
    model_name=MODEL_NAME,
    models=MODELS,
    api=_API,
    file_hosts=("*.klingai.com",),
    cancel="never",
    keeps_files_hours=30 * 24,
    number=re.compile(r"[0-9A-Za-z_-]{1,64}"),
    picture_kinds=("image/jpeg", "image/png"),
    picture_bytes=30_000_000,
    image="@image_{}",
)


class KlingVideo(FilmsOnce[Model]):
    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        super().__init__(MAKER, secrets, base_url=base_url, identity=identity)

    async def _ready(self) -> None:
        # The list of past jobs is free. What is left in the account is told twelve hours late, so nobody asks for it.
        await self._ask_api("POST", "/tasks", {"limit": 1})

    def _shape(self, order: ShotOrder, quality: Quality) -> str:
        return self._model.shapes[order.aspect]

    def _fields(self, order: ShotOrder, way: Way, words: str, seconds: int, quality: Quality) -> dict[str, Any]:
        settings: dict[str, Any] = {"resolution": f"{quality.lines}p", "duration": seconds}
        if way != "picture":
            settings["aspect_ratio"] = self._model.shapes[order.aspect]
        if self._model.mutes:  # those that can be silent can also be told not to cut to another shot
            settings |= {"audio": "native" if order.speech else "off", "multi_shot": False}
        return {"path": self._model.paths[way], "words": words, "settings": settings}

    def _request(
        self, settings: Mapping[str, Any], way: Way, pictures: list[PictureFile], recording: SoundFile | None, key: str
    ) -> tuple[str, dict[str, Any]]:
        fields = settings["fields"]
        body = {"settings": fields["settings"], "options": {"external_task_id": _own_name(key)}}
        if way == "text":
            return fields["path"], {"prompt": fields["words"], **body}
        contents = [{"type": "prompt", "text": fields["words"]}, *_shown(way, [as_text(one) for one in pictures])]
        return fields["path"], {"contents": contents, **body}

    def _number_in(self, said: dict[str, Any]) -> object:
        data = said.get("data")
        return data.get("id") if said.get("code") == 0 and isinstance(data, dict) else None

    async def _find(self, key: str) -> str | None:
        task = await self._task(external_task_ids=_own_name(key))
        number = task.get("id") if task is not None else None
        return number if isinstance(number, str) else None

    async def _standing(self, number: str) -> Job | Made | None:
        task = await self._task(task_ids=number)
        if task is None:
            return None
        status, charged = task.get("status"), _cost(task)
        if status in ("submitted", "processing"):
            return working(number)
        if status == "failed":
            if "risk" in str(task.get("message")).lower():
                return failed(number, str(against_rules(SERVICE)), "never", charged)
            return failed(number, f"{SERVICE} could not make this clip.", "later", charged)
        if status != "succeeded":
            raise self._unusable()
        made = task.get("outputs")
        urls = [one.get("url") for one in made if isinstance(one, dict)] if isinstance(made, list) else []
        url = next((one for one in urls if isinstance(one, str)), None)
        return Made(url, charged) if url is not None else self._no_file(number, charged)

    async def _stop(self, number: str) -> Cancelled:
        standing = await self._standing(number)
        if standing is None:
            raise self._not_known()
        goes_on = isinstance(standing, Job) and standing.state == "working"
        return Cancelled(result="still_running" if goes_on else "too_late")

    async def _task(self, **which: str) -> dict[str, Any] | None:
        said = await self._told("/tasks", params=which)
        if said is None:
            return None
        tasks = said.get("data")
        if said.get("code") != 0 or not isinstance(tasks, list):
            raise self._unusable()
        return next((task for task in tasks if isinstance(task, dict)), None)

    def _refusal(self, answer: Answer) -> Refused | None:
        """By the codes of https://kling.ai/document-api/api/get-started/error-codes"""
        said = answer.json()
        code = said.get("code") if isinstance(said, dict) else None
        if answer.status == 401:
            return key_refused(SERVICE)
        if code in (1101, 1102):
            return no_credit(SERVICE)
        if code == 1100:
            return Refused(f"{SERVICE} says that something is wrong with this account.", "never")
        if code in (1304, 1305):
            return Refused(f"The {SERVICE} account lets this key be used only from other addresses.", "never")
        if code in (1300, 1301):
            return against_rules(SERVICE)
        if answer.status == 429:
            return too_busy(SERVICE, answer)
        if answer.status in (403, 404):
            return not_offered(SERVICE)
        return not_accepted(SERVICE) if answer.status == 400 else None


def _own_name(key: str) -> str:
    """The name of an order at the service: always the same for one key, and without a meaning to anybody else."""
    return hashlib.sha256(key.encode()).hexdigest()[:32]


def _shown(way: Way, pictures: list[str]) -> list[dict[str, str]]:
    if way == "picture":
        return [{"type": at, "url": one} for at, one in zip(("first_frame", "last_frame"), pictures, strict=False)]
    return [{"type": "refer_image", "url": one, "id": f"image_{at}"} for at, one in enumerate(pictures, start=1)]


def _cost(task: Mapping[str, Any]) -> int | None:
    """What was taken in dollars. None when it was anything else, such as units of a prepaid pack."""
    bills = task.get("billing")
    if not isinstance(bills, list) or not bills:
        return None
    try:
        paid = [Decimal(str(one["amount"])) for one in bills if one["charge_type"] == "cash" and one["currency"] == "USD"]
    except (InvalidOperation, KeyError, TypeError):
        return None
    if len(paid) != len(bills) or not all(one.is_finite() and one >= 0 for one in paid):
        return None
    return math.ceil(sum(paid) * 1_000_000)
