"""Pixelfed, by its copy of the Mastodon API, which is older and differs where it matters.

So the order of steps, the notes and the looking are Mastodon's. A video can be attached to one post only, which is
what keeps it from being posted twice: the key is honoured by some versions only, and in different ways. There are no
posts that only one person or only people with a link can see, and many servers take no videos, which `problems` says
from the server's own answer.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, date, datetime
from typing import TypeVar

from salience.posting.contracts import (
    Limit,
    Notes,
    Numbers,
    PlaceBroken,
    PlaceCard,
    Post,
    Shown,
    Slides,
    Standing,
    Usable,
)
from salience.posting.places.files import picture_problem, unreadable
from salience.posting.places.mastodon import Mastodon, _never, _standing, _text
from salience.posting.places.mastodon_text import may_name_someone
from salience.posting.places.outside import Trouble, entries, found, secret, whole, word

T = TypeVar("T")
_SECRETS = ("PIXELFED_SERVER", "PIXELFED_TOKEN")
_SOURCE = "https://github.com/pixelfed/pixelfed/blob/v0.15.2/app/Http/Controllers/Api/ApiV1Controller.php"
_ONLY_EVERYONE = "Pixelfed has no posts that only you, or only people with the link, can see."


class Pixelfed(Mastodon):
    """Takes what Mastodon takes. `test_url` is a stand-in on this machine."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        pause_seconds: float = 3.0,
        patience_seconds: float = 300.0,
    ) -> None:
        super().__init__(
            {
                "MASTODON_SERVER": secret(settings, "PIXELFED_SERVER"),
                "MASTODON_TOKEN": secret(settings, "PIXELFED_TOKEN"),
            },
            test_url=test_url,
            clock=clock,
            pause_seconds=pause_seconds,
            patience_seconds=patience_seconds,
        )

    @property
    def card(self) -> PlaceCard:
        return PlaceCard(
            place_id="pixelfed",
            version="v1",
            name="Pixelfed",
            # Each server has its own numbers, so `problems` asks for them instead.
            limits=(Limit(name="who_can_see", value=("everyone",), source_url=_SOURCE, checked_on=date(2026, 12, 25)),),
            same_key_seconds=0,  # versions differ: some give the post back, some refuse the key
            can_take_down=True,
            gives_numbers=True,
            judged_by="likes",
            has_ai_label=False,
            # Its `context` gives the oldest 20 answers to a post and no more, so a part could pass for all of them.
            takes_replies=False,
            price_micros=0,
            secrets=_SECRETS,
            hosts=(self._host,) if self._host else (),
        )

    def shown(self, post: Post) -> Shown:
        text = _text(post)
        return Shown(title=None, text=text, title_length=0, text_length=len(text))  # every character counts there

    async def check(self) -> Usable:
        usable = await super().check()
        if usable.problem is not None:
            return usable.model_copy(update={"problem": _renamed(usable.problem)})
        try:
            answer = await self._signed("GET", "/api/v1/accounts/verify_credentials")
        except Trouble as trouble:
            return trouble.usable().model_copy(update={"problem": _renamed(str(trouble))})
        if found(answer.data, "locked") is True:
            return Usable(
                problem="The Pixelfed account is private, so its posts reach followers only. Make it public.",
                cause="needs_setup",
            )
        return usable

    async def problems(self, post: Post) -> tuple[str, ...]:
        return await _as_pixelfed(self._problems(post))

    async def _problems(self, post: Post) -> tuple[str, ...]:
        answer = await self._signed("GET", "/api/v1/instance")
        limits = found(answer.data, "configuration")
        most = whole(limits, "statuses", "max_characters")
        if answer.status != 200 or most is None:
            raise self._web.unreadable()
        said = []
        text = _text(post)
        if len(text) > most:
            said.append(f"The whole text is {len(text):,} characters long; this Pixelfed server allows {most:,}.")
        try:
            size = post.video.stat().st_size
        except OSError:
            raise unreadable("video") from None
        largest = whole(limits, "media_attachments", "video_size_limit")
        if largest is not None and size > largest:
            said.append(f"The video file has {size:,} bytes; this Pixelfed server allows {largest:,}.")
        if "video/mp4" not in entries(found(limits, "media_attachments", "supported_mime_types")):
            said.append("This Pixelfed server does not take MP4 videos.")
        if may_name_someone(text):
            said.append("The text may name someone with @, and Pixelfed would tell them.")
        if re.search(r"<(?!\s)", text):
            said.append("Pixelfed cuts off what follows a < sign. Put a space after it, or leave it out.")
        return (*said, *picture_problem(post))

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        if post.who_can_see != "everyone":
            return Standing(state="refused", reason=_ONLY_EVERYONE, again="never")
        return _told(await _as_pixelfed(super().send(post, key, notes)))

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        return _told(await _as_pixelfed(super().look(post, key, notes, handle, since)))

    async def remove(self, handle: str) -> Standing:
        return _told(await _as_pixelfed(super().remove(handle)))

    async def numbers(self, handle: str) -> Numbers:
        return await _as_pixelfed(super().numbers(handle))

    def handle_at(self, address: str) -> str | None:
        post = re.fullmatch(r"https://([^/?#]+)/p/([\w.-]+)/(\d+)/?(?:[?#].*)?", address, re.ASCII)
        if post is None or self._host is None or post[1].lower() != self._host:
            return None
        return f"{self._host}/@{post[2]}/{post[3]}"

    async def _upload(self, post: Post) -> str | Standing:
        try:
            video = post.video.open("rb")
        except OSError:
            raise unreadable("video") from None
        with video:
            # The first version of this call is on every server and takes no picture of its own.
            answer = await self._signed(
                "POST",
                "/api/v1/media",
                form={"description": post.title},
                files={"file": ("video.mp4", video, "video/mp4")},
            )
        if answer.status in (413, 422, 451):
            return _never("The Pixelfed server did not accept the video file.")
        media = word(answer.data, "id")
        if answer.status not in (200, 202) or media is None:
            raise self._web.unreadable()
        return media

    async def _post(
        self, post: Post | Slides, text: str, key: str, media: str, notes: Notes, *, first: bool
    ) -> Standing:
        try:
            answer = await self._signed(
                "POST",
                "/api/v1/statuses",
                # The video is part of the key: an old server holds a key for an hour even when nothing was made.
                headers={"Idempotency-Key": hashlib.sha256(f"{key} {media}".encode()).hexdigest()},
                form={"status": _text(post) if isinstance(post, Post) else text, "media_ids[]": [media], "visibility": "public"},
            )
        except Trouble as trouble:
            if first and not trouble.sent:
                await notes.write("sent", "")
            raise
        if answer.status in (400, 409, 422):
            if not first:
                standing = await self._search(post, media, notes, None)
                if standing.state != "not_there":
                    return standing
            # 409: the earlier call is still at work. A kept key: an old server, which says no more than that.
            if answer.status == 409 or "idempotency" in (word(answer.data, "error") or "").lower():
                raise Trouble("The Pixelfed server is still holding an earlier try of this post.", sent=True)
            await notes.write("sent", "")
            return _never("The Pixelfed server did not accept the post.")
        status, name = word(answer.data, "id"), word(answer.data, "account", "username")
        if answer.status != 200 or status is None or name is None:
            raise self._web.unreadable()
        handle = f"{self._host}/@{name}/{status}"
        await notes.write("post", handle)
        return _standing(handle, answer.data)


def _renamed(sentence: str) -> str:
    """The sentences that are shared with Mastodon name it, so here they are given their own network."""
    return sentence.replace("Mastodon", "Pixelfed")


async def _as_pixelfed(call: Awaitable[T]) -> T:
    try:
        return await call
    except PlaceBroken as broken:
        broken.args = (_renamed(str(broken)),)
        raise


def _told(standing: Standing) -> Standing:
    return standing if standing.reason is None else standing.model_copy(update={"reason": _renamed(standing.reason)})
