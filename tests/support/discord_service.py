"""A stand-in for Discord's webhooks, written from docs.discord.com/developers/resources/webhook, .../reference and
.../topics/opcodes-and-status-codes as read on 2026-12-25. It knows one webhook."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from tests.support.place_services import Asked, Reply, StandIn, _multipart, _payload, answer

WEBHOOK_ID = "223704706495545344"
TOKEN = "discord-hush-token_1-2"
PATH = f"/api/v10/webhooks/{WEBHOOK_ID}/{TOKEN}"
MOST_BYTES = 20 * 1024 * 1024


def discord_error(status: int, code: int, message: str) -> Reply:
    return answer({"code": code, "message": message}, status)


class DiscordStandIn(StandIn):
    settings = {"DISCORD_WEBHOOK": f"https://discord.com/api/webhooks/{WEBHOOK_ID}/{TOKEN}"}

    def __init__(self) -> None:
        super().__init__()
        self.channel_id = "199737254929760256"
        self.guild_id = "290926798626357250"
        self.keep_deleted = False
        self.messages: dict[str, dict[str, Any]] = {}
        self._last_id = 1_100_000_000_000_000_000

    def pass_time(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    def add_post(self, content: str, *, own: bool = True) -> str:
        """A message somebody put in the channel; `own` when it was through this webhook."""
        self._last_id += 1
        number = str(self._last_id)
        self.messages[number] = {"id": number, "channel_id": self.channel_id, "content": content, "own": own}
        return number

    def reply(self, asked: Asked) -> Reply:
        if not asked.path.startswith(PATH):
            return discord_error(401, 50027, "Invalid Webhook Token")
        assert asked.headers["user-agent"].startswith("DiscordBot (")
        rest = asked.path.removeprefix(PATH)
        if (asked.method, rest) == ("GET", ""):
            return answer({
                "id": WEBHOOK_ID, "type": 1, "name": "Sky bot", "avatar": None, "token": TOKEN,
                "channel_id": self.channel_id, "guild_id": self.guild_id,
            })
        if (asked.method, rest) == ("POST", ""):
            return self._execute(asked)
        number = rest.removeprefix("/messages/")
        message = self.messages.get(number)
        if message is None or not message["own"] or message["channel_id"] != self.channel_id:
            return discord_error(404, 10008, "Unknown Message")
        if asked.method == "GET":
            return answer({"id": number, "channel_id": self.channel_id, "content": message["content"]})
        if asked.method == "DELETE":
            if not self.keep_deleted:
                del self.messages[number]
            return Reply(204)
        return discord_error(405, 0, "405: Method Not Allowed")

    def _execute(self, asked: Asked) -> Reply:
        assert asked.query == {"wait": "true"}
        if asked.headers["content-type"] == "application/json":
            return self._execute_words(json.loads(asked.body))
        parts = {str(part.get_param("name", header="content-disposition")): part for part in _multipart(asked)}
        assert set(parts) == {"payload_json", "files[0]"}
        payload = json.loads(_payload(parts["payload_json"]))
        assert payload["allowed_mentions"] == {"parse": []}
        assert payload["flags"] == (1 << 2) | (1 << 12), "no link previews, and no notification"
        assert "nonce" not in payload
        video = _payload(parts["files[0]"])
        if len(video) > MOST_BYTES:
            return discord_error(413, 40005, "Request entity too large")
        if len(payload["content"]) > 2000:
            return discord_error(400, 50035, "Invalid Form Body")
        number = self.add_post(payload["content"])
        self.messages[number] |= {"video": video, "payload": payload}
        return answer({"id": number, "channel_id": self.channel_id, "content": payload["content"]})

    def _execute_words(self, payload: dict[str, Any]) -> Reply:
        assert set(payload) == {"content", "allowed_mentions", "flags"}
        assert payload["allowed_mentions"] == {"parse": []}
        assert payload["flags"] == 1 << 12, "no notification, and links look as they always do"
        if not payload["content"].strip():
            return discord_error(400, 50006, "Cannot send an empty message")
        if len(payload["content"]) > 2000:
            return discord_error(400, 50035, "Invalid Form Body")
        number = self.add_post(payload["content"])
        self.messages[number] |= {"payload": payload}
        return answer({"id": number, "channel_id": self.channel_id, "content": payload["content"]})
