"""YouTube, by its Data API v3.

A video goes there in an upload that can go on after a break. The upload has an address of its own, which is written
down before the first byte is sent: it knows how much arrived, and gives the finished video again when that answer was
lost. So one send makes one video, or says that it cannot tell. The facts are from the pages named beside them.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager, suppress
from datetime import UTC, date, datetime, timedelta
from functools import partial
from secrets import token_hex
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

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
from salience.posting.places.outside import (
    Answer,
    Trouble,
    Web,
    asked_wait,
    entries,
    found,
    paragraphs,
    read_part,
    secret,
    whole,
    word,
)

_API = "youtube.googleapis.com"
_SIGN_IN = "oauth2.googleapis.com"
_UPLOADS = "www.googleapis.com"  # where an upload's own address leads
_SECRETS = ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")

_READ_ON = date(2026, 12, 23)
_REFERENCE = "https://developers.google.com/youtube/data/reference/rest/v3/videos"
_TITLE_LIMIT = 100
_TEXT_LIMIT = 5_000
# All tags together, with a space between two and quotation marks around one that has spaces. From the same page as
# the title. It is not on the card, where `tags` means how many.
_TAGS_LIMIT = 500
_LONG_VIDEO_SECONDS = 900  # https://support.google.com/youtube/answer/71673
_SHORT_SECONDS = 180  # https://support.google.com/youtube/answer/15424877
# A comment that "exceeds 10,000 characters" is refused, says the page of errors under comments.update.
_REPLY_LIMIT = 10_000
_ERRORS = "https://developers.google.com/youtube/v3/docs/errors"
_MOST_COMMENTS = 200
_MOST_CALLS = 20  # for one reading of comments. Each costs a unit of the 10,000 that a day has.

_EXTRAS_FOR = timedelta(hours=24)  # for how long captions and a picture are tried again
# How long one of them may take within a look. Posting ends a look after a minute, and then nobody would learn that the
# video is live. A send has half an hour.
_EXTRA_SECONDS = 12.0
_EXTRA_SECONDS_IN_A_SEND = 240.0

# The one right that covers sending, looking, taking down and captions.
_RIGHT = "https://www.googleapis.com/auth/youtube.force-ssl"

# A part has to be a multiple of 256 KiB. The page advises one single part, for speed. Parts are used all the same:
# as long as the last one was not sent there can be no video, and that is worth more here than a few requests.
_PART_UNIT = 262_144
_PART_BYTES = 32 * _PART_UNIT

_PRIVACY: Mapping[WhoCanSee, str] = {"only_me": "private", "with_link": "unlisted", "everyone": "public"}
_WHO: Mapping[str, WhoCanSee] = {privacy: who for who, privacy in _PRIVACY.items()}

_PAUSES = {
    "quotaExceeded": "YouTube takes no more uploads from this installation today.",
    "dailyLimitExceeded": "YouTube takes no more uploads from this installation today.",
    "rateLimitExceeded": "YouTube asked for a pause between uploads.",
    "userRateLimitExceeded": "YouTube asked for a pause between uploads.",
}
_A_DAY_IS_USED_UP = frozenset({"quotaExceeded", "dailyLimitExceeded"})
_CHANNEL_IS_FULL = "uploadLimitExceeded"
_NEVER = {
    "invalidTitle": "YouTube did not accept the title.",
    "invalidDescription": "YouTube did not accept the text.",
    "invalidTags": "YouTube did not accept the tags.",
    "forbiddenPrivacySetting": "YouTube did not accept who can see the video.",
}
_ANSWER_LOST = "The last answer from YouTube was lost, and it does not say now what became of the video."
_HAS_IT_ALL = "YouTube has the whole file, but has not said yet what became of it."
_NO_RIGHT = "The connection to YouTube lacks the right to manage videos. Connect it again and allow that."
_REJECTED = {
    "claim": "because of a copyright claim",
    "copyright": "because of a copyright claim",
    "duplicate": "because it is already there",
    "inappropriate": "because of its content",
    "length": "because it is too long",
    "termsOfUse": "because of its terms of use",
    "trademark": "because of a trademark",
}


class _Upload(NamedTuple):
    """An upload that an earlier try began and that can still go on."""

    address: str
    size: int
    finishing: bool  # its last part was sent, so there can be a video


class _Channel(NamedTuple):
    channel_id: str
    account: str
    uploads: str | None  # the list of all its uploads
    long_uploads: str | None


class YouTube:
    """`test_url` is a stand-in on this machine; `part_bytes` is a multiple of 256 KiB."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        part_bytes: int = _PART_BYTES,
        extra_seconds: float = _EXTRA_SECONDS,
        extra_seconds_in_a_send: float = _EXTRA_SECONDS_IN_A_SEND,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if part_bytes <= 0 or part_bytes % _PART_UNIT:
            raise ValueError("a part of an upload must be a multiple of 256 KiB")
        self._secrets = {name: secret(settings, name) for name in _SECRETS}
        self._web = Web("YouTube", self.card.hosts, test_url=test_url)
        self._part_bytes = part_bytes
        self._extra_seconds = extra_seconds
        self._extra_seconds_in_a_send = extra_seconds_in_a_send
        self._clock = clock
        self._token: tuple[str, datetime] | None = None

    @property
    def card(self) -> PlaceCard:
        def limit(name: str, value: int | tuple[str, ...], source: str = _REFERENCE) -> Limit:
            return Limit.model_validate({"name": name, "value": value, "source_url": source, "checked_on": _READ_ON})

        return PlaceCard(
            place_id="youtube",
            version="v3",
            name="YouTube",
            limits=(
                limit("title_characters", _TITLE_LIMIT),
                limit("text_characters", _TEXT_LIMIT),
                limit("max_seconds", 12 * 3_600, "https://support.google.com/youtube/answer/71673"),
                limit("max_bytes", 256 * 2**30, f"{_REFERENCE}/insert"),
                limit("posts_a_day", 100, "https://developers.google.com/youtube/data/determine_quota_cost"),
                limit("who_can_see", tuple(_PRIVACY)),
                Limit(name="reply_characters", value=_REPLY_LIMIT, source_url=_ERRORS, checked_on=date(2026, 12, 25)),
            ),
            # The same notes give the same video for as long as they are kept. A day is time enough to go on.
            same_key_seconds=86_400,
            can_take_down=True,
            gives_numbers=True,
            judged_by="views",
            has_ai_label=True,
            takes_picture=True,
            takes_replies=True,
            price_micros=0,
            secrets=_SECRETS,
            hosts=(_API, _UPLOADS, _SIGN_IN),
        )

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> Usable:
        try:
            return Usable(account=(await self._channel()).account)
        except Trouble as trouble:
            return trouble.usable()

    def shown(self, post: Post) -> Shown:
        text = _text(post)
        return Shown(title=post.title, text=text, title_length=_length(post.title), text_length=_length(text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        said = []
        text = _text(post)
        if not post.title.strip():
            said.append("YouTube needs a title.")
        if re.search("[<>]", post.title):
            said.append("YouTube does not allow the signs < and > in a title.")
        if re.search("[<>]", text):
            said.append("YouTube does not allow the signs < and > in a text or its credits.")
        if re.search("[<>]", " ".join(post.tags)):
            said.append("YouTube does not allow the signs < and > in a tag.")
        tags = _length(" ".join(f'"{tag}"' if " " in tag else tag for tag in post.tags))
        if tags > _TAGS_LIMIT:
            said.append(f"The tags are {tags:,} characters long together; YouTube allows {_TAGS_LIMIT}.")
        if post.seconds > _LONG_VIDEO_SECONDS:
            allowed = (await self._channel()).long_uploads
            if allowed == "eligible":
                said.append(
                    "This channel cannot upload videos longer than 15 minutes until its owner confirms a phone number "
                    "with YouTube."
                )
            elif allowed == "disallowed":
                said.append("YouTube does not let this channel upload videos longer than 15 minutes.")
        return (*said, *captions_problem(post), *picture_problem(post))

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        async with _honest(notes):
            handle = (await notes.read()).get("video")
            taken_now = handle is None
            if handle is None:
                ended = await self._upload(post, notes)
                if isinstance(ended, Standing):
                    return ended
                handle = ended
            # YouTube took it a moment ago, so it is there, even when it does not show it yet or cannot be asked.
            taken = Standing(state="delivered", handle=handle, address=_watch(handle.rpartition("/")[2]))
            try:
                standing = await self._where_it_stands(handle, notes)
            except Trouble as trouble:
                standing = taken.model_copy(update={"wait_seconds": trouble.wait_seconds})
            if taken_now and standing.state in ("not_there", "unknown"):
                standing = taken
            return await self._complete(standing, post, notes, self._clock(), self._extra_seconds_in_a_send)

    async def _upload(self, post: Post, notes: Notes) -> str | Standing:
        """Put the file there, going on where an earlier try stopped. Gives the video's handle, or why there is none."""
        upload, begun = _open_upload(await notes.read()), 0
        if upload is not None:
            # Asked before anything else, because the video may be there already, whatever became of the file here.
            told = await self._ask(upload, post, notes, None)
            if isinstance(told, (str, Standing)):
                return told
            if told is None:
                upload = None
            else:
                begun = told
        try:
            size = post.video.stat().st_size
        except OSError:
            raise unreadable("video") from None
        if upload is None:
            started = await self._start(post, size)
            if isinstance(started, Standing):
                return started
            await notes.write("size", str(size))
            await notes.write("session", started)
            upload = _Upload(started, size, finishing=False)
        while True:
            try:
                part = await asyncio.to_thread(read_part, post.video, begun, self._part_bytes)
            except OSError:
                raise unreadable("video") from None
            last = begun + len(part) >= size
            if last:
                try:
                    await notes.may_post()
                except NotAllowedNow:
                    await self._drop(upload, notes)
                    raise
                await notes.write("finishing", upload.address)  # from here on there can be a video
            answer = await self._put(upload.address, part, f"bytes {begun}-{begun + len(part) - 1}/{size}")
            if answer.status in (200, 201):
                return await self._taken(answer, notes)
            if answer.status != 308:
                return await self._refused_part(answer, upload, post, notes, last=last)
            self._pause(answer)
            received = _received(answer)
            if received >= size:
                return await self._cannot_tell(post, None, _HAS_IT_ALL)
            if received <= begun:
                raise Trouble("YouTube did not take the next part of the video.")
            begun = received

    async def _drop(self, upload: _Upload, notes: Notes) -> None:
        """Give up an upload of which no video was made. YouTube forgets it anyway after a while."""
        await notes.write("ended", upload.address)
        with suppress(PlaceBroken):
            await self._signed("DELETE", upload.address, headers={"Content-Length": "0"})

    async def _refused_part(
        self, answer: Answer, upload: _Upload, post: Post, notes: Notes, *, last: bool
    ) -> Standing:
        """A part was sent and turned down. That ends this upload, and it certainly made no video, unless its last part
        was sent before and only the answer was lost."""
        if not 400 <= answer.status < 500:
            raise self._web.unreadable()
        if upload.finishing:
            self._pause(answer)
            return await self._verdict(answer, upload, post, notes, None)
        if not last:
            self._pause_a_little(answer)  # the upload can go on after it
        # Asked again, it would only say the same. The next try begins a new one.
        await notes.write("ended", upload.address)
        if answer.status in (404, 410):
            raise Trouble("YouTube closed the upload before it was finished.")
        return self._refusal(answer)

    async def _ask(
        self, upload: _Upload, post: Post, notes: Notes, since: datetime | None
    ) -> str | int | Standing | None:
        """What became of an upload: the video's handle, how many bytes it has, all that can be said, or None when it
        is over and certainly made no video. Sends nothing.

        The answer can be about the question instead of the video. So once the last part was sent, the answer alone
        never means that there is no video.
        """
        answer = await self._put(upload.address, b"", f"bytes */{upload.size}")
        if answer.status in (200, 201):
            return await self._taken(answer, notes)
        self._pause(answer)
        if answer.status == 308 and _received(answer) < upload.size:
            return _received(answer)
        if not upload.finishing:
            return None
        if answer.status == 308:
            return await self._cannot_tell(post, since, _HAS_IT_ALL)
        return await self._verdict(answer, upload, post, notes, since)

    async def _verdict(
        self, answer: Answer, upload: _Upload, post: Post, notes: Notes, since: datetime | None
    ) -> Standing:
        """What a refusal means once there can be a video: that there is none only when it is about the video itself and
        the channel has none that could be it."""
        standing = await self._cannot_tell(post, since, _ANSWER_LOST)
        about_the_video = _reason(answer) in _NEVER or _reason(answer) == _CHANNEL_IS_FULL
        if about_the_video and not standing.could_be:
            await notes.write("ended", upload.address)
            return self._refusal(answer)
        return standing

    async def _taken(self, answer: Answer, notes: Notes) -> str:
        """YouTube has the whole video and names it."""
        video = word(answer.data, "id")
        if video is None:
            raise self._web.unreadable()
        handle = f"{word(answer.data, 'snippet', 'channelId') or ''}/{video}"
        await notes.write("video", handle)
        return handle

    def _pause(self, answer: Answer) -> None:
        """Raise when YouTube is only asking to be left alone for a while."""
        if answer.status == 403 and _reason(answer) in _PAUSES:
            raise Trouble(_PAUSES[_reason(answer)], wait_seconds=self._pause_seconds(_reason(answer)))
        if answer.status == 308 and asked_wait(answer):  # an upload that is to go on, but not yet
            raise Trouble("YouTube asked for a pause.", wait_seconds=asked_wait(answer))

    def _pause_a_little(self, answer: Answer) -> None:
        """Raise when YouTube asks for minutes, not for the rest of the day. What was begun can go on after them, and
        they are not a refusal, of which there can be only a few."""
        if _reason(answer) not in _A_DAY_IS_USED_UP:
            self._pause(answer)

    def _pause_seconds(self, reason: str) -> float:
        return self._until_a_new_day() if reason in _A_DAY_IS_USED_UP else 60.0

    async def _start(self, post: Post, size: int) -> str | Standing:
        """Open an upload. It is not a video yet, and is forgotten when nothing follows."""
        answer = await self._api(
            "POST",
            "/upload/youtube/v3/videos",
            {"uploadType": "resumable", "part": "snippet,status"},
            headers={"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"},
            json_body={
                "snippet": {
                    "title": post.title,
                    "description": _text(post),
                    "tags": list(post.tags),
                    "defaultLanguage": post.language,
                    "defaultAudioLanguage": post.language,
                },
                # Both are always said. A video without a privacy status would be public.
                "status": {
                    "privacyStatus": _PRIVACY[post.who_can_see],
                    "containsSyntheticMedia": post.made_with_ai,
                },
            },
        )
        if answer.status != 200:
            return self._refusal(answer)
        address: str = answer.headers.get("Location", "")
        if not self._web.is_own(address):
            raise Trouble("YouTube pointed to an address that is not its own.")
        return address

    async def _put(self, address: str, content: bytes, span: str) -> Answer:
        return await self._signed(
            "PUT", address, headers={"Content-Range": span, "Content-Type": "video/mp4"}, content=content
        )

    def _refusal(self, answer: Answer) -> Standing:
        if not 400 <= answer.status < 500:
            raise self._web.unreadable()
        self._pause_a_little(answer)
        reason = _reason(answer)
        if reason in _PAUSES:
            return _later(_PAUSES[reason], self._pause_seconds(reason))
        if reason == _CHANNEL_IS_FULL:
            return _later("This channel has reached YouTube's number of uploads for one day.", 86_400)
        if reason == "insufficientPermissions":
            raise Trouble(_NO_RIGHT, "needs_setup")
        if reason in _NEVER or answer.status != 403:
            sentence = _NEVER.get(reason, "YouTube did not accept the video.")
            return Standing(state="refused", reason=sentence, again="never")
        return _later("YouTube does not let this channel upload at the moment.", None)

    # --- Captions and the picture

    async def _complete(
        self, standing: Standing, post: Post, notes: Notes, since: datetime, seconds: float
    ) -> Standing:
        """Add what is still missing of a video that this place sent, and say what is.

        `look` does this too, though it sends nothing else: one short fault would lose the captions for good otherwise.
        """
        kept = await notes.read()
        video = kept.get("video", "").rpartition("/")[2]
        if standing.state not in ("delivered", "live") or (standing.handle or "").rpartition("/")[2] != video:
            return standing
        extras = {"captions": self._add_captions} if post.captions is not None else {}
        # YouTube takes the picture of a Short only once it has worked on the video.
        if post.picture is not None and (standing.state == "live" or not _is_short(post)):
            extras["picture"] = self._add_picture
        now = self._clock()
        in_time = now - since < _EXTRAS_FOR
        missing = []
        for name, add in extras.items():
            noted = kept.get(name, "")
            if noted != "added" and in_time and _is_due(noted, now):
                noted = await self._try(name, partial(add, post, video), noted, now, notes, seconds)
            if noted != "added":
                missing.append(name)
        if not missing:
            return standing
        sentence = f"The {' and the '.join(missing)} could not be added{' yet' if in_time else ''}."
        return standing.model_copy(update={"reason": sentence})

    async def _try(
        self, name: str, add: Callable[[], Awaitable[bool]], noted: str, now: datetime, notes: Notes, seconds: float
    ) -> str:
        """Try once more, and note it: "added", or how many tries there were and when the next one is due.

        That is at once after the first, and then after 1, 4, 16, 64, 256 and 1,024 minutes, or when YouTube says. Each
        try for captions costs 400 of the 10,000 units YouTube gives for a day, so there cannot be many.
        """
        tries = int(noted.split()[0]) + 1 if noted else 1
        gap = 60.0 * 4 ** (tries - 2) if tries > 1 else 0.0

        async def note(value: str) -> str:
            await notes.write(name, value)
            return value

        def next_after(seconds: float) -> str:
            return f"{tries} {(now + timedelta(seconds=seconds)).isoformat()}"

        # Counted before it is made, because this can end while YouTube is still silent.
        tried = await note(next_after(gap))
        try:
            async with asyncio.timeout(seconds):
                return await note("added") if await add() else tried
        except Trouble as trouble:
            wait = trouble.wait_seconds or 0.0
            return await note(next_after(wait)) if wait > gap else tried
        except (OSError, TimeoutError):
            return tried

    async def _add_captions(self, post: Post, video: str) -> bool:
        assert post.captions is not None
        about = json.dumps({"snippet": {"videoId": video, "language": post.language, "name": ""}})
        mark = token_hex(16)
        track = await asyncio.to_thread(post.captions.read_bytes)
        content = (
            f"--{mark}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{about}\r\n"
            f"--{mark}\r\nContent-Type: application/octet-stream\r\nContent-Transfer-Encoding: binary\r\n\r\n"
        ).encode() + track + f"\r\n--{mark}--\r\n".encode()
        answer = await self._api(
            "POST",
            "/upload/youtube/v3/captions",
            {"uploadType": "multipart", "part": "snippet"},
            headers={"Content-Type": f"multipart/related; boundary={mark}"},
            content=content,
        )
        self._pause(answer)
        return answer.status == 200 or _reason(answer) == "captionExists"  # an earlier try added them

    async def _add_picture(self, post: Post, video: str) -> bool:
        assert post.picture is not None
        if _is_short(post):
            worked_on = await self._video(video, "processingDetails")
            if word(worked_on, "processingDetails", "processingStatus") != "succeeded":
                return False  # it would be taken, but might not be used
        picture = await asyncio.to_thread(post.picture.read_bytes)
        answer = await self._api(
            "POST",
            "/upload/youtube/v3/thumbnails/set",
            {"videoId": video},
            headers={"Content-Type": picture_type(post.picture) or "application/octet-stream"},
            content=picture,
        )
        self._pause(answer)
        return answer.status == 200

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            handle = handle if handle is not None else kept.get("video")
            upload = _open_upload(kept)
            if handle is None and upload is not None:
                told = await self._ask(upload, post, notes, since)
                if isinstance(told, Standing):
                    return told
                handle = told if isinstance(told, str) else None
            if handle is not None:
                standing = await self._where_it_stands(handle, notes)
                return await self._complete(standing, post, notes, since, self._extra_seconds)
            # The notes say that there is no video, and the channel's own list has to agree.
            alike = await self._alike(post, since)
            return Standing(state="unknown", could_be=alike) if alike else Standing(state="not_there")

    async def _where_it_stands(self, handle: str, notes: Notes | None = None) -> Standing:
        channel, _, video = handle.rpartition("/")
        shown = await self._video(video, "snippet,status")
        owner = word(shown, "snippet", "channelId") or channel
        # A private video of another channel looks like none at all, and an address from the owner names no channel.
        if owner and (shown is None or not channel) and owner != (await self._channel()).channel_id:
            return Standing(
                state="unknown", reason="The video is on another YouTube channel than the one connected now."
            )
        kept = {} if notes is None else await notes.read()
        if shown is None:
            if kept.get("video") == handle and "shown" not in kept:
                # Its lists may be late, so until it was in one, its absence proves nothing.
                return Standing(state="unknown", reason="YouTube took the video, but does not show it yet.")
            return Standing(state="not_there")
        if notes is not None and kept.get("video") == handle and "shown" not in kept:
            await notes.write("shown", "yes")
        status = found(shown, "status")
        uploaded = word(status, "uploadStatus")
        here = {
            "handle": f"{owner}/{video}",
            "address": _watch(video),
            "who_can_see": _WHO.get(word(status, "privacyStatus") or ""),
        }
        if uploaded == "deleted":
            return Standing(state="removed", **here)
        if uploaded == "failed":
            return Standing(state="refused", reason="YouTube could not read the video file.", again="never", **here)
        if uploaded == "rejected":
            why = _REJECTED.get(word(status, "rejectionReason") or "")
            sentence = f"YouTube rejected the video {why}." if why else "YouTube rejected the video."
            return Standing(state="refused", reason=sentence, again="never", **here)
        return Standing(state="live" if uploaded == "processed" else "delivered", **here)

    async def _cannot_tell(self, post: Post, since: datetime | None, reason: str) -> Standing:
        return Standing(state="unknown", could_be=await self._alike(post, since), reason=reason)

    async def _alike(self, post: Post, since: datetime | None) -> tuple[str, ...]:
        """Videos of this channel with the same title, among its last 50. They could be this one, or not."""
        uploads = (await self._channel()).uploads
        if uploads is None:
            return ()
        params = {"playlistId": uploads, "part": "snippet", "maxResults": "50"}
        answer = await self._api("GET", "/youtube/v3/playlistItems", params)
        if answer.status == 404:  # a channel that never had a video has no such list
            return ()
        addresses = []
        for item in entries(found(self._readable(answer), "items")):
            video = word(item, "snippet", "resourceId", "videoId")
            when = _time(word(item, "snippet", "publishedAt"))
            if video is None or word(item, "snippet", "title") != post.title:
                continue
            if since is None or when is None or when >= since - timedelta(minutes=5):  # clocks can differ a little
                addresses.append(_watch(video))
        return tuple(addresses[:5])

    def handle_at(self, address: str) -> str | None:
        """The video at an address, without its channel, which only YouTube can tell."""
        try:
            parts = urlsplit(address)
            host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
        except ValueError:
            return None
        if parts.scheme not in ("https", "http"):
            return None
        way = parts.path.strip("/").split("/")
        video = None
        if host == "youtu.be" and len(way) == 1:
            video = way[0]
        elif host == "youtube.com" and way == ["watch"]:
            video = parse_qs(parts.query).get("v", [""])[0]
        elif (host == "youtube.com" and way[0] == "shorts") or (host == "studio.youtube.com" and way[0] == "video"):
            video = way[1] if len(way) > 1 else None
        return video if video and re.fullmatch(r"[A-Za-z0-9_-]{6,32}", video) else None

    async def remove(self, handle: str) -> Standing:
        answer = await self._api("DELETE", "/youtube/v3/videos", {"id": handle.rpartition("/")[2]})
        forbidden = _reason(answer) == "forbidden"
        if answer.status == 403 and not forbidden:
            self._readable(answer)  # says what is in the way, by raising
        standing = await self._where_it_stands(handle)
        if standing.state == "not_there":
            return Standing(state="removed")
        if standing.state not in ("delivered", "live"):
            return standing
        if forbidden:
            return standing.model_copy(
                update={
                    "state": "refused",
                    "reason": "YouTube does not let the connected channel take this video down.",
                    "again": "never",
                }
            )
        return standing.model_copy(update={"reason": "YouTube still has the video."})

    async def numbers(self, handle: str) -> Numbers:
        shown = await self._video(handle.rpartition("/")[2], "statistics")
        return Numbers(
            read_at=self._clock(),
            views=whole(shown, "statistics", "viewCount"),
            likes=whole(shown, "statistics", "likeCount"),
            comments=whole(shown, "statistics", "commentCount"),
        )

    async def there_since(self, handle: str) -> datetime | None:
        """When YouTube says that the video was published."""
        return _time(word(await self._video(handle.rpartition("/")[2], "snippet"), "snippet", "publishedAt"))

    # --- Comments

    async def comments(self, handle: str) -> tuple[Comment, ...]:
        """The newest 200. Threads are read newest first until that many are there, so a new answer under a very old
        comment of a busy video can be missed."""
        video = handle.rpartition("/")[2]
        ours = (await self._channel()).channel_id
        calls = 0

        async def ask(kind: str, params: Mapping[str, str], page: str | None) -> Answer:
            nonlocal calls
            calls += 1
            if calls > _MOST_CALLS:
                raise Trouble("This video has more comments than can be read at once.")
            params = {**params, "maxResults": "100", "textFormat": "plainText", **({"pageToken": page} if page else {})}
            return await self._api("GET", f"/youtube/v3/{kind}", params)

        said: list[Comment] = []
        page: str | None = ""
        while page is not None and len(said) < _MOST_COMMENTS:
            answer = await ask("commentThreads", {"videoId": video, "part": "snippet,replies", "order": "time"}, page)
            if answer.status == 403 and _reason(answer) == "commentsDisabled":
                return ()
            threads, page = self._page(answer)
            for thread in threads:
                top = found(thread, "snippet", "topLevelComment")
                said += self._comment(top, ours)
                # A thread brings a few of its answers along. The others cost a call, so only then is one made.
                items = entries(found(thread, "replies", "comments"))
                total = whole(thread, "snippet", "totalReplyCount")
                if total is None or total > len(items):
                    items = []
                    more: str | None = ""
                    while more is not None:
                        params = {"parentId": word(top, "id") or "", "part": "snippet"}
                        part, more = self._page(await ask("comments", params, more))
                        items += part
                said += [one for item in items for one in self._comment(item, ours)]
        said.sort(key=lambda one: one.written_at or datetime.min.replace(tzinfo=UTC))
        return tuple(said[-_MOST_COMMENTS:])

    def _page(self, answer: Answer) -> tuple[list[object], str | None]:
        if answer.status == 404:
            raise Trouble("YouTube no longer has this video or comment.")
        self._needs_the_right(answer)
        data = self._readable(answer)
        items = found(data, "items")
        if not isinstance(items, list):
            raise self._web.unreadable()
        return items, word(data, "nextPageToken")

    def _comment(self, item: object, ours: str) -> list[Comment]:
        """One comment, or none for one that is held for review. Our own are kept even then, so that a reply whose
        answer was lost is found and not made again."""
        number, snippet = word(item, "id"), found(item, "snippet")
        if number is None or not isinstance(snippet, dict):
            raise self._web.unreadable()
        is_ours = word(snippet, "authorChannelId", "value") == ours
        if snippet.get("moderationStatus") not in (None, "published") and not is_ours:
            return []
        # The first is the words as they were written, which only their author is given.
        text = word(snippet, "textOriginal") or word(snippet, "textDisplay") or ""
        return [
            Comment(
                comment_id=number,
                answers=word(snippet, "parentId"),
                author=(word(snippet, "authorDisplayName") or "")[:300],
                text=text[:10_000],
                is_ours=is_ours,
                written_at=_time(word(snippet, "publishedAt")),
            )
        ]

    async def reply(self, handle: str, comment_id: str, text: str) -> str:
        if not text.strip():
            raise Trouble("The reply is empty.")
        if _length(text) > _REPLY_LIMIT:
            raise Trouble(f"The reply is longer than the {_REPLY_LIMIT:,} characters that YouTube allows.")
        # YouTube has one level of answers, so an answer to an answer goes under the comment that began the thread.
        answer = await self._api("GET", "/youtube/v3/comments", {"id": comment_id, "part": "snippet"})
        self._needs_the_right(answer)
        items = found(self._readable(answer), "items")
        if not isinstance(items, list):
            raise self._web.unreadable()
        if not items:
            raise Trouble("That comment is no longer on YouTube.")
        parent = word(items[0], "snippet", "parentId") or comment_id
        try:
            answer = await self._api(
                "POST",
                "/youtube/v3/comments",
                {"part": "snippet"},
                json_body={"snippet": {"parentId": parent, "textOriginal": text}},
            )
            number = word(answer.data, "id")
            if answer.status == 200 and number is not None:
                return number
            raise self._no_reply(answer)
        except Trouble as trouble:
            trouble.may_have_sent = trouble.sent
            raise

    def _no_reply(self, answer: Answer) -> Trouble:
        """Why a reply was not taken. Anything but a clear no may have made it all the same."""
        if not 400 <= answer.status < 500:
            return self._web.unreadable()
        reason = _reason(answer)
        if reason in _PAUSES:
            return Trouble("YouTube asked for a pause.", wait_seconds=self._pause_seconds(reason))
        self._needs_the_right(answer)
        if reason == "commentsDisabled":
            return Trouble("Comments are turned off for this video.")
        if reason == "parentCommentNotFound":
            return Trouble("That comment is no longer on YouTube.")
        return Trouble("YouTube did not accept the reply.")

    def _needs_the_right(self, answer: Answer) -> None:
        if answer.status == 403 and _reason(answer) == "insufficientPermissions":
            raise Trouble(_NO_RIGHT, "needs_setup")

    async def _video(self, video: str, part: str) -> object:
        """A video as YouTube describes it, or None when this channel sees none."""
        data = self._readable(await self._api("GET", "/youtube/v3/videos", {"id": video, "part": part}))
        return next((item for item in entries(found(data, "items")) if word(item, "id") == video), None)

    async def _channel(self) -> _Channel:
        params = {"mine": "true", "part": "snippet,contentDetails,status"}
        data = self._readable(await self._api("GET", "/youtube/v3/channels", params))
        channel = next(iter(entries(found(data, "items"))), None)
        channel_id = word(channel, "id")
        if channel_id is None:
            raise Trouble("The connected Google account has no YouTube channel.", "needs_setup")
        return _Channel(
            channel_id,
            word(channel, "snippet", "customUrl") or word(channel, "snippet", "title") or "A channel without a name",
            word(channel, "contentDetails", "relatedPlaylists", "uploads"),
            word(channel, "status", "longUploadsStatus"),
        )

    # --- Asking

    async def _api(
        self,
        method: str,
        path: str,
        params: Mapping[str, str],
        *,
        headers: Mapping[str, str] | None = None,
        json_body: object | None = None,
        content: bytes | None = None,
    ) -> Answer:
        address = self._web.address(_API, path)
        return await self._signed(method, address, params=params, headers=headers, json_body=json_body, content=content)

    async def _signed(
        self,
        method: str,
        address: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json_body: object | None = None,
        content: bytes | None = None,
    ) -> Answer:
        """Ask as the channel. Raises for an outage and for a connection that is no longer accepted."""
        for renew in (False, True):
            answer = await self._web.ask(
                method,
                address,
                params=params,
                headers={**(headers or {}), "Authorization": f"Bearer {await self._access(renew)}"},
                json=json_body,
                content=content,
            )
            if answer.status != 401:
                break
            if _reason(answer) == "youtubeSignupRequired":
                raise Trouble("The connected Google account has no YouTube channel.", "needs_setup")
        else:
            raise _not_accepted()
        busy = self._web.busy(answer)
        if busy is not None:
            raise busy
        return answer

    def _readable(self, answer: Answer) -> object:
        """The data of a good answer to a question."""
        if answer.status == 200 and isinstance(answer.data, dict):
            return answer.data
        reason = _reason(answer)
        if reason in _PAUSES:
            wait = self._pause_seconds(reason)
            sentence = "asked for a pause" if wait <= 60 else "answers no more questions from this installation today"
            raise Trouble(f"YouTube {sentence}.", wait_seconds=wait)
        if answer.status == 403:
            raise Trouble("YouTube does not let the connected account do this.", "needs_setup")
        raise self._web.unreadable()

    async def _access(self, renew: bool) -> str:
        """An access token. Each lasts about an hour, so it is kept until shortly before that."""
        if self._token is not None and not renew and self._clock() < self._token[1]:
            return self._token[0]
        self._token = None
        if not all(self._secrets.values()):
            raise Trouble("YouTube is not connected yet.", "needs_setup")
        answer = await self._web.ask(
            "POST",
            self._web.address(_SIGN_IN, "/token"),
            form={
                "client_id": self._secrets["YOUTUBE_CLIENT_ID"],
                "client_secret": self._secrets["YOUTUBE_CLIENT_SECRET"],
                "refresh_token": self._secrets["YOUTUBE_REFRESH_TOKEN"],
                "grant_type": "refresh_token",
            },
        )
        busy = self._web.busy(answer)
        if busy is not None:
            raise busy
        if answer.status in (400, 401, 403):
            raise _not_accepted()
        token, scope = word(answer.data, "access_token"), word(answer.data, "scope")
        if answer.status != 200 or token is None:
            raise self._web.unreadable()
        if scope is not None and _RIGHT not in scope.split():
            raise Trouble(_NO_RIGHT, "needs_setup")
        lasts = whole(answer.data, "expires_in") or 0
        self._token = (token, self._clock() + timedelta(seconds=max(0, lasts - 60)))
        return token

    def _until_a_new_day(self) -> float:
        """Seconds until Google counts from zero again, at midnight Pacific time: 08:00 UTC, and 07:00 in summer, when
        this waits an hour longer than it has to. Real time zones need data that not every installation has."""
        now = self._clock()
        midnight = now.replace(hour=8, minute=0, second=0, microsecond=0)
        return ((midnight if now < midnight else midnight + timedelta(days=1)) - now).total_seconds()


@asynccontextmanager
async def _honest(notes: Notes) -> AsyncIterator[None]:
    """Whatever goes wrong inside says whether there can be a video all the same."""
    try:
        yield
    except PlaceBroken as broken:
        kept = await notes.read()
        upload = _open_upload(kept)
        broken.may_have_sent = "video" in kept or (upload is not None and upload.finishing)
        raise


def _open_upload(kept: Mapping[str, str]) -> _Upload | None:
    address = kept.get("session")
    if address is None or kept.get("ended") == address:
        return None
    return _Upload(address, int(kept["size"]), finishing=kept.get("finishing") == address)


def _not_accepted() -> Trouble:
    return Trouble("YouTube no longer accepts the connection to this channel. Connect it again.", "needs_setup")


def _text(post: Post) -> str:
    return paragraphs(post.text, post.credits)


def _length(text: str) -> int:
    """Characters as UTF-16 counts them, so that most emoji are two. YouTube's page only says "characters", and this is
    the stricter way to read it."""
    return len(text.encode("utf-16-le")) // 2


def _is_short(post: Post) -> bool:
    return post.aspect != "16:9" and post.seconds <= _SHORT_SECONDS


def _later(sentence: str, wait_seconds: float | None) -> Standing:
    return Standing(state="refused", reason=sentence, again="later", wait_seconds=wait_seconds)


def _is_due(noted: str, now: datetime) -> bool:
    return not noted or now >= datetime.fromisoformat(noted.split()[1])


def _received(answer: Answer) -> int:
    """How many bytes an unfinished upload has, from a header such as `bytes=0-999999`. None yet: no header."""
    told = re.fullmatch(r"(?:bytes=)?0-(\d+)", answer.headers.get("Range", ""))
    return int(told[1]) + 1 if told else 0


def _reason(answer: Answer) -> str:
    """Google's short name for what is wrong, or nothing."""
    problems = entries(found(answer.data, "error", "errors"))
    return (word(problems[0], "reason") if problems else None) or ""


def _watch(video: str) -> str:
    return f"https://www.youtube.com/watch?v={video}"


def _time(value: str | None) -> datetime | None:
    try:
        when = datetime.fromisoformat(value or "")
    except ValueError:
        return None
    return when.replace(tzinfo=when.tzinfo or UTC)
