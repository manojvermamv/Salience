"""Mastodon, by the API every server of it has.

The video is uploaded first and is no post yet. The post is made in one call that carries a key: for an hour the server
answers the same key with the same post. After that hour the video itself tells: a server lists which post carries it,
or still offers it unused. So a post that was sent once is found again, or this place says that it cannot tell.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager, suppress
from datetime import UTC, date, datetime, timedelta
from html import unescape
from typing import IO, Literal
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
    Standing,
    Usable,
    WhoCanSee,
)
from salience.posting.places.files import picture_problem, picture_type, unreadable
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
            ),
            same_key_seconds=int(_SAME_KEY.total_seconds()),
            can_take_down=True,
            gives_numbers=True,
            judged_by="likes",  # it counts no views
            has_ai_label=False,
            takes_picture=True,
            takes_replies=True,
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

    async def problems(self, post: Post) -> tuple[str, ...]:
        # Signed, because some servers show nothing at all to others.
        answer = await self._signed("GET", "/api/v2/instance")
        limits = found(answer.data, "configuration")
        most = whole(limits, "statuses", "max_characters")
        if answer.status != 200 or most is None:
            raise self._web.unreadable()
        said = []
        text = _text(post)
        reserved = whole(limits, "statuses", "characters_reserved_per_url")
        length = characters(text) if reserved is None else characters(text, reserved)
        if length > most:
            said.append(
                f"The whole text is {length:,} characters long as this Mastodon server counts it; it allows {most:,}."
            )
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
        if post.who_can_see != "everyone" and may_name_someone(text):
            said.append("The text may name someone with @, and Mastodon could send it to them.")
        return (*said, *picture_problem(post))

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        if post.who_can_see not in _VISIBILITY:
            return Standing(
                state="refused", reason="Mastodon has no posts that only people with the link can see.", again="never"
            )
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
                ready = await self._ready_video(post, media, notes)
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
            return await self._post(post, key, media, notes, first=not before)

    async def _drop(self, media: str, notes: Notes) -> None:
        """Take back a video that no post was made of. A server that cannot do this clears it away after a while."""
        await notes.write("media", "")
        with suppress(PlaceBroken):
            await self._signed("DELETE", f"/api/v1/media/{media}")

    async def _post(self, post: Post, key: str, media: str, notes: Notes, *, first: bool) -> Standing:
        try:
            answer = await self._signed(
                "POST",
                "/api/v1/statuses",
                # The key is hashed, because it can say things about this installation.
                headers={"Idempotency-Key": hashlib.sha256(key.encode()).hexdigest()},
                form={
                    "status": _text(post),
                    "media_ids[]": [media],
                    "visibility": _VISIBILITY[post.who_can_see],
                    "language": re.split("[-_]", post.language)[0].lower(),
                },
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
        loop = asyncio.get_running_loop()
        until = loop.time() + self._patience_seconds
        while state == "working":
            state = await self._media(media)
            if state == "working":
                if loop.time() >= until:
                    raise Trouble("The Mastodon server is still working on the video.")
                await asyncio.sleep(self._pause_seconds)
        if state != "ready":
            return _never("The Mastodon server could not read the video file.")
        return media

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
            answer = await self._signed("POST", "/api/v2/media", form={"description": post.title}, files=files)
        finally:
            for file in opened:
                file.close()
        if answer.status in (413, 422):
            return _never("The Mastodon server did not accept the video file.")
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

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            handle = handle if handle is not None else kept.get("post")
            if handle is not None:
                return await self._where_it_stands(handle)
            if kept.get("sent") and kept.get("media"):
                return await self._search(post, kept["media"], notes, since)
            alike = _alike(post, (await self._own_posts())[1], since)
            return Standing(state="unknown", could_be=alike) if alike else Standing(state="not_there")

    async def _search(self, post: Post, media: str, notes: Notes, since: datetime | None) -> Standing:
        """Find a post whose answer was lost, by the uploaded video that only it can carry."""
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
            reason="The last answer from the Mastodon server was lost, and it can no longer be asked for.",
        )

    async def _own_posts(self) -> tuple[str, list[object]]:
        """How handles of this account begin, and its last 40 posts with media."""
        number, name = await self._account()
        answer = await self._signed(
            "GET",
            f"/api/v1/accounts/{number}/statuses",
            params={"limit": "40", "only_media": "true", "exclude_reblogs": "true"},
        )
        if answer.status != 200 or not isinstance(answer.data, list):
            raise self._web.unreadable()
        return _prefix(name), answer.data

    async def _where_it_stands(self, handle: str) -> Standing:
        if not await self._is_own(handle):
            # Another account or another server may not see this post, which does not mean that it is gone.
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        status = await self._status(handle)
        return Standing(state="not_there") if status is None else _standing(handle, status)

    async def _is_own(self, handle: str) -> bool:
        return handle.rpartition("/")[0].lower() == _prefix((await self._account())[1]).lower()

    async def _status(self, handle: str) -> object:
        """A post as the server describes it, or None when this account sees none."""
        if handle.split("/")[0] != self._connected():
            return None  # the number could be somebody else's post here
        answer = await self._signed("GET", f"/api/v1/statuses/{handle.rpartition('/')[2]}")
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
        number = handle.rpartition("/")[2]
        answer = await self._signed("DELETE", f"/api/v1/statuses/{number}", params={"delete_media": "true"})
        if answer.status not in (200, 404):
            raise self._web.unreadable()
        standing = await self._where_it_stands(handle)
        if standing.state == "not_there":
            return Standing(state="removed")
        return standing.model_copy(update={"reason": "The Mastodon server still has the post."})

    async def numbers(self, handle: str) -> Numbers:
        status = await self._status(handle)
        return Numbers(
            read_at=self._clock(),
            likes=whole(status, "favourites_count"),
            comments=whole(status, "replies_count"),
            shares=whole(status, "reblogs_count"),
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
        post = handle.rpartition("/")[2]
        answer = await self._signed("GET", f"/api/v1/statuses/{post}/context")
        if answer.status == 404:
            raise Trouble("The Mastodon server no longer has this post.")
        under = found(answer.data, "descendants")
        if answer.status != 200 or not isinstance(under, list):
            raise self._web.unreadable()
        number, name = await self._account()
        said = [self._comment(status, post, number, name) for status in under]
        said.sort(key=lambda one: one.written_at or datetime.min.replace(tzinfo=UTC))
        return tuple(said[-_MOST_COMMENTS:])

    def _comment(self, status: object, post: str, own_number: str, own_name: str) -> Comment:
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
            answers=None if parent == post else parent,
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
        original = await self._answered(handle.rpartition("/")[2])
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
        broken.may_have_sent = bool(kept.get("sent") or kept.get("post"))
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


def _text(post: Post) -> str:
    tags = dict.fromkeys(tag for tag in map(hashtag, post.tags) if tag is not None)
    # Mastodon has no label for this, so the text says it.
    label = "Made with AI." if post.made_with_ai else ""
    return paragraphs(post.title, post.text, " ".join(tags), label, post.credits)


def _never(sentence: str) -> Standing:
    return Standing(state="refused", reason=sentence, again="never")


def _standing(handle: str, status: object) -> Standing:
    return Standing(
        state="live",
        handle=handle,
        address=word(status, "url") or word(status, "uri"),
        who_can_see=_WHO.get(word(status, "visibility") or ""),
    )


def _alike(post: Post, statuses: list[object], since: datetime | None) -> tuple[str, ...]:
    """The addresses of posts that begin with the same title. They could be this one, or not."""
    addresses = []
    title = " ".join(post.title.split())
    for status in statuses:
        words = " ".join(unescape(re.sub(r"<[^>]*>", " ", word(status, "content") or "")).split())
        address = word(status, "url") or word(status, "uri")
        if address is None or not words.startswith(title):
            continue
        try:
            when = datetime.fromisoformat(word(status, "created_at") or "")
        except ValueError:
            when = None
        if since is None or when is None or when >= since - timedelta(minutes=5):  # clocks can differ a little
            addresses.append(address)
    return tuple(addresses[:5])
