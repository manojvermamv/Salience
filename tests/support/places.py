"""Stand-in places and posts for tests of posting. Nothing here talks to anything outside this process."""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from salience.posting.contracts import (
    Limit,
    Notes,
    Numbers,
    PlaceBroken,
    PlaceCard,
    Post,
    Picture,
    Shown,
    ShownWords,
    Slides,
    Standing,
    Usable,
    Words,
)
from salience.posting.places.threads import missing, partly, put_there, take_all_back, there
from support.place_contract import Case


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


def make_words(*parts: str, **changes: Any) -> Words:
    """Words that no other test posts, unless it gives them."""
    fields: dict[str, Any] = {"language": "en", "made_with_ai": False, "who_can_see": "everyone", **changes}
    return Words(parts=parts or (f"Bees dance to tell the way. {uuid4().hex}",), **fields)


# A real JPEG file of 1 by 1, so that whatever looks at a picture finds one.
JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgy"
    "PC4zNDL/wAALCAABAAEBAREA/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEG"
    "E1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKT"
    "lJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/9oACAEBAAA/APn+v//Z"
)


def make_slides(folder: Path, *says: str, **changes: Any) -> Slides:
    """Slides with real picture files, whose words no other test posts unless it gives them."""
    says = says or ("Why bees dance", f"Bees dance to tell the way. {uuid4().hex}\nHive Notes", "Sources\n2. Hive Notes")
    folder.mkdir(parents=True, exist_ok=True)
    pictures = []
    for text in says:
        # Bytes behind the end of a JPEG are not looked at, so each is a file of its own.
        content = JPEG + uuid4().bytes
        file = folder / f"{uuid4().hex}.jpg"
        file.write_bytes(content)
        pictures.append(Picture(file=file, sha256=hashlib.sha256(content).hexdigest(), says=text))
    fields: dict[str, Any] = {
        "title": "Why bees dance", "text": f"Why bees dance {uuid4().hex}", "language": "en", "made_with_ai": True, "who_can_see": "everyone",
    }
    return Slides(slides=tuple(pictures), **{**fields, **changes})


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
        await notes.may_post()
        return await self._answer("send")

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        self.handles.append(handle)
        self.since.append(since)
        return await self._answer("look")

    def handle_at(self, address: str) -> str | None:
        return paper_handle(address)

    async def remove(self, handle: str) -> Standing:
        return await self._answer("remove")

    async def numbers(self, handle: str) -> Numbers:
        raise NotImplementedError

    async def aclose(self) -> None:
        return None


# --- A small service, and two good places that use it in the two ways real services allow


REMEMBERED = 3600  # for how many seconds after its first use the service knows a key again


class TakesWords(ScriptedPlace):
    """A place that takes words too, and threads unless it is told otherwise. It answers about them as about a video."""

    def __init__(self, *, most: int = 300, **card: Any) -> None:
        limit = Limit(
            name="post_characters", value=most, source_url="https://paper.example/rules", checked_on=date(2026, 12, 25)
        )
        super().__init__(**{"takes_text": True, "takes_threads": True, "limits": (limit,), **card})
        self.posted: list[Words] = []

    def shown_words(self, words: Words) -> ShownWords:
        first, *rest = words.parts if self.card.takes_threads else (words.text,)
        parts = (f"{first}\n\nMade with AI" if words.made_with_ai else first, *rest)
        return ShownWords(parts=parts, lengths=tuple(len(part) for part in parts))

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        return await self.problems(words)  # type: ignore[arg-type]

    async def send_words(self, words: Words, key: str, notes: Notes) -> Standing:
        self.posted.append(words)
        return await self.send(words, key, notes)  # type: ignore[arg-type]

    async def look_words(
        self, words: Words, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        return await self.look(words, key, notes, handle, since)  # type: ignore[arg-type]


class TakesSlides(TakesWords):
    """A place that takes slides too, 20 of them unless it is told otherwise."""

    def __init__(self, *, slides: int = 20, most: int = 300, **card: Any) -> None:
        def limit(name: Any, value: int) -> Limit:
            return Limit(name=name, value=value, source_url="https://paper.example/rules", checked_on=date(2026, 12, 25))

        limits = (limit("post_characters", most), limit("slides", slides), limit("slides_characters", most), limit("slide_bytes", 1_000_000))
        super().__init__(**{"takes_slides": True, "limits": limits, **card})
        self.shown_as_pictures: list[Slides] = []

    def shown_slides(self, slides: Slides) -> ShownWords:
        text = f"{slides.text}\n\nMade with AI" if slides.made_with_ai else slides.text
        return ShownWords(parts=(text,), lengths=(len(text),))

    async def slides_problems(self, slides: Slides) -> tuple[str, ...]:
        return await self.problems(slides)  # type: ignore[arg-type]

    async def send_slides(self, slides: Slides, key: str, notes: Notes) -> Standing:
        self.shown_as_pictures.append(slides)
        return await self.send(slides, key, notes)  # type: ignore[arg-type]

    async def look_slides(self, slides: Slides, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        return await self.look(slides, key, notes, handle, since)  # type: ignore[arg-type]


class PaperDown(Exception):
    """The connection to the service broke. Whether it did what was asked is not known."""


@dataclass
class PaperService:
    """What exists outside, whatever happens to the program that uses it."""

    token: str = field(default_factory=lambda: f"paper-token-{uuid4().hex}")
    account: str = ACCOUNT
    posts: dict[str, dict[str, Any]] = field(default_factory=dict)
    drafts: dict[str, str | None] = field(default_factory=dict)  # draft -> the post made of it
    keys: dict[str, tuple[str, float]] = field(default_factory=dict)  # key -> its post, and when it was first used
    now: float = 0  # seconds on the service's own clock
    writes: int = 0
    down: bool = False
    lose_answer: bool = False
    keep_removed: bool = False
    counts: bool = True
    calls_to_publish: int = 0
    meets: dict[int, str] = field(default_factory=dict)  # which call to publish meets what: `lost` or `refused`

    def _open(self, token: str) -> None:
        if self.down:
            raise PaperDown(f"no answer to the call with {token}")
        if token != self.token:
            raise PermissionError("wrong token")

    def who(self, token: str) -> str:
        self._open(token)
        return self.account

    def draft(self, token: str) -> str:
        self._open(token)
        self.writes += 1
        draft = f"draft-{uuid4().hex}"
        self.drafts[draft] = None
        return draft

    def draft_became(self, token: str, draft: str) -> str | None:
        self._open(token)
        return self.drafts[draft]

    def publish(
        self, token: str, title: str, *, draft: str | None = None, key: str | None = None, answers: str | None = None
    ) -> str:
        self._open(token)
        self.writes += 1
        self.calls_to_publish += 1
        meets = self.meets.pop(self.calls_to_publish, "")
        if meets == "refused":
            raise ValueError("no such words here")
        if key is not None and key in self.keys and self.now - self.keys[key][1] < REMEMBERED:
            return self.keys[key][0]
        post = f"post-{uuid4().hex}"
        self.posts[post] = {"title": title, "live": False, "answers": answers}
        if draft is not None:
            self.drafts[draft] = post
        if key is not None:
            self.keys[key] = (post, self.now)
        if self.lose_answer or meets == "lost":
            self.lose_answer = False
            raise PaperDown(f"no answer to the call with {token}")
        return post

    def read(self, token: str, post: str) -> dict[str, Any] | None:
        self._open(token)
        return self.posts.get(post)

    def titled(self, token: str, title: str) -> list[str]:
        self._open(token)
        return [post for post, content in self.posts.items() if content["title"] == title]

    def delete(self, token: str, post: str) -> None:
        self._open(token)
        self.writes += 1
        if not self.keep_removed:
            self.posts.pop(post, None)


def paper_address(post: str) -> str:
    return f"https://paper.example/{post}"


def paper_handle(address: str) -> str | None:
    site, _, post = address.partition("paper.example/")
    return post if site == "https://" and post else None


class PaperPlace:
    """Makes a draft first and notes it, so a send can go on and its outcome can be asked."""

    def __init__(self, service: PaperService, **card: Any) -> None:
        self.service = service
        self.token = service.token
        self.card = make_card(judged_by="likes", secrets=("PAPER_TOKEN",), **card)

    async def check(self) -> Usable:
        try:
            return Usable(account=self.service.who(self.token))
        except PaperDown:
            return Usable(problem="Paper cannot be reached.", cause="passing")

    def shown(self, post: Post) -> Shown:
        return Shown(title=post.title, text=post.text, title_length=len(post.title), text_length=len(post.text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        return ()

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        draft = (await notes.read()).get("draft")
        try:
            if draft is None:
                draft = self.service.draft(self.token)
                await notes.write("draft", draft)
            made = self.service.draft_became(self.token, draft)
        except PaperDown:
            raise PlaceBroken("Paper cannot be reached.") from None
        try:
            if made is None:
                await notes.may_post()  # Raises after a stop, and when another worker may be at it by now.
                made = self.service.publish(self.token, post.title, draft=draft)
        except PaperDown:
            raise PlaceBroken("Paper stopped answering.", may_have_sent=True) from None
        return self._standing(made)

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        try:
            return self._standing(handle) if handle else await self._search(post, key, notes)
        except PaperDown:
            raise PlaceBroken("Paper cannot be reached.") from None

    async def _search(self, post: Post, key: str, notes: Notes) -> Standing:
        draft = (await notes.read()).get("draft")
        made = self.service.draft_became(self.token, draft) if draft else None
        return self._standing(made) if made else NOT_THERE

    def _standing(self, handle: str) -> Standing:
        found = self.service.read(self.token, handle)
        if found is None:
            return NOT_THERE
        return Standing(state="live" if found["live"] else "delivered", handle=handle, address=paper_address(handle))

    def handle_at(self, address: str) -> str | None:
        return paper_handle(address)

    async def remove(self, handle: str) -> Standing:
        try:
            self.service.delete(self.token, handle)
            return self._standing(handle)
        except PaperDown:
            raise PlaceBroken("Paper cannot be reached.") from None

    async def numbers(self, handle: str) -> Numbers:
        try:
            found = self.service.read(self.token, handle)
        except PaperDown:
            raise PlaceBroken("Paper cannot be reached.") from None
        return Numbers(read_at=datetime.now(UTC), likes=3 if found and self.service.counts else None)

    async def aclose(self) -> None:
        return None


class KeyedPaperPlace(PaperPlace):
    """Sends in one call with a key that the service knows again. Without its answer it cannot tell which is ours."""

    def __init__(self, service: PaperService, **card: Any) -> None:
        super().__init__(service, **{"same_key_seconds": 3000, **card})

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        await notes.may_post()  # Raises after a stop, and when another worker may be at it by now.
        try:
            return self._standing(self.service.publish(self.token, post.title, key=key))
        except PaperDown:
            raise PlaceBroken("Paper stopped answering.", may_have_sent=True) from None

    async def _search(self, post: Post, key: str, notes: Notes) -> Standing:
        alike = self.service.titled(self.token, post.title)
        if not alike:
            return NOT_THERE
        return Standing(state="unknown", could_be=tuple(paper_address(one) for one in alike[:5]))


class WordPaperPlace(KeyedPaperPlace):
    """Takes words and threads, each part with a key of its own. The handle of a thread is the ids of its posts."""

    def __init__(self, service: PaperService, **card: Any) -> None:
        limit = Limit(name="post_characters", value=300, source_url="https://paper.example/rules", checked_on=date(2026, 12, 25))
        super().__init__(service, **{"takes_text": True, "takes_threads": True, "limits": (limit,), **card})

    def shown_words(self, words: Words) -> ShownWords:
        return ShownWords(parts=words.parts, lengths=tuple(len(part) for part in words.parts))

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        return ()

    async def send_words(self, words: Words, key: str, notes: Notes) -> Standing:
        async def make(part_key: str, text: str, before: tuple[str, ...]) -> str | Standing:
            try:
                return self.service.publish(
                    self.token, text, key=part_key, answers=before[-1] if before else None
                )
            except PaperDown:
                raise PlaceBroken("Paper stopped answering.", may_have_sent=True) from None
            except ValueError:
                return refused()

        made = await put_there(words.parts, key, notes, "Paper", make=make, take_back=self._take_back)
        return made if isinstance(made, Standing) else self._of(made)

    async def take_back_words(self, words: Words, key: str, notes: Notes) -> Standing:
        return await take_all_back(len(words.parts), notes, "Paper", take_back=self._take_back)

    async def _take_back(self, post: str) -> bool:
        try:
            self.service.delete(self.token, post)
            return self.service.read(self.token, post) is None
        except PaperDown:
            raise PlaceBroken("Paper cannot be reached.") from None

    def _of(self, ids: tuple[str, ...]) -> Standing:
        standing = self._standing(ids[0])
        return standing if standing.handle is None else standing.model_copy(update={"handle": " ".join(ids)})

    async def look_words(self, words: Words, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        try:
            if handle is not None:
                ids = self._all_from(handle.split()[0])
                standing = self._of(ids)
                if standing.state == "not_there" or len(ids) == len(words.parts):
                    return standing
                return standing.model_copy(update={"reason": missing("Paper", len(ids), len(words.parts))})
            ids = await there(notes, len(words.parts))
            if len(ids) == len(words.parts):
                return self._of(ids)
            if ids:
                return partly("Paper", len(ids), len(words.parts), address=paper_address(ids[0]))
            alike = self.service.titled(self.token, words.parts[0])
        except PaperDown:
            raise PlaceBroken("Paper cannot be reached.") from None
        return Standing(state="unknown", could_be=tuple(map(paper_address, alike[:5]))) if alike else NOT_THERE

    def _all_from(self, first: str) -> tuple[str, ...]:
        """A post and those that hang under it, one under the other."""
        ids = [first]
        while under := [post for post, content in self.service.posts.items() if content["answers"] == ids[-1]]:
            ids.append(under[0])
        return tuple(ids)

    async def remove(self, handle: str) -> Standing:
        ids = handle.split()
        for post in reversed(ids[1:]):
            await super().remove(post)
        return await super().remove(ids[0])

    async def numbers(self, handle: str) -> Numbers:
        return await super().numbers(handle.split()[0])


class PaperCase(Case):
    """The stand-in service as the shared suite needs it."""

    def __init__(self, folder: Path) -> None:
        self.service = PaperService()
        self.post = make_post(folder)
        self.words = make_words("Bees dance.", "They tell the way.", "The others follow.")
        self.secrets = (self.service.token,)

    def posts(self) -> int:
        return len(self.service.posts)

    def writes(self) -> int:
        return self.service.writes

    async def finish(self) -> None:
        for post in self.service.posts.values():
            post["live"] = True

    def is_live(self) -> bool:
        return all(post["live"] for post in self.service.posts.values())

    async def pass_time(self, seconds: float) -> None:
        self.service.now += seconds

    async def lose_answer(self) -> None:
        self.service.lose_answer = True

    async def meets(self, call: int, what: Literal["lost", "refused"]) -> None:
        self.service.meets[self.service.calls_to_publish + call] = what

    async def thread(self) -> list[str]:
        by_parent = {post["answers"]: (name, post["title"]) for name, post in self.service.posts.items()}
        texts, at = [], by_parent.get(None)
        while at is not None:
            texts.append(at[1])
            at = by_parent.get(at[0])
        return texts

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        text = self.post.parts[0] if isinstance(self.post, Words) else self.post.title
        self.service.posts["another"] = {"title": text, "live": True, "answers": None}
        return paper_address("another")

    async def other_account(self) -> None:
        self.service.account = "Wasp Channel"

    async def keep_removed(self) -> None:
        self.service.keep_removed = True

    async def forget_numbers(self) -> None:
        self.service.counts = False
