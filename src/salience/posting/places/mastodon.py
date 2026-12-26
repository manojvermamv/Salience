"""Mastodon, by the API every server of it has.

The video is uploaded first and is no post yet. The post is made in one call that carries a key: for an hour the server
answers the same key with the same post. After that hour the video itself tells: a server lists which post carries it,
or still offers it unused. So a post that was sent once is found again, or this place says that it cannot tell.

Words have no video to be known by. A later part of a thread is found again as this account's own answer to the part
before it, with the same words. For a first post the same words are only a hint, since anybody can write them twice.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import re
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from datetime import UTC, date, datetime, timedelta
from html import unescape
from typing import IO, Any, Literal
from uuid import uuid4

import httpx

from salience.posting.contracts import (
    Comment,
    Limit,
    NotAllowedNow,
    Notes,
    Numbers,
    PlaceBroken,
    PlaceCard,
    Post,
    Shown,
    ShownWords,
    Slides,
    Standing,
    Usable,
    WhoCanSee,
    Words,
)
from salience.posting.places.files import picture_problem, picture_type, slides_problem, unreadable
from salience.posting.places.mastodon_text import characters, hashtag, may_name_someone, plain
from salience.posting.places.outside import (
    Answer,
    Trouble,
    Web,
    entries,
    found,
    paragraphs,
    secret,
    whole,
    word,
)
from salience.posting.kinds import part_note
from salience.posting.places.threads import TakeBack, missing, not_there, partly, put_there, take_all_back, there

_SERVER = "The Mastodon server"
_SECRETS = ("MASTODON_SERVER", "MASTODON_TOKEN")
_RIGHTS = ("read:statuses", "write:media", "write:statuses")

# "Idempotency keys are stored for up to 1 hour", says docs.joinmastodon.org/methods/statuses/. Ten minutes are left
# for clocks that differ and for a request that takes long.
_SAME_KEY = timedelta(minutes=50)

# "Quiet public" is not offered as "with the link": such a post is on the profile and in every follower's home feed.
_VISIBILITY: Mapping[WhoCanSee, str] = {"only_me": "direct", "everyone": "public"}
_WHO: Mapping[str, WhoCanSee] = {"direct": "only_me", "public": "everyone", "unlisted": "everyone"}

_OTHER_ACCOUNT = "The post is on another Mastodon account than the one connected now."

# The default of a server, https://docs.joinmastodon.org/user/posting/. The name of the person answered counts too,
# and a server with another number says no to a reply that is too long.
_REPLY_LIMIT = 500
_MOST_COMMENTS = 200
_MOST_LISTED = 40  # of an account's posts in one answer, https://docs.joinmastodon.org/methods/accounts/#statuses

# Each server sets its own limit and tells it, and `words_problems` asks for it before every send. 500, the default,
# would keep the owner of a server that allows more from using it. So the card has the most that `Words` can hold.
_LONGEST_WORDS = 10_000
# A server says itself how many pictures it takes and how long the words of each may be. These are what its page shows.
_PICTURES, _DESCRIPTION = 4, 1_500
_INSTANCE_LIMITS: tuple[
    tuple[Literal["post_characters", "slides", "slides_characters", "slide_words"], int, int], ...
] = (
    ("post_characters", _LONGEST_WORDS, 25),
    ("slides", _PICTURES, 26),
    ("slides_characters", _LONGEST_WORDS, 26),
    ("slide_words", _DESCRIPTION, 26),
)
_AI_LABEL = "Made with AI."  # Mastodon has no label for this, so the text says it

_NO_LINK_ONLY = Standing(
    state="refused", reason="Mastodon has no posts that only people with the link can see.", again="never"
)
_LOST = "The last answer from the Mastodon server was lost, and it can no longer be asked for."
_WIDTH = ("direct", "private", "unlisted", "public")  # from the narrowest to the widest


class Mastodon:
    """`test_url` is a stand-in on this machine. `patience_seconds` is how long one send waits for the server to get a
    video ready before it leaves the rest for later."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        pause_seconds: float = 3.0,
        patience_seconds: float = 300.0,
    ) -> None:
        self._server_given = secret(settings, "MASTODON_SERVER")
        self._host = _host(self._server_given)
        self._token = secret(settings, "MASTODON_TOKEN")
        self._web = Web(_SERVER, self.card.hosts, test_url=test_url)
        self._clock = clock
        self._pause_seconds = pause_seconds
        self._patience_seconds = patience_seconds

    @property
    def card(self) -> PlaceCard:
        return PlaceCard(
            place_id="mastodon",
            version="v1",
            name="Mastodon",
            # Each server has its own numbers, so `problems` asks for them instead.
            limits=(
                Limit(
                    name="who_can_see",
                    value=tuple(_VISIBILITY),
                    source_url="https://docs.joinmastodon.org/user/posting/",
                    checked_on=date(2026, 12, 23),
                ),
                Limit(
                    name="reply_characters",
                    value=_REPLY_LIMIT,
                    source_url="https://docs.joinmastodon.org/user/posting/",
                    checked_on=date(2026, 12, 25),
                ),
                *(
                    Limit(
                        name=name,
                        value=value,
                        source_url="https://docs.joinmastodon.org/methods/instance/#v2",
                        checked_on=date(2026, 12, day),
                    )
                    for name, value, day in _INSTANCE_LIMITS
                ),
            ),
            same_key_seconds=int(_SAME_KEY.total_seconds()),
            can_take_down=True,
            gives_numbers=True,
            judged_by="likes",  # it counts no views
            has_ai_label=False,
            takes_picture=True,
            takes_replies=True,
            takes_text=True,
            takes_threads=True,
            takes_slides=True,
            price_micros=0,
            secrets=_SECRETS,
            hosts=(self._host,) if self._host else (),
        )

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> Usable:
        try:
            _, name = await self._account()
            rights = await self._rights()
        except Trouble as trouble:
            return trouble.usable()
        if rights is not None and not all({right, right.split(":")[0]} & rights for right in _RIGHTS):
            return Usable(
                problem="The connection to Mastodon lacks a right it needs: to read posts, to upload media and to "
                "write posts.",
                cause="needs_setup",
            )
        return Usable(account=name)

    def shown(self, post: Post) -> Shown:
        text = _text(post)
        return Shown(title=None, text=text, title_length=0, text_length=characters(text))

    async def _limits(self) -> object:
        """The server's own numbers. Signed, because some servers show nothing at all to others."""
        answer = await self._signed("GET", "/api/v2/instance")
        limits: object = found(answer.data, "configuration")
        if answer.status != 200 or whole(limits, "statuses", "max_characters") is None:
            raise self._web.unreadable()
        return limits

    async def problems(self, post: Post) -> tuple[str, ...]:
        limits = await self._limits()
        text = _text(post)
        said = _too_long("The whole text", text, limits)
        try:
            size = post.video.stat().st_size
        except OSError:
            raise unreadable("video") from None
        largest = whole(limits, "media_attachments", "video_size_limit")
        if largest is not None and size > largest:
            said.append(f"The video file has {size:,} bytes; this Mastodon server allows {largest:,}.")
        kinds = entries(found(limits, "media_attachments", "supported_mime_types"))
        if kinds and "video/mp4" not in kinds:
            said.append("This Mastodon server does not take MP4 videos.")
        said += _names_someone(post.who_can_see, text)
        return (*said, *picture_problem(post))

    def shown_words(self, words: Words) -> ShownWords:
        first, *rest = words.parts
        parts = (paragraphs(first, _AI_LABEL if words.made_with_ai else ""), *rest)
        return ShownWords(parts=parts, lengths=tuple(map(characters, parts)))

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        limits = await self._limits()
        parts = self.shown_words(words).parts
        said = []
        for number, text in enumerate(parts, 1):
            said += _too_long("The post" if len(parts) == 1 else f"Part {number} of the thread", text, limits)
        return (*said, *_names_someone(words.who_can_see, *parts))

    def shown_slides(self, slides: Slides) -> ShownWords:
        text = _beside(slides)
        return ShownWords(parts=(text,), lengths=(characters(text),))

    async def slides_problems(self, slides: Slides) -> tuple[str, ...]:
        limits, text, count = await self._limits(), _beside(slides), len(slides.slides)
        said = _too_long("The text beside the slides", text, limits)
        most = whole(limits, "statuses", "max_media_attachments") or _PICTURES
        if count > most:
            said.append(f"There are {count} slides; this Mastodon server allows {most} pictures in one post.")
        kinds = entries(found(limits, "media_attachments", "supported_mime_types"))
        if kinds and "image/jpeg" not in kinds:
            said.append("This Mastodon server does not take JPEG pictures.")
        largest = whole(limits, "media_attachments", "image_size_limit")
        longest = whole(limits, "media_attachments", "description_limit") or _DESCRIPTION
        for number, slide in enumerate(slides.slides, 1):
            try:
                size = slide.file.stat().st_size
            except OSError:
                raise unreadable("picture") from None
            if largest is not None and size > largest:
                said.append(f"The picture of slide {number} has {size:,} bytes; this Mastodon server allows {largest:,}.")
            if len(slide.says) > longest:
                said.append(
                    f"The words of slide {number} are {len(slide.says):,} characters long; this Mastodon server allows "
                    f"{longest:,}."
                )
        said += _names_someone(slides.who_can_see, text)
        return (*said, *slides_problem(slides))

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        return await self._send_one(post, _text(post), key, notes, lambda media: self._ready_video(post, media, notes))

    async def send_slides(self, slides: Slides, key: str, notes: Notes) -> Standing:
        return await self._send_one(
            slides, _beside(slides), key, notes, lambda media: self._ready_slides(slides, media, notes)
        )

    async def _send_one(
        self,
        post: Post | Slides,
        text: str,
        key: str,
        notes: Notes,
        ready_media: Callable[[str | None], Awaitable[str | Standing]],
    ) -> Standing:
        """Make one post of what is uploaded. The note `media` has the number of each file, with a space between them."""
        if post.who_can_see not in _VISIBILITY:
            return _NO_LINK_ONLY
        async with _honest(notes):
            kept = await notes.read()
            if "post" in kept:
                return await self._where_it_stands(kept["post"])
            media, before = kept.get("media"), kept.get("sent")
            if media and before and self._clock() - datetime.fromisoformat(before) >= _SAME_KEY:
                # The server may no longer know the key, so a second call could make a second post.
                standing = await self._search(post, media, notes, None)
                if standing.state != "not_there":
                    return standing
                before = None
            if not media or not before:
                ready = await ready_media(media)
                if isinstance(ready, Standing):
                    return ready
                media = ready
            try:
                await notes.may_post()
            except NotAllowedNow:
                if not before:
                    await self._drop(media, notes)
                raise
            if not before:
                await notes.write("sent", self._clock().isoformat())  # from here on there can be a post
            return await self._post(post, text, key, media, notes, first=not before)

    async def _drop(self, media: str, notes: Notes) -> None:
        """Take back files that no post was made of. A server that cannot do this clears them away after a while."""
        await notes.write("media", "")
        with suppress(PlaceBroken):
            for number in media.split():
                await self._signed("DELETE", f"/api/v1/media/{number}")

    async def _post(
        self, post: Post | Slides, text: str, key: str, media: str, notes: Notes, *, first: bool
    ) -> Standing:
        try:
            answer = await self._signed(
                "POST",
                "/api/v1/statuses",
                headers=_known_by(key),
                form={"media_ids[]": media.split(), **_said(post, text)},
            )
        except Trouble as trouble:
            if first and not trouble.sent:
                await notes.write("sent", "")
            raise
        if answer.status == 422:
            if not first:
                # It may be the earlier post that is in the way, when the server forgot the key early.
                standing = await self._search(post, media, notes, None)
                if standing.state != "not_there":
                    return standing
            await notes.write("sent", "")
            return _never("The Mastodon server did not accept the post.")
        status, name = word(answer.data, "id"), word(answer.data, "account", "username")
        if answer.status != 200 or status is None or name is None:
            raise self._web.unreadable()
        handle = f"{self._host}/@{name}/{status}"
        await notes.write("post", handle)
        return _standing(handle, answer.data)

    async def _ready_video(self, post: Post, media: str | None, notes: Notes) -> str | Standing:
        """The number of the uploaded video once a post can carry it, or why there will be none."""
        state = "gone" if not media else await self._media(media)
        if not media or state == "gone":  # a video that no post uses is cleared away after a while
            uploaded = await self._upload(post)
            if isinstance(uploaded, Standing):
                return uploaded
            media, state = uploaded, "working"
            await notes.write("media", media)
        if state == "working":
            state = await self._done_with(media, "video")
        if state != "ready":
            return _never("The Mastodon server could not read the video file.")
        return media

    async def _done_with(self, media: str, what: str) -> Literal["ready", "broken", "gone"]:
        """What became of an uploaded file once the server is done with it."""
        loop = asyncio.get_running_loop()
        until = loop.time() + self._patience_seconds
        while (state := await self._media(media)) == "working":
            if loop.time() >= until:
                raise Trouble(f"The Mastodon server is still working on the {what}.")
            await asyncio.sleep(self._pause_seconds)
        return state

    async def _ready_slides(self, slides: Slides, media: str | None, notes: Notes) -> str | Standing:
        """The numbers of all uploaded pictures once a post can carry them, or why there will be none. Those that an
        earlier try uploaded are used, unless the server has cleared one away."""
        kept = (media or "").split()
        if "gone" in [await self._media(number) for number in kept]:
            kept = []
        for slide in slides.slides[len(kept) :]:
            try:
                content = await asyncio.to_thread(slide.file.read_bytes)
            except OSError:
                raise unreadable("picture") from None
            files: dict[str, tuple[str, IO[bytes], str]] = {"file": ("slide.jpg", io.BytesIO(content), "image/jpeg")}
            uploaded = await self._upload_files(files, slide.says, "picture")
            if isinstance(uploaded, Standing):
                return uploaded
            kept.append(uploaded)
            await notes.write("media", " ".join(kept))
        for number in kept:
            if await self._done_with(number, "pictures") != "ready":
                return _never("The Mastodon server could not read a picture.")
        return " ".join(kept)

    async def _upload(self, post: Post) -> str | Standing:
        opened: list[IO[bytes]] = []
        try:
            for path, kind in ((post.video, "video"), (post.picture, "picture")):
                try:
                    opened += [] if path is None else [path.open("rb")]
                except OSError:
                    raise unreadable(kind) from None
            files = {"file": ("video.mp4", opened[0], "video/mp4")}
            if post.picture is not None:
                kept_as = picture_type(post.picture) or "image/jpeg"
                files["thumbnail"] = (f"picture.{kept_as.rpartition('/')[2]}", opened[1], kept_as)
            # There are no captions on Mastodon. The description is what a screen reader says instead of the video.
            return await self._upload_files(files, post.title, "video")
        finally:
            for file in opened:
                file.close()

    async def _upload_files(self, files: Mapping[str, tuple[str, IO[bytes], str]], description: str, what: str) -> str | Standing:
        answer = await self._signed("POST", "/api/v2/media", form={"description": description}, files=files)
        if answer.status in (413, 422):
            return _never(f"The Mastodon server did not accept the {what} file.")
        media = word(answer.data, "id")
        if answer.status not in (200, 202) or media is None:
            raise self._web.unreadable()
        return media

    async def _media(self, media: str) -> Literal["ready", "working", "broken", "gone"]:
        """What became of an uploaded video. `gone` is also the answer for one that a post carries."""
        answer = await self._signed("GET", f"/api/v1/media/{media}")
        if answer.status == 200:
            return "ready"
        if answer.status == 206:
            return "working"
        if answer.status == 422:
            return "broken"
        if answer.status == 404:
            return "gone"
        raise self._web.unreadable()

    # --- Words

    async def send_words(self, words: Words, key: str, notes: Notes) -> Standing:
        if words.who_can_see not in _VISIBILITY:
            return _NO_LINK_ONLY
        parts = self.shown_words(words).parts
        first: object = None  # the first post as the server gave it, when it was made just now

        async def make(part_key: str, text: str, before: tuple[str, ...]) -> str | Standing:
            nonlocal first
            made = await self._part(_said(words, text), part_key, parts, before, notes)
            if isinstance(made, dict) and not before:
                first = made
            return made if isinstance(made, (str, Standing)) else str(made["id"])

        async with _honest(notes):
            tried = _tried(await notes.read(), len(await there(notes, len(parts))) + 1)
            # Looked for even while the key is good: should the server have forgotten it early, no second one is made,
            # and a part that is noted is taken down with the others after a stop.
            lost = await self._settle(parts, notes)
            if lost is not None and lost.state == "not_there":  # so what comes now is a first try again
                await notes.write("sent", "")
                await not_there(notes)
            elif lost is not None and tried is not None and self._clock() - tried >= _SAME_KEY:
                return lost

            made = await put_there(parts, key, notes, "Mastodon", make=make, take_back=self._back(notes))
            if isinstance(made, Standing):
                return made
            handle = f"{_prefix((await self._account())[1])}/{' '.join(made)}"
            return await self._where_it_stands(handle) if first is None else _standing(handle, first)

    def _back(self, notes: Notes) -> TakeBack:
        async def take_back(number: str) -> bool:
            await self._delete(number)
            gone = await self._status(f"{_prefix((await self._account())[1])}/{number}") is None
            if gone:
                await notes.write("sent", "")
            return gone

        return take_back

    async def take_back_words(self, words: Words, key: str, notes: Notes) -> Standing:
        parts = self.shown_words(words).parts
        async with _honest(notes):
            lost = await self._settle(parts, notes)
            if lost is not None and lost.state == "unknown":
                return lost
            if len(await there(notes, len(parts))) == len(parts):
                return await self.look_words(words, key, notes, None, self._clock())
            return await take_all_back(len(parts), notes, "Mastodon", take_back=self._back(notes))

    async def _part(
        self, said: dict[str, str | list[str]], key: str, parts: Sequence[str], before: tuple[str, ...], notes: Notes
    ) -> dict[str, object] | str | Standing:
        """Make one part. Gives it as the server does, or its id when an earlier try had made it."""
        number = len(before) + 1
        again = _tried(await notes.read(), number) is not None
        if not again:
            await notes.write("sent", f"{number} {self._clock().isoformat()}")  # from here on it can be there
        if before:
            said["in_reply_to_id"] = before[-1]
        try:
            answer = await self._signed("POST", "/api/v1/statuses", headers=_known_by(key), form=said)
        except Trouble as trouble:
            if not again and not trouble.sent:
                await notes.write("sent", "")
            raise
        if answer.status == 404 and before and not again:
            await notes.write("sent", "")
            sentence = "A part of the thread was taken down while the rest was on its way."
            return Standing(state="refused", reason=sentence, again="later")
        if answer.status == 422:
            if again:
                # The server does not know the key, but the part can be there all the same.
                lost = await self._settle(parts, notes)
                if lost is None:
                    return (await there(notes, number))[-1]
                if lost.state == "unknown":
                    raise Trouble(_LOST)
            await notes.write("sent", "")
            return _never("The Mastodon server did not accept the post.")
        if answer.status != 200 or not isinstance(answer.data, dict) or word(answer.data, "id") is None:
            raise self._web.unreadable()
        return answer.data

    async def _settle(self, parts: Sequence[str], notes: Notes) -> Standing | None:
        """Look for the part that was sent and never answered for. None when there is none, or when it is found and
        noted. Otherwise `not_there`, or `unknown` with what could be it."""
        ids = await there(notes, len(parts))
        tried = _tried(await notes.read(), len(ids) + 1)
        if tried is None:
            return None
        text = parts[len(ids)]
        if not ids:
            # A server may write words otherwise than they were sent, so any post made since then could be this one.
            since = await self._own_since(tried)
            if not since:
                return Standing(state="not_there")
            alike = [each for each in since if _reads(each) == _bare(text)]
            could_be = tuple(filter(None, map(_address, alike or since)))[:5]
            return Standing(state="unknown", could_be=could_be, reason=_LOST)
        under = await self._own_under(ids[-1])
        answers = [each for each in under or () if word(each, "in_reply_to_id") == ids[-1]]
        for each in answers:
            if _reads(each) == _bare(text):
                await notes.write(part_note(len(ids) + 1), word(each, "id") or "")
                return None
        if under is not None and not answers:
            return Standing(state="not_there")
        # Other words of our own in its place, or nothing to look under any more.
        only = await self._only(ids, len(parts), why="The answer to the next one was lost, so it may be there too.")
        return only.model_copy(update={"could_be": (*only.could_be, *filter(None, map(_address, answers)))[:5]})

    async def _only(self, ids: Sequence[str], of: int, *, why: str = "") -> Standing:
        """What to say of a thread that was not finished. `why` tells of a doubt that remains when all of it is gone."""
        statuses = await self._statuses(f"{_prefix((await self._account())[1])}/{' '.join(ids)}")
        if any(status is not None for status in statuses):
            return partly("Mastodon", len(ids), of, why=why, address=_address(statuses[0]))
        return Standing(state="unknown", reason=_LOST) if why else Standing(state="not_there")

    async def _own_since(self, since: datetime) -> list[object]:
        """What this account posted since then, answers left out, or its newest posts when there were more than one list
        holds."""
        _, statuses = await self._own_posts(only_media=False)
        recent = [status for status in statuses if _made_since(status, since)]
        first_ones = [status for status in recent if word(status, "in_reply_to_id") is None]
        return first_ones or (recent if len(recent) >= _MOST_LISTED else [])

    async def _own_under(self, number: str) -> list[object] | None:
        """What this account wrote under a post, at any depth. None when the post is gone."""
        under = await self._under(number)
        if under is None:
            return None
        own = (await self._account())[0]
        return [status for status in under if word(status, "account", "id") == own]

    async def look_words(
        self, words: Words, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        parts = self.shown_words(words).parts
        async with _honest(notes):
            if handle is not None:
                return await self._where_it_stands(await self._with_all_parts(handle, parts), len(parts))
            lost = await self._settle(parts, notes)
            if lost is not None and lost.state == "unknown":
                return lost
            ids = await there(notes, len(parts))
            if len(ids) == len(parts):
                return await self._where_it_stands(f"{_prefix((await self._account())[1])}/{' '.join(ids)}")
            if ids:
                return (await self._only(ids, len(parts))).model_copy(update={"can_go_on": True})
            alike = [each for each in await self._own_since(since) if _reads(each) == _bare(parts[0])] if lost is None else []
            could_be = tuple(filter(None, map(_address, alike)))[:5]
            return Standing(state="unknown", could_be=could_be) if could_be else Standing(state="not_there")

    async def _with_all_parts(self, handle: str, parts: Sequence[str]) -> str:
        """The handle with the later parts too, where it came from the address of the first one. Only answers with the
        very words of the thread belong to it."""
        ids = _ids(handle)
        if len(ids) >= len(parts) or not await self._is_own(handle):
            return handle
        under = await self._own_under(ids[0]) or []
        for text in parts[len(ids) :]:
            following = (
                word(each, "id") for each in under
                if word(each, "in_reply_to_id") == ids[-1] and _reads(each) == _bare(text)
            )
            found_one = next(following, None)
            if found_one is None:
                break
            ids.append(found_one)
        return f"{handle.rpartition('/')[0]}/{' '.join(ids)}"

    # --- Looking

    async def look_slides(
        self, slides: Slides, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        return await self._look(slides, notes, handle, since)

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        return await self._look(post, notes, handle, since)

    async def _look(self, post: Post | Slides, notes: Notes, handle: str | None, since: datetime) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            handle = handle if handle is not None else kept.get("post")
            if handle is not None:
                return await self._where_it_stands(handle)
            if kept.get("sent") and kept.get("media"):
                return await self._search(post, kept["media"], notes, since)
            alike = _alike(post, (await self._own_posts())[1], since)
            return Standing(state="unknown", could_be=alike) if alike else Standing(state="not_there")

    async def _search(self, post: Post | Slides, media: str, notes: Notes, since: datetime | None) -> Standing:
        """Find a post whose answer was lost, by an uploaded file that only it can carry."""
        media = media.split()[0]
        name, statuses = await self._own_posts()
        for status in statuses:
            if media in (word(file, "id") for file in entries(found(status, "media_attachments"))):
                handle = f"{name}/{word(status, 'id')}"
                await notes.write("post", handle)
                return _standing(handle, status)
        if await self._media(media) != "gone":
            return Standing(state="not_there")
        return Standing(
            state="unknown",
            could_be=_alike(post, statuses, since),
            reason=_LOST,
        )

    async def _own_posts(self, *, only_media: bool = True) -> tuple[str, list[object]]:
        """How handles of this account begin, and its last 40 posts: those with media, or all but answers to others."""
        number, name = await self._account()
        answer = await self._signed(
            "GET",
            f"/api/v1/accounts/{number}/statuses",
            params={
                "limit": str(_MOST_LISTED),
                "only_media" if only_media else "exclude_replies": "true",
                "exclude_reblogs": "true",
            },
        )
        if answer.status != 200 or not isinstance(answer.data, list):
            raise self._web.unreadable()
        return _prefix(name), answer.data

    async def _where_it_stands(self, handle: str, count: int | None = None) -> Standing:
        """`count` is how many posts there should be, when the handle may name fewer."""
        if not await self._is_own(handle):
            # Another account or another server may not see this post, which does not mean that it is gone.
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        statuses = await self._statuses(handle)
        left = [status for status in statuses if status is not None]
        if not left:
            return Standing(state="not_there")
        standing, whole_is = _standing(handle, left[0]), count or len(statuses)
        if len(left) < whole_is:
            return standing.model_copy(update={"reason": missing("Mastodon", len(left), whole_is)})
        return standing

    async def _is_own(self, handle: str) -> bool:
        return handle.rpartition("/")[0].lower() == _prefix((await self._account())[1]).lower()

    async def _statuses(self, handle: str) -> list[object]:
        """Every post that a handle names, as `_status` gives it."""
        start = handle.rpartition("/")[0]
        return [await self._status(f"{start}/{number}") for number in _ids(handle)]

    async def _status(self, handle: str) -> object:
        """A post as the server describes it, or None when this account sees none. Of a thread it is the first one."""
        if handle.split("/")[0] != self._connected():
            return None  # the number could be somebody else's post here
        answer = await self._signed("GET", f"/api/v1/statuses/{_ids(handle)[0]}")
        if answer.status == 404:
            return None
        if answer.status != 200 or word(answer.data, "id") is None:
            raise self._web.unreadable()
        return answer.data

    def handle_at(self, address: str) -> str | None:
        """The post at an address of the configured server. One that it only shows for another server is not its own."""
        post = re.fullmatch(
            r"https://([^/?#]+)/(?:@(\w+)|users/(\w+)/statuses)/(\d+)/?(?:[?#].*)?", address, re.ASCII
        )
        if post is None or self._host is None or post[1].lower() != self._host:
            return None
        return f"{self._host}/@{post[2] or post[3]}/{post[4]}"

    async def remove(self, handle: str) -> Standing:
        if not await self._is_own(handle):
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        for number in reversed(_ids(handle)):  # the last part first, so that none is left under one that is gone
            await self._delete(number)
        standing = await self._where_it_stands(handle)
        if standing.state == "not_there":
            return Standing(state="removed")
        return standing.model_copy(update={"reason": "The Mastodon server still has the post."})

    async def _delete(self, number: str) -> None:
        answer = await self._signed("DELETE", f"/api/v1/statuses/{number}", params={"delete_media": "true"})
        if answer.status not in (200, 404):
            raise self._web.unreadable()

    async def numbers(self, handle: str) -> Numbers:
        """Likes and shares are those of a thread's first post, since one person can like every part. Comments are those
        under all of its parts."""
        first, *later = await self._statuses(handle)
        answers = [whole(status, "replies_count") for status in (first, *later)]
        # The server counts a part as an answer to the one before, unless it is a direct one.
        own = sum(word(status, "visibility") in ("public", "unlisted") for status in later)
        known = [count for count in answers if count is not None]
        return Numbers(
            read_at=self._clock(),
            likes=whole(first, "favourites_count"),
            comments=max(0, sum(known) - own) if len(known) == len(answers) else None,
            shares=whole(first, "reblogs_count"),
        )

    async def there_since(self, handle: str) -> datetime | None:
        """When the server says that the post was made."""
        try:
            return datetime.fromisoformat(word(await self._status(handle), "created_at") or "")
        except ValueError:
            return None

    # --- Comments

    async def comments(self, handle: str) -> tuple[Comment, ...]:
        if not await self._is_own(handle):
            raise Trouble(_OTHER_ACCOUNT)
        posts = _ids(handle)
        under = await self._under(posts[0])
        if under is None:
            raise Trouble("The Mastodon server no longer has this post.")
        number, name = await self._account()
        said = [self._comment(status, posts, number, name) for status in under if word(status, "id") not in posts]
        said.sort(key=lambda one: one.written_at or datetime.min.replace(tzinfo=UTC))
        return tuple(said[-_MOST_COMMENTS:])

    async def _under(self, number: str) -> list[object] | None:
        """Every answer under a post, and those under them. None when the post is gone."""
        answer = await self._signed("GET", f"/api/v1/statuses/{number}/context")
        if answer.status == 404:
            return None
        under = found(answer.data, "descendants")
        if answer.status != 200 or not isinstance(under, list):
            raise self._web.unreadable()
        return under

    def _comment(self, status: object, posts: Sequence[str], own_number: str, own_name: str) -> Comment:
        number, author = word(status, "id"), word(status, "account", "acct")
        content = found(status, "content")
        if number is None or author is None or not isinstance(content, str):
            raise self._web.unreadable()
        is_ours = word(status, "account", "id") == own_number
        text = plain(content)
        answered = word(status, "in_reply_to_account_id")
        if is_ours and answered != own_number:
            # The name that `reply` put in front, so that the words read back as they were asked to be said.
            for mention in entries(found(status, "mentions")):
                if word(mention, "id") == answered:
                    name = re.escape(word(mention, "username") or "")
                    text = re.sub(rf"^@{name}(@[\w.-]+)?\s+", "", text, flags=re.IGNORECASE)
        try:
            written = datetime.fromisoformat(word(status, "created_at") or "")
        except ValueError:
            written = None
        parent = word(status, "in_reply_to_id")
        return Comment(
            comment_id=number,
            answers=None if parent in posts else parent,
            author=f"@{author}"[:300],
            text=text[:10_000],
            is_ours=is_ours,
            written_at=written,
            address=word(status, "url") or word(status, "uri"),
        )

    async def reply(self, handle: str, comment_id: str, text: str) -> str:
        if not text.strip():
            raise Trouble("The reply is empty.")
        if may_name_someone(text):
            raise Trouble("A reply may not name anybody with @, because Mastodon would tell them.")
        if len(text) > _REPLY_LIMIT:
            raise Trouble(f"The reply is longer than the {_REPLY_LIMIT} characters that Mastodon allows.")
        if not await self._is_own(handle):
            raise Trouble(_OTHER_ACCOUNT)
        target = await self._answered(comment_id)
        original = await self._answered(_ids(handle)[0])
        seen = [word(status, "visibility") or "" for status in (target, original)]
        if any(each not in _WIDTH for each in seen):
            raise self._web.unreadable()
        author = word(target, "account", "acct")
        if author is None:
            raise self._web.unreadable()
        # Mastodon tells only those who are named, so the person answered is, unless that is us.
        ours = word(target, "account", "id") == (await self._account())[0]
        try:
            answer = await self._signed(
                "POST",
                "/api/v1/statuses",
                headers={"Idempotency-Key": uuid4().hex},
                form={
                    "status": text if ours else f"@{author} {text}",
                    "in_reply_to_id": comment_id,
                    "visibility": min(seen, key=_WIDTH.index),
                },
            )
            number = word(answer.data, "id")
            if answer.status == 200 and number is not None:
                return number
            if answer.status in (400, 404, 422):
                raise Trouble(
                    "The Mastodon server did not accept the reply. With the name of the person answered, it may be "
                    "too long."
                )
            raise self._web.unreadable()
        except Trouble as trouble:
            trouble.may_have_sent = trouble.sent
            raise

    async def _answered(self, number: str) -> object:
        """A post or comment that a reply is about to go under."""
        if not re.fullmatch(r"\w+", number, re.ASCII):
            raise Trouble("That comment is not one of Mastodon's.")
        answer = await self._signed("GET", f"/api/v1/statuses/{number}")
        if answer.status == 404:
            raise Trouble("That comment or its post is no longer on Mastodon.")
        if answer.status != 200 or word(answer.data, "id") is None:
            raise self._web.unreadable()
        return answer.data

    async def _rights(self) -> set[str] | None:
        """What the connection may do, or None where a server does not say, as before version 4.3."""
        try:
            answer = await self._signed("GET", "/api/v1/apps/verify_credentials")
        except Trouble as trouble:
            if trouble.cause == "needs_setup":  # the question itself needed a right then
                return None
            raise
        scopes = found(answer.data, "scopes")
        return {scope for scope in scopes if isinstance(scope, str)} if isinstance(scopes, list) else None

    async def _account(self) -> tuple[str, str]:
        """The connected account's number and its full name, such as `@name@example.social`."""
        answer = await self._signed("GET", "/api/v1/accounts/verify_credentials")
        number, name = word(answer.data, "id"), word(answer.data, "username")
        if answer.status != 200 or number is None or name is None:
            raise self._web.unreadable()
        return number, f"@{name}@{self._host}"

    # --- Asking

    def _connected(self) -> str:
        if not self._server_given or not self._token:
            raise Trouble("Mastodon is not connected yet.", "needs_setup")
        if not self._host:
            raise Trouble("The address of the Mastodon server has to look like https://example.social.", "needs_setup")
        return self._host

    async def _signed(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        form: Mapping[str, str | list[str]] | None = None,
        files: Mapping[str, tuple[str, IO[bytes], str]] | None = None,
    ) -> Answer:
        """Ask as the account. Raises for an outage and for a connection that is no longer accepted."""
        answer = await self._web.ask(
            method,
            self._web.address(self._connected(), path),
            params=params,
            headers={**(headers or {}), "Authorization": f"Bearer {self._token}"},
            form=form,
            files=files,
        )
        busy = self._web.busy(answer)
        if busy is not None:
            raise busy
        if answer.status == 401:
            raise Trouble(
                "The Mastodon server no longer accepts the connection to this account. Connect it again.", "needs_setup"
            )
        if answer.status == 403:
            raise Trouble("The Mastodon server does not let the connected account do this.", "needs_setup")
        return answer


@asynccontextmanager
async def _honest(notes: Notes) -> AsyncIterator[None]:
    """Whatever goes wrong inside says whether there can be a post all the same."""
    try:
        yield
    except PlaceBroken as broken:
        kept = await notes.read()
        broken.may_have_sent = bool(kept.get("sent") or kept.get("post") or kept.get(part_note(1)))
        raise


def _host(server: str) -> str | None:
    """The host of a server given as `https://example.social` or `example.social`; None when it is neither."""
    try:
        url = httpx.URL(server if "://" in server else f"https://{server}")
    except httpx.InvalidURL:
        return None
    plain = url.scheme == "https" and url.port is None and not url.userinfo and not url.query and url.path in ("", "/")
    return url.host if plain and re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", url.host) else None


def _prefix(name: str) -> str:
    """How the handles of an account's posts begin: `example.social/@name`."""
    _, user, host = name.split("@")
    return f"{host}/@{user}"


def _ids(handle: str) -> list[str]:
    """The numbers of the posts that a handle names: one, or all of a thread in order."""
    return handle.rpartition("/")[2].split() or [""]


def _tried(kept: Mapping[str, str], number: int) -> datetime | None:
    """When this part of a thread was first sent, if no answer to it was ever noted."""
    of, _, at = kept.get("sent", "").partition(" ")
    return datetime.fromisoformat(at) if of == str(number) else None


def _known_by(key: str) -> dict[str, str]:
    """The key is hashed, because it can say things about this installation."""
    return {"Idempotency-Key": hashlib.sha256(key.encode()).hexdigest()}


def _said(post: Post | Words | Slides, text: str) -> dict[str, str | list[str]]:
    return {
        "status": text,
        "visibility": _VISIBILITY[post.who_can_see],
        "language": re.split("[-_]", post.language)[0].lower(),
    }


def _too_long(what: str, text: str, limits: object) -> list[str]:
    most = whole(limits, "statuses", "max_characters") or 0
    reserved = whole(limits, "statuses", "characters_reserved_per_url")
    length = characters(text) if reserved is None else characters(text, reserved)
    if length <= most:
        return []
    return [f"{what} is {length:,} characters long as this Mastodon server counts it; it allows {most:,}."]


def _names_someone(who_can_see: WhoCanSee, *texts: str) -> list[str]:
    if who_can_see == "everyone" or not any(map(may_name_someone, texts)):
        return []
    return ["The text may name someone with @, and Mastodon could send it to them."]


def _text(post: Post) -> str:
    tags = dict.fromkeys(tag for tag in map(hashtag, post.tags) if tag is not None)
    label = _AI_LABEL if post.made_with_ai else ""
    return paragraphs(post.title, post.text, " ".join(tags), label, post.credits)


def _beside(slides: Slides) -> str:
    return paragraphs(slides.text, _AI_LABEL if slides.made_with_ai else "")


def _never(sentence: str) -> Standing:
    return Standing(state="refused", reason=sentence, again="never")


def _standing(handle: str, status: object) -> Standing:
    return Standing(
        state="live",
        handle=handle,
        address=_address(status),
        who_can_see=_WHO.get(word(status, "visibility") or ""),
    )


def _address(status: object) -> str | None:
    return word(status, "url") or word(status, "uri")


def _made_since(status: object, since: datetime | None) -> bool:
    """Also true when one of the two times is not known."""
    try:
        when = datetime.fromisoformat(word(status, "created_at") or "")
    except ValueError:
        return True
    return since is None or when >= since - timedelta(minutes=5)  # clocks can differ a little


def _reads(status: object) -> str:
    return _bare(plain(word(status, "content") or ""))


def _bare(text: str) -> str:
    """A text without what a server changes when it writes one out: spaces, and the server in the name of somebody."""
    named = re.sub(r"(@\w+(?:[.-]+\w+)*)@\w+(?:[.-]+\w+)*", r"\1", unicodedata.normalize("NFC", text))
    return "".join(named.split()).casefold()


def _alike(post: Post | Slides, statuses: list[object], since: datetime | None) -> tuple[str, ...]:
    """The addresses of posts that begin with the same title. They could be this one, or not."""
    addresses = []
    title = " ".join(post.title.split())
    for status in statuses:
        words = " ".join(unescape(re.sub(r"<[^>]*>", " ", word(status, "content") or "")).split())
        address = _address(status)
        if address is not None and words.startswith(title) and _made_since(status, since):
            addresses.append(address)
    return tuple(addresses[:5])
