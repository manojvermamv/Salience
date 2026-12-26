"""What the services have in common that answer an order with the finished thing: voices, music and ears.

They have no way to ask for the same thing again without paying again. So an order is noted before it is sent. If its
answer is lost, nothing is ever sent again under the same key, and the job is reported as unknown.
"""

from __future__ import annotations

import base64
import binascii
import re
import wave
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from salience.studio.contracts import (
    Cancelled,
    EarAnswer,
    EarOrder,
    Job,
    MadeFile,
    ToolBroken,
    ToolCard,
    VoiceOrder,
    WordTime,
)
from salience.studio.tools.filming import Refused
from salience.studio.tools.http import (
    Answer,
    Web,
    WebProblem,
    file_tag,
    kind_of,
    room_for,
    save,
    save_first,
    secret,
)

_ANSWER_BYTES = 60_000_000
# Makes the finished job of a key from a good answer, with its file in the folder.
Keep = Callable[[str, Answer, Path], Job]
OWN_SPEED = "It speaks at its own speed, so the wish for another is left out."
_ENDINGS = {"audio/mpeg": "mp3", "audio/wav": "wav"}


class AnswersAtOnce(ABC):
    """The key, what refusals mean, and paying at most once for a key."""

    def __init__(
        self, card: ToolCard, service: str, secrets: Mapping[str, str], *, api: str, base_url: str | None, identity: str
    ) -> None:
        self._card, self._service = card, service
        assert urlsplit(api).netloc in card.hosts
        key = secret(secrets, card.secrets[0])
        self._key = self._signed(key) if key else None
        self._api = base_url or api
        self._web = Web(service, card.hosts, test_url=base_url, identity=identity)

    @property
    def card(self) -> ToolCard:
        return self._card

    async def aclose(self) -> None:
        await self._web.aclose()

    # --- What each service has of its own

    @abstractmethod
    def _signed(self, key: str) -> dict[str, str]:
        """The headers that carry the key."""

    @abstractmethod
    async def _ready(self) -> None:
        """Ask something that is free and needs the key. Raises Refused when nothing can be ordered now."""

    @abstractmethod
    def _refusal(self, answer: Answer) -> Refused | None:
        """The clear no in an answer: those that the documentation gives for a request that was not accepted. None for
        any other, server errors above all, since the work may have been done and charged."""

    # --- The calls that are the same for all

    async def check(self) -> str | None:
        try:
            await self._ready()
        except Refused as refused:
            return str(refused)
        return None

    async def look(self, job_id: str, out_dir: Path) -> Job:
        result, noted = _notes(job_id, out_dir)
        if result.is_file():
            return Job.model_validate_json(result.read_bytes())
        if noted.is_file():
            return Job(job_id=job_id, state="unknown", reason=f"It is not known whether {self._service} made this.")
        return Job(
            job_id=job_id,
            state="failed",
            charged_micros=0,
            reason=f"This was not sent to {self._service} yet.",
            again="now",
        )

    async def cancel(self, job_id: str) -> Cancelled:
        # There is a job number only once the answer has come.
        return Cancelled(result="too_late")

    # --- Talking to it

    def _signature(self) -> dict[str, str]:
        if self._key is None:
            raise Refused(f"There is no key for {self._service}.", "never")
        return self._key

    async def _ask_free(self, path: str, params: Mapping[str, str] | None = None) -> Answer:
        signature = self._signature()
        try:
            answer = await self._web.ask("GET", self._api + path, params=params, headers=signature)
        except WebProblem as problem:
            raise _not_reached(problem) from None
        if answer.status != 200:
            raise self._refusal(answer) or self._unusable()
        return answer

    def _unusable(self) -> Refused:
        return Refused(f"{self._service} did not give a usable answer.", "later", passing=True)

    async def _pay_once(
        self,
        key: str,
        price_micros: int | None,
        out_dir: Path,
        path: str,
        *,
        keep: Keep,
        json: Mapping[str, Any] | None = None,
        content: tuple[str, bytes] | None = None,  # its type and itself, where the order is not JSON
        params: Mapping[str, str] | None = None,
        seconds: float,
    ) -> Job:
        """Send a request that costs money, unless one was already sent under this key or its price is not known."""
        result, noted = _notes(key, out_dir)
        if result.is_file():
            return Job.model_validate_json(result.read_bytes())
        sent = ToolBroken(f"It is not known whether {self._service} already made this.", may_have_started=True)
        if noted.is_file():
            raise sent  # before anything that could end as a refusal
        try:
            headers = dict(self._signature())
            if price_micros is None:
                raise Refused(f"{self._service} did not say what this would cost.", "never")
            try:
                room_for(out_dir, _ANSWER_BYTES)
            except WebProblem as full:
                raise Refused(str(full), "later") from None
            if not save_first(noted, b"{}"):
                raise sent
            if content is not None:
                headers["Content-Type"] = content[0]
            try:
                answer = await self._web.ask(
                    "POST",
                    self._api + path,
                    params=params,
                    headers=headers,
                    json=json,
                    content=content[1] if content is not None else None,
                    limit=_ANSWER_BYTES,
                    seconds=seconds,
                )
            except WebProblem as problem:
                if problem.sent:
                    raise ToolBroken(str(problem), may_have_started=True) from None
                noted.unlink()
                raise _not_reached(problem) from None
            if answer.status != 200:
                refused = self._refusal(answer)
                if refused is None:
                    raise ToolBroken(f"{self._service} did not give a usable answer.", may_have_started=True)
                noted.unlink()
                raise refused
        except Refused as refused:
            return refused_job(key, refused)
        try:
            job = keep(key, answer, out_dir)
            save(result, job.model_dump_json().encode())
        except WebProblem as full:
            raise ToolBroken(str(full), may_have_started=True) from None  # made and paid for, but not kept
        return job

    async def _not_sent(self, key: str, out_dir: Path, why: Refused) -> Job:
        """The answer to a start that cannot be sent now. If it was sent before, that is what is told."""
        before = await self.look(key, out_dir)
        return before if before.state != "failed" else refused_job(key, why)

    def _sound(
        self,
        key: str,
        text: object,
        out_dir: Path,
        kind: str,
        *,
        words: tuple[WordTime, ...] = (),
        charged: int | None = None,
    ) -> Job:
        """The finished job for a sound that came as text."""
        try:
            sound = base64.b64decode(text if isinstance(text, str) else "", validate=True)
        except (binascii.Error, ValueError):
            sound = b""
        return self._finished(key, sound, out_dir, kind, words=words, charged=charged)

    def _finished(
        self,
        key: str,
        sound: bytes,
        out_dir: Path,
        kind: str,
        *,
        words: tuple[WordTime, ...] = (),
        charged: int | None = None,
    ) -> Job:
        path = out_dir / f"sound-{file_tag(key)}.{_ENDINGS[kind]}"
        save(path, sound)
        if kind_of(path) != kind:
            path.unlink()
            # It answered yes, so this was most likely paid for.
            raise ToolBroken(f"{self._service} sent no usable sound.", may_have_started=True)
        files = (MadeFile(path=path, media_type=kind),)
        return Job(job_id=key, state="done", files=files, words=words, charged_micros=charged)


def language_of(order: VoiceOrder | EarOrder) -> str:
    """The language alone, without a country: "hi" of "hi-IN"."""
    return re.split("[-_]", order.language.lower())[0]


def left_out(order: VoiceOrder) -> Iterator[str]:
    """What a voice that takes neither a speed nor what is said around the text would leave out of an order."""
    if order.speed != 1.0:
        yield OWN_SPEED
    if order.before or order.after:
        yield "It is not told what is said before and after, so that is left out."
    if order.seed is not None:
        yield "It says a line a little differently each time, so the seed is left out."


def held_inside(words: tuple[WordTime, ...], seconds: float) -> tuple[WordTime, ...]:
    """The words, with no time after the end of the sound."""
    last = max(0, round(seconds * 1000))
    return tuple(
        word.model_copy(update={"start_ms": min(word.start_ms, last), "end_ms": min(word.end_ms, last)}) for word in words
    )


def seconds_of(sound: Path) -> float | None:
    """How long a sound for an ear is, which the studio always gives as WAV. None when it cannot be read."""
    try:
        with wave.open(str(sound), "rb") as file:
            return file.getnframes() / file.getframerate() or None
    except (OSError, EOFError, wave.Error, ZeroDivisionError):
        return None


NO_SOUND = "This sound cannot be read."


def as_form(fields: Mapping[str, str], sound: bytes) -> tuple[str, bytes]:
    """A form with a WAV file in it, with its type."""
    mark = uuid4().hex
    parts = [
        f'--{mark}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, value in fields.items()
    ]
    head = 'Content-Disposition: form-data; name="file"; filename="sound.wav"\r\nContent-Type: audio/wav'
    whole = b"".join([*parts, f"--{mark}\r\n{head}\r\n\r\n".encode(), sound, f"\r\n--{mark}--\r\n".encode()])
    return f"multipart/form-data; boundary={mark}", whole


def word_times(found: Iterable[tuple[object, object, object]]) -> tuple[WordTime, ...]:
    """Words with their seconds, as an ear gives them. None at all when one of them has no time that can be right."""
    words: list[WordTime] = []
    for text, start, end in found:
        if not isinstance(text, str) or not isinstance(start, int | float) or not isinstance(end, int | float):
            return ()
        if not 0 <= start <= end < 100_000:  # which nothing that is no number is
            return ()
        if text.strip():
            words.append(WordTime(text=text.strip(), start_ms=round(start * 1000), end_ms=round(end * 1000)))
    return tuple(words)


def heard_job(key: str, text: str, words: tuple[WordTime, ...], charged: int | None) -> Job:
    answer = EarAnswer(text=text, words=words)
    return Job(job_id=key, state="done", answer=answer.model_dump(mode="json"), charged_micros=charged)


def refused_job(key: str, refused: Refused) -> Job:
    """What became of an order that was not taken: it certainly cost nothing."""
    return Job(
        job_id=key,
        state="failed",
        charged_micros=0,
        reason=str(refused),
        again=refused.again,
        wait_seconds=refused.wait_seconds,
    )


def _not_reached(problem: WebProblem) -> Refused:
    if problem.kind == "not_allowed":
        return Refused(str(problem), "never")
    return Refused(str(problem), "later", passing=True, wait_seconds=problem.wait_seconds)


def _notes(key: str, out_dir: Path) -> tuple[Path, Path]:
    """Where the end of a job is kept, and the note that its request is being sent."""
    return out_dir / f"result-{file_tag(key)}.json", out_dir / f"sent-{file_tag(key)}.json"
