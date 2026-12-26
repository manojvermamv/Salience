"""What tests of places need: a post, notes that can be cut off, and stand-ins for the outside services.

The stand-ins are small web servers on this machine, written from each service's official documentation. They check
requests as strictly as that says, and keep what they were given, so a test can count what was really posted.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.message import Message
from email.parser import BytesParser
from html import escape, unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import TracebackType
from typing import Any, Self
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from salience.posting.contracts import NotAllowedNow, Post

MP4 = b"\0\0\0\x18ftypmp42\0\0\0\0mp42isom"
CAPTIONS = "WEBVTT\n\n00:00.000 --> 00:02.000\nThe sky scatters blue light.\n"
JPEG = b"\xff\xd8\xff\xe0\0\x10JFIF\0" + b"\1" * 40 + b"\xff\xd9"


def a_post(folder: Path, *, size: int = 5_000, **changes: Any) -> Post:
    """A post with real files in `folder`. Every argument of `Post` can be changed."""
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / "finished.mp4"
    content = (MP4 + bytes(range(256)) * (size // 256 + 1))[:size]
    video.write_bytes(content)
    captions = folder / "finished.vtt"
    captions.write_text(CAPTIONS)
    picture = folder / "finished.jpg"
    picture.write_bytes(JPEG)
    told: dict[str, Any] = {
        "video": video,
        "video_sha256": hashlib.sha256(content).hexdigest(),
        "seconds": 42.0,
        "aspect": "16:9",
        "captions": captions,
        "picture": picture,
        "title": "Why the sky is blue",
        "text": "Short light waves scatter more than long ones.",
        "tags": ("science", "blue sky"),
        "credits": "Footage: NASA, public domain.",
        "language": "en",
        "made_with_ai": True,
        "who_can_see": "everyone",
    }
    return Post(**{**told, **changes})


class CutOff(BaseException):
    """The worker died. Not an Exception, so that nothing in a place can catch it by accident."""


class KeptNotes:
    """Notes as posting keeps them. `die_after` ends the worker right after that note was kept."""

    def __init__(self, die_after: str | None = None) -> None:
        self.kept: dict[str, str] = {}
        self.written: list[str] = []
        self.die_after = die_after
        self.no: NotAllowedNow | None = None  # what it says when a place asks whether it may still post
        self.asked = 0

    async def read(self) -> dict[str, str]:
        return dict(self.kept)

    async def write(self, name: str, value: str) -> None:
        self.kept[name] = value
        self.written.append(name)
        if name == self.die_after:
            self.die_after = None
            raise CutOff

    async def may_post(self) -> None:
        self.asked += 1
        if self.no is not None:
            raise self.no


# --- A web server that lives for one test


@dataclass(frozen=True)
class Asked:
    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]  # names in lower case
    body: bytes


@dataclass(frozen=True)
class Reply:
    status: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)

    def json(self) -> Any:
        return json.loads(self.body)


def answer(value: object, status: int = 200, **headers: str) -> Reply:
    return Reply(status, json.dumps(value).encode(), {"Content-Type": "application/json", **headers})


@dataclass(frozen=True)
class _Upset:
    method: str
    path: str
    reply: Reply | None
    handled: bool
    first_bytes: int | None


class StandIn:
    """One service. `asked` is every request it got, and `upset` makes the next fitting one go wrong."""

    def __init__(self) -> None:
        self.asked: list[Asked] = []
        self.now = datetime.now(UTC)
        self.down = False  # no request gets a useful answer
        self.hangs_at: tuple[str, ...] = ()  # requests for these paths are read, and then nothing comes
        self._over = threading.Event()
        self._upsets: list[_Upset] = []
        self._one_at_a_time = threading.Lock()
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _handle(self) -> None:
                parts = urlsplit(self.path)
                with stand_in._one_at_a_time:
                    upset = stand_in._next_upset(self.command, parts.path)
                    length = int(self.headers.get("Content-Length") or 0)
                    whole = upset is None or upset.first_bytes is None
                    asked = Asked(
                        method=self.command,
                        path=parts.path,
                        query={name: values[-1] for name, values in parse_qs(parts.query).items()},
                        headers={name.lower(): value for name, value in self.headers.items()},
                        body=self.rfile.read(length if whole or upset is None else upset.first_bytes or 0),
                    )
                    stand_in.asked.append(asked)
                    reply: Reply | None = None
                    hangs = parts.path.endswith(stand_in.hangs_at) if stand_in.hangs_at else False
                    if hangs:
                        pass
                    elif stand_in.down:
                        reply = Reply(503)
                    elif upset is None or upset.handled:
                        reply = stand_in.reply(asked)
                    if upset is not None:
                        reply = upset.reply
                if hangs:
                    stand_in._over.wait()
                if reply is None:
                    self.close_connection = True
                    return
                self.send_response(reply.status)
                for name, value in reply.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(reply.body)))
                self.end_headers()
                self.wfile.write(reply.body)

            do_GET = do_POST = do_PUT = do_DELETE = _handle

            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self._over.set()
        self._server.shutdown()
        self._server.server_close()

    def upset(
        self,
        method: str,
        path: str,
        reply: Reply | None = None,
        *,
        handled: bool = False,
        first_bytes: int | None = None,
    ) -> None:
        """The next `method` request whose path ends in `path` gets `reply`, or no answer at all.

        `handled`: the service did what was asked before that. `first_bytes`: the line broke after so many.
        """
        self._upsets.append(_Upset(method, path, reply, handled, first_bytes))

    def _next_upset(self, method: str, path: str) -> _Upset | None:
        for upset in self._upsets:
            if upset.method == method and path.endswith(upset.path):
                self._upsets.remove(upset)
                return upset
        return None

    def reply(self, asked: Asked) -> Reply:
        raise NotImplementedError


def _multipart(asked: Asked) -> list[Message]:
    head = f"Content-Type: {asked.headers['content-type']}\r\n\r\n".encode()
    message = BytesParser().parsebytes(head + asked.body)
    assert message.is_multipart()
    parts = message.get_payload()
    assert isinstance(parts, list)
    return [part for part in parts if isinstance(part, Message)]


def _payload(part: Message) -> bytes:
    content = part.get_payload(decode=True)
    assert isinstance(content, bytes)
    return content


# --- YouTube Data API v3, read on 2026-12-23:
# developers.google.com/youtube/data/guides/using_resumable_upload_protocol, .../reference/rest/v3/videos (insert,
# list, delete), .../captions/insert, .../thumbnails/set, .../channels/list, .../playlistItems/list, .../errors, and
# developers.google.com/identity/protocols/oauth2/web-server#offline


GOOGLE = "https://www.googleapis.com/auth/"


def youtube_error(status: int, reason: str) -> Reply:
    problem = {"message": f"A message about {reason}", "domain": "youtube.video", "reason": reason}
    return answer({"error": {"code": status, "message": problem["message"], "errors": [problem]}}, status)


class YouTubeStandIn(StandIn):
    settings = {
        "YOUTUBE_CLIENT_ID": "an-installation.apps.example",
        "YOUTUBE_CLIENT_SECRET": "client-secret-hush",
        "YOUTUBE_REFRESH_TOKEN": "refresh-token-hush",
    }

    def __init__(self) -> None:
        super().__init__()
        self.scope = GOOGLE + "youtube.force-ssl"
        self.channel: dict[str, str] | None = {"id": "UCown", "title": "Sky facts", "customUrl": "@skyfacts"}
        self.long_uploads = "allowed"
        self.sessions: dict[str, dict[str, Any]] = {}
        self.videos: dict[str, dict[str, Any]] = {}
        self.files: dict[str, bytes] = {}
        self.captions: dict[str, list[tuple[str, bytes]]] = {}
        self.pictures: dict[str, bytes] = {}
        self.slow_to_delete = False
        self.makes_shorts = False  # its videos are upright and short
        self.refuses_videos: Reply | None = None  # said when the last part of an upload has come
        self._tokens: set[str] = set()
        self.comments: dict[str, dict[str, Any]] = {}
        self.comments_disabled = False
        self.page_size = 100  # smaller makes more pages
        self._parts = {
            "snippet": ("title", "description", "tags", "defaultLanguage", "defaultAudioLanguage", "categoryId"),
            "status": ("privacyStatus", "containsSyntheticMedia", "selfDeclaredMadeForKids", "embeddable"),
        }

    def forget_tokens(self) -> None:
        """All access tokens run out, as they do after about an hour."""
        self._tokens.clear()

    def expire_sessions(self) -> None:
        self.sessions.clear()

    def add_video(self, title: str, *, channel: str = "UCown", privacy: str = "private", status: str = "processed") -> str:
        """A video that somebody else, or the owner by hand, put there."""
        return self._new_video({"snippet": {"title": title}, "status": {"privacyStatus": privacy}}, b"", channel, status)

    def _new_video(self, told: dict[str, Any], content: bytes, channel: str, status: str) -> str:
        video = uuid4().hex[:11]
        self.files[video] = content
        self.videos[video] = {
            "id": video,
            "snippet": {**told["snippet"], "channelId": channel, "publishedAt": self.now.isoformat()},
            "status": {"privacyStatus": "public", **told.get("status", {}), "uploadStatus": status},
            "statistics": {"viewCount": "0", "likeCount": "0", "commentCount": "0", "favoriteCount": "0"},
        }
        return video

    def reply(self, asked: Asked) -> Reply:
        if (asked.method, asked.path) == ("POST", "/token"):
            return self._token(asked)
        token = asked.headers.get("authorization", "").removeprefix("Bearer ")
        if token not in self._tokens:
            return youtube_error(401, "authError")
        if asked.path == "/upload/youtube/v3/videos":
            if asked.method == "DELETE":
                # How an upload is given up at other services of Google. The documents of YouTube do not say it.
                return Reply(499 if self.sessions.pop(asked.query.get("upload_id", ""), None) else 404)
            return self._start(asked) if asked.method == "POST" else self._part(asked)
        routes: dict[tuple[str, str], Callable[[Asked], Reply]] = {
            ("GET", "/youtube/v3/videos"): self._list,
            ("DELETE", "/youtube/v3/videos"): self._delete,
            ("GET", "/youtube/v3/channels"): self._channels,
            ("GET", "/youtube/v3/playlistItems"): self._uploads,
            ("POST", "/upload/youtube/v3/captions"): self._captions,
            ("POST", "/upload/youtube/v3/thumbnails/set"): self._picture,
            ("GET", "/youtube/v3/commentThreads"): self._threads,
            ("GET", "/youtube/v3/comments"): self._replies,
            ("POST", "/youtube/v3/comments"): self._reply,
        }
        route = routes.get((asked.method, asked.path))
        return youtube_error(404, "notFound") if route is None else route(asked)

    def _token(self, asked: Asked) -> Reply:
        form = {name: values[0] for name, values in parse_qs(asked.body.decode()).items()}
        told = (form.get("client_id"), form.get("client_secret"))
        if told != (self.settings["YOUTUBE_CLIENT_ID"], self.settings["YOUTUBE_CLIENT_SECRET"]):
            return answer({"error": "invalid_client"}, 401)
        if form.get("grant_type") != "refresh_token" or form.get("refresh_token") != self.settings["YOUTUBE_REFRESH_TOKEN"]:
            return answer({"error": "invalid_grant", "error_description": "Token has been revoked."}, 400)
        token = f"access-token-hush-{uuid4().hex}"
        self._tokens.add(token)
        return answer({"access_token": token, "expires_in": 3920, "scope": self.scope, "token_type": "Bearer"})

    def _start(self, asked: Asked) -> Reply:
        if asked.query.get("uploadType") != "resumable":
            return youtube_error(501, "notImplemented")
        told = json.loads(asked.body)
        if self.channel is None:
            return youtube_error(401, "youtubeSignupRequired")
        if set(told) - set(asked.query.get("part", "").split(",")):
            return youtube_error(400, "unexpectedPart")
        for part, values in told.items():
            if set(values) - set(self._parts[part]):
                return youtube_error(400, "invalidVideoMetadata")
        snippet = told.get("snippet", {})
        title, text = snippet.get("title", ""), snippet.get("description", "")
        if not title.strip() or len(title) > 100 or re.search("[<>]", title):
            return youtube_error(400, "invalidTitle")
        if len(text) > 5_000 or re.search("[<>]", text):
            return youtube_error(400, "invalidDescription")
        if len(" ".join(f'"{tag}"' if " " in tag else tag for tag in snippet.get("tags", []))) > 500:
            return youtube_error(400, "invalidTags")
        kind = asked.headers.get("x-upload-content-type", "")
        if not kind.startswith("video/") and kind != "application/octet-stream":
            return youtube_error(400, "badRequest")
        session = uuid4().hex
        size = int(asked.headers["x-upload-content-length"])
        self.sessions[session] = {"told": told, "size": size, "content": b"", "ended": None}
        return Reply(200, headers={"Location": f"{self.url}{asked.path}?uploadType=resumable&upload_id={session}"})

    def _part(self, asked: Asked) -> Reply:
        session = self.sessions.get(asked.query.get("upload_id", ""))
        if session is None:
            return youtube_error(404, "notFound")
        if session["ended"] is not None:
            return Reply(session["ended"].status, session["ended"].body, session["ended"].headers)
        told = re.fullmatch(r"bytes (?:\*|(\d+)-(\d+))/(\d+)", asked.headers["content-range"])
        assert told is not None and int(told[3]) == session["size"]
        assert told[1] is None or int(told[1]) <= int(told[2]) < session["size"]
        if told[1] is not None:
            announced = int(told[2]) - int(told[1]) + 1
            assert announced == int(asked.headers["content-length"])
            last = int(told[2]) + 1 == session["size"]
            if not last and announced % 262_144:
                return youtube_error(400, "badRequest")
            if int(told[1]) == len(session["content"]):  # anything but the very next byte is not taken at all
                session["content"] += asked.body
        elif asked.body:
            return youtube_error(400, "badRequest")
        if told[1] is not None and len(session["content"]) == session["size"]:
            # From now on every question gets this answer again, "regardless of whether it succeeded or failed".
            if self.refuses_videos is not None:
                session["ended"] = self.refuses_videos
            else:
                assert self.channel is not None
                video = self._new_video(session["told"], session["content"], self.channel["id"], "uploaded")
                session["ended"] = answer(self.videos[video], 201)
            return self._part(asked)
        received = len(session["content"])
        return Reply(308, headers={"Range": f"bytes=0-{received - 1}"} if received else {})

    def _seen(self, video: str) -> dict[str, Any] | None:
        found = self.videos.get(video)
        own = found is not None and self.channel is not None and found["snippet"]["channelId"] == self.channel["id"]
        if found is None or (found["status"]["privacyStatus"] == "private" and not own):
            return None
        return found

    def _list(self, asked: Asked) -> Reply:
        parts = asked.query["part"].split(",")
        items = []
        for video in asked.query["id"].split(","):
            found = self._seen(video)
            if found is not None:
                found = {**found, "processingDetails": {"processingStatus": self._processing(found)}}
                item = {"id": video, **{part: dict(found[part]) for part in parts if part != "id"}}
                item.get("status", {}).pop("containsSyntheticMedia", None)  # said in answers to writes only
                items.append(item)
        return answer({"kind": "youtube#videoListResponse", "items": items})

    @staticmethod
    def _processing(video: dict[str, Any]) -> str:
        done = video["status"].get("uploadStatus") == "processed"
        return str(video.get("processing", "succeeded" if done else "processing"))

    def _delete(self, asked: Asked) -> Reply:
        found = self._seen(asked.query["id"])
        if found is None:
            return youtube_error(404, "videoNotFound")
        if self.channel is None or found["snippet"]["channelId"] != self.channel["id"]:
            return youtube_error(403, "forbidden")
        if not self.slow_to_delete:
            del self.videos[asked.query["id"]]
        return Reply(204)

    def _channels(self, asked: Asked) -> Reply:
        assert asked.query["mine"] == "true"
        if self.channel is None:
            return answer({"pageInfo": {"totalResults": 0}})
        every = {
            "id": self.channel["id"],
            "snippet": {name: value for name, value in self.channel.items() if name != "id"},
            "contentDetails": {"relatedPlaylists": {"likes": "LL", "uploads": "UU" + self.channel["id"][2:]}},
            "status": {"privacyStatus": "public", "longUploadsStatus": self.long_uploads},
        }
        wanted = ("id", *asked.query["part"].split(","))
        return answer({"items": [{name: value for name, value in every.items() if name in wanted}]})

    def _uploads(self, asked: Asked) -> Reply:
        assert self.channel is not None and int(asked.query["maxResults"]) <= 50
        if asked.query["playlistId"] != "UU" + self.channel["id"][2:]:
            return youtube_error(404, "playlistNotFound")
        own = [video for video in self.videos.values() if video["snippet"]["channelId"] == self.channel["id"]]
        items = [
            {"snippet": {**_only(video["snippet"], "title", "publishedAt"), "resourceId": {"videoId": video["id"]}}}
            for video in reversed(own)
        ]
        return answer({"items": items[: int(asked.query["maxResults"])]})

    # Comments: .../v3/docs/commentThreads/list, comments/list, comments/insert and errors, read on 2026-12-25.

    def say(
        self, video: str, text: str, *, parent: str | None = None, channel: str = "UCother", held: bool = False
    ) -> str:
        """A comment on a video, or an answer to a top-level one."""
        self.now += timedelta(seconds=1)
        number = f"Ug{uuid4().hex[:16]}"
        comment = number if parent is None else f"{parent}.{number}"
        snippet: dict[str, Any] = {
            "textDisplay": text,
            "authorDisplayName": "@skyfacts" if channel == "UCown" else "@curious",
            "authorChannelId": {"value": channel},
            "publishedAt": self.now.isoformat(),
        }
        if parent is None:
            snippet["videoId"] = video
        else:
            snippet["parentId"] = parent
        if held:
            snippet["moderationStatus"] = "heldForReview"
        self.comments[comment] = {"id": comment, "snippet": snippet}
        return comment

    def _page(self, asked: Asked, items: list[Any]) -> Reply:
        assert 1 <= int(asked.query["maxResults"]) <= 100 and asked.query["textFormat"] == "plainText"
        start, size = int(asked.query.get("pageToken", "0")), min(self.page_size, int(asked.query["maxResults"]))
        page: dict[str, Any] = {"items": items[start : start + size]}
        if start + size < len(items):
            page["nextPageToken"] = str(start + size)
        return answer(page)

    def _threads(self, asked: Asked) -> Reply:
        assert asked.query["part"] == "snippet,replies" and asked.query["order"] == "time"
        video = asked.query["videoId"]
        if self._seen(video) is None:
            return youtube_error(404, "videoNotFound")
        if self.comments_disabled:
            return youtube_error(403, "commentsDisabled")
        tops = [each for each in self.comments.values() if each["snippet"].get("videoId") == video]
        items = []
        for top in reversed(tops):
            replies = [each for each in self.comments.values() if each["snippet"].get("parentId") == top["id"]]
            snippet = {"videoId": video, "topLevelComment": top, "totalReplyCount": len(replies)}
            thread: dict[str, Any] = {"id": top["id"], "snippet": snippet}
            if replies:
                thread["replies"] = {"comments": replies[-5:]}  # "a limited number (at most 5)"
            items.append(thread)
        return self._page(asked, items)

    def _replies(self, asked: Asked) -> Reply:
        if "id" in asked.query:
            found = self.comments.get(asked.query["id"])
            return answer({"items": [] if found is None else [found]})
        replies = [
            each for each in self.comments.values() if each["snippet"].get("parentId") == asked.query["parentId"]
        ]
        return self._page(asked, replies)

    def _reply(self, asked: Asked) -> Reply:
        assert asked.query == {"part": "snippet"}
        snippet = json.loads(asked.body)["snippet"]
        assert set(snippet) == {"parentId", "textOriginal"}
        if self.comments_disabled:
            return youtube_error(403, "commentsDisabled")
        parent = self.comments.get(snippet["parentId"])
        if parent is None or "parentId" in parent["snippet"]:  # only one level of answers
            return youtube_error(404, "parentCommentNotFound")
        if len(snippet["textOriginal"]) > 10_000:
            return youtube_error(400, "commentTextTooLong")
        assert self.channel is not None
        made = self.say("", snippet["textOriginal"], parent=parent["id"], channel=self.channel["id"])
        return answer(self.comments[made])

    def _captions(self, asked: Asked) -> Reply:
        assert asked.query["uploadType"] == "multipart" and asked.headers["content-type"].startswith("multipart/related")
        about, track = _multipart(asked)
        assert about.get_content_type() == "application/json"
        snippet = json.loads(_payload(about))["snippet"]
        assert set(snippet) == {"videoId", "language", "name"} and len(snippet["name"].encode()) <= 150
        if self._seen(snippet["videoId"]) is None:
            return youtube_error(404, "videoNotFound")
        tracks = self.captions.setdefault(snippet["videoId"], [])
        if any(language == snippet["language"] for language, _ in tracks):
            return youtube_error(409, "captionExists")
        tracks.append((snippet["language"], _payload(track)))
        return answer({"id": uuid4().hex, "snippet": snippet})

    def _picture(self, asked: Asked) -> Reply:
        if self._seen(asked.query["videoId"]) is None:
            return youtube_error(404, "videoNotFound")
        if len(asked.body) < 4 or asked.headers["content-type"] not in ("image/jpeg", "image/png"):
            return youtube_error(400, "invalidImage")
        if not self.makes_shorts or self._processing(self.videos[asked.query["videoId"]]) == "succeeded":
            self.pictures[asked.query["videoId"]] = asked.body  # one for a Short is lost when it comes too early
        return answer({"items": [{}]})


def _only(values: dict[str, Any], *names: str) -> dict[str, Any]:
    return {name: values[name] for name in names if name in values}


# --- Mastodon 4.5, read on 2026-12-23: docs.joinmastodon.org/methods/statuses, /methods/media, /methods/instance,
# /methods/accounts, /methods/apps, /entities/Status, /api/rate-limits, /user/posting. For what those leave open, the
# server's own code, github.com/mastodon/mastodon: app/services/post_status_service.rb (the order of checks),
# app/services/process_mentions_service.rb and app/models/account.rb (who is named), and, as in versions 4.3 to 4.5,
# app/validators/status_length_validator.rb with config/initializers/twitter_regex.rb (how long a text is). For threads,
# read on 2026-12-25 at v4.5.0: app/lib/text_formatter.rb (a name is shown without its server), app/models/status.rb
# (which answers are counted) and app/lib/account_statuses_filter.rb (an owner's list has the direct ones too).

_PATH = r"[^\s<>()?]"
_IN_BRACKETS = rf"\((?:{_PATH}+|{_PATH}*\({_PATH}+\){_PATH}*)\)"
_PATH_END = rf"(?:[^\s()?!*\"'「」<>;:=,.$%\[\]~&|]|{_IN_BRACKETS})"
_LABEL = r"[^\W_](?:[\w-]*[^\W_])?\."
_OFFICIAL_LINK = re.compile(
    rf"(?<![A-Za-z0-9@＠$#＃])https?://(?:{_LABEL})+(?:com|org|net|gov|social|de|jp)(?=[^0-9A-Za-z@+-]|$)"
    rf"(?::\d+)?(?:/(?:{_PATH}*(?:{_IN_BRACKETS}{_PATH}*)*{_PATH_END}|{_PATH}+/)*)?"
    r"(?:\?[^\s<>\"`{}\\]*[A-Za-z0-9_&=#/\-\u00a0-\U0010fffd])?",
    re.IGNORECASE,
)
_OFFICIAL_MENTION = re.compile(r"(?<![=/\w])@([A-Za-z0-9_]+(?:[.-]+[A-Za-z0-9_]+)*)(@\w+(?:[.-]+\w+)*)?")


def mastodon_error(status: int, message: str) -> Reply:
    return answer({"error": message}, status)


def _formatted(text: str) -> str:
    """A text as a Mastodon server writes it out: paragraphs, links cut up for show, and names as cards."""

    def marked(found: re.Match[str]) -> str:
        if found["name"]:
            name = found["name"][1:]
            return f'<span class="h-card"><a href="https://sky.example/@{name}">@<span>{name}</span></a></span>'
        url = found["url"]
        hidden, shown, rest = url[:8], url[8:38], url[38:]
        return (
            f'<a href="{url}" target="_blank"><span class="invisible">{hidden}</span>'
            f'<span class="ellipsis">{shown}</span><span class="invisible">{rest}</span></a>'
        )

    found = r"(?P<url>https://[^\s<]+)|(?P<name>(?<![\w/=])@\w+)(?:@\w+(?:[.-]+\w+)*)?"
    written = re.sub(found, marked, escape(text, quote=False))
    return "".join(f"<p>{part}</p>" for part in written.split("\n\n")).replace("\n", "<br />")


class MastodonStandIn(StandIn):
    settings = {"MASTODON_SERVER": "https://sky.example", "MASTODON_TOKEN": "mastodon-token-hush"}

    def __init__(self) -> None:
        super().__init__()
        self.username = "skyfacts"
        self.scopes = ["profile", "read:statuses", "write:media", "write:statuses"]
        self.limits: dict[str, Any] = {
            "statuses": {"max_characters": 500, "max_media_attachments": 4, "characters_reserved_per_url": 23},
            "media_attachments": {
                "supported_mime_types": ["image/jpeg", "video/mp4"],
                "video_size_limit": 103_809_024,
            },
        }
        self.looks_until_ready = 0  # how often a new video is still being worked on when it is asked about
        self.unreadable_video = False
        self.keep_deleted = False
        self.closed = False  # shows nothing at all without signing in
        self.media: dict[str, dict[str, Any]] = {}
        self.posts: dict[str, dict[str, Any]] = {}
        self.texts: dict[str, str] = {}  # post -> the text it was sent with
        self.meets: dict[int, str] = {}  # which call that makes a post meets what: `lost`, `unheard` or `refused`
        self.calls_to_post = 0
        self._keys: dict[tuple[str, str], tuple[str, datetime]] = {}
        self._last_id = 109_000

    def _new_id(self) -> str:
        self._last_id += 1
        return str(self._last_id)

    def _next_upset(self, method: str, path: str) -> _Upset | None:
        if (method, path) == ("POST", "/api/v1/statuses"):
            self.calls_to_post += 1
            what = self.meets.pop(self.calls_to_post, None)
            if what in ("lost", "unheard"):  # its answer is lost, or the call itself
                return _Upset(method, path, None, what == "lost", None)
            if what == "refused":
                return _Upset(method, path, mastodon_error(422, "Validation failed"), False, None)
        return super()._next_upset(method, path)

    def pass_time(self, seconds: float) -> None:
        """Keys are kept for an hour, and media that no post uses for about a day."""
        self.now += timedelta(seconds=seconds)
        self._keys = {key: kept for key, kept in self._keys.items() if self.now - kept[1] < timedelta(hours=1)}
        used = {file["id"] for post in self.posts.values() for file in post["media_attachments"]}
        for media in [each for each, file in self.media.items() if self.now - file["at"] > timedelta(days=1)]:
            if media not in used:
                del self.media[media]

    def forget_keys(self) -> None:
        self._keys.clear()

    def add_post(self, text: str, *, username: str = "skyfacts", visibility: str = "public") -> str:
        """A post that somebody else, or the owner by hand, put there."""
        file = {"id": self._new_id(), "type": "video"}
        return str(self._new_post(username, f"<p>{text}</p>", visibility, [file])["id"])

    def say(self, to: str, text: str, *, username: str = "curious", visibility: str = "public") -> str:
        """Somebody answers a post, or an answer."""
        return str(self._answer(username, text, self.posts[to], visibility)["id"])

    def _answer(self, username: str, text: str, to: dict[str, Any], visibility: str) -> dict[str, Any]:
        self.now += timedelta(seconds=1)
        named = [name.lstrip("@") for name in self.names(text)]
        mentions = [{"id": "id-" + name, "username": name, "acct": name} for name in named]
        post = self._new_post(username, _formatted(text), visibility, [])
        post |= {"in_reply_to_id": to["id"], "in_reply_to_account_id": to["account"]["id"], "mentions": mentions}
        self._count_answer(post, 1)
        return post

    def _count_answer(self, post: dict[str, Any], change: int) -> None:
        """Only an answer that others can pass on is counted, whoever wrote it."""
        to = self.posts.get(post.get("in_reply_to_id", ""), {})
        if post["visibility"] in ("public", "unlisted") and "replies_count" in to:
            to["replies_count"] += change

    def _new_post(self, username: str, content: str, visibility: str, files: list[dict[str, Any]]) -> dict[str, Any]:
        post = self._new_id()
        self.posts[post] = {
            "id": post,
            "created_at": self.now.isoformat(),
            "visibility": visibility,
            "uri": f"https://sky.example/users/{username}/statuses/{post}",
            "url": f"https://sky.example/@{username}/{post}",
            "content": content,
            "replies_count": 0,
            "reblogs_count": 0,
            "favourites_count": 0,
            "account": {"id": "id-" + username, "username": username, "acct": username},
            "media_attachments": files,
        }
        return self.posts[post]

    def sent_to(self, post: str) -> list[str]:
        """Everyone the text of a post names, who are shown it whoever else can see it."""
        inline = re.sub(r"</?(?:span|a)\b[^>]*>", "", self.posts[post]["content"])  # a name is cut up for show
        return self.names(unescape(re.sub(r"<[^>]*>", " ", inline)))

    @staticmethod
    def names(text: str) -> list[str]:
        # For Ruby a mark, such as a Hindi vowel sign, is part of a word, and no name begins inside one.
        marked = (unicodedata.category(text[found.start() - 1]).startswith("M") if found.start() else False
                  for found in _OFFICIAL_MENTION.finditer(text))
        return [found[0] for found, inside in zip(_OFFICIAL_MENTION.finditer(text), marked, strict=True) if not inside]

    def reply(self, asked: Asked) -> Reply:
        signed = asked.headers.get("authorization") == "Bearer " + self.settings["MASTODON_TOKEN"]
        if self.closed and not signed:
            return mastodon_error(401, "This method requires an authenticated user")
        if (asked.method, asked.path) == ("GET", "/api/v2/instance"):
            return answer({"domain": "sky.example", "version": "4.5.0", "configuration": self.limits})
        if not signed:
            return mastodon_error(401, "The access token is invalid")
        kind, _, one = asked.path.removeprefix("/api/").partition("/")[2].partition("/")
        routes: dict[tuple[str, str], tuple[str, Callable[[Asked, str], Reply]]] = {
            ("GET", "accounts"): ("read:statuses", self._account),
            ("GET", "apps"): ("", lambda *_: answer({"name": "An app", "scopes": self.scopes})),
            ("POST", "media"): ("write:media", self._upload),
            ("GET", "media"): ("write:media", self._media),
            ("DELETE", "media"): ("write:media", self._drop_media),
            ("POST", "statuses"): ("write:statuses", self._post),
            ("GET", "statuses"): ("read:statuses", self._status),
            ("DELETE", "statuses"): ("write:statuses", self._delete),
        }
        route = routes.get((asked.method, kind))
        if route is None:
            return mastodon_error(404, "Record not found")
        if route[0] and one != "verify_credentials" and not {route[0], route[0].split(":")[0]} & set(self.scopes):
            return mastodon_error(403, "This action is outside the authorized scopes")
        return route[1](asked, one)

    def _account(self, asked: Asked, one: str) -> Reply:
        if one == "verify_credentials":
            return answer({"id": "id-" + self.username, "username": self.username, "acct": self.username})
        assert one == f"id-{self.username}/statuses" and int(asked.query["limit"]) <= 40
        own = [
            post for post in self.posts.values()
            if post["account"]["username"] == self.username
            and (post["media_attachments"] or asked.query.get("only_media") != "true")
            and (
                post.get("in_reply_to_account_id") in (None, post["account"]["id"])
                or asked.query.get("exclude_replies") != "true"
            )
        ]
        return answer(list(reversed(own))[: int(asked.query["limit"])])

    def _upload(self, asked: Asked, _: str) -> Reply:
        assert asked.path == "/api/v2/media"
        parts = {str(part.get_param("name", header="content-disposition")): part for part in _multipart(asked)}
        assert set(parts) <= {"file", "thumbnail", "description", "focus"}
        file = parts["file"]
        if file.get_content_type() not in self.limits["media_attachments"]["supported_mime_types"]:
            return mastodon_error(422, "Validation failed: File content type is invalid, File is invalid")
        media = self._new_id()
        self.media[media] = {
            "id": media,
            "at": self.now,
            "content": _payload(file),
            "thumbnail": _payload(parts["thumbnail"]) if "thumbnail" in parts else None,
            "description": _payload(parts["description"]).decode() if "description" in parts else None,
            "looks_left": self.looks_until_ready,
            "used": False,
            "type": file.get_content_type().partition("/")[0],
        }
        return answer({"id": media, "type": self.media[media]["type"], "url": None}, 202)

    def _drop_media(self, asked: Asked, one: str) -> Reply:
        media = self.media.get(one)
        if media is None or media["used"]:
            return mastodon_error(404 if media is None else 422, "Record not found")
        del self.media[one]
        return answer({})

    def _media(self, asked: Asked, one: str) -> Reply:
        media = self.media.get(one)
        if media is None or media["used"]:  # one that a post uses is no longer found here
            return mastodon_error(404, "Record not found")
        if self.unreadable_video:
            return mastodon_error(422, "Error processing thumbnail for uploaded media")
        if media["looks_left"] > 0:
            media["looks_left"] -= 1
            return answer({"id": one, "type": "video", "url": None}, 206)
        return answer({"id": one, "type": "video", "url": f"https://files.sky.example/{one}.mp4"})

    def _post(self, asked: Asked, _: str) -> Reply:
        form = parse_qs(asked.body.decode(), strict_parsing=True)
        allowed = {"status", "media_ids[]", "visibility", "language", "sensitive", "spoiler_text", "in_reply_to_id"}
        assert set(form) <= allowed
        key = (self.username, asked.headers.get("idempotency-key", ""))
        if key[1] and key in self._keys:  # looked at before anything else
            earlier = self.posts.get(self._keys[key][0])
            return answer(earlier) if earlier is not None else mastodon_error(404, "Record not found")
        files = [self.media.get(media) for media in form.get("media_ids[]", [])]
        if any(file is None or file["used"] for file in files):
            return mastodon_error(422, "Validation failed: Media not found or already attached to another post")
        to = form.get("in_reply_to_id", [""])[0]
        if to and to not in self.posts:
            return mastodon_error(404, "Record not found")
        if any(file["looks_left"] > 0 for file in files if file is not None):
            return mastodon_error(422, "Cannot attach files that have not finished processing.")
        if len(files) > self.limits["statuses"]["max_media_attachments"]:
            return mastodon_error(422, "Validation failed: Cannot attach more than 4 files")
        if len(files) > 1 and any(file["type"] != "image" for file in files if file is not None):
            return mastodon_error(422, "Cannot attach a video to a post that already contains images")
        if any(len(file["description"] or "") > 1500 for file in files if file is not None):
            return mastodon_error(422, "Validation failed: Description is too long")
        text = form["status"][0]
        if self.length(text) > self.limits["statuses"]["max_characters"]:
            return mastodon_error(422, "Validation failed: Text character limit of 500 exceeded")
        for file in files:
            assert file is not None
            file["used"] = True
        used = [{"id": file["id"], "type": "video"} for file in files if file is not None]
        visibility = form.get("visibility", ["public"])[0]
        if to:
            post = self._answer(self.username, text, self.posts[to], visibility)
        else:
            content = "".join(f"<p>{escape(part)}</p>" for part in text.split("\n\n")).replace("\n", "<br />")
            post = self._new_post(self.username, content if used else _formatted(text), visibility, used)
        self.texts[post["id"]] = text
        self._keys[key] = (post["id"], self.now)
        return answer(post)

    @staticmethod
    def length(text: str) -> int:
        """Links are 23 whatever their length, and of a full mention only the name counts."""
        counted, end = [], 0
        for link in _OFFICIAL_LINK.finditer(text):
            counted += [_OFFICIAL_MENTION.sub(r"@\1", text[end : link.start()]), "x" * 23]
            end = link.end()
        return len("".join(counted) + _OFFICIAL_MENTION.sub(r"@\1", text[end:]))

    def _status(self, asked: Asked, one: str) -> Reply:
        number, _, more = one.partition("/")
        post = self.posts.get(number)
        if post is None or not self._visible(post):
            return mastodon_error(404, "Record not found")
        if more != "context":
            return answer(post)
        under, descendants = {number}, []
        for other in self.posts.values():  # in the order they were written, so parents come first
            if other.get("in_reply_to_id") in under and self._visible(other):
                under.add(other["id"])
                descendants.append(other)
        return answer({"ancestors": [], "descendants": descendants})

    def _visible(self, post: dict[str, Any]) -> bool:
        own = post["account"]["username"] == self.username
        named = any(mention["username"] == self.username for mention in post.get("mentions", ()))
        return own or named or post["visibility"] not in ("private", "direct")

    def _delete(self, asked: Asked, one: str) -> Reply:
        post = self.posts.get(one)
        if post is None or post["account"]["username"] != self.username:
            return mastodon_error(404, "Record not found")
        if not self.keep_deleted:
            del self.posts[one]
            self._count_answer(post, -1)
        return answer({**post, "text": "the words of the post"})
