"""Generated video clips from Higgsfield, a paid service that offers the models of many makers.

What it does is described at https://docs.higgsfield.ai/docs. Three of its rules shape this file:

- The same `Idempotency-Key` gives the first clip back, but only with the very same request. So the request is kept
  before it is sent, with the addresses of uploaded pictures, and a repeat sends the kept one.
- A clip can be cancelled only while it waits. One that failed, was refused or was cancelled is not charged.
- It never says what a finished clip cost, only what an order would cost.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlsplit
from uuid import uuid4

from salience.studio.contracts import (
    Cancelled,
    Charge,
    Job,
    Limits,
    MadeFile,
    Option,
    Order,
    PictureFile,
    Plan,
    ShotOrder,
    ToolBroken,
    ToolCard,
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

_SERVICE = "Higgsfield"
_API = "https://api.higgsfield.ai"
# Where pictures go and finished clips come from. The documentation does not name these hosts. They are the ones that
# users of the service report, read on 2026-12-23, and none has been tried with a real account.
_FILE_HOSTS = (
    "d8j0ntlcm91z4.cloudfront.net",
    "d2ol7oe51mr4n9.cloudfront.net",
    "upload.higgsfield.ai",
    "cdn.higgsfield.ai",
)
_CLIP_BYTES = 500_000_000
_PICTURE_BYTES = 30_000_000
_CANCEL_PAUSES = (0.0, 0.5, 1.5)
_LOOK_AGAIN_SECONDS = 5.0  # it asks for two seconds at first, and up to ten later

Way = Literal["text", "picture", "characters"]


@dataclass(frozen=True)
class Model:
    """What one model takes, from its pages in Higgsfield's documentation."""

    name: str
    page: str
    checked_on: date
    paths: Mapping[Way, str]
    seconds: tuple[int, int]
    shapes: Mapping[str, str]  # the shape asked for, and the closest one it makes
    lines: tuple[int, ...]  # best first
    most_pictures: int


# The first one is used. Another goes in front once its own pages have been checked against this table.
MODELS = (
    Model(
        name="seedance-2.5",
        page="https://docs.higgsfield.ai/docs/models/seedance-2-5",
        checked_on=date(2026, 12, 23),
        paths={
            "text": "/bytedance/seedance-2.5/text-to-video",
            "picture": "/bytedance/seedance-2.5/image-to-video",
            "characters": "/bytedance/seedance-2.5/reference-to-video",
        },
        seconds=(4, 30),
        shapes={"9:16": "9:16", "16:9": "16:9", "1:1": "1:1", "4:5": "3:4"},
        lines=(1080, 720),
        most_pictures=30,
    ),
)
# Stands for a picture when only the price is asked, so that none leaves this machine before the price is agreed.
_ANY_PICTURE = "https://example.com/input.jpg"

_FRAMING = {"wide": "wide shot", "medium": "medium shot", "close": "close-up"}
_MOVES = {
    "still": "not moving",
    "pan": "slowly panning",
    "tilt": "slowly tilting",
    "push_in": "slowly moving in",
    "pull_out": "slowly moving back",
    "follow": "following what happens",
    "orbit": "circling around",
    "handheld": "handheld",
}


class _Refused(Exception):
    """The service said no, or was not reached, so nothing was started."""

    def __init__(
        self,
        sentence: str,
        again: Literal["now", "later", "never"],
        *,
        passing: bool = False,
        wait_seconds: float | None = None,
    ) -> None:
        super().__init__(sentence)
        self.again = again
        self.passing = passing  # it is busy or down, and nobody has to change anything
        self.wait_seconds = wait_seconds


class _KeyUsed(_Refused):
    """The key belongs to an earlier request, which was accepted."""


class HiggsfieldVideo:
    def __init__(self, secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY) -> None:
        self._model = MODELS[0]
        self._card = ToolCard(
            tool_id="higgsfield-video",
            version=f"1 with {self._model.name}",
            name="Video from Higgsfield",
            ability="shot",
            origin="generated",
            limits=Limits(
                max_seconds=self._model.seconds[1],
                aspects=("9:16", "16:9", "1:1", "4:5"),
                reference_images=self._model.most_pictures,
                first_frame=True,
                last_frame=True,
                camera=True,
            ),
            charge=Charge(kind="asked"),
            cancel="before_it_runs",
            same_key_same_job=True,
            keeps_files_hours=7 * 24,
            quiet_seconds=1800,  # it may wait in the account's queue behind other clips
            secrets=("HIGGSFIELD_KEY_ID", "HIGGSFIELD_KEY_SECRET"),
            hosts=(urlsplit(_API).netloc, *_FILE_HOSTS),
        )
        key_id, key_secret = (secret(secrets, name) for name in self._card.secrets)
        self._key = {"Authorization": f"Key {key_id}:{key_secret}"} if key_id and key_secret else None
        self._api = base_url or _API
        self._web = Web(_SERVICE, self._card.hosts, test_url=base_url, identity=identity)

    @property
    def card(self) -> ToolCard:
        return self._card

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> str | None:
        low, _ = self._model.seconds
        try:
            await self._price(self._model.paths["text"], {"prompt": "A quiet lake at sunrise.", "duration": low})
        except _Refused as refused:
            return str(refused)
        return None

    # --- Planning

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, ShotOrder):
            return Plan(why_not=f"{_SERVICE} only makes video clips.")
        why_not = self._beyond(order)
        if why_not is not None:
            return Plan(why_not=why_not)
        way = _way(order)
        duration = max(self._model.seconds[0], math.ceil(order.seconds))
        options: list[Option] = []
        for lines in self._model.lines:
            fields: dict[str, Any] = {
                "prompt": _prompt(order, way),
                "duration": duration,
                "resolution": f"{lines}p",
                "generate_audio": False,  # the studio lays its own sound
            }
            if way != "picture":
                fields["aspect_ratio"] = self._model.shapes[order.aspect]
            pictures = _pictures(order, way)
            try:
                price = await self._price(
                    self._model.paths[way], {**fields, **_with_pictures(way, [_ANY_PICTURE] * len(pictures))}
                )
            except _Refused as refused:
                if options:
                    break  # the first choice has its price, and is enough
                return Plan(why_not=str(refused), ask_again=refused.passing)
            options.append(
                Option(
                    settings={
                        "model": self._model.name,
                        "fields": fields,
                        "pictures": [picture.sha256 for picture in pictures],
                    },
                    price_micros=price,
                    differs=self._differs(order, way, duration, lines),
                    seconds=duration,
                )
            )
        return Plan(options=tuple(options))

    def _beyond(self, order: ShotOrder) -> str | None:
        _, longest = self._model.seconds
        if order.seconds > longest:
            return f"{_SERVICE} makes clips of at most {longest} seconds."
        if len(order.pictures) > self._model.most_pictures:
            return f"{_SERVICE} takes at most {self._model.most_pictures} pictures of the characters."
        if order.last_frame is not None and order.first_frame is None:
            return f"{_SERVICE} can end on a given picture only when it also starts from one."
        return None

    def _differs(self, order: ShotOrder, way: Way, duration: int, lines: int) -> tuple[str, ...]:
        differs = []
        if duration > order.seconds:
            differs.append(f"The clip is {duration} seconds long, a little longer than asked.")
        shape = self._model.shapes[order.aspect]
        if way == "picture":
            differs.append("Its shape is that of the first picture.")
            if order.pictures:
                differs.append("It starts from the first picture, so the characters' own pictures are not used.")
        elif shape != order.aspect:
            differs.append(f"It is made in the shape {shape} and has to be cut to {order.aspect}.")
        if order.seed is not None:
            differs.append("It takes no seed, so making it again gives another clip.")
        if lines < self._model.lines[0]:
            differs.append(f"It is made with {lines} lines, so it is a little softer.")
        return tuple(differs)

    async def _price(self, path: str, body: dict[str, Any]) -> int | None:
        """The most this request can cost, in micros. None when the answer holds no price."""
        said = (await self._ask_api("/estimate" + path, body)).json()
        try:
            dollars = Decimal(said["usd"]) if isinstance(said, dict) and isinstance(said.get("usd"), str) else None
        except InvalidOperation:
            return None
        # Nothing here is free, so a price of 0 is no price. Taken as one, it would pass a spending limit of 0.
        if dollars is None or not dollars.is_finite() or not 0 < dollars < 1_000_000:
            return None
        return int((dollars * 1_000_000).to_integral_value(ROUND_CEILING))

    # --- Making

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        kept, ticket = (out_dir / f"{what}-{file_tag(key)}.json" for what in ("request", "accepted"))
        if ticket.is_file():
            return _working(ticket.read_text("utf-8"))
        # Every worker that sends a request it did not write leaves a mark before it reads it. One that is refused
        # deletes its request and then looks for marks. In this order neither can miss the other.
        marks = f"again-{file_tag(key)}-"
        mark = out_dir / f"{marks}{uuid4().hex}"
        content: bytes | None = None
        first = False
        try:
            while content is None:
                if kept.is_file():
                    content = _join(mark, kept)
                    continue
                fresh = json.dumps(await self._request(order, option)).encode()
                first = save_first(kept, fresh)
                content = fresh if first else None
            request = json.loads(content)
            answer = await self._ask_api(request["path"], request["body"], start_key=_usable_key(key))
        except _KeyUsed:
            # There is a clip under this key, from a request that is not the kept one, and nothing says how it stands.
            reason = f"{_SERVICE} already had an order under this name, and does not say what became of it."
            return _unknown(key, reason)
        except _Refused as refused:
            if ticket.is_file():
                return _working(ticket.read_text("utf-8"))  # another worker had more luck in the meantime
            if first and content is not None:
                kept.unlink(missing_ok=True)
                alone = not any(out_dir.glob(marks + "*"))
                if not alone:
                    # The same request may still bring the other worker's clip back. Without room for it, the answer
                    # stays the same.
                    with suppress(WebProblem):
                        save_first(kept, content)
            else:
                alone = not any(out_dir.glob(marks + "*")) and not kept.is_file()
            if not alone:
                reason = f"{refused} Another try with this order may have been accepted."
                return _unknown(key, reason, refused.wait_seconds)
            return Job(
                job_id=key,
                state="failed",
                charged_micros=0,
                reason=str(refused),
                again=refused.again,
                wait_seconds=refused.wait_seconds,
            )
        accepted = answer.json()
        number = accepted.get("request_id") if isinstance(accepted, dict) else None
        if not isinstance(number, str) or not number:
            raise ToolBroken(f"{_SERVICE} did not give a usable answer.", may_have_started=True)
        job_id = json.dumps(
            {
                "request_id": number,
                "status_url": self._own_address(accepted.get("status_url"), number, "status"),
                "cancel_url": self._own_address(accepted.get("cancel_url"), number, "cancel"),
            }
        )
        # Only saves a repeat the question. Without it the same request brings the same clip again.
        with suppress(WebProblem):
            save(ticket, job_id.encode())
        return _working(job_id)

    async def _request(self, order: Order, option: Option) -> dict[str, Any]:
        """The exact request for an option, with its pictures uploaded and its price asked once more."""
        settings = option.settings
        fields = settings.get("fields")
        model = next((model for model in MODELS if model.name == settings.get("model")), None)
        if model is None or not isinstance(fields, dict) or not isinstance(order, ShotOrder):
            raise _Refused("This plan was not made by this tool.", "never")
        way = _way(order)
        addresses = [await self._upload(picture) for picture in _pictures(order, way)]
        body = {**fields, **_with_pictures(way, addresses)}
        price = await self._price(model.paths[way], body)
        if price is None or option.price_micros is None:
            raise _Refused(f"{_SERVICE} did not say what this clip would cost.", "later")
        if price > option.price_micros:
            raise _Refused(f"{_SERVICE} now asks more for this clip than was agreed.", "now")
        return {"path": model.paths[way], "body": body}

    async def _upload(self, picture: PictureFile) -> str:
        """Put a picture where the service can read it, and give back its address there."""
        try:
            kind, content = kind_of(picture.path), picture.path.read_bytes()
        except OSError:
            kind, content = None, b""
        if kind not in ("image/jpeg", "image/png", "image/webp") or len(content) > _PICTURE_BYTES:
            raise _Refused("One of the given pictures cannot be used.", "never")
        said = (await self._ask_api("/files/generate-upload-url", {"content_type": kind})).json()
        said = said if isinstance(said, dict) else {}
        address, upload_to, headers = said.get("public_url"), said.get("upload_url"), said.get("upload_headers")
        if not isinstance(address, str) or not isinstance(upload_to, str) or not isinstance(headers, dict):
            raise _Refused(f"{_SERVICE} did not give a usable answer.", "later", passing=True)
        try:
            # The address itself is the permission. The key stays with the service's own host.
            plain = {str(name): str(value) for name, value in headers.items()}
            stored = await self._web.ask("PUT", upload_to, headers=plain, content=content, seconds=120)
        except WebProblem as problem:
            raise _not_reached(problem) from None
        if stored.status not in (200, 201, 204):
            raise _Refused(f"{_SERVICE} did not take one of the given pictures.", "later", passing=True)
        return address

    async def look(self, job_id: str, out_dir: Path) -> Job:
        # A start whose answer was unclear is known by its key, until the same key brings the service's number.
        accepted, kept = (out_dir / f"{what}-{file_tag(job_id)}.json" for what in ("accepted", "request"))
        if not accepted.is_file() and kept.is_file():
            return _unknown(job_id, f"It is not known what became of this order at {_SERVICE}.")
        ticket = self._ticket(accepted.read_text("utf-8") if accepted.is_file() else job_id)
        clip = out_dir / f"clip-{file_tag(ticket['request_id'])}.mp4"
        if clip.is_file():
            return _done(job_id, clip)
        state = await self._state(ticket)
        if state is None:
            return Job(job_id=job_id, state="unknown", reason=f"{_SERVICE} does not know this job.")
        status = state.get("status")
        if status in ("queued", "in_progress"):
            return _working(job_id)
        if status == "canceled":
            return Job(job_id=job_id, state="cancelled", charged_micros=0)
        if status == "failed":
            return _failed(job_id, f"{_SERVICE} could not make this clip.", "now", charged=0)
        if status == "nsfw":
            return _failed(job_id, f"{_SERVICE}'s own rules did not allow this clip.", "never", charged=0)
        if status != "completed":
            raise ToolBroken(f"{_SERVICE} did not give a usable answer.", may_have_started=True)
        video = state.get("video")
        url = video.get("url") if isinstance(video, dict) else None
        if not isinstance(url, str):
            return _failed(job_id, f"{_SERVICE} says the clip is finished, but gave no file.", "now")
        if _is_past(state.get("expires_at")):
            return _failed(job_id, f"{_SERVICE} has deleted this clip, since it was not fetched in time.", "now")
        return await self._collect(job_id, url, clip)

    async def _collect(self, job_id: str, url: str, clip: Path) -> Job:
        part = clip.with_name(f"fetched-{uuid4().hex}")  # its own name, in case another worker is fetching it too
        try:
            await self._web.fetch(url, part, limit=_CLIP_BYTES)
        except WebProblem as problem:
            sentence = str(problem)
            if problem.kind == "not_allowed":
                sentence = "The clip is finished, but it is on a file server that this tool does not know yet."
                host = urlsplit(url).hostname
                logger.warning("%s has a finished clip on %r, which is not in _FILE_HOSTS", _SERVICE, host)
            # The clip is made and paid for, and can still be fetched by a later look.
            raise ToolBroken(sentence, may_have_started=True) from None
        if not (kind_of(part) or "").startswith("video/"):
            part.unlink()
            return _failed(job_id, f"What {_SERVICE} sent is not a video.", "now")
        part.replace(clip)
        return _done(job_id, clip)

    async def cancel(self, job_id: str) -> Cancelled:
        unclear = ToolBroken(f"It is not known whether {_SERVICE} stopped this clip.", may_have_started=True)
        if not job_id.startswith("{"):
            raise unclear  # the key of a start whose answer was unclear, and not a number to cancel by
        ticket = self._ticket(job_id)
        for pause in _CANCEL_PAUSES:
            await asyncio.sleep(pause)
            try:
                answer = await self._web.ask("POST", ticket["cancel_url"], headers=self._key, seconds=10)
                if answer.status == 202:
                    return Cancelled(result="cancelled")
            except WebProblem:
                pass
            # Refused, or not the documented yes. Only the job's own state says what became of it, and one that still
            # waits can still be cancelled.
            try:
                status = (await self._state(ticket) or {}).get("status")
            except ToolBroken:
                continue
            if status == "canceled":
                return Cancelled(result="cancelled")
            if status in ("completed", "failed", "nsfw"):
                return Cancelled(result="too_late")
            if status == "in_progress":
                return Cancelled(result="still_running")
        raise unclear

    def _own_address(self, given: object, number: str, what: str) -> str:
        """The address the service gave for a job, or the documented one if the key must not be sent there."""
        if isinstance(given, str) and given.startswith(self._api + "/"):
            return given
        return f"{self._api}/requests/{quote(number, safe='')}/{what}"

    def _ticket(self, job_id: str) -> dict[str, str]:
        """The parts of a job number. Its addresses must be the service's own, since the key is sent there."""
        try:
            ticket = json.loads(job_id)
        except ValueError:
            ticket = None
        names = ("request_id", "status_url", "cancel_url")
        if (
            not isinstance(ticket, dict)
            or not all(isinstance(ticket.get(name), str) for name in names)
            or not all(ticket[name].startswith(self._api + "/") for name in names[1:])
        ):
            raise ToolBroken(f"This is not a job of {_SERVICE}.")
        return {name: ticket[name] for name in names}

    async def _state(self, ticket: dict[str, str]) -> dict[str, Any] | None:
        """What the service says of a job, or None when it does not know it."""
        try:
            answer = await self._web.ask("GET", ticket["status_url"], headers=self._key, seconds=10)
        except WebProblem as problem:
            raise ToolBroken(str(problem), may_have_started=True) from None
        if answer.status == 404:
            return None
        state = answer.json()
        if answer.status != 200 or not isinstance(state, dict):
            refused = _refusal(answer)
            sentence = f"{_SERVICE} did not give a usable answer." if refused is None else str(refused)
            raise ToolBroken(sentence, may_have_started=True)
        return state

    async def _ask_api(self, path: str, body: object, *, start_key: str | None = None) -> Answer:
        """Send one request with the key. Raises _Refused for a clear no.

        With `start_key` the request starts a clip, and an unclear answer raises ToolBroken, since there may be one.
        """
        if self._key is None:
            raise _Refused(f"There is no key for {_SERVICE}.", "never")
        starts = start_key is not None
        headers = {**self._key, **({"Idempotency-Key": start_key} if start_key else {})}
        try:
            answer = await self._web.ask("POST", self._api + path, headers=headers, json=body, seconds=60)
        except WebProblem as problem:
            if starts and problem.sent:
                raise ToolBroken(str(problem), may_have_started=True) from None
            raise _not_reached(problem) from None
        if answer.status in (200, 201, 202):
            return answer
        refused = _refusal(answer)
        if refused is None:
            sentence = f"{_SERVICE} did not give a usable answer."
            if starts:
                raise ToolBroken(sentence, may_have_started=True)
            if answer.status == 503:
                wait = retry_after(answer.headers)
                raise _Refused(str(busy(_SERVICE, wait)), "later", passing=True, wait_seconds=wait)
            raise _Refused(sentence, "later", passing=True)
        if starts and answer.status == 422 and _says_key_used(answer):
            raise _KeyUsed(str(refused), "never")
        raise refused


# --- What an answer means


def _says_key_used(answer: Answer) -> bool:
    """Whether a 422 is about a key that an earlier request had, and not about this request. Only its words tell."""
    said = json.dumps(answer.json()).lower()
    return "idempotency" in said and "used" in said


def _join(mark: Path, kept: Path) -> bytes | None:
    """Mark that one more worker sends the kept request, and read it. None when it was deleted just now."""
    try:
        save(mark, b"")
    except WebProblem as full:
        raise ToolBroken(str(full), may_have_started=True) from None  # the one who wrote it may have a clip
    try:
        return kept.read_bytes()
    except FileNotFoundError:
        mark.unlink()
        return None


def _refusal(answer: Answer) -> _Refused | None:
    """The clear no in an answer: those that the documentation gives for a request that was not accepted. None for any
    other, server errors above all, since the work may be under way."""
    status = answer.status
    if status == 401 or (status == 403 and "no-store" in answer.headers.get("Cache-Control", "")):
        return _Refused(f"The key for {_SERVICE} was refused.", "never")
    if status == 403:
        return _Refused(f"There is not enough money in the {_SERVICE} account.", "later")
    if status == 404:
        return _Refused(f"{_SERVICE} does not offer this model to this account.", "never")
    if status in (400, 422):
        return _Refused(f"{_SERVICE} did not accept this order.", "never")
    if status == 423:
        return _Refused(f"{_SERVICE} has switched this model off for now.", "later", passing=True)
    if status == 429:
        wait = retry_after(answer.headers)
        return _Refused(str(busy(_SERVICE, wait)), "later", passing=True, wait_seconds=wait)
    return None


def _not_reached(problem: WebProblem) -> _Refused:
    if problem.kind == "not_allowed":
        return _Refused(str(problem), "never")
    return _Refused(str(problem), "later", passing=True, wait_seconds=problem.wait_seconds)


def _unknown(job_id: str, reason: str, wait_seconds: float | None = None) -> Job:
    return Job(job_id=job_id, state="unknown", reason=reason, wait_seconds=wait_seconds)


def _working(job_id: str) -> Job:
    return Job(job_id=job_id, state="working", wait_seconds=_LOOK_AGAIN_SECONDS)


def _done(job_id: str, clip: Path) -> Job:
    return Job(job_id=job_id, state="done", files=(MadeFile(path=clip, media_type=kind_of(clip) or "video/mp4"),))


def _failed(job_id: str, reason: str, again: Literal["now", "never"], charged: int | None = None) -> Job:
    return Job(job_id=job_id, state="failed", reason=reason, again=again, charged_micros=charged)


def _is_past(moment: object) -> bool:
    try:
        when = datetime.fromisoformat(moment) if isinstance(moment, str) else None
    except ValueError:
        return False
    return when is not None and when.tzinfo is not None and when < datetime.now(UTC)


# --- What an order becomes


def _way(order: ShotOrder) -> Way:
    if order.first_frame is not None:
        return "picture"
    return "characters" if order.pictures else "text"


def _pictures(order: ShotOrder, way: Way) -> list[PictureFile]:
    if way == "picture":
        return [picture for picture in (order.first_frame, order.last_frame) if picture is not None]
    return list(order.pictures) if way == "characters" else []


def _with_pictures(way: Way, addresses: list[str]) -> dict[str, Any]:
    if way == "picture":
        return dict(zip(("image_url", "end_image_url"), addresses, strict=False))
    return {"image_urls": addresses} if way == "characters" else {}


def _prompt(order: ShotOrder, way: Way) -> str:
    """The whole order in words, since the model has no other field for style, camera, cast or what to avoid."""
    parts = [order.wanted]
    places = {picture.sha256: number for number, picture in reversed(list(enumerate(order.pictures, start=1)))}
    for character in order.characters:
        shown = [f"image {places[sha]}" for sha in character.pictures if sha in places] if way == "characters" else []
        parts.append(f"{character.name}{' is shown in ' + ' and '.join(shown) if shown else ''}: {character.looks}")
    if order.style:
        parts.append(f"Style: {order.style}")
    camera = [_FRAMING[order.camera.framing]] if order.camera.framing else []
    camera += [_MOVES[order.camera.move]] if order.camera.move else []
    if camera:
        parts.append(f"Camera: {', '.join(camera)}")
    if order.avoid:
        parts.append(f"Do not show: {order.avoid}")
    return " ".join(part.strip().rstrip(".") + "." for part in parts)


def _usable_key(key: str) -> str:
    """The key itself if the service would take it, or else another that is always the same for it."""
    return key if re.fullmatch(r"[\x21-\x7e]{1,255}", key) else hashlib.sha256(key.encode()).hexdigest()

