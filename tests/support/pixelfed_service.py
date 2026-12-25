"""A stand-in for one Pixelfed server, read on 2026-12-25 from github.com/pixelfed/pixelfed, tags v0.14.0 and v0.15.2:
routes/api.php and app/Http/Controllers/Api/ApiV1Controller.php. Where it answers as Mastodon does, that stand-in is
used."""

from __future__ import annotations

import re
from datetime import timedelta
from html import escape
from typing import Any
from urllib.parse import parse_qs

from tests.support.place_services import Asked, MastodonStandIn, Reply, _multipart, _payload, answer


def pixelfed_error(status: int, message: str) -> Reply:
    return answer({"error": message}, status)


class PixelfedStandIn(MastodonStandIn):
    settings = {"PIXELFED_SERVER": "https://pix.example", "PIXELFED_TOKEN": "pixelfed-token-hush"}

    def __init__(self) -> None:
        super().__init__()
        self.locked = False
        self.old = False  # before 0.15 a key that is used again is refused instead of answered
        self.limits = {
            "statuses": {"max_characters": 500, "max_media_attachments": 4},
            "media_attachments": {
                "supported_mime_types": ["image/jpeg", "image/png", "video/mp4"],
                "video_size_limit": 15_360_000,
            },
        }

    def _new_post(self, username: str, content: str, visibility: str, files: list[dict[str, Any]]) -> dict[str, Any]:
        post = super()._new_post(username, content, visibility, files)
        post["url"] = f"https://pix.example/p/{username}/{post['id']}"
        post["uri"] = post["url"]
        return post

    def reply(self, asked: Asked) -> Reply:
        if (asked.method, asked.path) == ("GET", "/api/v1/instance"):
            return answer({"uri": "pix.example", "configuration": self.limits})
        if asked.headers.get("authorization") != "Bearer " + self.settings["PIXELFED_TOKEN"]:
            return pixelfed_error(401, "Unauthenticated.")
        route = (asked.method, asked.path.removeprefix("/api/v1/"))
        if route == ("GET", "accounts/verify_credentials"):
            name = self.username
            return answer({"id": "id-" + name, "username": name, "acct": name, "locked": self.locked})
        if route == ("GET", "apps/verify_credentials"):
            return answer({"name": "Personal Access Token", "website": None})
        if route == ("POST", "media"):
            return self._upload(asked, "")
        if route == ("POST", "statuses"):
            return self._post(asked, "")
        kind, _, one = route[1].partition("/")
        if (asked.method, kind) == ("GET", "accounts"):
            return self._account(asked, one)
        if (asked.method, kind) == ("GET", "media"):
            return self._media(asked, one)
        if (asked.method, kind) == ("GET", "statuses"):
            return self._status(asked, one)
        if (asked.method, kind) == ("DELETE", "statuses"):
            return self._delete(asked, one)
        return pixelfed_error(404, "Not found")

    def _upload(self, asked: Asked, _: str) -> Reply:
        parts = {str(part.get_param("name", header="content-disposition")): part for part in _multipart(asked)}
        assert set(parts) <= {"file", "description"}
        file = parts["file"]
        if file.get_content_type() not in self.limits["media_attachments"]["supported_mime_types"]:
            return pixelfed_error(422, "The file field must be a file of type: image/jpeg.")
        media = self._new_id()
        self.media[media] = {
            "id": media,
            "at": self.now,
            "content": _payload(file),
            "description": _payload(parts["description"]).decode() if "description" in parts else None,
            "looks_left": self.looks_until_ready,
            "used": False,
        }
        return answer({"id": media, "type": "video"})

    def _post(self, asked: Asked, _: str) -> Reply:
        form = parse_qs(asked.body.decode(), strict_parsing=True)
        assert set(form) <= {"status", "media_ids[]", "visibility"}
        visibility = form.get("visibility", ["public"])[0]
        if visibility == "direct":
            return pixelfed_error(400, "Direct visibility is not available.")
        key = (self.username, asked.headers.get("idempotency-key", ""))
        kept = self._keys.get(key)
        if key[1] and kept is not None and self.now - kept[1] < timedelta(hours=1):
            if self.old:
                return pixelfed_error(400, "Duplicate idempotency key.")
            if kept[0] in self.posts:
                return answer(self.posts[kept[0]])
        if self.old and key[1]:
            self._keys[key] = ("", self.now)
        files = [self.media.get(media) for media in form.get("media_ids[]", [])]
        if not files:
            return pixelfed_error(403, "Empty statuses are not allowed")
        if any(file is None or file["used"] for file in files):
            return pixelfed_error(400, "Invalid media_ids")
        text = form["status"][0]
        if len(text) > self.limits["statuses"]["max_characters"]:
            return pixelfed_error(422, "The status field is too long.")
        used = []
        for file in files:
            assert file is not None
            file["used"] = True
            used.append({"id": file["id"], "type": "video"})
        content = escape(re.sub(r"<(?!\s)[^>]*>?", "", text)).replace("\n", "<br />\n")
        post = self._new_post(self.username, content, "private" if self.locked else visibility, used)
        self._keys[key] = (post["id"], self.now)
        return answer(post)
