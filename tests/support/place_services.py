"""What tests of places need: a post, notes that can be cut off, and stand-ins for the outside services.

The stand-ins are small web servers on this machine, written from each service's official documentation. They check
requests as strictly as that says, and keep what they were given, so a test can count what was really posted.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import Message
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import TracebackType
from typing import Any, Self
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from salience.posting.contracts import Post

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

    async def read(self) -> dict[str, str]:
        return dict(self.kept)

    async def write(self, name: str, value: str) -> None:
        self.kept[name] = value
        self.written.append(name)
        if name == self.die_after:
            self.die_after = None
            raise CutOff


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
                    if upset is None or upset.handled:
                        reply = stand_in.reply(asked)
                    if upset is not None:
                        reply = upset.reply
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
        self._tokens: set[str] = set()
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
            return self._start(asked) if asked.method == "POST" else self._part(asked)
        routes: dict[tuple[str, str], Callable[[Asked], Reply]] = {
            ("GET", "/youtube/v3/videos"): self._list,
            ("DELETE", "/youtube/v3/videos"): self._delete,
            ("GET", "/youtube/v3/channels"): self._channels,
            ("GET", "/youtube/v3/playlistItems"): self._uploads,
            ("POST", "/upload/youtube/v3/captions"): self._captions,
            ("POST", "/upload/youtube/v3/thumbnails/set"): self._picture,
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
                item = {"id": video, **{part: dict(found[part]) for part in parts if part != "id"}}
                item.get("status", {}).pop("containsSyntheticMedia", None)  # said in answers to writes only
                items.append(item)
        return answer({"kind": "youtube#videoListResponse", "items": items})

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
        self.pictures[asked.query["videoId"]] = asked.body
        return answer({"items": [{}]})


def _only(values: dict[str, Any], *names: str) -> dict[str, Any]:
    return {name: values[name] for name in names if name in values}
