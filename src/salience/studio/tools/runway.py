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
import base64
import json
import logging
import math
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, TypeGuard
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from salience.shared.wording import dollars
from salience.studio.contracts import (
    Cancelled,
    Charge,
    Job,
    Limits,
    Option,
    Order,
    PictureFile,
    Plan,
    ShotOrder,
    ToolBroken,
    ToolCard,
)
from salience.studio.tools.filming import (
    CLIP_BYTES,
    cut_to,
    done,
    failed,
    in_words,
    lasting,
    pictures_for,
    said_of,
    shape_of,
    way_of,
    working,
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
    save,
    save_first,
    secret,
)

logger = logging.getLogger(__name__)

SERVICE = "Runway"
KEY_NAME, MODEL_NAME = "RUNWAYML_API_SECRET", "RUNWAY_MODEL"
_API = "https://api.dev.runwayml.com"
_VERSION = "2024-11-06"
# Finished clips lie behind addresses of this kind, by its page about outputs, each with a permission of its own in it.
_FILE_HOSTS = ("*.cloudfront.net",)
_MICROS_A_CREDIT = 10_000  # a credit is a cent
# It takes files of up to 5 MB inside an order, counted after they were written as text, which makes them a third larger.
_PICTURE_BYTES = 3_700_000
_KINDS = ("image/jpeg", "image/png", "image/webp")


@dataclass(frozen=True)
class Quality:
    lines: int
    credits: Decimal  # for a second without sound
    sizes: Mapping[str, str]  # by the shape asked for, the closest that it makes
    framed: str  # what is asked for when the shape is that of a given picture


@dataclass(frozen=True)
class Model:
    """What one model takes, from Runway's API description and its price list."""

    name: str
    label: str
    seconds: tuple[int, ...]
    qualities: tuple[Quality, ...]  # best first
    words: int  # letters that a description may have
    pictures: int = 0  # of the characters, at most
    seed: bool = False
    mutes: bool = True  # whether it can be told to make no sound
    speaks: bool = False  # whether its people speak, by its page
    sounds: bool = False  # whether it takes a recording to go by
    dearer: Decimal = Decimal(1)  # how many times the price a second with sound takes
    least: int = 0  # credits that a clip costs, however short


_AS_RECORDED = (
    "Audio 1 is the recording of all that is said, at its moments: the people speak with these voices, these words and "
    "this timing."
)
_PORTRAIT = (
    "Photograph of one invented person who does not exist, an adult, from the chest up, facing the camera with a calm "
    "face, plain light grey background, soft even light, natural skin, nothing else in the picture. The person is"
)
_PORTRAIT_MODEL, _PORTRAIT_WORDS = "gen4_image", 1000
PORTRAIT_MICROS = 80_000
READ_ON = date(2026, 12, 26)
PAGE = "https://docs.dev.runwayml.com/guides/pricing/"
_UPRIGHT = {"9:16": "1080:1920", "16:9": "1920:1080", "1:1": "1440:1440", "4:5": "1248:1664"}
_SMALLER = {"9:16": "720:1280", "16:9": "1280:720", "1:1": "960:960", "4:5": "834:1112"}
_DRAFT = {"9:16": "480:854", "16:9": "854:480", "1:1": "640:640", "4:5": "560:752"}


def _made(lines: int, credits: str, sizes: Mapping[str, str], framed: str = "") -> Quality:
    return Quality(lines, Decimal(credits), sizes, framed or f"auto_{lines}p")


def _every(first: int, last: int) -> tuple[int, ...]:
    return tuple(range(first, last + 1))


# The first one is used where the owner chose none.
MODELS = (
    Model(
        "kling_4_5", "Kling 4.5", _every(3, 45),
        (_made(1080, "24.6", _UPRIGHT), _made(480, "6.6", _DRAFT)), 52_000, mutes=False, least=20, speaks=True,
    ),
    Model(
        "kling_4", "Kling 4.0", _every(3, 30),
        (
            _made(1080, "23.5", {**_UPRIGHT, "4:5": "1080:1920"}),
            _made(720, "15.7", {"9:16": "720:1280", "16:9": "1280:720", "1:1": "940:940", "4:5": "720:1280"}),
        ),
        26_000, pictures=10, mutes=False,
    ),
    Model(
        "seedance2_5", "Seedance 2.5", _every(4, 30),
        (
            _made(1080, "68", _UPRIGHT, "1080:1920"),
            _made(720, "30", _SMALLER, "720:1280"),
            _made(480, "20", _DRAFT, "480:854"),
        ),
        15_000, pictures=30, seed=True, least=80, speaks=True, sounds=True,
    ),
    Model(
        "happywan", "HappyWan", _every(2, 45),
        (_made(1080, "20", _UPRIGHT), _made(720, "10", _SMALLER), _made(480, "5", _DRAFT)), 25_000, pictures=50,
        speaks=True, sounds=True,
    ),
    Model(
        "happywan_prime", "HappyWan Prime", _every(2, 45),
        (_made(1080, "28", _UPRIGHT), _made(720, "14", _SMALLER), _made(480, "6.8", _DRAFT)), 25_000, pictures=50,
        speaks=True, sounds=True,
    ),
    Model(
        "wan3", "WAN 3.0", _every(2, 30),
        (
            _made(1080, "20", {**_UPRIGHT, "4:5": "1248:1648"}),
            _made(720, "10", {**_SMALLER, "4:5": "832:1104"}),
        ),
        20_000, pictures=10, speaks=True, sounds=True,
    ),
    Model(
        "veo3.1", "Veo 3.1", (4, 6, 8),
        (_made(1080, "20", {"9:16": "1080:1920", "16:9": "1920:1080", "1:1": "1920:1080", "4:5": "1080:1920"}, "1080:1920"),),
        1000, seed=True, speaks=True, dearer=Decimal(2),
    ),
    Model(
        "veo3.1_fast", "Veo 3.1 Fast", (4, 6, 8),
        (_made(1080, "10", {"9:16": "1080:1920", "16:9": "1920:1080", "1:1": "1920:1080", "4:5": "1080:1920"}, "1080:1920"),),
        1000, seed=True, speaks=True, dearer=Decimal("1.5"),
    ),
)  # fmt: skip


class _Refused(Exception):
    """The service said no, or was not reached, so nothing was started."""

    def __init__(
        self, sentence: str, again: Literal["now", "later", "never"], *, passing: bool = False, wait_seconds: float | None = None
    ) -> None:
        super().__init__(sentence)
        self.again = again
        self.passing = passing  # it is busy or down, or its account is empty, and the order itself is right
        self.wait_seconds = wait_seconds


class RunwayVideo:
    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        self._wanted_model = secrets.get(MODEL_NAME, "").strip() or MODELS[0].name
        found = next((model for model in MODELS if model.name == self._wanted_model), None)
        self._is_known, self._model = found is not None, found or MODELS[0]
        self._card = ToolCard(
            tool_id="runway-video",
            version=f"1 with {self._model.name}",
            name=f"{self._model.label} at Runway",
            ability="shot",
            origin="generated",
            limits=Limits(
                max_seconds=self._model.seconds[-1],
                aspects=("9:16", "16:9", "1:1", "4:5"),
                reference_images=self._model.pictures,
                first_frame=True,
                last_frame=True,
                camera=True,
                seed=self._model.seed,
                speech="sound" if self._model.sounds else "words" if self._model.speaks else None,
            ),
            charge=Charge(kind="asked"),
            cancel="before_it_runs",
            same_key_same_job=False,
            keeps_files_hours=24,
            quiet_seconds=1800,
            secrets=(KEY_NAME,),
            hosts=(urlsplit(_API).netloc, *_FILE_HOSTS),
        )
        key = secret(secrets, KEY_NAME)
        self._key = {"Authorization": f"Bearer {key}", "X-Runway-Version": _VERSION} if key else None
        self._api = base_url or _API
        self._web = Web(SERVICE, self._card.hosts, test_url=base_url, identity=identity)
        self._stopped: set[str] = set()  # what this program told to stop, since Runway forgets those

    @property
    def card(self) -> ToolCard:
        return self._card

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> str | None:
        try:
            left = await self._credits()
        except _Refused as refused:
            return str(refused)
        return None if left > 0 else f"There is no credit left in the {SERVICE} account."

    # --- Planning

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, ShotOrder):
            return Plan(why_not="This tool only makes video clips.")
        why_not = self._beyond(order)
        if why_not is not None:
            return Plan(why_not=why_not)
        try:
            left = await self._credits()
        except _Refused as refused:
            return Plan(why_not=str(refused), ask_again=refused.passing)
        options = [self._option(order, quality) for quality in self._model.qualities]
        costs = [option.price_micros or 0 for option in options]
        kept = [option for option, cost in zip(options, costs, strict=True) if cost <= left * _MICROS_A_CREDIT]
        if not kept:
            has, takes = dollars(left * _MICROS_A_CREDIT), dollars(min(costs))
            return Plan(why_not=f"The {SERVICE} account has {has} left, and this clip takes {takes}.", ask_again=True)
        return Plan(options=tuple(kept))

    def _beyond(self, order: ShotOrder) -> str | None:
        model = self._model
        if order.seconds > model.seconds[-1]:
            return f"{model.label} makes clips of at most {model.seconds[-1]} seconds."
        if len(order.pictures) > model.pictures and order.first_frame is None:
            most = f"at most {model.pictures}" if model.pictures else "no"
            return f"{model.label} takes {most} pictures of the characters."
        if order.last_frame is not None and order.first_frame is None:
            return f"{SERVICE} can end on a given picture only when it also starts from one."
        return self._unfit(pictures_for(order, way_of(order)))

    def _unfit(self, pictures: list[PictureFile]) -> str | None:
        for picture in pictures:
            try:
                kind, size = kind_of(picture.path), picture.path.stat().st_size
            except OSError:
                kind, size = None, 0
            if kind not in _KINDS:
                return "One of the given pictures cannot be used."
            if size > _PICTURE_BYTES:
                return f"{SERVICE} takes pictures of at most 3.7 MB, and one of these is larger."
        return None

    def _option(self, order: ShotOrder, quality: Quality) -> Option:
        model, way = self._model, way_of(order)
        duration = lasting(order.seconds, model.seconds)
        assert duration is not None  # a longer one was refused
        if not model.speaks:
            order = order.model_copy(update={"speech": (), "speech_sound": None})
        said = in_words(order, way)
        if order.speech_sound is not None and model.sounds and way != "picture":
            said = f"{said} {_AS_RECORDED}"
        words = cut_to(said, model.words)
        size = quality.sizes[order.aspect] if way != "picture" else quality.framed
        fields: dict[str, Any] = {"model": model.name, "promptText": words, "duration": duration, "ratio": size}
        if model.mutes:
            fields["audio"] = bool(order.speech)  # for the rest the studio lays its own sound
        if model.seed and order.seed is not None:
            fields["seed"] = order.seed
        shape = shape_of(*(int(side) for side in quality.sizes[order.aspect].split(":")))
        best = model.qualities[0].lines
        differs = said_of(order, way, duration, shape, seed=model.seed, lines=quality.lines, best=best)
        if words != said:
            differs.append("Its description is too long for this model, so the end of it is left out.")
        a_second = quality.credits * (model.dearer if order.speech else 1)
        credits = max(model.least, math.ceil(a_second * duration))
        return Option(
            settings={"fields": fields}, price_micros=credits * _MICROS_A_CREDIT, differs=tuple(differs), seconds=duration
        )

    async def _credits(self) -> int:
        """What is left in the account. Raises _Refused, as when there is no key."""
        if not self._is_known:
            raise _Refused(f"{SERVICE} has no model {self._wanted_model} that is known here.", "never")
        said = (await self._ask_api("GET", "/v1/organization")).json()
        left = said.get("creditBalance") if isinstance(said, dict) else None
        if not isinstance(left, int):
            raise _Refused(f"{SERVICE} did not give a usable answer.", "later", passing=True)
        return left

    # --- Making

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        mark, ticket = (out_dir / f"{what}-{file_tag(key)}.json" for what in ("sending", "accepted"))
        if ticket.is_file():
            return working(ticket.read_text("utf-8"))
        fields = option.settings.get("fields")
        if not isinstance(fields, dict) or not isinstance(order, ShotOrder):
            return failed(key, "This plan was not made by this tool.", "never", 0)
        way = way_of(order)
        pictures = pictures_for(order, way)
        if (unfit := self._unfit(pictures)) is not None:
            return failed(key, unfit, "never", 0)
        path = "/v1/image_to_video" if way == "picture" else "/v1/text_to_video"
        body = {**fields, **_with_pictures(way == "picture", [_as_text(one.path) for one in pictures])}
        if order.speech_sound is not None and self._model.sounds and fields.get("audio") and way != "picture":
            body["referenceAudio"] = [{"type": "audio", "uri": _as_text(order.speech_sound.path)}]
        if not save_first(mark, b"{}"):
            return _unknown(key)  # it was sent before, and no answer is here
        try:
            accepted = (await self._ask_api("POST", path, body, starts=True)).json()
        except _Refused as refused:
            mark.unlink(missing_ok=True)
            return Job(
                job_id=key, state="failed", charged_micros=0, reason=str(refused), again=refused.again,
                wait_seconds=refused.wait_seconds,
            )  # fmt: skip
        number = accepted.get("id") if isinstance(accepted, dict) else None
        if not _is_number(number):
            raise ToolBroken(f"{SERVICE} did not give a usable answer.", may_have_started=True)
        # The clip is ordered now. Without this file it is still followed, but a repeat could only say that it is unknown.
        with suppress(WebProblem):
            save(ticket, number.encode())
        return working(number)

    async def look(self, job_id: str, out_dir: Path) -> Job:
        mark, ticket = (out_dir / f"{what}-{file_tag(job_id)}.json" for what in ("sending", "accepted"))
        if ticket.is_file():
            number = ticket.read_text("utf-8")
        elif mark.is_file():
            return _unknown(job_id)
        else:
            number = _number(job_id)
        clip, bill = out_dir / f"clip-{file_tag(number)}.mp4", out_dir / f"clip-{file_tag(number)}.json"
        if clip.is_file():
            return done(job_id, clip, _billed(bill))
        task = await self._task(number)
        if task is None:
            if number in self._stopped:
                return Job(job_id=job_id, state="cancelled")
            return Job(job_id=job_id, state="unknown", reason=f"{SERVICE} does not know this job.")
        status, charged = task.get("status"), _cost(task)
        if status in ("PENDING", "THROTTLED", "RUNNING"):
            return working(job_id)
        if status == "CANCELLED":
            return Job(job_id=job_id, state="cancelled", charged_micros=charged)
        if status == "FAILED":
            return failed(job_id, *_why(task.get("failureCode")), charged)
        if status != "SUCCEEDED":
            raise ToolBroken(f"{SERVICE} did not give a usable answer.", may_have_started=True)
        made = task.get("output")
        url = made[0] if isinstance(made, list) and made else None
        if not isinstance(url, str):
            return failed(job_id, f"{SERVICE} says the clip is finished, but gave no file.", "now", charged)
        return await self._collect(job_id, url, clip, bill, charged)

    async def _collect(self, job_id: str, url: str, clip: Path, bill: Path, charged: int | None) -> Job:
        part = clip.with_name(f"fetched-{uuid4().hex}")  # its own name, in case another worker is fetching it too
        try:
            await self._web.fetch(url, part, limit=CLIP_BYTES)
            save(bill, json.dumps(charged).encode())
        except WebProblem as problem:
            sentence = str(problem)
            if problem.kind == "not_allowed":
                sentence = "The clip is finished, but it is on a file server that this tool does not know yet."
                logger.warning("%s has a finished clip on %r, which is not in _FILE_HOSTS", SERVICE, urlsplit(url).hostname)
            # The clip is made and paid for, and can still be fetched by a later look.
            raise ToolBroken(sentence, may_have_started=True) from None
        if not (kind_of(part) or "").startswith("video/"):
            part.unlink()
            return failed(job_id, f"What {SERVICE} sent is not a video.", "now", charged)
        part.replace(clip)
        return done(job_id, clip, charged)

    async def cancel(self, job_id: str) -> Cancelled:
        if not _is_number(job_id):
            # The key of a start whose answer was lost, and not a number to cancel by.
            raise ToolBroken(f"It is not known whether {SERVICE} has this clip.", may_have_started=True)
        task = await self._task(job_id)
        if task is None or task.get("status") in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return Cancelled(result="too_late")
        if task.get("status") == "RUNNING":
            return Cancelled(result="still_running")  # it would cost the same, so its clip is rather waited for
        try:
            answer = await self._web.ask("DELETE", f"{self._api}/v1/tasks/{job_id}", headers=self._key, seconds=30)
        except WebProblem as problem:
            raise ToolBroken(str(problem), may_have_started=True) from None
        if answer.status not in (200, 202, 204, 404):
            raise ToolBroken(f"It is not known whether {SERVICE} stopped this clip.", may_have_started=True)
        self._stopped.add(job_id)
        return Cancelled(result="asked")

    # --- A picture of somebody

    async def portrait(self, looks: str, to: Path, *, pause: float = 3.0, rounds: int = 100) -> int:
        """One picture of an invented person, to go with every shot that they are in. Gives what it cost, in micros. Raises
        ToolBroken with a sentence, which says when it may have been paid for all the same."""
        words = cut_to(f"{_PORTRAIT} {looks.strip()}", _PORTRAIT_WORDS)
        body = {"model": _PORTRAIT_MODEL, "promptText": words, "ratio": "1080:1440"}
        try:
            accepted = (await self._ask_api("POST", "/v1/text_to_image", body, starts=True)).json()
        except _Refused as refused:
            raise ToolBroken(str(refused)) from None
        number = accepted.get("id") if isinstance(accepted, dict) else None
        if not _is_number(number):
            raise ToolBroken(f"{SERVICE} did not give a usable answer.", may_have_started=True)
        for _ in range(rounds):
            task = await self._task(number) or {}
            status, made = task.get("status"), task.get("output")
            if status == "SUCCEEDED" and isinstance(made, list) and made and isinstance(made[0], str):
                await self._web.fetch(made[0], to, limit=50_000_000)
                if kind_of(to) not in _KINDS:
                    to.unlink()
                    raise ToolBroken(f"What {SERVICE} sent is not a picture.", may_have_started=True)
                return _cost(task) or PORTRAIT_MICROS
            if status in ("FAILED", "CANCELLED"):
                raise ToolBroken(_why(task.get("failureCode"))[0].replace("clip", "picture"))
            await asyncio.sleep(pause)
        raise ToolBroken(f"{SERVICE} has not finished the picture. Look into the account there.", may_have_started=True)

    # --- Talking to it

    async def _task(self, number: str) -> dict[str, Any] | None:
        """What the service says of a job, or None when it does not know it."""
        try:
            answer = await self._web.ask("GET", f"{self._api}/v1/tasks/{number}", headers=self._key, seconds=30)
        except WebProblem as problem:
            raise ToolBroken(str(problem), may_have_started=True) from None
        if answer.status == 404:
            return None
        task = answer.json()
        if answer.status != 200 or not isinstance(task, dict):
            refused = _refusal(answer)
            raise ToolBroken(str(refused or f"{SERVICE} did not give a usable answer."), may_have_started=True)
        return task

    async def _ask_api(self, method: str, path: str, body: object = None, *, starts: bool = False) -> Answer:
        """Send one request with the key. Raises _Refused for a clear no.

        When it starts a clip, an unclear answer raises ToolBroken, since there may be one.
        """
        if self._key is None:
            raise _Refused(f"There is no key for {SERVICE}.", "never")
        try:
            answer = await self._web.ask(method, self._api + path, headers=self._key, json=body, seconds=90)
        except WebProblem as problem:
            if starts and problem.sent:
                raise ToolBroken(str(problem), may_have_started=True) from None
            passing = problem.kind != "not_allowed"
            again: Literal["later", "never"] = "later" if passing else "never"
            raise _Refused(str(problem), again, passing=passing, wait_seconds=problem.wait_seconds) from None
        if answer.status in (200, 201, 202):
            return answer
        refused = _refusal(answer)
        if refused is not None:
            raise refused
        if starts:
            raise ToolBroken(f"{SERVICE} did not give a usable answer.", may_have_started=True)
        wait = retry_after(answer.headers)
        raise _Refused(str(busy(SERVICE, wait, answer.status)), "later", passing=True, wait_seconds=wait)


# --- What an answer means


def _refusal(answer: Answer) -> _Refused | None:
    """The clear no in an answer. None for any other, server errors above all, since the work may be under way."""
    if answer.status in (401, 403):
        return _Refused(f"The key for {SERVICE} was refused.", "never")
    if answer.status == 429:
        wait = retry_after(answer.headers)
        return _Refused(str(busy(SERVICE, wait)), "later", passing=True, wait_seconds=wait)
    if answer.status in (404, 405):
        return _Refused(f"{SERVICE} does not offer this model to this account.", "never")
    if answer.status in (400, 402, 422):
        if "credit" in json.dumps(answer.json()).lower():
            return _Refused(f"There is not enough credit in the {SERVICE} account.", "later", passing=True)
        return _Refused(f"{SERVICE} did not accept this order.", "never")
    return None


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


def _billed(bill: Path) -> int | None:
    try:
        said = json.loads(bill.read_bytes())
    except (OSError, ValueError):
        return None
    return said if isinstance(said, int) else None


def _unknown(job_id: str) -> Job:
    reason = f"It is not known what became of this order at {SERVICE}. Look into the account there."
    return Job(job_id=job_id, state="unknown", reason=reason)


def _is_number(value: object) -> TypeGuard[str]:
    try:
        return isinstance(value, str) and str(UUID(value)) == value.lower()
    except ValueError:
        return False


def _number(job_id: str) -> str:
    """The number of a job. It becomes a part of an address, so it has to be one."""
    if not _is_number(job_id):
        raise ToolBroken(f"This is not a job of {SERVICE}.")
    return job_id


def _as_text(file: Path) -> str:
    return f"data:{kind_of(file)};base64,{base64.b64encode(file.read_bytes()).decode()}"


def _with_pictures(is_framed: bool, pictures: list[str]) -> dict[str, Any]:
    if is_framed:
        return {"promptImage": [{"uri": uri, "position": at} for uri, at in zip(pictures, ("first", "last"), strict=False)]}
    return {"references": [{"uri": uri} for uri in pictures]} if pictures else {}
