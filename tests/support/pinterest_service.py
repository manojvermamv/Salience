"""A stand-in for Pinterest's API v5 and for the storage that a video is uploaded to.

Written from Pinterest's own description of the API (github.com/pinterest/api-description, v5/openapi.json) and from
developers.pinterest.com/docs/work-with-organic-content-and-users/create-boards-and-pins, read on 2026-12-25.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from tests.support.place_services import MP4, Asked, Reply, StandIn, _multipart, _payload, answer


def pinterest_error(status: int) -> Reply:
    return answer({"code": status, "message": f"A message about {status}"}, status)


def _number() -> str:
    return str(uuid4().int % 10**18)


class PinterestStandIn(StandIn):
    settings = {"PINTEREST_TOKEN": "access-token-hush", "PINTEREST_BOARD": "549755885175"}

    def __init__(self) -> None:
        super().__init__()
        self.username = "skyfacts"
        self.privacy = "PUBLIC"
        self.media: dict[str, dict[str, Any]] = {}
        self.pins: dict[str, dict[str, Any]] = {}
        self.looks_until_ready = 0
        self.media_fails = False
        self.keep_deleted = False
        self.metrics: dict[str, int] = {"reaction": 0, "comment": 0, "impression": 0}

    def add_pin(self, title: str, *, owner: str | None = None) -> str:
        """A pin that somebody made by hand."""
        pin = _number()
        self.pins[pin] = {
            "id": pin,
            "title": title,
            "board_id": self.settings["PINTEREST_BOARD"],
            "created_at": self.now.isoformat(),
            "owner": owner or self.username,
        }
        return pin

    def reply(self, asked: Asked) -> Reply:
        if asked.path == "/upload":
            return self._upload(asked)
        if asked.headers.get("authorization") != f"Bearer {self.settings['PINTEREST_TOKEN']}":
            return pinterest_error(401)
        parts = asked.path.removeprefix("/v5/").split("/")
        route = (asked.method, parts[0], len(parts))
        if route == ("GET", "user_account", 1):
            return answer({"id": "1", "username": self.username})
        if route == ("GET", "boards", 2):
            if parts[1] != self.settings["PINTEREST_BOARD"]:
                return pinterest_error(404)
            return answer({"id": parts[1], "name": "Sky", "privacy": self.privacy})
        if route == ("GET", "boards", 3):
            return answer({"items": [self._told(pin) for pin in self.pins.values()]})
        if route == ("POST", "media", 1):
            return self._register(asked)
        if route == ("GET", "media", 2):
            return self._media(parts[1])
        if route == ("POST", "pins", 1):
            return self._create(asked)
        if parts[0] == "pins" and len(parts) == 2:
            pin = self.pins.get(parts[1])
            if pin is None or pin["owner"] != self.username:
                return pinterest_error(404)
            if asked.method == "DELETE":
                if not self.keep_deleted:
                    del self.pins[parts[1]]
                return Reply(204)
            told = self._told(pin)
            if asked.query.get("pin_metrics") == "true":
                told["pin_metrics"] = {"lifetime_metrics": dict(self.metrics)}
            return answer(told)
        return pinterest_error(404)

    def _told(self, pin: dict[str, Any]) -> dict[str, Any]:
        told = {name: value for name, value in pin.items() if name != "owner"}
        return {**told, "is_owner": pin["owner"] == self.username}

    def _register(self, asked: Asked) -> Reply:
        assert json.loads(asked.body) == {"media_type": "video"}
        media = _number()
        self.media[media] = {"status": "registered", "content": None, "looks": self.looks_until_ready}
        fields = {"key": f"uploads/{media}", "policy": "signed", "Content-Type": "multipart/form-data"}
        self.media[media]["fields"] = fields
        return answer(
            {"media_id": media, "media_type": "video", "upload_url": f"{self.url}/upload", "upload_parameters": fields}
        )

    def _upload(self, asked: Asked) -> Reply:
        if "authorization" in asked.headers:
            return Reply(400)  # the storage takes what it signed, and nothing else
        parts = _multipart(asked)
        named = {str(part.get_param("name", header="content-disposition")): part for part in parts}
        media = _payload(named["key"]).decode().removeprefix("uploads/") if "key" in named else ""
        signed = self.media.get(media, {}).get("fields")
        sent = {name: _payload(part).decode() for name, part in named.items() if name != "file"}
        if signed is None or sent != signed or list(named)[-1] != "file":
            return Reply(403)  # the storage takes every field it signed, as given, and the file after them
        content = _payload(named["file"])
        assert content.startswith(MP4[:12])
        self.media[media].update(status="processing", content=content)
        return Reply(204)

    def _media(self, media: str) -> Reply:
        kept = self.media.get(media)
        if kept is None:
            return pinterest_error(404)
        if kept["status"] == "processing":
            if kept["looks"]:
                kept["looks"] -= 1
            else:
                kept["status"] = "failed" if self.media_fails else "succeeded"
        return answer({"media_id": media, "media_type": "video", "status": kept["status"]})

    def _create(self, asked: Asked) -> Reply:
        told = json.loads(asked.body)
        source = told["media_source"]
        media = self.media.get(source["media_id"])
        covered = "cover_image_data" in source or "cover_image_key_frame_time" in source
        if told["board_id"] != self.settings["PINTEREST_BOARD"] or source["source_type"] != "video_id" or not covered:
            return pinterest_error(400)
        if media is None or media["status"] != "succeeded":
            return pinterest_error(400)
        if len(told.get("title", "")) > 100 or len(told.get("description", "")) > 800:
            return pinterest_error(400)
        pin = _number()
        self.pins[pin] = {**told, "id": pin, "created_at": self.now.isoformat(), "owner": self.username}
        return answer(self._told(self.pins[pin]), 201)
