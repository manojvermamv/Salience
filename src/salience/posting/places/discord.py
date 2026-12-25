"""Discord: a video or words posted in a channel through the channel's webhook.

A webhook message is made in one call that takes no key (Execute Webhook lists no nonce), and a webhook cannot list
what it posted. So when the answer is lost, this place says that it cannot tell, and it never sends again. A message
whose number is known can be asked for and deleted.

The webhook's address is itself the key, so no address of the API is ever put in an answer, note, error or log.
"""

from __future__ import annotations

import json as jsonlib
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from typing import IO, NamedTuple

from salience.posting.contracts import (
    Anything,
    Limit,
    Notes,
    Numbers,
    PlaceBroken,
    PlaceCard,
    Post,
    Shown,
    ShownWords,
    Standing,
    Usable,
    Words,
)
from salience.posting.places.files import unreadable
from salience.posting.places.outside import Answer, Trouble, Web, found, paragraphs, secret, word

_SECRETS = ("DISCORD_WEBHOOK",)
_HOST = "discord.com"
_DOCS = "https://docs.discord.com/developers"
_CHECKED = date(2026, 12, 25)
_MOST_BYTES = 20 * 1024 * 1024  # the default for every file; a server with boosts may take more
# The form that Discord's reference asks of every client. It says what kind of program asks, not who runs it.
_AGENT = {"User-Agent": "DiscordBot (MediaPoster, 1.0)"}
_NO_PING = 1 << 12  # SUPPRESS_NOTIFICATIONS
_NO_PREVIEWS = 1 << 2  # SUPPRESS_EMBEDS, about links
_AI_LABEL = "Made with AI."
_WEBHOOK = re.compile(r"https://discord\.com/api(?:/v\d+)?/webhooks/(\d+)/([A-Za-z0-9_-]+)/?", re.ASCII)
_ADDRESS = re.compile(r"https://discord\.com/channels/(\d+)/(\d+)/(\d+)/?", re.ASCII)

# Codes under "JSON" at .../topics/opcodes-and-status-codes, each a no that sending again would not change.
_NEVER = {
    40005: "Discord finds the video file too large for this server.",
    200000: "The server's automatic moderation blocked the post.",
    220001: "The webhook belongs to a forum channel. Make one for an ordinary text or announcement channel.",
}
_LOST = "The answer to the send was lost, and a Discord webhook cannot list what it posted."


class _Channel(NamedTuple):
    guild: str
    channel: str


class Discord:
    """`test_url` is a stand-in on this machine."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._given = secret(settings, "DISCORD_WEBHOOK")
        self._webhook = _WEBHOOK.fullmatch(self._given)
        self._web = Web("Discord", self.card.hosts, test_url=test_url)
        self._clock = clock

    @property
    def card(self) -> PlaceCard:
        execute = f"{_DOCS}/resources/webhook#execute-webhook"
        return PlaceCard(
            place_id="discord",
            version="v1",
            name="Discord",
            limits=(
                Limit(name="text_characters", value=2000, source_url=execute, checked_on=_CHECKED),
                Limit(name="post_characters", value=2000, source_url=execute, checked_on=_CHECKED),
                Limit(
                    name="max_bytes",
                    value=_MOST_BYTES,
                    source_url=f"{_DOCS}/reference#uploading-files",
                    checked_on=_CHECKED,
                ),
                # Whoever is in the channel sees it, and a webhook cannot tell how open its server is. So the yes is
                # asked for the widest, which never says less than what can happen.
                Limit(name="who_can_see", value=("everyone",), source_url=execute, checked_on=_CHECKED),
            ),
            same_key_seconds=0,
            can_take_down=True,
            gives_numbers=False,  # a message says nothing about who saw it
            has_ai_label=False,
            takes_text=True,
            price_micros=0,
            secrets=_SECRETS,
            hosts=(_HOST,),
        )

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> Usable:
        try:
            channel = await self._channel()
        except Trouble as trouble:
            return trouble.usable()
        assert self._webhook is not None  # or no channel could have been asked for
        # Not the webhook's name, which anyone who manages it can change.
        return Usable(account=f"channel {channel.channel}, webhook {self._webhook[1]}")

    def shown(self, post: Post) -> Shown:
        text = _text(post)
        return Shown(title=None, text=text, title_length=0, text_length=_length(text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        return ()

    # --- Words

    def shown_words(self, words: Words) -> ShownWords:
        text = _whole(words)
        return ShownWords(parts=(text,), lengths=(_length(_as_written(text)),))

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        return ()  # Nobody is told of an @ in it: see `allowed_mentions`.

    async def send_words(self, words: Words, key: str, notes: Notes) -> Standing:
        return await self._send(words, notes, lambda: self._write(words))

    async def look_words(
        self, words: Words, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        return await self._look(notes, handle)

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        return await self._send(post, notes, lambda: self._upload(post))

    async def _send(self, post: Anything, notes: Notes, make: Callable[[], Awaitable[Answer]]) -> Standing:
        if post.who_can_see != "everyone":
            return Standing(
                state="refused", reason="A Discord channel post cannot be kept from others.", again="never"
            )
        async with _honest(notes):
            channel = await self._channel()
            kept = await notes.read()
            if "post" in kept:
                return await self._where(channel, kept["post"])
            if kept.get("sent"):
                return Standing(state="unknown", reason=_LOST)
            await notes.may_post()
            await notes.write("sent", self._clock().isoformat())  # from here on there can be a post
            try:
                answer = await make()
            except Trouble as trouble:
                if not trouble.sent:
                    await notes.write("sent", "")
                raise
            code = found(answer.data, "code")
            if answer.status in (400, 413) and isinstance(code, int):
                await notes.write("sent", "")
                reason = _NEVER.get(code, "Discord did not accept the post.")
                return Standing(state="refused", reason=reason, again="never")
            number = word(answer.data, "id")
            if answer.status != 200 or number is None:
                raise self._web.unreadable()
            handle = f"{channel.guild}/{channel.channel}/{number}"
            await notes.write("post", handle)
            return _live(handle)

    async def _upload(self, post: Post) -> Answer:
        payload = {
            "content": _text(post),
            "allowed_mentions": {"parse": []},
            "flags": _NO_PING | _NO_PREVIEWS,
            "attachments": [{"id": 0, "filename": "video.mp4", "description": post.title}],
        }
        try:
            video = post.video.open("rb")
        except OSError:
            raise Trouble(str(unreadable("video"))) from None
        with video:
            return await self._ask(
                "POST",
                params={"wait": "true"},
                form={"payload_json": jsonlib.dumps(payload)},
                files={"files[0]": ("video.mp4", video, "video/mp4")},
            )

    async def _write(self, words: Words) -> Answer:
        text = _as_written(_whole(words))
        # Unlike under a video, the preview of a link stays: the author put the link there.
        payload = {"content": text, "allowed_mentions": {"parse": []}, "flags": _NO_PING}
        return await self._ask("POST", params={"wait": "true"}, json=payload)

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        return await self._look(notes, handle)

    async def _look(self, notes: Notes, handle: str | None) -> Standing:
        async with _honest(notes):
            channel = await self._channel()
            kept = await notes.read()
            handle = handle or kept.get("post")
            if handle is None:
                return Standing(state="unknown", reason=_LOST) if kept.get("sent") else Standing(state="not_there")
            return await self._where(channel, handle)

    async def _where(self, channel: _Channel, handle: str) -> Standing:
        _, where, number = handle.split("/")
        if where != channel.channel:
            # The webhook only finds messages of its own channel, so "unknown message" would prove nothing.
            return Standing(state="unknown", reason="The post is in another Discord channel than the webhook's now.")
        answer = await self._ask("GET", f"/messages/{number}")
        if answer.status == 404 and found(answer.data, "code") == 10008:  # "Unknown message"
            return Standing(state="not_there")
        if answer.status != 200 or word(answer.data, "id") != number:
            raise self._web.unreadable()
        return _live(handle)

    def handle_at(self, address: str) -> str | None:
        post = _ADDRESS.fullmatch(address)
        return None if post is None else "/".join(post.groups())

    async def remove(self, handle: str) -> Standing:
        channel = await self._channel()
        standing = await self._where(channel, handle)
        if standing.state == "live":
            answer = await self._ask("DELETE", f"/messages/{handle.rpartition('/')[2]}")
            if answer.status not in (204, 404):
                raise self._web.unreadable()
            standing = await self._where(channel, handle)
        if standing.state == "not_there":
            return Standing(state="removed")
        if standing.state == "live":
            return standing.model_copy(update={"reason": "Discord still has the post."})
        return standing

    async def numbers(self, handle: str) -> Numbers:
        return Numbers(read_at=self._clock())

    # --- Asking

    async def _channel(self) -> _Channel:
        """Where the webhook posts now."""
        answer = await self._ask("GET")
        guild, channel = word(answer.data, "guild_id"), word(answer.data, "channel_id")
        if answer.status != 200 or guild is None or channel is None or found(answer.data, "type") != 1:
            raise self._web.unreadable()
        return _Channel(guild, channel)

    async def _ask(
        self,
        method: str,
        path: str = "",
        *,
        params: Mapping[str, str] | None = None,
        json: object | None = None,
        form: Mapping[str, str | list[str]] | None = None,
        files: Mapping[str, tuple[str, IO[bytes], str]] | None = None,
    ) -> Answer:
        """Ask the webhook. Raises for an outage and for a webhook that is no longer there."""
        if not self._given:
            raise Trouble("Discord is not connected yet. Give the address of a channel's webhook.", "needs_setup")
        if self._webhook is None:
            raise Trouble(
                "DISCORD_WEBHOOK has to look like https://discord.com/api/webhooks/number/key. Copy it again.",
                "needs_setup",
            )
        number, token = self._webhook.groups()
        address = self._web.address(_HOST, f"/api/v10/webhooks/{number}/{token}{path}")
        answer = await self._web.ask(method, address, params=params, headers=_AGENT, json=json, form=form, files=files)
        busy = self._web.busy(answer)
        if busy is not None:
            wait = found(answer.data, "retry_after")
            if isinstance(wait, int | float):
                busy.wait_seconds = float(wait)
            raise busy
        if answer.status in (401, 403) or found(answer.data, "code") == 10015:  # "Unknown webhook"
            raise Trouble("Discord no longer accepts the webhook. Make a new one for the channel.", "needs_setup")
        return answer


@asynccontextmanager
async def _honest(notes: Notes) -> AsyncIterator[None]:
    """Whatever goes wrong inside says whether there can be a post all the same."""
    try:
        yield
    except PlaceBroken as broken:
        kept = await notes.read()
        broken.may_have_sent = bool(kept.get("sent") or kept.get("post"))
        raise


def _live(handle: str) -> Standing:
    return Standing(state="live", handle=handle, address=f"https://discord.com/channels/{handle}")


def _whole(words: Words) -> str:
    return f"{words.text}\n\n{_AI_LABEL}" if words.made_with_ai else words.text


# Discord makes bold text, headings, lists, quotes, hidden parts and links with another name out of these. Whoever said yes
# saw the letters as they are. https://support.discord.com/hc/en-us/articles/210298617
_MARKUP = re.compile(r"(https?://[^\s<>]+)|([\\*_~`|\[\]<]|^[ \t]*(?:-#|[#>+-]|\d+(?=\.)))", re.MULTILINE)


def _as_written(text: str) -> str:
    """The text so that Discord shows it letter for letter. An address stays as it is, or it would lead elsewhere."""

    def plain(found: re.Match[str]) -> str:
        if found[1]:
            return found[1]
        mark = found[2]
        return f"{mark}\\" if mark[-1].isdigit() else f"{mark[: len(mark) - len(mark.lstrip())]}\\{mark.lstrip()}"

    return _MARKUP.sub(plain, text)


def _length(text: str) -> int:
    # The documents do not say what counts as one character. UTF-16 units are never fewer than any other count.
    return len(text.encode("utf-16-le")) // 2


def _text(post: Post) -> str:
    # Discord has no hashtags, so tags are left out. It has no label for AI either, so the text says it.
    label = _AI_LABEL if post.made_with_ai else ""
    return paragraphs(post.title, post.text, label, post.credits)
