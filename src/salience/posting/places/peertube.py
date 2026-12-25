"""PeerTube, by the REST API of any server of it.

The video goes up in parts, and the server makes it when the last part has come. So the notes keep where the upload
is, and an upload that was cut off is asked how much arrived. When the answer to the last part is lost, the upload is
gone, and the video is found by the name of its file, which only this upload has and only the owner can see. A video
with the same title is never taken for it. Where it cannot be found, nothing is uploaded again.

Comments are read thread by thread, and where the server cuts a thread short, the rest is asked for. A comment
from this server reads as it was typed; one from another server may arrive as HTML.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from html import unescape
from typing import IO
from uuid import uuid4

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
from salience.posting.places.files import captions_problem, picture_problem, picture_type, unreadable
from salience.posting.places.mastodon import _host
from salience.posting.places.mastodon_text import may_name_someone
from salience.posting.places.outside import (
    Answer,
    Trouble,
    Web,
    entries,
    found,
    paragraphs,
    read_part,
    secret,
    whole,
    word,
)

_SERVER = "PeerTube"
_SECRETS = ("PEERTUBE_SERVER", "PEERTUBE_USERNAME", "PEERTUBE_PASSWORD", "PEERTUBE_CHANNEL")
_UPLOADS = "/api/v1/videos/upload-resumable"

_API = "https://github.com/Chocobozzz/PeerTube/blob/develop/support/doc/api/openapi.yaml"
_CONSTANTS = "https://github.com/Chocobozzz/PeerTube/blob/develop/server/core/initializers/constants.ts"
_CHECKED = date(2026, 12, 25)
_DESCRIPTION = (3, 10_000)  # characters, by the constants of the server
_TAG = (2, 30)
_PICTURE_BYTES = 8 * 1024 * 1024
_REPLY = 10_000  # characters
_COMMENTS = 200  # how many are given
_MOST_THREADS, _MOST_QUESTIONS = 1_000, 200  # beyond these the comments are not read at all, never in part

_PRIVACY: Mapping[WhoCanSee, int] = {"only_me": 3, "with_link": 2, "everyone": 1}
_WHO: Mapping[int, WhoCanSee] = {number: who for who, number in _PRIVACY.items()}
_PUBLISHED, _FAILED = 1, 7
_SOME_AI = 3  # "contains AI-generated content"; older servers have no such field and leave it out
_NEWEST = 50  # how many videos since a send are asked for their file name

_LOST = "The last answer from PeerTube was lost, and it shows no video that came from this upload."
_OTHER_CHANNEL = "The video is on another PeerTube channel than the one connected now."
_AGAIN = "PeerTube did not take the sign-in. "


class PeerTube:
    """`test_url` is a stand-in on this machine. `part_bytes` is how much of a video one request carries."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        part_bytes: int = 8 * 1024 * 1024,
    ) -> None:
        self._server_given = secret(settings, "PEERTUBE_SERVER")
        self._host = _host(self._server_given)
        self._username = settings.get("PEERTUBE_USERNAME", "").strip()
        self._password = settings.get("PEERTUBE_PASSWORD", "")
        self._channel = secret(settings, "PEERTUBE_CHANNEL")
        self._web = Web(_SERVER, self.card.hosts, test_url=test_url)
        self._clock = clock
        self._part_bytes = part_bytes
        self._token: tuple[str, datetime] | None = None  # in memory only

    @property
    def card(self) -> PlaceCard:
        def limit(name: str, value: int | tuple[str, ...], url: str = _API) -> Limit:
            return Limit.model_validate({"name": name, "value": value, "source_url": url, "checked_on": _CHECKED})

        return PlaceCard(
            place_id="peertube",
            version="v1",
            name="PeerTube",
            limits=(
                limit("title_characters", 120),
                limit("text_characters", _DESCRIPTION[1], _CONSTANTS),
                limit("tags", 5),
                limit("who_can_see", tuple(_PRIVACY)),
                limit("reply_characters", _REPLY, _CONSTANTS),
            ),
            same_key_seconds=0,  # the server promises nothing; the notes are what keeps a video from being sent twice
            can_take_down=True,
            gives_numbers=True,
            judged_by="views",
            has_ai_label=False,  # only from version 9, so the text says it as well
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
            await self._own_channel()
        except Trouble as trouble:
            return trouble.usable()
        return Usable(account=self._account())

    def shown(self, post: Post) -> Shown:
        text = _text(post)
        return Shown(title=post.title, text=text, title_length=len(post.title), text_length=len(text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        said = []
        if len(post.title.strip()) < 3:
            said.append("PeerTube needs a title of at least 3 characters.")
        if 0 < len(_text(post)) < _DESCRIPTION[0]:
            said.append("PeerTube needs a description of at least 3 characters, or none.")
        if any(not _TAG[0] <= len(tag) <= _TAG[1] for tag in _tags(post)):
            said.append("Each tag on PeerTube has 2 to 30 characters.")
        size = _size(post)
        user = await self._me()
        used = await self._signed("GET", "/api/v1/users/me/video-quota-used")
        for quota, name, when in (
            ("videoQuota", "videoQuotaUsed", "in all"),
            ("videoQuotaDaily", "videoQuotaUsedDaily", "a day"),
        ):
            most, taken = found(user, quota), whole(used.data, name)  # -1: no limit
            if isinstance(most, int) and most >= 0 and taken is not None and taken + size > most:
                said.append(
                    f"The video file has {size:,} bytes; this PeerTube account has {max(0, most - taken):,} "
                    f"left of its {most:,} {when}."
                )
        if post.picture is not None and not picture_problem(post) and post.picture.stat().st_size > _PICTURE_BYTES:
            said.append("The picture is larger than the 8 MiB that PeerTube takes.")
        return (*said, *captions_problem(post), *picture_problem(post))

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            if kept.get("post"):
                return await self._complete(post, await self._where(kept["post"]), notes)
            channel = await self._own_channel()
            size = _size(post)
            name = kept.get("name")
            if not name:
                # Unlike the key, this name is never the same twice, so only this upload can carry it.
                name = f"salience-{hashlib.sha256(f'{key} {uuid4()}'.encode()).hexdigest()[:32]}.mp4"
                await notes.write("name", name)
            upload, arrived = kept.get("upload"), 0
            if upload:
                if kept.get("sent"):
                    # With every byte there, even the question how much arrived can make the video.
                    await self._may_post(upload, notes)
                answer = await self._arrived(upload, size)
                if isinstance(answer, str):
                    return await self._record(post, answer, notes)
                if answer is None:
                    if kept.get("sent"):
                        return await self._search(post, notes, None)
                    upload = None
                else:
                    arrived = answer
            if not upload:
                started = await self._start(post, name, channel, size)
                if isinstance(started, Standing):
                    return started
                upload, arrived = started, 0
                await notes.write("upload", upload)
            return await self._upload(post, upload, arrived, size, notes)

    async def _start(self, post: Post, name: str, channel: int, size: int) -> str | Standing:
        """Ask for an upload of the video, with everything it says. This makes no video yet."""
        told: dict[str, object] = {
            "name": post.title,
            "channelId": channel,
            "filename": name,
            "privacy": _PRIVACY[post.who_can_see],
            "language": re.split("[-_]", post.language)[0].lower(),
            "waitTranscoding": True,  # so that others see it only once it can be played
        }
        if _text(post):
            told["description"] = _text(post)
        if _tags(post):
            told["tags"] = _tags(post)
        if post.made_with_ai:
            told["aiUsage"] = _SOME_AI
        answer = await self._signed(
            "POST",
            _UPLOADS,
            json=told,
            headers={"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"},
        )
        if answer.status == 413:
            return _refused("PeerTube has no room for the video in this account.", "later")
        if answer.status in (400, 403, 415, 422):
            return _refused("PeerTube did not accept the video or what is said about it.", "never")
        address = str(answer.headers.get("Location", ""))
        if address.startswith("/"):
            address = self._web.address(self._connected(), address)
        if answer.status != 201 or not self._web.is_own(address):
            raise self._web.unreadable()
        return address

    async def _upload(self, post: Post, upload: str, arrived: int, size: int, notes: Notes) -> Standing:
        part = await self._part_size(size)
        while size - arrived > part:
            answer = await self._put(upload, post, arrived, part, size)
            further = _received(answer)
            if answer.status != 308 or further <= arrived:
                raise self._web.unreadable()
            arrived = further
        if arrived >= size:
            raise Trouble("PeerTube is still working on the upload.")
        await self._may_post(upload, notes)
        first = not (await notes.read()).get("sent")
        if first:
            await notes.write("sent", self._clock().isoformat())  # from here on there can be a video
        try:
            answer = await self._put(upload, post, arrived, size - arrived, size)
        except Trouble as trouble:
            if first and not trouble.sent:
                await notes.write("sent", "")
            raise
        if answer.status in (400, 403, 413, 422):
            # The server looked at the whole video and made none of it.
            await notes.write("sent", "")
            await notes.write("upload", "")
            if answer.status == 413:
                return _refused("PeerTube has no room for the video in this account.", "later")
            return _refused("PeerTube did not accept the video file.", "never")
        uuid = word(answer.data, "video", "uuid")
        if answer.status != 200 or uuid is None:
            raise self._web.unreadable()
        return await self._record(post, uuid, notes)

    async def _put(self, upload: str, post: Post, start: int, length: int, size: int) -> Answer:
        try:
            content = read_part(post.video, start, length)
        except OSError:
            raise unreadable("video") from None
        headers = {
            "Content-Type": "application/octet-stream",
            "Content-Range": f"bytes {start}-{start + length - 1}/{size}",
        }
        return await self._signed("PUT", upload, content=content, headers=headers)

    async def _arrived(self, upload: str, size: int) -> int | str | None:
        """How many bytes of an upload the server has; the video's id when this made it; None when it is gone."""
        answer = await self._signed("PUT", upload, content=b"", headers={"Content-Range": f"bytes */{size}"})
        if answer.status == 308:
            return _received(answer)
        if answer.status == 404:
            return None
        uuid = word(answer.data, "video", "uuid")
        if answer.status != 200 or uuid is None:
            raise self._web.unreadable()
        return uuid

    async def _part_size(self, size: int) -> int:
        answer = await self._ask("GET", "/api/v1/config")
        told = found(answer.data, "client", "videos", "resumableUpload")
        if answer.status != 200:
            raise self._web.unreadable()
        part = max(self._part_bytes, whole(told, "minChunkSize") or 0, math.ceil(size / 10_000))
        most = whole(told, "maxChunkSize")
        return min(part, most) if most else part

    async def _may_post(self, upload: str, notes: Notes) -> None:
        """Ask the notes. After a no, give the upload up where the server still can."""
        try:
            await notes.may_post()
        except NotAllowedNow:
            answer = None
            try:
                answer = await self._signed("DELETE", upload)
            except PlaceBroken:
                pass  # the server clears an unfinished upload away after a while
            gone = answer is not None and answer.status == 204
            # An upload that is gone already may have become the video, so then the notes stay as they are.
            if gone or not (await notes.read()).get("sent"):
                await notes.write("upload", "")
                await notes.write("sent", "")
            raise

    async def _record(self, post: Post, uuid: str, notes: Notes) -> Standing:
        handle = f"{self._account()}/{uuid}"
        await notes.write("post", handle)
        return await self._complete(post, await self._where(handle), notes)

    async def _complete(self, post: Post, standing: Standing, notes: Notes) -> Standing:
        """Add the captions and the picture to a video of this post, and say which of them it lacks."""
        kept = await notes.read()
        if standing.state not in ("delivered", "live") or standing.handle != kept.get("post"):
            return standing
        uuid = standing.handle.rpartition("/")[2] if standing.handle else ""
        lacks = [] if standing.reason is None else [standing.reason]
        if post.captions is not None:
            language = re.split("[-_]", post.language)[0].lower()
            state = kept.get("captions") or await self._add(
                f"/api/v1/videos/{uuid}/captions/{language}", "captionfile", post.captions.read_bytes, "text/vtt"
            )
            if state and not kept.get("captions"):
                await notes.write("captions", state)
            if state != "added":
                lacks.append(_lacking("the captions", "are", state))
        if post.picture is not None:
            picture = post.picture
            state = kept.get("picture") or await self._add(
                f"/api/v1/videos/{uuid}", "thumbnailfile", picture.read_bytes, picture_type(picture) or "image/jpeg"
            )
            if state and not kept.get("picture"):
                await notes.write("picture", state)
            if state != "added":
                lacks.append(_lacking("the picture", "is", state))
        return standing.model_copy(update={"reason": " ".join(lacks) or None})

    async def _add(self, path: str, field: str, content: Callable[[], bytes], kind: str) -> str:
        """`added`, `refused` for good, or nothing when it could not be done yet."""
        try:
            data = content()
            answer = await self._signed("PUT", path, files={field: (f"{field}.{kind.rpartition('/')[2]}", data, kind)})
        except (OSError, Trouble):
            return ""
        if answer.status == 204:
            return "added"
        return "refused" if answer.status in (400, 413, 415, 422) else ""

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            handle = handle if handle is not None else kept.get("post")
            if handle:
                return await self._complete(post, await self._where(handle), notes)
            await self._own_channel()
            if not kept.get("sent"):
                return Standing(state="not_there")  # the only call that makes a video was never made
            if kept.get("upload"):
                # With every byte there, even the question how much arrived can make the video.
                try:
                    await notes.may_post()
                except NotAllowedNow:
                    return await self._search(post, notes, since)
                arrived = await self._arrived(kept["upload"], _size(post))
                if isinstance(arrived, str):
                    return await self._record(post, arrived, notes)
                if arrived is not None:
                    if arrived < _size(post):
                        return Standing(state="not_there")
                    raise Trouble("PeerTube is still working on the upload.")
            return await self._search(post, notes, since)

    async def _search(self, post: Post, notes: Notes, since: datetime | None) -> Standing:
        """Find the video of an upload that is gone, by the name of its file."""
        kept = await notes.read()
        begun = datetime.fromisoformat(kept["sent"]) - timedelta(hours=1)  # clocks can differ
        recent: list[object] = []
        for start in range(0, 1000, 100):
            answer = await self._signed(
                "GET",
                "/api/v1/users/me/videos",
                params={"start": str(start), "count": "100", "sort": "-createdAt"},
            )
            videos = found(answer.data, "data")
            if answer.status != 200 or not isinstance(videos, list):
                raise self._web.unreadable()
            recent += [video for video in videos if (_when(video) or begun) >= begun]
            if len(videos) < 100 or (_when(videos[-1]) or begun) < begun:
                break
        alike = [video for video in recent if word(video, "name") == post.title.strip()]
        for video in [*alike, *(video for video in recent if video not in alike)][:_NEWEST]:
            uuid = word(video, "uuid")
            if uuid is None or word(video, "channel", "name") != self._channel:
                continue
            source = await self._signed("GET", f"/api/v1/videos/{uuid}/source")
            if word(source.data, "inputFilename") == kept["name"]:
                return await self._record(post, uuid, notes)
        return Standing(
            state="unknown",
            reason=_LOST,
            could_be=tuple(
                self._address(video)
                for video in alike
                if since is None or (_when(video) or since) >= since - timedelta(minutes=5)
            )[:5],
        )

    async def _where(self, handle: str) -> Standing:
        channel, _, uuid = handle.rpartition("/")
        if channel != self._account():
            return Standing(state="unknown", reason=_OTHER_CHANNEL)
        await self._own_channel()  # another account would not see a private video, which proves nothing
        video = await self._video(uuid)
        if video is None:
            return Standing(state="not_there")
        if f"{word(video, 'channel', 'name')}@{word(video, 'channel', 'host')}" != channel:
            return Standing(state="unknown", reason=_OTHER_CHANNEL)
        return self._standing(handle, video)

    async def _video(self, uuid: str) -> object:
        if not re.fullmatch(r"[A-Za-z0-9-]+", uuid):
            return None
        answer = await self._signed("GET", f"/api/v1/videos/{uuid}")
        if answer.status == 404:
            return None
        if answer.status != 200 or word(answer.data, "uuid") is None:
            raise self._web.unreadable()
        return answer.data

    def _standing(self, handle: str, video: object) -> Standing:
        state = whole(video, "state", "id")
        address = self._address(video)
        who = _WHO.get(whole(video, "privacy", "id") or 0)
        if state is None:
            raise self._web.unreadable()
        if state == _FAILED:
            return Standing(
                state="refused",
                handle=handle,
                address=address,
                reason="PeerTube could not convert the video, so it cannot be played there.",
                again="never",
            )
        held = found(video, "blacklisted") is True
        return Standing(
            state="live" if state == _PUBLISHED and not held else "delivered",
            handle=handle,
            address=address,
            who_can_see=who,
            reason="The PeerTube server holds the video back for its moderators." if held else None,
        )

    def _address(self, video: object) -> str:
        return f"https://{self._host}/w/{word(video, 'shortUUID') or word(video, 'uuid')}"

    def handle_at(self, address: str) -> str | None:
        video = re.fullmatch(r"https://([^/?#]+)/(?:w|videos/watch)/([A-Za-z0-9-]+)/?(?:[?#].*)?", address)
        if video is None or self._host is None or video[1].lower() != self._host:
            return None
        return f"{self._account()}/{video[2]}"

    async def remove(self, handle: str) -> Standing:
        standing = await self._where(handle)
        if standing.state == "unknown":
            return standing
        answer = await self._signed("DELETE", f"/api/v1/videos/{handle.rpartition('/')[2]}")
        if answer.status not in (204, 404):
            raise self._web.unreadable()
        standing = await self._where(handle)
        if standing.state == "not_there":
            return Standing(state="removed")
        return standing.model_copy(update={"reason": "The PeerTube server still has the video."})

    async def numbers(self, handle: str) -> Numbers:
        video = await self._video(handle.rpartition("/")[2])
        return Numbers(
            read_at=self._clock(),
            views=whole(video, "views"),
            likes=whole(video, "likes"),
            comments=whole(video, "comments"),
        )

    # --- Comments

    async def comments(self, handle: str) -> tuple[Comment, ...]:
        video, name = await self._talking(handle)
        found_there: list[object] = []
        questions = 0

        async def ask(path: str, params: Mapping[str, str] | None = None) -> object:
            nonlocal questions
            questions += 1
            if questions > _MOST_QUESTIONS:
                raise Trouble("There are more comments under this video than can be read at once.")
            answer = await self._signed("GET", f"/api/v1/videos/{video}/{path}", params=params)
            if answer.status != 200:
                raise Trouble("PeerTube did not give all the comments of this video.")
            return answer.data

        async def pages(path: str, **more: str) -> list[object]:
            listed: list[object] = []
            while True:
                data = await ask(path, {"start": str(len(listed)), "count": "100", **more})
                page, total = found(data, "data"), whole(data, "total")
                if not isinstance(page, list) or total is None or total > _MOST_THREADS:
                    raise Trouble("PeerTube did not give all the comments of this video.")
                listed += page
                if len(listed) >= total:
                    return listed
                if not page:
                    raise Trouble("PeerTube did not give all the comments of this video.")

        async def walk(tree: object) -> None:
            comment, children = found(tree, "comment"), found(tree, "children")
            number, total = whole(comment, "id"), whole(tree, "totalChildren")
            if number is None or total is None or not isinstance(children, list):
                raise self._web.unreadable()
            found_there.append(comment)
            if len(children) < total:  # cut short in width or depth
                children = await pages(f"comments/{number}/replies", maxDepth="1")
            for child in children:
                await walk(child)

        for thread in await pages("comment-threads", sort="-createdAt"):
            if whole(thread, "totalReplies") == 0:
                found_there.append(thread)
            else:
                await walk(await ask(f"comment-threads/{whole(thread, 'id')}"))
        comments = [one for one in (self._comment(each, name) for each in found_there) if one is not None]
        oldest = datetime.min.replace(tzinfo=UTC)
        comments.sort(key=lambda one: (one.written_at or oldest, int(one.comment_id)))
        return tuple(comments[-_COMMENTS:])

    def _comment(self, comment: object, own_name: str) -> Comment | None:
        """A comment as it is given on, or None for one that was deleted or is held back."""
        number = whole(comment, "id")
        if number is None:
            raise self._web.unreadable()
        if found(comment, "isDeleted") is True or found(comment, "heldForReview") is True:
            return None
        name, host = word(comment, "account", "name"), word(comment, "account", "host")
        here = host == self._host
        text = str(found(comment, "text") or "")
        if not here and re.match(r"\s*<(p|div|span|a|br)\b", text):
            text = unescape(re.sub(r"<[^>]*>", "", re.sub(r"<br\s*/?>|</p>\s*(?=<p)", "\n", text))).strip()
        author = word(comment, "account", "displayName") or name or ""
        parent = whole(comment, "inReplyToCommentId")
        return Comment(
            comment_id=str(number),
            answers=None if parent is None else str(parent),
            author=(author if here or not name else f"{author} (@{name}@{host})")[:300],
            text=text[:10_000],
            is_ours=here and name == own_name,
            written_at=_when(comment),
            address=(word(comment, "url") or "")[:2000] or None,
        )

    async def reply(self, handle: str, comment_id: str, text: str) -> str:
        if not 1 <= len(text) <= _REPLY:
            raise PlaceBroken(f"A reply on PeerTube has 1 to {_REPLY:,} characters.")
        if may_name_someone(text):
            raise PlaceBroken("The reply names someone with @, and PeerTube would tell them. Leave the name out.")
        if not re.fullmatch(r"[0-9]+", comment_id):
            raise PlaceBroken("That is not a comment of this video.")
        video, _ = await self._talking(handle)  # this signs in too, so that nothing is left to do but to say it
        try:
            answer = await self._signed(
                "POST", f"/api/v1/videos/{video}/comments/{comment_id}", json={"text": text}, again=False
            )
        except Trouble as trouble:
            trouble.may_have_sent = trouble.sent
            raise
        if answer.status == 404:
            raise PlaceBroken("The comment or its video is no longer on PeerTube, so no reply was made.")
        if answer.status in (400, 403, 409):
            raise PlaceBroken("PeerTube did not accept the reply. Comments may be closed for this video.")
        number = whole(answer.data, "comment", "id")
        if answer.status != 200 or number is None:
            raise PlaceBroken("PeerTube did not say whether it has the reply.", may_have_sent=True)
        return str(number)

    async def _talking(self, handle: str) -> tuple[str, str]:
        """The video of a handle of this channel, and the name under which the account writes."""
        channel, _, video = handle.rpartition("/")
        if channel != self._account() or not re.fullmatch(r"[A-Za-z0-9-]+", video):
            raise PlaceBroken(_OTHER_CHANNEL)
        name = word(await self._me(), "account", "name")
        if name is None:
            raise self._web.unreadable()
        return video, name

    # --- Asking

    def _connected(self) -> str:
        if not (self._server_given and self._username and self._password and self._channel):
            raise Trouble(
                "PeerTube is not connected yet. Set PEERTUBE_SERVER, PEERTUBE_USERNAME, PEERTUBE_PASSWORD and "
                "PEERTUBE_CHANNEL.",
                "needs_setup",
            )
        if not self._host:
            raise Trouble("PEERTUBE_SERVER has to look like https://example.tube.", "needs_setup")
        return self._host

    def _account(self) -> str:
        return f"{self._channel}@{self._host}"

    async def _me(self) -> object:
        answer = await self._signed("GET", "/api/v1/users/me")
        if answer.status != 200 or not isinstance(found(answer.data, "videoChannels"), list):
            raise self._web.unreadable()
        return answer.data

    async def _own_channel(self) -> int:
        """The number of the configured channel, which has to belong to the account that signs in."""
        for channel in entries(found(await self._me(), "videoChannels")):
            number = whole(channel, "id")
            if word(channel, "name") == self._channel and number is not None:
                return number
        raise Trouble(
            f"The PeerTube account has no channel named {self._channel[:60]}. Set PEERTUBE_CHANNEL to the name of one "
            "of its channels.",
            "needs_setup",
        )

    async def _sign_in(self) -> str:
        if self._token is not None and self._clock() < self._token[1]:
            return self._token[0]
        client = await self._ask("GET", "/api/v1/oauth-clients/local")
        identity, key = word(client.data, "client_id"), word(client.data, "client_secret")
        if client.status != 200 or identity is None or key is None:
            raise self._web.unreadable()
        answer = await self._ask(
            "POST",
            "/api/v1/users/token",
            form={
                "client_id": identity,
                "client_secret": key,
                "grant_type": "password",
                "username": self._username,
                "password": self._password,
            },
        )
        code = word(answer.data, "code")
        if code in ("missing_two_factor", "invalid_two_factor"):
            raise Trouble(
                _AGAIN + "This account asks for a two-factor code; use an account without two-factor sign-in.",
                "needs_setup",
            )
        if answer.status in (400, 401, 403):
            raise Trouble(
                _AGAIN + "Check PEERTUBE_USERNAME and PEERTUBE_PASSWORD, and that the account is not blocked or "
                "waiting for approval.",
                "needs_setup",
            )
        token = word(answer.data, "access_token")
        if answer.status != 200 or token is None or not (token.isascii() and token.isprintable()):
            raise self._web.unreadable()
        lasts = whole(answer.data, "expires_in") or 3600
        self._token = (token, self._clock() + timedelta(seconds=max(0, lasts - 60)))
        return token

    async def _signed(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json: object | None = None,
        files: Mapping[str, tuple[str, bytes | IO[bytes], str]] | None = None,
        content: bytes | None = None,
        again: bool = True,
    ) -> Answer:
        """Ask as the account, at a path or at an address of an upload. Signs in once more when the sign-in ran out,
        unless the request may only be made once."""
        for _ in range(2 if again else 1):
            token = await self._sign_in()
            answer = await self._ask(
                method,
                path,
                params=params,
                headers={**(headers or {}), "Authorization": f"Bearer {token}"},
                json=json,
                files=files,
                content=content,
            )
            if answer.status != 401:
                return answer
            self._token = None  # a request that was turned away at the door did nothing
        raise Trouble("The PeerTube server does not accept its own sign-in.", "needs_setup")

    async def _ask(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json: object | None = None,
        form: Mapping[str, str | list[str]] | None = None,
        files: Mapping[str, tuple[str, bytes | IO[bytes], str]] | None = None,
        content: bytes | None = None,
    ) -> Answer:
        host = self._connected()
        address = path if "://" in path else self._web.address(host, path)
        answer = await self._web.ask(
            method,
            address,
            params=params,
            headers=headers,
            json=json,
            form=form,
            files=files,  # type: ignore[arg-type]  # httpx takes bytes as well as open files
            content=content,
        )
        busy = self._web.busy(answer)
        if busy is not None:
            raise busy
        return answer


@asynccontextmanager
async def _honest(notes: Notes) -> AsyncIterator[None]:
    """Whatever goes wrong inside says whether there can be a video all the same."""
    try:
        yield
    except PlaceBroken as broken:
        kept = await notes.read()
        broken.may_have_sent = bool(kept.get("sent") or kept.get("post"))
        raise


def _text(post: Post) -> str:
    # Older servers have no label for this, so the text says it.
    return paragraphs(post.text, "Made with AI." if post.made_with_ai else "", post.credits)


def _tags(post: Post) -> list[str]:
    return list(dict.fromkeys(cleaned for tag in post.tags if (cleaned := tag.strip().lstrip("#"))))


def _size(post: Post) -> int:
    try:
        return post.video.stat().st_size
    except OSError:
        raise unreadable("video") from None


def _received(answer: Answer) -> int:
    told = re.fullmatch(r"bytes=0-(\d+)", answer.headers.get("Range", ""))
    return 0 if told is None else int(told[1]) + 1


def _when(video: object) -> datetime | None:
    try:
        when = datetime.fromisoformat(word(video, "createdAt") or "")
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _refused(sentence: str, again: str) -> Standing:
    return Standing.model_validate({"state": "refused", "reason": sentence, "again": again})


def _lacking(what: str, are: str, state: str) -> str:
    if state == "refused":
        return f"PeerTube did not take {what}."
    return f"{what.capitalize()} {are} not on PeerTube yet."
