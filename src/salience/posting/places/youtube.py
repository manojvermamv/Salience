"""YouTube, by its Data API v3.

A video goes there in an upload that can go on after a break. The upload has an address of its own, which is written
down before the first byte is sent: it knows how much arrived, and gives the finished video again when that answer was
lost. So one send makes one video, or says that it cannot tell. The facts are from the pages named beside them.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from secrets import token_hex
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

from salience.posting.contracts import (
    Limit,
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
from salience.posting.places.files import picture_type, unreadable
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

# The one right that covers sending, looking, taking down and captions.
_RIGHT = "https://www.googleapis.com/auth/youtube.force-ssl"

# A part has to be a multiple of 256 KiB. The page advises one single part, for speed. Parts are used all the same:
# as long as the last one was not sent there can be no video, and that is worth more here than a few requests.
_PART_UNIT = 262_144
_PART_BYTES = 32 * _PART_UNIT

_PRIVACY: Mapping[WhoCanSee, str] = {"only_me": "private", "with_link": "unlisted", "everyone": "public"}
_WHO: Mapping[str, WhoCanSee] = {privacy: who for who, privacy in _PRIVACY.items()}

_LATER = {
    "uploadLimitExceeded": "This channel has reached YouTube's number of uploads for one day.",
    "quotaExceeded": "YouTube takes no more uploads from this installation today.",
    "rateLimitExceeded": "YouTube asked for a pause between uploads.",
    "forbidden": "YouTube does not let this channel upload at the moment.",
}
_NEVER = {
    "invalidTitle": "YouTube did not accept the title.",
    "invalidDescription": "YouTube did not accept the text.",
    "invalidTags": "YouTube did not accept the tags.",
}
_REJECTED = {
    "claim": "because of a copyright claim",
    "copyright": "because of a copyright claim",
    "duplicate": "because it is already there",
    "inappropriate": "because of its content",
    "length": "because it is too long",
    "termsOfUse": "because of its terms of use",
    "trademark": "because of a trademark",
}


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
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if part_bytes <= 0 or part_bytes % _PART_UNIT:
            raise ValueError("a part of an upload must be a multiple of 256 KiB")
        self._secrets = {name: secret(settings, name) for name in _SECRETS}
        self._web = Web("YouTube", self.card.hosts, test_url=test_url)
        self._part_bytes = part_bytes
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
            ),
            # The same notes give the same video for as long as they are kept. A day is time enough to go on.
            same_key_seconds=86_400,
            can_take_down=True,
            gives_numbers=True,
            judged_by="views",
            has_ai_label=True,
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
        return tuple(said)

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
            await self._add_extras(post, handle, notes)
            try:
                standing = await self._where_it_stands(handle, post, notes)
            except Trouble:
                standing = None
            if standing is None or (taken_now and standing.state in ("not_there", "unknown")):
                # YouTube took it a moment ago, so it is there, even when it does not show it yet or cannot be asked.
                return Standing(state="delivered", handle=handle, address=_watch(handle.rpartition("/")[2]))
            return standing

    async def _upload(self, post: Post, notes: Notes) -> str | Standing:
        """Put the file there, going on where an earlier try stopped. Gives the video's handle, or why there is none."""
        kept = await notes.read()
        address, begun = kept.get("session"), 0
        if address is not None:
            # Asked before anything else, because the video may be there already, whatever became of the file here.
            answer = await self._how_far(kept)
            if answer.status == 404:  # the upload ran out
                if "finishing" in kept:
                    return await self._cannot_tell(post, None)
                address = None
            else:
                ended = await self._ended(answer, notes)
                if ended is not None:
                    return ended
                begun = _received(answer)
        try:
            size = post.video.stat().st_size
        except OSError:
            raise unreadable("video") from None
        if address is None:
            started = await self._start(post, size)
            if isinstance(started, Standing):
                return started
            address = started
            await notes.write("size", str(size))
            await notes.write("session", address)
        while True:
            try:
                part = await asyncio.to_thread(read_part, post.video, begun, self._part_bytes)
            except OSError:
                raise unreadable("video") from None
            if begun + len(part) >= size:
                await notes.write("finishing", "yes")  # from here on there can be a video
            answer = await self._put(address, part, f"bytes {begun}-{begun + len(part) - 1}/{size}")
            ended = await self._ended(answer, notes)
            if ended is not None:
                return ended
            if _received(answer) <= begun:
                raise Trouble("YouTube did not take the next part of the video.")
            begun = _received(answer)

    async def _how_far(self, kept: Mapping[str, str]) -> Answer:
        """What an upload has. It answers with the whole video when it was finished. Sends nothing."""
        return await self._put(kept["session"], b"", f"bytes */{kept['size']}")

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

    async def _ended(self, answer: Answer, notes: Notes) -> str | Standing | None:
        """What an upload's answer means: the video it became, a refusal, or None when more bytes are wanted."""
        if answer.status == 308:
            return None
        if answer.status == 404:
            raise Trouble("YouTube closed the upload before it was finished.")
        if answer.status not in (200, 201):
            return self._refusal(answer)
        video = word(answer.data, "id")
        if video is None:
            raise self._web.unreadable()
        handle = f"{word(answer.data, 'snippet', 'channelId') or ''}/{video}"
        await notes.write("video", handle)
        return handle

    def _refusal(self, answer: Answer) -> Standing:
        if not 400 <= answer.status < 500:
            raise self._web.unreadable()
        reason = _reason(answer)
        if reason in _LATER:
            wait = self._until_a_new_day() if reason == "quotaExceeded" else None
            return Standing(state="refused", reason=_LATER[reason], again="later", wait_seconds=wait)
        return Standing(
            state="refused", reason=_NEVER.get(reason, "YouTube did not accept the video."), again="never"
        )

    async def _add_extras(self, post: Post, handle: str, notes: Notes) -> None:
        """Add the captions and the picture. The video is there already, so what cannot be added is left out."""
        kept = await notes.read()
        video = handle.rpartition("/")[2]
        if post.captions is not None and "captions" not in kept:
            await notes.write("captions", "added" if await self._add_captions(post, video) else "left out")
        if post.picture is not None and "picture" not in kept and not _is_short(post):
            await notes.write("picture", "added" if await self._add_picture(post, video) else "left out")

    async def _add_captions(self, post: Post, video: str) -> bool:
        assert post.captions is not None
        about = json.dumps({"snippet": {"videoId": video, "language": post.language, "name": ""}})
        mark = token_hex(16)
        try:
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
        except (OSError, Trouble):
            return False
        return answer.status == 200 or _reason(answer) == "captionExists"  # an earlier try added them

    async def _add_picture(self, post: Post, video: str) -> bool:
        assert post.picture is not None
        try:
            picture = await asyncio.to_thread(post.picture.read_bytes)
            answer = await self._api(
                "POST",
                "/upload/youtube/v3/thumbnails/set",
                {"videoId": video},
                headers={"Content-Type": picture_type(post.picture) or "application/octet-stream"},
                content=picture,
            )
        except (OSError, Trouble):
            return False
        return answer.status == 200

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            handle = handle if handle is not None else kept.get("video")
            if handle is None and "session" in kept:
                answer = await self._how_far(kept)
                if answer.status != 404:
                    ended = await self._ended(answer, notes)
                    if isinstance(ended, Standing):
                        return ended
                    if ended is None:
                        return Standing(state="not_there", reason="The upload to YouTube is not finished.")
                    handle = ended
                elif "finishing" in kept:
                    return await self._cannot_tell(post, since)
            if handle is not None:
                return await self._where_it_stands(handle, post, notes)
            alike = await self._alike(post, since)
            return Standing(state="unknown", could_be=alike) if alike else Standing(state="not_there")

    async def _where_it_stands(self, handle: str, post: Post | None = None, notes: Notes | None = None) -> Standing:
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
        left_out = None if post is None or notes is None else _left_out(post, kept)
        return Standing(state="live" if uploaded == "processed" else "delivered", reason=left_out, **here)

    async def _cannot_tell(self, post: Post, since: datetime | None) -> Standing:
        return Standing(
            state="unknown",
            could_be=await self._alike(post, since),
            reason="The last answer from YouTube was lost, and it can no longer be asked for.",
        )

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
        if reason == "quotaExceeded":
            wait = self._until_a_new_day()
            raise Trouble("YouTube answers no more questions from this installation today.", wait_seconds=wait)
        if reason == "rateLimitExceeded":
            raise Trouble("YouTube asked for a pause.", wait_seconds=60)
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
            raise Trouble(
                "The connection to YouTube lacks the right to manage videos. Connect it again and allow that.",
                "needs_setup",
            )
        lasts = whole(answer.data, "expires_in") or 0
        self._token = (token, self._clock() + timedelta(seconds=max(0, lasts - 60)))
        return token

    def _until_a_new_day(self) -> float:
        """Seconds until Google counts from zero again, at midnight Pacific time. In summer that is an hour early."""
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
        broken.may_have_sent = "finishing" in kept or "video" in kept
        raise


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


def _left_out(post: Post, kept: Mapping[str, str]) -> str | None:
    """What of the post is not there, for the owner to know."""
    missing = [
        name
        for name, wanted in (("captions", post.captions), ("picture", None if _is_short(post) else post.picture))
        if wanted is not None and kept.get(name) != "added"
    ]
    said = []
    if missing:
        said.append(f"The {' and the '.join(missing)} could not be added.")
    if post.picture is not None and _is_short(post):
        said.append(
            "YouTube chose the picture itself, because it takes one for a Short only after it has worked on the video."
        )
    return " ".join(said) or None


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
