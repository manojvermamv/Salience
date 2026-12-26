"""A stand-in for TikTok's Content Posting API, written from developers.tiktok.com as read on 2026-12-25: the pages on
direct post, creator info, the media transfer guide, post status, user access tokens and video query.

Read again on 2026-12-26: a bad or missing parameter is `invalid_param` on the pages about posting, and `invalid_params` in
the general guide on errors. The two brand fields are required by the table of the page on direct post, though its own
example leaves them out. This stand-in goes by the table."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs
from uuid import uuid4

from tests.support.place_services import Asked, Reply, StandIn, answer

MB = 1_000_000


def tiktok_error(status: int, code: str) -> Reply:
    return answer({"data": {}, "error": {"code": code, "message": f"A message about {code}", "log_id": "1"}}, status)


def _ok(data: dict[str, Any]) -> Reply:
    return answer({"data": data, "error": {"code": "ok", "message": "", "log_id": "1"}})


class TikTokStandIn(StandIn):
    settings = {
        "TIKTOK_CLIENT_KEY": "an-app-key",
        "TIKTOK_CLIENT_SECRET": "tiktok-secret-hush",
        "TIKTOK_REFRESH_TOKEN": "tiktok-refresh-hush",
    }

    def __init__(self) -> None:
        super().__init__()
        self.username = "skyfacts"
        self.scope = "user.info.basic,video.publish,video.list"
        self.options = ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "SELF_ONLY"]
        self.checked = True  # TikTok has checked the app; one that it has not posts only for oneself
        self.longest = 600
        self.off = {"comment_disabled": False, "duet_disabled": False, "stitch_disabled": False}
        self.chunk_least = 5 * MB
        self.rotates = False  # every refresh gives a new refresh token and ends the old one
        self.refresh_token = self.settings["TIKTOK_REFRESH_TOKEN"]
        self.publishes: dict[str, dict[str, Any]] = {}
        self.videos: dict[str, dict[str, Any]] = {}  # public ones, by their number
        self.counts = True
        self._tokens: set[str] = set()
        self._number = 7_300_000_000_000_000_000

    def forget_tokens(self) -> None:
        self._tokens.clear()

    def posts(self) -> int:
        sent = sum(len(each["content"]) == each["size"] for each in self.publishes.values())
        return sent + sum(video["publish"] is None for video in self.videos.values())

    def add_video(self, title: str) -> str:
        """A video that somebody else, or the owner by hand, put there."""
        return self._new_video(title, None)

    def finish(self) -> None:
        for publish, each in self.publishes.items():
            if each["status"] == "PROCESSING_UPLOAD" and len(each["content"]) == each["size"]:
                each["status"] = "PUBLISH_COMPLETE"
                if each["info"]["privacy_level"] == "PUBLIC_TO_EVERYONE":
                    each["post_id"] = self._new_video(each["info"].get("title", ""), publish)

    def _new_video(self, title: str, publish: str | None) -> str:
        self._number += 1
        video = str(self._number)
        self.videos[video] = {"id": video, "title": title, "publish": publish, "owner": self.username}
        return video

    def reply(self, asked: Asked) -> Reply:
        if (asked.method, asked.path) == ("POST", "/v2/oauth/token/"):
            return self._token(asked)
        if (asked.method, asked.path) == ("PUT", "/upload/"):
            return self._part(asked)
        if asked.headers.get("authorization", "").removeprefix("Bearer ") not in self._tokens:
            return tiktok_error(401, "access_token_invalid")
        routes = {
            "/v2/post/publish/creator_info/query/": self._creator,
            "/v2/post/publish/video/init/": self._init,
            "/v2/post/publish/status/fetch/": self._status,
            "/v2/video/query/": self._query,
        }
        route = routes.get(asked.path)
        if asked.method != "POST" or route is None:
            return tiktok_error(404, "invalid_params")
        assert asked.headers["content-type"].startswith("application/json") or not asked.body
        return route(asked)

    def _token(self, asked: Asked) -> Reply:
        assert asked.headers["content-type"].startswith("application/x-www-form-urlencoded")
        form = {name: values[0] for name, values in parse_qs(asked.body.decode()).items()}
        if (form.get("client_key"), form.get("client_secret")) != (
            self.settings["TIKTOK_CLIENT_KEY"],
            self.settings["TIKTOK_CLIENT_SECRET"],
        ):
            return answer({"error": "invalid_client", "error_description": "Client key or secret is incorrect."})
        if form.get("grant_type") != "refresh_token" or form.get("refresh_token") != self.refresh_token:
            return answer({"error": "invalid_grant", "error_description": "Refresh token is invalid or expired."})
        if self.rotates:
            self.refresh_token = f"tiktok-refresh-hush-{uuid4().hex}"
        token = f"tiktok-access-hush-{uuid4().hex}"
        self._tokens.add(token)
        return answer(
            {
                "access_token": token,
                "expires_in": 86400,
                "refresh_token": self.refresh_token,
                "refresh_expires_in": 31536000,
                "open_id": "an-open-id",
                "scope": self.scope,
                "token_type": "Bearer",
            }
        )

    def _creator(self, asked: Asked) -> Reply:
        return _ok(
            {
                "creator_username": self.username,
                "creator_nickname": "Sky facts",
                "privacy_level_options": self.options,
                **self.off,
                "max_video_post_duration_sec": self.longest,
            }
        )

    def _init(self, asked: Asked) -> Reply:
        if "video.publish" not in self.scope:
            return tiktok_error(401, "scope_not_authorized")
        told = json.loads(asked.body)
        info, source = told["post_info"], told["source_info"]
        assert set(info) <= {
            "title",
            "privacy_level",
            "disable_comment",
            "disable_duet",
            "disable_stitch",
            "is_aigc",
            "brand_content_toggle",
            "brand_organic_toggle",
            "video_cover_timestamp_ms",
        }
        if not all(isinstance(info.get(name), bool) for name in ("brand_content_toggle", "brand_organic_toggle")):
            return tiktok_error(400, "invalid_param")
        assert type(info.get("video_cover_timestamp_ms", 0)) is int
        if info["privacy_level"] not in self.options:
            return tiktok_error(403, "privacy_level_option_mismatch")
        if not self.checked and info["privacy_level"] != "SELF_ONLY":
            return tiktok_error(403, "unaudited_client_can_only_post_to_private_accounts")
        if len(info.get("title", "").encode("utf-16-le")) // 2 > 2200:
            return tiktok_error(400, "invalid_param")
        assert source["source"] == "FILE_UPLOAD"
        size, chunk, count = source["video_size"], source["chunk_size"], source["total_chunk_count"]
        if count == 1:
            assert chunk == size <= 64 * MB
        else:
            assert self.chunk_least <= chunk <= 64 * MB and count == size // chunk and count <= 1000
        publish = f"v_pub_file~{uuid4().hex}"
        self.publishes[publish] = {
            "info": info,
            "size": size,
            "chunk": chunk,
            "count": count,
            "content": b"",
            "status": "PROCESSING_UPLOAD",
            "post_id": None,
            "owner": self.username,
        }
        address = f"{self.url}/upload/?upload_id={publish}&upload_token=upload-hush"
        return _ok({"publish_id": publish, "upload_url": address})

    def _part(self, asked: Asked) -> Reply:
        publish = self.publishes.get(asked.query.get("upload_id", ""))
        if publish is None or asked.query.get("upload_token") != "upload-hush":
            return Reply(404)
        told = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", asked.headers["content-range"])
        assert told is not None and int(told[3]) == publish["size"]
        first, last = int(told[1]), int(told[2])
        assert asked.headers["content-type"] == "video/mp4"
        assert last - first + 1 == int(asked.headers["content-length"]) == len(asked.body)
        if first != len(publish["content"]):
            return Reply(416)
        number = first // publish["chunk"]
        end = publish["size"] if number == publish["count"] - 1 else first + publish["chunk"]
        assert first == number * publish["chunk"] and last + 1 == end
        publish["content"] += asked.body
        return Reply(201 if end == publish["size"] else 206)

    def _status(self, asked: Asked) -> Reply:
        publish = self.publishes.get(json.loads(asked.body)["publish_id"])
        if publish is None:
            return tiktok_error(400, "invalid_publish_id")
        if publish["owner"] != self.username:
            return tiktok_error(400, "token_not_authorized_for_specified_publish_id")
        data: dict[str, Any] = {"status": publish["status"], "uploaded_bytes": len(publish["content"])}
        if publish["status"] == "FAILED":
            data["fail_reason"] = publish["fail_reason"]
        if publish["post_id"] is not None:
            data["publicaly_available_post_id"] = [int(publish["post_id"])]
        return _ok(data)

    def _query(self, asked: Asked) -> Reply:
        if "video.list" not in self.scope:
            return tiktok_error(401, "scope_not_authorized")
        fields = asked.query["fields"].split(",")
        counts = {"view_count": 0, "like_count": 0, "comment_count": 0, "share_count": 0} if self.counts else {}
        videos = []
        for video in json.loads(asked.body)["filters"]["video_ids"]:
            found = self.videos.get(video)
            if found is not None and found["owner"] == self.username:
                told = {"id": video, "title": found["title"], **counts}
                videos.append({name: value for name, value in told.items() if name in fields})
        return _ok({"videos": videos})
