"""What the tools that order clips from a video AI have in common: how an order is said in words, how a job is told, and
how a clip is ordered from a service that would film the same order twice (`FilmsOnce`)."""

from __future__ import annotations

import base64
import json
import logging
import math
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from salience.shared.wording import dollars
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
    SoundFile,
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

# From words alone, from a first picture, or with pictures of who and what is in it.
Way = Literal["text", "picture", "characters"]
CLIP_BYTES = 500_000_000
LOOK_AGAIN_SECONDS = 5.0
NOTHING: Mapping[Any, str] = MappingProxyType({})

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
_SHAPES = {"9:16": 9 / 16, "16:9": 16 / 9, "1:1": 1.0, "4:5": 4 / 5, "3:4": 3 / 4}


def way_of(order: ShotOrder) -> Way:
    if order.first_frame is not None:
        return "picture"
    return "characters" if order.pictures else "text"


def pictures_for(order: ShotOrder, way: Way) -> list[PictureFile]:
    if way == "picture":
        return [picture for picture in (order.first_frame, order.last_frame) if picture is not None]
    return list(order.pictures) if way == "characters" else []


def in_words(order: ShotOrder, way: Way, image: str = "image {}") -> str:
    """The whole order in words, since the models have no other field for style, camera, cast or what to avoid. `image`
    is how a picture is pointed to."""
    parts = [order.wanted]
    places = {picture.sha256: number for number, picture in reversed(list(enumerate(order.pictures, start=1)))}
    for character in order.characters:
        shown = [image.format(places[sha]) for sha in character.pictures if sha in places] if way == "characters" else []
        parts.append(f"{character.name}{' is shown in ' + ' and '.join(shown) if shown else ''}: {character.looks}")
    parts += _spoken(order)
    if order.style:
        parts.append(f"Style: {order.style}")
    camera = [_FRAMING[order.camera.framing]] if order.camera.framing else []
    camera += [_MOVES[order.camera.move]] if order.camera.move else []
    if camera:
        parts.append(f"Camera: {', '.join(camera)}")
    if order.avoid:
        parts.append(f"Do not show: {order.avoid}")
    return " ".join(part.strip().rstrip(".") + ("" if part.strip().endswith("”") else ".") for part in parts)


_UNBROKEN = "One continuous shot without a cut"  # a clip with one in it is refused, and it would be paid for all the same


def _spoken(order: ShotOrder) -> list[str]:
    """Who says what, and when. Whoever has a recording too is told of it by the tool, in the words of its service."""
    if not order.speech:
        return [_UNBROKEN]
    names = {one.character_id: one.name for one in order.characters}
    language = LANGUAGES.get(order.language.split("-")[0].casefold(), order.language)
    said = [
        f"At second {one.start_seconds:.1f} {names.get(one.speaker, one.speaker)} says in {language}: “{one.text}”"
        for one in order.speech
    ]
    only = f"{_UNBROKEN}. The lips of whoever speaks move with the words. Nobody says anything else. No music, no captions"
    # Below that stand the captions, and what a phone app lays over the picture.
    upper = ["Their faces stay in the upper half of the picture"] if order.aspect in ("9:16", "4:5") else []
    return [*said, *upper, only]


def cut_to(words: str, most: int) -> str:
    """The words, or as many whole sentences or at least whole words of them as fit."""
    if _length(words) <= most:
        return words
    kept = words
    while _length(kept) > most:
        kept = kept[: len(kept) - max(1, (_length(kept) - most) // 2)]
    for end in (". ", " "):
        if (at := kept.rfind(end)) > len(kept) // 2:
            return kept[: at + 1].strip()
    return kept


def _length(words: str) -> int:
    """As services count it, in the units of UTF-16."""
    return len(words.encode("utf-16-le")) // 2


def lasting(seconds: float, allowed: Sequence[int]) -> int | None:
    """The shortest length that the model makes and that is long enough, or None when there is none."""
    return min((one for one in allowed if one >= math.ceil(seconds - 1e-6)), default=None)


def shape_of(width: int, height: int) -> str:
    return min(_SHAPES, key=lambda name: abs(math.log(_SHAPES[name] * height / width)))


def said_of(
    order: ShotOrder, way: Way, duration: int, shape: str, *, seed: bool, lines: int, best: int, follows: bool = True
) -> list[str]:
    """What will differ from the order, each as a sentence. `follows` when a clip has the shape of its first picture."""
    differs = []
    if duration > order.seconds:
        differs.append(f"The clip is {duration} seconds long, a little longer than asked.")
    if way == "picture" and order.pictures:
        differs.append("It starts from the first picture, so the characters' own pictures are not used.")
    if way == "picture" and follows:
        differs.append("Its shape is that of the first picture.")
    elif shape != order.aspect:
        differs.append(f"It is made in the shape {shape} and has to be cut to {order.aspect}.")
    if order.seed is not None and not seed:
        differs.append("It takes no seed, so making it again gives another clip.")
    if lines < best:
        softer = "a little softer" if lines >= 720 else "soft, as a draft is"
        differs.append(f"It is made with {lines} lines, so it is {softer}.")
    return differs


# As the makers of these models name them in English.
LANGUAGES = {
    "ar": "Arabic", "bn": "Bengali", "de": "German", "en": "English", "es": "Spanish", "fr": "French", "gu": "Gujarati",
    "hi": "Hindi", "id": "Indonesian", "it": "Italian", "ja": "Japanese", "kn": "Kannada", "ko": "Korean",
    "ml": "Malayalam", "mr": "Marathi", "pa": "Punjabi", "pl": "Polish", "pt": "Portuguese", "ru": "Russian",
    "ta": "Tamil", "te": "Telugu", "th": "Thai", "tr": "Turkish", "uk": "Ukrainian", "ur": "Urdu", "vi": "Vietnamese",
    "zh": "Chinese",
}  # fmt: skip


# --- How a job stands


def working(job_id: str) -> Job:
    return Job(job_id=job_id, state="working", wait_seconds=LOOK_AGAIN_SECONDS)


def done(job_id: str, clip: Path, charged: int | None = None) -> Job:
    file = MadeFile(path=clip, media_type=kind_of(clip) or "video/mp4")
    return Job(job_id=job_id, state="done", files=(file,), charged_micros=charged)


def failed(job_id: str, reason: str, again: Literal["now", "later", "never"], charged: int | None = None) -> Job:
    return Job(job_id=job_id, state="failed", reason=reason, again=again, charged_micros=charged)


def unknown(service: str, job_id: str) -> Job:
    reason = f"It is not known what became of this order at {service}. Look into the account there."
    return Job(job_id=job_id, state="unknown", reason=reason)


# --- A clear no


class Refused(Exception):
    """The service said no, or was not reached, so nothing was started."""

    def __init__(
        self, sentence: str, again: Literal["now", "later", "never"], *, passing: bool = False, wait_seconds: float | None = None
    ) -> None:
        super().__init__(sentence)
        self.again = again
        self.passing = passing  # it is busy or down, or its account is empty, and the order itself is right
        self.wait_seconds = wait_seconds


def key_refused(service: str) -> Refused:
    return Refused(f"The key for {service} was refused.", "never")


def not_offered(service: str) -> Refused:
    return Refused(f"{service} does not offer this model to this account.", "never")


def not_accepted(service: str) -> Refused:
    return Refused(f"{service} did not accept this order.", "never")


def against_rules(service: str, what: str = "clip") -> Refused:
    return Refused(f"{service}'s own rules did not allow this {what}.", "never")


def no_credit(service: str) -> Refused:
    return Refused(f"There is not enough credit in the {service} account.", "later", passing=True)


def too_busy(service: str, answer: Answer) -> Refused:
    wait = retry_after(answer.headers)
    return Refused(str(busy(service, wait)), "later", passing=True, wait_seconds=wait)


# --- What a model takes, and who makes it


@dataclass(frozen=True)
class Speech:
    """What a maker says of people who speak in the picture."""

    languages: tuple[str, ...] = ()  # those that it names for spoken words; empty when it names none
    recordings: int = 0  # of voices that one order can carry
    dearer: Decimal = Decimal(1)  # how many times the price a second with sound takes


@dataclass(frozen=True)
class Quality:
    lines: int
    dollars: Decimal  # the most that a second without sound costs


@dataclass(frozen=True)
class Model[Q: Quality]:
    """What one model takes, from its maker's own pages."""

    name: str
    label: str
    seconds: tuple[int, ...]
    qualities: tuple[Q, ...]  # best first
    words: int  # letters that a description may have
    pictures: int = 0  # of the characters, at most
    last_frame: bool = True  # whether it can end on a given picture when it starts from one
    seed: bool = False
    mutes: bool = True  # whether it can be told to make no sound
    speech: Speech | None = None
    besides: Decimal = Decimal(0)  # dollars that a clip can cost beside its seconds


@dataclass(frozen=True)
class Maker[M]:
    """What is the same for all models of a service."""

    service: str
    tool_id: str
    named: str  # what a person is shown, with {} for the model
    key_name: str
    model_name: str
    models: tuple[M, ...]  # the first one is used where the owner chose none
    api: str
    file_hosts: tuple[str, ...]
    cancel: Literal["any_time", "before_it_runs", "never"]
    keeps_files_hours: int
    number: re.Pattern[str]  # how it numbers a job. A number becomes a part of an address, so it has to be one.
    picture_kinds: tuple[str, ...]
    picture_bytes: int
    bytes_in_all: int | None = None  # of all pictures in one order
    image: str = "image {}"  # how a description points to a picture
    as_recorded: str = (  # how a description points to a recording
        "Audio 1 is the recording of all that is said, at its moments: the people speak with these voices, these words and "
        "this timing."
    )
    follows_picture: bool = True  # whether a clip from a given picture has its shape, whatever was asked for


@dataclass(frozen=True)
class Made:
    """A finished clip: the address where it lies, or the clip itself."""

    clip: str | bytes
    charged: int | None = None


def seconds_from(first: int, last: int) -> tuple[int, ...]:
    return tuple(range(first, last + 1))


def as_data(file: PictureFile | SoundFile) -> str:
    return f"data:{kind_of(file.path)};base64,{as_text(file)}"


def as_text(file: PictureFile | SoundFile) -> str:
    return base64.b64encode(file.path.read_bytes()).decode()


def _speaks(speech: Speech | None) -> Literal["sound", "words"] | None:
    if speech is None:
        return None
    return "sound" if speech.recordings else "words"


# --- Ordering once


class FilmsOnce[M: Model[Any]](ABC):
    """A tool of a service that has nothing against the same order twice.

    So a mark is left before an order is sent, and when its answer is lost nobody sends it again: only the account
    itself can tell what became of it.
    """

    def __init__(
        self, maker: Maker[M], secrets: Mapping[str, str], *, base_url: str | None = None, identity: str = IDENTITY
    ) -> None:
        self._maker, self._service = maker, maker.service
        self._wanted_model = secrets.get(maker.model_name, "").strip() or maker.models[0].name
        found = next((model for model in maker.models if model.name == self._wanted_model), None)
        self._is_known, self._model = found is not None, found or maker.models[0]
        self._card = ToolCard(
            tool_id=maker.tool_id,
            version=f"1 with {self._model.name}",
            name=maker.named.format(self._model.label),
            ability="shot",
            origin="generated",
            limits=Limits(
                max_seconds=self._model.seconds[-1],
                aspects=("9:16", "16:9", "1:1", "4:5"),
                reference_images=self._model.pictures,
                first_frame=True,
                last_frame=self._model.last_frame,
                camera=True,
                seed=self._model.seed,
                speech=_speaks(self._model.speech),
            ),
            charge=Charge(kind="asked"),
            cancel=maker.cancel,
            same_key_same_job=False,
            keeps_files_hours=maker.keeps_files_hours,
            quiet_seconds=1800,
            secrets=(maker.key_name,),
            hosts=(urlsplit(maker.api).netloc, *maker.file_hosts),
        )
        key = secret(secrets, maker.key_name)
        self._key = self._signed(key) if key else None
        self._api = base_url or maker.api
        self._web = Web(self._service, self._card.hosts, test_url=base_url, identity=identity)

    @property
    def card(self) -> ToolCard:
        return self._card

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> str | None:
        try:
            left = await self._ready_now()
        except Refused as refused:
            return str(refused)
        return None if left is None or left > 0 else f"There is no credit left in the {self._service} account."

    # --- What each service has of its own

    def _signed(self, key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {key}"}

    @abstractmethod
    async def _ready(self) -> int | None:
        """Ask something that is free and needs the key. Gives what is left in the account, in micros, where it says so."""

    @abstractmethod
    def _shape(self, order: ShotOrder, quality: Any) -> str:
        """The closest shape that it makes, such as 3:4."""

    @abstractmethod
    def _fields(self, order: ShotOrder, way: Way, words: str, seconds: int, quality: Any) -> dict[str, Any]:
        """What stands in the request, but for the pictures."""

    @abstractmethod
    def _request(
        self, settings: Mapping[str, Any], way: Way, pictures: list[PictureFile], recording: SoundFile | None, key: str
    ) -> tuple[str, dict[str, Any]]:
        """The path and the body of an order. `settings` are those of its option. The people in the clip speak as in the
        `recording`, where there is one."""

    @abstractmethod
    def _number_in(self, said: dict[str, Any]) -> object:
        """The number of the job in the answer to an order."""

    @abstractmethod
    async def _standing(self, number: str) -> Job | Made | None:
        """How a job stands. None when the service does not know it."""

    @abstractmethod
    async def _stop(self, number: str) -> Cancelled: ...

    @abstractmethod
    def _refusal(self, answer: Answer) -> Refused | None:
        """The clear no in an answer. None for any other, server errors above all, since the work may be under way."""

    async def _find(self, key: str) -> str | None:
        """The number of an order whose answer was lost, where the service can be asked for it by our own name."""
        return None

    def _price(self, quality: Any, seconds: int, times: Decimal) -> int:
        """The most that a clip can cost, in micros. `times` is how much dearer its seconds are with sound."""
        most: Decimal = quality.dollars * times * seconds + self._model.besides
        return math.ceil(most * 1_000_000)

    # --- Planning

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, ShotOrder):
            return Plan(why_not="This tool only makes video clips.")
        why_not = self._beyond(order)
        if why_not is not None:
            return Plan(why_not=why_not)
        try:
            left = await self._ready_now()
        except Refused as refused:
            return Plan(why_not=str(refused), ask_again=refused.passing)
        options = [self._option(order, quality) for quality in self._model.qualities]
        kept = [option for option in options if left is None or (option.price_micros or 0) <= left]
        if not kept:
            has, takes = dollars(left or 0), dollars(min(option.price_micros or 0 for option in options))
            return Plan(why_not=f"The {self._service} account has {has} left, and this clip takes {takes}.", ask_again=True)
        return Plan(options=tuple(kept))

    async def _ready_now(self) -> int | None:
        if not self._is_known:
            raise Refused(f"{self._service} has no model {self._wanted_model} that is known here.", "never")
        return await self._ready()

    def _beyond(self, order: ShotOrder) -> str | None:
        model = self._model
        if order.seconds > model.seconds[-1]:
            return f"{model.label} makes clips of at most {model.seconds[-1]} seconds."
        if len(order.pictures) > model.pictures and order.first_frame is None:
            most = f"at most {model.pictures} picture" if model.pictures else "no picture"
            return f"{model.label} takes {most}{'' if model.pictures == 1 else 's'} of the characters."
        if order.last_frame is not None and order.first_frame is None:
            return f"{self._service} can end on a given picture only when it also starts from one."
        if order.last_frame is not None and not model.last_frame:
            return f"{model.label} can start from a given picture, but not end on one."
        return self._unfit(pictures_for(order, way_of(order)))

    def _unfit(self, pictures: list[PictureFile]) -> str | None:
        in_all, most = 0, self._maker.picture_bytes
        for picture in pictures:
            try:
                kind, size = kind_of(picture.path), picture.path.stat().st_size
            except OSError:
                kind, size = None, 0
            if kind not in self._maker.picture_kinds:
                return "One of the given pictures cannot be used."
            if size > most:
                return f"{self._service} takes pictures of at most {most / 1e6:g} MB, and one of these is larger."
            in_all += size
        if self._maker.bytes_in_all is not None and in_all > self._maker.bytes_in_all:
            return f"The given pictures are too large together for one order at {self._service}."
        return None

    def _option(self, order: ShotOrder, quality: Quality) -> Option:
        model, way = self._model, way_of(order)
        duration = lasting(order.seconds, model.seconds)
        assert duration is not None  # a longer one was refused
        if model.speech is None:
            order = order.model_copy(update={"speech": (), "speech_sound": None})
        said = self._said(order, way)
        if self._recording(order, way) is not None:
            said = f"{said} {self._maker.as_recorded}"
        words = cut_to(said, model.words)
        shape = self._shape(order, quality)
        differs = said_of(
            order, way, duration, shape, seed=model.seed, lines=quality.lines, best=model.qualities[0].lines,
            follows=self._maker.follows_picture,
        )  # fmt: skip
        if words != said:
            differs.append("Its description is too long for this model, so the end of it is left out.")
        if order.speech and model.speech is not None:
            language = order.language.split("-")[0].casefold()
            if model.speech.languages and language not in model.speech.languages:
                named = LANGUAGES.get(language, order.language)
                differs.append(f"Its maker does not name {named} among the languages that it speaks, so listen closely.")
            times = model.speech.dearer
        else:
            times = Decimal(1)
        return Option(
            settings={"model": model.name, "fields": self._fields(order, way, words, duration, quality)},
            price_micros=self._price(quality, duration, times),
            differs=tuple(differs),
            seconds=duration,
        )

    def _recording(self, order: ShotOrder, way: Way) -> SoundFile | None:
        """What the people in the clip are to speak like. No service takes it beside a first picture."""
        speech = self._model.speech
        return order.speech_sound if speech is not None and speech.recordings and way != "picture" else None

    def _said(self, order: ShotOrder, way: Way) -> str:
        return in_words(order, way, self._maker.image)

    # --- Making

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        mark, ticket = (out_dir / f"{what}-{file_tag(key)}.json" for what in ("sending", "accepted"))
        if ticket.is_file():
            return working(ticket.read_text("utf-8"))
        if not isinstance(option.settings.get("fields"), dict) or not isinstance(order, ShotOrder):
            return failed(key, "This plan was not made by this tool.", "never", 0)
        way = way_of(order)
        pictures = pictures_for(order, way)
        if (unfit := self._unfit(pictures)) is not None:
            return failed(key, unfit, "never", 0)
        path, body = self._request(option.settings, way, pictures, self._recording(order, way), key)
        if not save_first(mark, b"{}"):
            found = await self._found(key, ticket)  # it was sent before, and no answer is here
            return working(found) if found is not None else unknown(self._service, key)
        try:
            accepted = (await self._ask_api("POST", path, body, starts=True)).json()
        except Refused as refused:
            mark.unlink(missing_ok=True)
            return Job(
                job_id=key, state="failed", charged_micros=0, reason=str(refused), again=refused.again,
                wait_seconds=refused.wait_seconds,
            )  # fmt: skip
        number = self._number_in(accepted) if isinstance(accepted, dict) else None
        if not isinstance(number, str) or not self._maker.number.fullmatch(number):
            raise ToolBroken(f"{self._service} did not give a usable answer.", may_have_started=True)
        # The clip is ordered now. Without this file it is still followed, but a repeat could only say that it is unknown.
        with suppress(WebProblem):
            save(ticket, number.encode())
        return working(number)

    async def _found(self, key: str, ticket: Path) -> str | None:
        number = await self._find(key)
        if number is None or not self._maker.number.fullmatch(number):
            return None
        with suppress(WebProblem):
            save(ticket, number.encode())
        return number

    async def look(self, job_id: str, out_dir: Path) -> Job:
        mark, ticket = (out_dir / f"{what}-{file_tag(job_id)}.json" for what in ("sending", "accepted"))
        number: str | None = job_id
        if ticket.is_file():
            number = ticket.read_text("utf-8")
        elif mark.is_file():
            number = await self._found(job_id, ticket)
        if number is None:
            return unknown(self._service, job_id)
        if not self._maker.number.fullmatch(number):
            raise ToolBroken(f"This is not a job of {self._service}.")
        clip, bill = out_dir / f"clip-{file_tag(number)}.mp4", out_dir / f"clip-{file_tag(number)}.json"
        if clip.is_file():
            return done(job_id, clip, _billed(bill))
        standing = await self._standing(number)
        if standing is None:
            return Job(job_id=job_id, state="unknown", reason=f"{self._service} does not know this job.")
        if isinstance(standing, Made):
            return await self._collect(job_id, standing, clip, bill)
        return standing.model_copy(update={"job_id": job_id})

    async def _collect(self, job_id: str, made: Made, clip: Path, bill: Path) -> Job:
        part = clip.with_name(f"fetched-{uuid4().hex}")  # its own name, in case another worker is fetching it too
        try:
            if isinstance(made.clip, bytes):
                save(part, made.clip)
            else:
                await self._web.fetch(made.clip, part, limit=CLIP_BYTES)
            save(bill, json.dumps(made.charged).encode())
        except WebProblem as problem:
            sentence = str(problem)
            if problem.kind == "not_allowed" and isinstance(made.clip, str):
                sentence = "The clip is finished, but it is on a file server that this tool does not know yet."
                host = urlsplit(made.clip).hostname
                logger.warning("%s has a finished clip on %r, which is not among its file hosts", self._service, host)
            # The clip is made and paid for, and can still be fetched by a later look.
            raise ToolBroken(sentence, may_have_started=True) from None
        if not (kind_of(part) or "").startswith("video/"):
            part.unlink()
            return failed(job_id, f"What {self._service} sent is not a video.", "now", made.charged)
        part.replace(clip)
        return done(job_id, clip, made.charged)

    def _no_file(self, number: str, charged: int | None) -> Job:
        return failed(number, f"{self._service} says the clip is finished, but gave no file.", "now", charged)

    async def cancel(self, job_id: str) -> Cancelled:
        if not self._maker.number.fullmatch(job_id):
            raise self._not_known()  # the key of a start whose answer was lost, and not a number to cancel by
        return await self._stop(job_id)

    def _not_known(self) -> ToolBroken:
        return ToolBroken(f"It is not known whether {self._service} has this clip.", may_have_started=True)

    # --- Talking to it

    async def _told(
        self, path: str, *, params: Mapping[str, str] | None = None, limit: int = 8_000_000, seconds: float = 30
    ) -> dict[str, Any] | None:
        """What the service says of a job, or None when it does not know it."""
        try:
            answer = await self._web.ask(
                "GET", self._api + path, headers=self._key, params=params, limit=limit, seconds=seconds
            )
        except WebProblem as problem:
            raise ToolBroken(str(problem), may_have_started=True) from None
        if answer.status == 404:
            return None
        said = answer.json()
        if answer.status != 200 or not isinstance(said, dict):
            raise ToolBroken(str(self._refusal(answer) or self._unusable()), may_have_started=True)
        return said

    def _unusable(self) -> ToolBroken:
        return ToolBroken(f"{self._service} did not give a usable answer.", may_have_started=True)

    async def _ask_api(
        self, method: str, path: str, body: object = None, *, params: Mapping[str, str] | None = None, starts: bool = False
    ) -> Answer:
        """Send one request with the key. Raises Refused for a clear no.

        When it starts a clip, an unclear answer raises ToolBroken, since there may be one.
        """
        if self._key is None:
            raise Refused(f"There is no key for {self._service}.", "never")
        try:
            answer = await self._web.ask(method, self._api + path, headers=self._key, params=params, json=body, seconds=90)
        except WebProblem as problem:
            if starts and problem.sent:
                raise ToolBroken(str(problem), may_have_started=True) from None
            passing = problem.kind != "not_allowed"
            again: Literal["later", "never"] = "later" if passing else "never"
            raise Refused(str(problem), again, passing=passing, wait_seconds=problem.wait_seconds) from None
        if answer.status in (200, 201, 202):
            return answer
        refused = self._refusal(answer)
        if refused is not None:
            raise refused
        if starts:
            raise self._unusable()
        wait = retry_after(answer.headers)
        raise Refused(str(busy(self._service, wait, answer.status)), "later", passing=True, wait_seconds=wait)


def _billed(bill: Path) -> int | None:
    try:
        said = json.loads(bill.read_bytes())
    except (OSError, ValueError):
        return None
    return said if isinstance(said, int) else None
