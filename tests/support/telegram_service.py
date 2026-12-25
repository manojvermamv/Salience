"""A stand-in for the Telegram Bot API, written from core.telegram.org/bots/api as read on 2026-12-25.

It knows one bot and one channel. What the documents leave open, such as the words of an error, is made up here.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from tests.support.place_services import Asked, Reply, StandIn, _multipart, _payload, answer

TOKEN = "123456:telegram-hush-token"
CHANNEL_ID = -1001234567890


def telegram_error(status: int, description: str, **parameters: int) -> Reply:
    body: dict[str, Any] = {"ok": False, "error_code": status, "description": description}
    if parameters:
        body["parameters"] = parameters
    return answer(body, status)


def _ok(result: object) -> Reply:
    return answer({"ok": True, "result": result})


class TelegramStandIn(StandIn):
    settings = {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHANNEL": "@SkyFacts"}

    def __init__(self) -> None:
        super().__init__()
        self.chat: dict[str, Any] = {"id": CHANNEL_ID, "type": "channel", "title": "Sky facts", "username": "SkyFacts"}
        self.member: dict[str, Any] = {"status": "administrator", "can_post_messages": True}
        self.schedules = False  # takes a video to post it later, and so has no number for it yet
        self.messages: dict[int, dict[str, Any]] = {}
        self._last_id = 0

    def pass_time(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    def add_post(self, caption: str) -> int:
        self._last_id += 1
        self.messages[self._last_id] = {"caption": caption}
        return self._last_id

    def reply(self, asked: Asked) -> Reply:
        bot, _, method = asked.path.removeprefix("/").partition("/")
        if bot != "bot" + TOKEN:
            return telegram_error(401, "Unauthorized")
        if (asked.method, method) == ("GET", "getMe"):
            return _ok({"id": 4242, "is_bot": True, "username": "sky_bot"})
        if (asked.method, method) == ("GET", "getChat"):
            return _ok(self.chat) if self._is_the_channel(asked.query["chat_id"]) else self._no_chat()
        if (asked.method, method) == ("GET", "getChatMember"):
            assert asked.query["user_id"] == "4242"
            return _ok(self.member) if self._is_the_channel(asked.query["chat_id"]) else self._no_chat()
        if (asked.method, method) == ("POST", "sendVideo"):
            return self._send_video(asked)
        return telegram_error(404, "Not Found")

    def _is_the_channel(self, chat: str) -> bool:
        username = self.chat.get("username")
        return chat == str(self.chat["id"]) or bool(username) and chat.lower() == f"@{username}".lower()

    @staticmethod
    def _no_chat() -> Reply:
        return telegram_error(400, "Bad Request: chat not found")

    def _send_video(self, asked: Asked) -> Reply:
        parts = {str(part.get_param("name", header="content-disposition")): part for part in _multipart(asked)}
        fields = {name: _payload(part).decode() for name, part in parts.items() if name not in ("video", "picture")}
        allowed = {"chat_id", "caption", "supports_streaming", "disable_notification", "duration", "cover"}
        assert set(fields) <= allowed, "no parse_mode or anything else unexpected"
        if not self._is_the_channel(fields["chat_id"]):
            return self._no_chat()
        if self.member != {"status": "administrator", "can_post_messages": True}:
            return telegram_error(403, "Forbidden: not enough rights")
        video = _payload(parts["video"])
        if len(video) > 50_000_000:
            return telegram_error(413, "Request Entity Too Large")
        if len(fields.get("caption", "").encode("utf-16-le")) // 2 > 1024:
            return telegram_error(400, "Bad Request: message caption is too long")
        cover = None
        if "cover" in fields:
            assert fields["cover"] == "attach://picture"
            cover = _payload(parts["picture"])
        self._last_id += 1
        number = 0 if self.schedules else self._last_id
        self.messages[self._last_id] = {**fields, "video": video, "cover": cover}
        return _ok({"message_id": number, "chat": self.chat, "caption": fields.get("caption")})
