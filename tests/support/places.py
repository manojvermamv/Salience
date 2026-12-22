"""Stand-in places and posts for tests of posting. Nothing here talks to anything outside this process."""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from salience.posting.contracts import Notes, Numbers, PlaceCard, Post, Shown, Standing, Usable


class Clock:
    """A clock that stands still until a test moves it."""

    def __init__(self, now: datetime = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def forward(self, **time: float) -> None:
        self.now += timedelta(**time)


def make_post(folder: Path, **changes: Any) -> Post:
    """A post with a real, unique video file, so that posts of different tests are never the same video."""
    if "video" not in changes:
        content = uuid4().bytes
        video = folder / f"{uuid4().hex}.mp4"
        video.write_bytes(content)
        changes = {"video": video, "video_sha256": hashlib.sha256(content).hexdigest(), **changes}
    fields: dict[str, Any] = {
        "seconds": 30.0,
        "aspect": "9:16",
        "title": "Why bees dance",
        "text": "They tell each other the way.",
        "language": "en",
        "made_with_ai": True,
        "who_can_see": "everyone",
    }
    return Post(**{**fields, **changes})


ACCOUNT = "Bee Channel"
LIVE = Standing(state="live", handle="1", address="https://paper.example/1", who_can_see="everyone")
DELIVERED = Standing(state="delivered", handle="1")
NOT_THERE = Standing(state="not_there")
UNKNOWN = Standing(state="unknown")
REMOVED = Standing(state="removed")


def refused(reason: str = "Paper does not take videos of bees.", again: Any = "never", **more: Any) -> Standing:
    return Standing(state="refused", reason=reason, again=again, **more)


def make_card(**changes: Any) -> PlaceCard:
    fields: dict[str, Any] = {
        "place_id": "paper",
        "version": "1",
        "name": "Paper",
        "same_key_seconds": 0,
        "can_take_down": True,
        "gives_numbers": True,
        "has_ai_label": True,
        "price_micros": 0,
    }
    return PlaceCard(**{**fields, **changes})


Answer = Standing | BaseException | Callable[[], Awaitable[Standing]]


class ScriptedPlace:
    """A place that answers what a test tells it to: each answer once, the last one again and again.

    An answer can be an error, which is raised, or a function, which is awaited while the call is going on.
    """

    def __init__(self, *, send: Answer | list[Answer] = LIVE, look: Answer | list[Answer] = LIVE, **card: Any) -> None:
        self.card = make_card(**card)
        self.answers: dict[str, list[Answer]] = {"remove": [REMOVED]}
        self.now_send(send)
        self.now_look(look)
        self.usable: Usable | BaseException = Usable(account=ACCOUNT)
        self.says: tuple[str, ...] | BaseException = ()
        self.calls: list[str] = []
        self.keys: list[str] = []
        self.notes_seen: list[dict[str, str]] = []
        self.handles: list[str | None] = []
        self.since: list[datetime] = []

    def now_send(self, answers: Answer | list[Answer]) -> None:
        self.answers["send"] = answers if isinstance(answers, list) else [answers]

    def now_look(self, answers: Answer | list[Answer]) -> None:
        self.answers["look"] = answers if isinstance(answers, list) else [answers]

    def now_remove(self, answers: Answer | list[Answer]) -> None:
        self.answers["remove"] = answers if isinstance(answers, list) else [answers]

    def count(self, call: str) -> int:
        return self.calls.count(call)

    async def _answer(self, call: str) -> Standing:
        self.calls.append(call)
        answers = self.answers[call]
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, Standing) else await answer()

    async def check(self) -> Usable:
        self.calls.append("check")
        if isinstance(self.usable, BaseException):
            raise self.usable
        return self.usable

    def shown(self, post: Post) -> Shown:
        return Shown(title=post.title, text=post.text, title_length=len(post.title), text_length=len(post.text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        self.calls.append("problems")
        if isinstance(self.says, BaseException):
            raise self.says
        return self.says

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        self.keys.append(key)
        self.notes_seen.append(await notes.read())
        await notes.write("try", str(len(self.keys)))
        return await self._answer("send")

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        self.handles.append(handle)
        self.since.append(since)
        return await self._answer("look")

    async def remove(self, handle: str) -> Standing:
        return await self._answer("remove")

    async def numbers(self, handle: str) -> Numbers:
        raise NotImplementedError

    async def aclose(self) -> None:
        return None
