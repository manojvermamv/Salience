"""A stand-in for one PeerTube server, read on 2026-12-25 from its REST API description and server code
(github.com/Chocobozzz/PeerTube: support/doc/api/openapi.yaml, server/core/controllers/api/videos/upload.ts,
server/core/lib/uploadx.ts, middlewares/validators) and the upload protocol it names, node-uploadx proto.md."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs
from uuid import uuid4

from tests.support.place_services import Asked, Reply, StandIn, _multipart, _payload, answer

_INIT = {"name", "channelId", "filename", "privacy", "description", "tags", "language", "waitTranscoding", "aiUsage"}


def peertube_error(status: int, code: str) -> Reply:
    return answer({"type": "about:blank", "status": status, "code": code, "detail": "A message."}, status)


class PeerTubeStandIn(StandIn):
    settings = {
        "PEERTUBE_SERVER": "https://tube.example",
        "PEERTUBE_USERNAME": "skyfacts",
        "PEERTUBE_PASSWORD": "peertube-password-hush",
        "PEERTUBE_CHANNEL": "sky_channel",
    }

    def __init__(self) -> None:
        super().__init__()
        self.channels = [{"id": 7, "name": "sky_channel", "host": "tube.example"}]
        self.two_factor = False
        self.quota = -1
        self.quota_daily = -1
        self.quota_used = 0
        self.min_chunk = 0
        self.max_chunk = 100_000_000
        self.new_state = 2  # "to transcode", as with waitTranscoding
        self.keep_deleted = False
        self.refuses_videos: Reply | None = None
        self.refuses_captions = False
        self.uploads: dict[str, dict[str, Any]] = {}
        self.videos: dict[str, dict[str, Any]] = {}
        self.captions: dict[str, dict[str, bytes]] = {}
        self.pictures: dict[str, bytes] = {}
        self.comments: dict[str, list[dict[str, Any]]] = {}  # by the video's uuid, oldest first
        self._last_comment = 100
        self._tokens: dict[str, datetime] = {}

    def pass_time(self, seconds: float) -> None:
        """Tokens last a day, and an upload that nothing was added to for an hour is cleared away."""
        self.now += timedelta(seconds=seconds)
        self.uploads = {key: kept for key, kept in self.uploads.items() if self.now - kept["at"] < timedelta(hours=1)}

    def forget_tokens(self) -> None:
        self._tokens.clear()

    def finish(self) -> None:
        for video in self.videos.values():
            video["state"] = {"id": 1}

    def add_video(self, name: str, *, channel: str = "sky_channel", filename: str = "holiday.mp4") -> str:
        """A video that somebody else, or the owner by hand, put there."""
        return str(self._new_video({"name": name, "filename": filename, "privacy": 1}, b"", channel, 1)["shortUUID"])

    def _new_video(self, told: dict[str, Any], content: bytes, channel: str, state: int) -> dict[str, Any]:
        uuid = str(uuid4())
        self.videos[uuid] = {
            "id": len(self.videos) + 1,
            "uuid": uuid,
            "shortUUID": uuid4().hex[:22],
            "name": told["name"],
            "description": told.get("description"),
            "tags": told.get("tags", []),
            "privacy": {"id": told["privacy"]},
            "language": {"id": told.get("language")},
            "aiUsage": {"id": told.get("aiUsage", 1)},
            "state": {"id": state},
            "createdAt": self.now.isoformat(),
            "channel": {"name": channel, "host": "tube.example"},
            "blacklisted": False,
            "views": 0,
            "likes": 0,
            "comments": 0,
            "content": content,
            "inputFilename": told["filename"],
        }
        return self.videos[uuid]

    def _find(self, one: str) -> dict[str, Any] | None:
        return next((v for v in self.videos.values() if one in (v["uuid"], v["shortUUID"], str(v["id"]))), None)

    @staticmethod
    def _public(video: dict[str, Any]) -> dict[str, Any]:
        return {name: value for name, value in video.items() if name not in ("content", "inputFilename")}

    def _owns(self, video: dict[str, Any]) -> bool:
        return video["channel"]["name"] in [channel["name"] for channel in self.channels]

    def reply(self, asked: Asked) -> Reply:
        if (asked.method, asked.path) == ("GET", "/api/v1/oauth-clients/local"):
            return answer({"client_id": "client-of-this-server", "client_secret": "client-secret-hush"})
        if (asked.method, asked.path) == ("POST", "/api/v1/users/token"):
            return self._token(asked)
        if (asked.method, asked.path) == ("GET", "/api/v1/config"):
            chunks = {"maxChunkSize": self.max_chunk, "minChunkSize": self.min_chunk}
            return answer({"client": {"videos": {"resumableUpload": chunks}}})
        token = asked.headers.get("authorization", "").removeprefix("Bearer ")
        if token not in self._tokens or self.now - self._tokens[token] >= timedelta(days=1):
            return peertube_error(401, "invalid_token")
        if asked.path == "/api/v1/videos/upload-resumable":
            routes: dict[str, Callable[[Asked], Reply]] = {"POST": self._start, "PUT": self._part}
            return routes.get(asked.method, self._cancel)(asked)
        if (asked.method, asked.path) == ("GET", "/api/v1/users/me"):
            return answer(
                {
                    "account": {"name": "skyfacts", "host": "tube.example"},
                    "videoChannels": self.channels,
                    "videoQuota": self.quota,
                    "videoQuotaDaily": self.quota_daily,
                }
            )
        if (asked.method, asked.path) == ("GET", "/api/v1/users/me/video-quota-used"):
            return answer({"videoQuotaUsed": self.quota_used, "videoQuotaUsedDaily": self.quota_used})
        if (asked.method, asked.path) == ("GET", "/api/v1/users/me/videos"):
            start, count = int(asked.query.get("start", "0")), int(asked.query.get("count", "15"))
            assert count <= 100 and asked.query["sort"] == "-createdAt"
            own = [self._public(video) for video in reversed(self.videos.values()) if self._owns(video)]
            return answer({"total": len(own), "data": own[start : start + count]})
        talk = re.fullmatch(r"/api/v1/videos/([^/]+)/(comment-threads|comments)(?:/(\d+))?(/replies)?", asked.path)
        if talk is not None:
            video = self._find(talk[1])
            if video is None:
                return peertube_error(404, "not_found")
            return self._talk(asked, video["uuid"], talk[2], None if talk[3] is None else int(talk[3]), bool(talk[4]))
        one = re.fullmatch(r"/api/v1/videos/([^/]+)(/source|/captions/([^/]+))?", asked.path)
        video = None if one is None else self._find(one[1])
        if one is None or video is None:
            return peertube_error(404, "not_found")
        if asked.method == "GET" and one[2] is None:
            return answer(self._public(video))
        if not self._owns(video):
            return peertube_error(403, "forbidden")
        if asked.method == "GET" and one[2] == "/source":
            return answer({"inputFilename": video["inputFilename"]})
        if asked.method == "PUT" and one[3]:
            (part,) = _multipart(asked)
            assert part.get_param("name", header="content-disposition") == "captionfile"
            if self.refuses_captions:
                return peertube_error(400, "invalid_request")
            assert part.get_content_type() == "text/vtt"
            self.captions.setdefault(video["uuid"], {})[one[3]] = _payload(part)
            return Reply(204)
        if asked.method == "PUT":
            (part,) = _multipart(asked)
            assert part.get_param("name", header="content-disposition") == "thumbnailfile"
            self.pictures[video["uuid"]] = _payload(part)
            return Reply(204)
        if asked.method == "DELETE":
            if not self.keep_deleted:
                del self.videos[video["uuid"]]
            return Reply(204)
        return peertube_error(404, "not_found")

    def add_comment(
        self, video: str, text: str, *, to: int | None = None, name: str = "ada", host: str = "tube.example",
        **more: Any,
    ) -> int:
        """A comment on the video with this uuid; `to` is the comment that it answers."""
        self._last_comment += 1
        comments = self.comments.setdefault(video, [])
        parent = next((each for each in comments if each["id"] == to), None)
        comments.append(
            {
                "id": self._last_comment,
                "url": f"https://{host}/comments/{self._last_comment}",
                "text": text,
                "threadId": self._last_comment if parent is None else parent["threadId"],
                "inReplyToCommentId": to,
                "createdAt": (self.now + timedelta(milliseconds=self._last_comment)).isoformat(),
                "isDeleted": False,
                "heldForReview": False,
                "account": {"name": name, "host": host, "displayName": name.title()},
                **more,
            }
        )
        return self._last_comment

    def _tree(self, video: str, comment: dict[str, Any], depth: int) -> dict[str, Any]:
        """A comment and what answers it, cut in depth and width as the server cuts it."""
        children = [each for each in self.comments[video] if each["inReplyToCommentId"] == comment["id"]]
        shown = [self._tree(video, each, depth - 1) for each in children[:10]] if depth > 0 else []
        return {"comment": comment, "children": shown, "totalChildren": len(children)}

    def _talk(self, asked: Asked, video: str, kind: str, number: int | None, replies: bool) -> Reply:
        comments = self.comments.get(video, [])
        start, count = int(asked.query.get("start", "0")), int(asked.query.get("count", "15"))
        assert count <= 100
        if asked.method == "GET" and kind == "comment-threads" and number is None:
            assert asked.query["sort"] == "-createdAt"
            roots = [each for each in reversed(comments) if each["inReplyToCommentId"] is None]
            data = [
                {**each, "totalReplies": sum(c["threadId"] == each["id"] for c in comments) - 1}
                for each in roots[start : start + count]
            ]
            return answer({"total": len(roots), "data": data})
        comment = next((each for each in comments if each["id"] == number), None)
        if comment is None:
            return peertube_error(404, "not_found")
        if asked.method == "GET" and kind == "comment-threads":
            return answer(self._tree(video, comment, 5))
        if asked.method == "GET" and replies:
            depth = int(asked.query["maxDepth"])
            tree = self._tree(video, comment, 0)
            children = [each for each in comments if each["inReplyToCommentId"] == number]
            data = [self._tree(video, each, depth - 1) for each in children[start : start + count]]
            return answer({"total": tree["totalChildren"], "data": data})
        if asked.method == "POST" and kind == "comments":
            text = json.loads(asked.body)["text"]
            if not 1 <= len(text) <= 10_000:
                return peertube_error(400, "invalid_request")
            made = self.add_comment(video, text, to=number, name="skyfacts")
            return answer({"comment": self.comments[video][-1], "id": made})
        return peertube_error(404, "not_found")

    def _token(self, asked: Asked) -> Reply:
        form = {name: values[0] for name, values in parse_qs(asked.body.decode()).items()}
        if (form.get("client_id"), form.get("client_secret")) != ("client-of-this-server", "client-secret-hush"):
            return peertube_error(400, "invalid_client")
        told = (form.get("username"), form.get("password"))
        right = (self.settings["PEERTUBE_USERNAME"], self.settings["PEERTUBE_PASSWORD"])
        if form.get("grant_type") != "password" or told != right:
            return peertube_error(400, "invalid_grant")
        if self.two_factor:
            return peertube_error(401, "missing_two_factor")
        token = f"access-token-hush-{uuid4().hex}"
        self._tokens[token] = self.now
        return answer(
            {"token_type": "Bearer", "access_token": token, "expires_in": 86_400, "refresh_token": "refresh-hush"}
        )

    def _start(self, asked: Asked) -> Reply:
        told = json.loads(asked.body)
        assert set(told) <= _INIT, set(told) - _INIT
        assert asked.headers["x-upload-content-type"] == "video/mp4"
        if not 3 <= len(told["name"].strip()) <= 120 or told["channelId"] not in [c["id"] for c in self.channels]:
            return peertube_error(400, "invalid_request")
        tags = told.get("tags", [])
        if len(tags) > 5 or any(not 2 <= len(tag) <= 30 for tag in tags):
            return peertube_error(400, "invalid_request")
        if "description" in told and not 3 <= len(told["description"]) <= 10_000:
            return peertube_error(400, "invalid_request")
        if told["privacy"] not in (1, 2, 3) or not told["filename"].endswith(".mp4"):
            return peertube_error(400, "invalid_request")
        upload = uuid4().hex
        size = int(asked.headers["x-upload-content-length"])
        self.uploads[upload] = {"told": told, "size": size, "content": b"", "at": self.now}
        return Reply(201, headers={"Location": f"{self.url}{asked.path}?upload_id={upload}"})

    def _part(self, asked: Asked) -> Reply:
        upload = self.uploads.get(asked.query.get("upload_id", ""))
        if upload is None:
            return peertube_error(404, "not_found")
        told = re.fullmatch(r"bytes (?:\*|(\d+)-(\d+))/(\d+)", asked.headers["content-range"])
        assert told is not None and int(told[3]) == upload["size"]
        if told[1] is not None:
            assert int(told[2]) - int(told[1]) + 1 == int(asked.headers["content-length"])
            last = int(told[2]) + 1 == upload["size"]
            if not last and int(told[2]) - int(told[1]) + 1 < self.min_chunk:
                return peertube_error(400, "invalid_request")
            if int(told[1]) != len(upload["content"]):
                return peertube_error(409, "conflict")
            upload["content"] += asked.body
            upload["at"] = self.now
        received = len(upload["content"])
        if received < upload["size"]:
            return Reply(308, headers={"Range": f"bytes=0-{received - 1}"} if received else {})
        del self.uploads[asked.query["upload_id"]]  # processed once, then the upload is gone
        if self.refuses_videos is not None:
            return self.refuses_videos
        channel = next(c["name"] for c in self.channels if c["id"] == upload["told"]["channelId"])
        video = self._new_video(upload["told"], upload["content"], channel, self.new_state)
        return answer({"video": {name: video[name] for name in ("id", "uuid", "shortUUID")}})

    def _cancel(self, asked: Asked) -> Reply:
        return Reply(204 if self.uploads.pop(asked.query.get("upload_id", ""), None) else 404)
