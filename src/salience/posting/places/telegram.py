"""Telegram: a bot that posts videos, words and slides in a channel, by the Bot API.

A video is uploaded and posted in one call that takes no key, and words and an album of
pictures are sent in one like it. A bot cannot list or
read a channel's messages, and the API has no call that only asks whether a message is still there. So a post is known
only by the answer to its send: when that is lost, this place says that it cannot tell, and it never sends again. For
the same reason it offers no taking down: a removal could not be checked afterwards, and a bot may only delete a
message for 48 hours anyway.

The bot's token is part of every address, so no address is ever put in an answer, note, error or log.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from typing import IO, Any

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
    Slides,
    Standing,
    Usable,
    Words,
)
from salience.posting.places.files import picture_problem, picture_type, slides_problem, unreadable
from salience.posting.places.mastodon_text import hashtag, may_name_someone
from salience.posting.places.outside import Answer, Trouble, Web, found, paragraphs, secret, whole, word

_SECRETS = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHANNEL")
_HOST = "api.telegram.org"
_API = "https://core.telegram.org/bots/api#sendvideo"
_API_WORDS = "https://core.telegram.org/bots/api#sendmessage"
_API_ALBUM = "https://core.telegram.org/bots/api#sendmediagroup"
_API_PHOTO = "https://core.telegram.org/bots/api#inputmediaphoto"
_CHECKED = date(2026, 12, 25)
_CHECKED_ALBUM = date(2026, 12, 26)
_MOST_BYTES = 50_000_000  # "Bots can currently send video files of up to 50 MB in size"
_MOST_PICTURE_BYTES = 10_000_000  # "10 MB max size for photos", under "Sending files"; a cover is a photo
_TOKEN = re.compile(r"\d+:[A-Za-z0-9_-]+")
_CHANNEL = re.compile(r"@[A-Za-z][A-Za-z0-9_]{3,31}|-100\d+")
_ADDRESS = re.compile(r"https://t\.me/(?:c/(\d+)|([A-Za-z][A-Za-z0-9_]{3,31}))/([1-9]\d*)/?(?:\?.*)?", re.ASCII)

_CANNOT_ASK = "Telegram does not let a bot ask whether a message is in the channel."
_AI_LABEL = "Made with AI."
_LOST = f"The answer to the send was lost. {_CANNOT_ASK}"
_OTHER_CHANNEL = "The post is in another Telegram channel than the one connected now."


class Telegram:
    """`test_url` is a stand-in on this machine."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._token = secret(settings, "TELEGRAM_BOT_TOKEN")
        self._channel = secret(settings, "TELEGRAM_CHANNEL")
        self._web = Web("Telegram", self.card.hosts, test_url=test_url)
        self._clock = clock
        self._chat_seen: object = None  # the channel as Telegram last described it

    @property
    def card(self) -> PlaceCard:
        return PlaceCard(
            place_id="telegram",
            version="v1",
            name="Telegram",
            limits=(
                Limit(name="text_characters", value=1024, source_url=_API, checked_on=_CHECKED),
                # "1-4096 characters after entities parsing"
                Limit(name="post_characters", value=4096, source_url=_API_WORDS, checked_on=_CHECKED),
                # An album "must include 2-10 items", and its text is the caption of the first one.
                Limit(name="slides", value=10, source_url=_API_ALBUM, checked_on=_CHECKED_ALBUM),
                Limit(name="slides_characters", value=1024, source_url=_API_PHOTO, checked_on=_CHECKED_ALBUM),
                Limit(name="slide_bytes", value=_MOST_PICTURE_BYTES, source_url=_API_PHOTO, checked_on=_CHECKED_ALBUM),
                Limit(name="max_bytes", value=_MOST_BYTES, source_url=_API, checked_on=_CHECKED),
                # Whoever is in the channel sees it, and a public one is open to anybody. A private one can be joined by
                # a link that is passed on. So the yes is only ever asked for the widest of these.
                Limit(
                    name="who_can_see",
                    value=("everyone",),
                    source_url="https://telegram.org/faq_channels",
                    checked_on=_CHECKED,
                ),
            ),
            same_key_seconds=0,
            can_take_down=False,
            gives_numbers=False,  # the Bot API says nothing about views
            has_ai_label=False,
            takes_picture=True,
            takes_text=True,
            takes_slides=True,
            price_micros=0,
            secrets=_SECRETS,
            hosts=(_HOST,),
        )

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> Usable:
        try:
            me = await self._ask("getMe")
            chat = await self._chat()
            bot = whole(me, "id")
            if bot is None:
                raise self._web.unreadable()
            member = await self._ask("getChatMember", {"chat_id": self._channel, "user_id": str(bot)})
        except Trouble as trouble:
            return trouble.usable()
        if word(chat, "type") != "channel":
            return _setup("TELEGRAM_CHANNEL does not name a channel. Give the @name or -100 number of a channel.")
        if word(member, "status") != "administrator" or found(member, "can_post_messages") is not True:
            return _setup("Make the bot an administrator of the Telegram channel, with the right to post messages.")
        name, number = _username(chat), found(chat, "id")
        return Usable(account=f"@{name} ({number})" if name else str(number))

    def shown(self, post: Post) -> Shown:
        text = _text(post)
        return Shown(title=None, text=text, title_length=0, text_length=_length(text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        said = _names_someone(_text(post))
        picture = post.picture if post.picture is not None and picture_type(post.picture) else None
        if picture is not None and picture.stat().st_size > _MOST_PICTURE_BYTES:
            said += ("The picture has more than the 10 MB that Telegram allows.",)
        return (*said, *picture_problem(post))

    # --- Words

    def shown_words(self, words: Words) -> ShownWords:
        text = f"{words.text}\n\n{_AI_LABEL}" if words.made_with_ai else words.text
        return ShownWords(parts=(text,), lengths=(_length(text),))

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        return _names_someone(words.text)

    async def send_words(self, words: Words, key: str, notes: Notes) -> Standing:
        return await self._send(words, notes, lambda: self._write(words))

    async def look_words(
        self, words: Words, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        return await self._look(notes, handle)

    # --- Slides. Telegram has no words for whoever cannot see a picture, so what they say is on them alone.

    def shown_slides(self, slides: Slides) -> ShownWords:
        text = paragraphs(slides.text, _AI_LABEL if slides.made_with_ai else "")
        return ShownWords(parts=(text,), lengths=(_length(text),))

    async def slides_problems(self, slides: Slides) -> tuple[str, ...]:
        return (*_names_someone(slides.text), *slides_problem(slides))

    async def send_slides(self, slides: Slides, key: str, notes: Notes) -> Standing:
        return await self._send(slides, notes, lambda: self._lay_out(slides))

    async def look_slides(
        self, slides: Slides, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        return await self._look(notes, handle)

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        return await self._send(post, notes, lambda: self._upload(post))

    async def _send(self, post: Anything, notes: Notes, make: Callable[[], Awaitable[Answer]]) -> Standing:
        if post.who_can_see != "everyone":
            return Standing(
                state="refused", reason="A Telegram channel post cannot be kept from others.", again="never"
            )
        async with _honest(notes):
            chat = await self._chat()
            kept = await notes.read()
            if "post" in kept:
                return self._where(chat, kept["post"])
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
            return await self._taken(answer, notes, _CALLED.get(post.called, "post"))

    async def _upload(self, post: Post) -> Answer:
        opened: list[IO[bytes]] = []
        try:
            for path, kind in ((post.video, "video"), (post.picture, "picture")):
                try:
                    opened += [] if path is None else [path.open("rb")]
                except OSError:
                    raise Trouble(str(unreadable(kind))) from None
            form: dict[str, str | list[str]] = {
                "chat_id": self._channel,
                "caption": _text(post),  # with no parse_mode, so nothing in it is read as markup
                "duration": str(round(post.seconds)),
                "supports_streaming": "true",
                "disable_notification": "true",
            }
            files = {"video": ("video.mp4", opened[0], "video/mp4")}
            if post.picture is not None:
                kind = picture_type(post.picture) or "image/jpeg"
                form["cover"] = "attach://picture"
                files["picture"] = (f"picture.{kind.rpartition('/')[2]}", opened[1], kind)
            return await self._request("POST", "sendVideo", form=form, files=files)
        finally:
            for file in opened:
                file.close()

    async def _lay_out(self, slides: Slides) -> Answer:
        (text,) = self.shown_slides(slides).parts
        media: list[dict[str, str]] = []
        files: dict[str, tuple[str, IO[bytes], str]] = {}
        for number, slide in enumerate(slides.slides, 1):
            try:
                content = await asyncio.to_thread(slide.file.read_bytes)
            except OSError:
                raise Trouble(str(unreadable("picture"))) from None
            files[f"slide{number}"] = (f"slide-{number}.jpg", io.BytesIO(content), "image/jpeg")
            media.append({"type": "photo", "media": f"attach://slide{number}"})
        media[0]["caption"] = text  # with no parse_mode, so nothing in it is read as markup
        form = {"chat_id": self._channel, "media": json.dumps(media), "disable_notification": "true"}
        return await self._request("POST", "sendMediaGroup", form=form, files=files)

    async def _write(self, words: Words) -> Answer:
        # With no parse_mode, so nothing in it is read as markup. Nothing is said about previews of links either: the
        # author put the link there, so Telegram shows it as it shows any other.
        (text,) = self.shown_words(words).parts
        form: dict[str, str | list[str]] = {"chat_id": self._channel, "text": text, "disable_notification": "true"}
        return await self._request("POST", "sendMessage", form=form)

    async def _taken(self, answer: Answer, notes: Notes, called: str) -> Standing:
        """What the answer to the call that posts means."""
        if answer.status in (400, 413) and found(answer.data, "ok") is False:
            await notes.write("sent", "")
            if answer.status == 413:
                large = "video file" if called == "video" else called
                return Standing(state="refused", reason=f"Telegram finds the {large} too large.", again="never")
            return Standing(state="refused", reason=f"Telegram did not accept the {called}.", again="later")
        result = found(answer.data, "result")
        if isinstance(result, list):  # an album: every picture is a message, and the first one stands for all
            result = result[0] if result else None
        number, chat = whole(result, "message_id"), found(result, "chat")
        if answer.status != 200 or number is None or not isinstance(found(chat, "id"), int):
            raise self._web.unreadable()
        if number == 0:  # "the server might automatically schedule a message instead of sending it immediately"
            return Standing(state="unknown", reason=f"Telegram will post the {called} later and gave no number for it.")
        self._chat_seen = chat
        handle = f"{_prefix(chat)}/{number}"
        await notes.write("post", handle)
        return self._where(chat, handle)

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        return await self._look(notes, handle)

    async def _look(self, notes: Notes, handle: str | None) -> Standing:
        async with _honest(notes):
            chat = await self._chat()
            kept = await notes.read()
            handle = handle or kept.get("post")
            if handle is None:
                return Standing(state="unknown", reason=_LOST) if kept.get("sent") else Standing(state="not_there")
            if handle != kept.get("post"):
                return Standing(state="unknown", reason=_CANNOT_ASK)
            return self._where(chat, handle)

    def _where(self, chat: object, handle: str) -> Standing:
        """A post whose send Telegram answered, and which is therefore known to be there."""
        where, _, number = handle.rpartition("/")
        if where not in (_prefix(chat), str(found(chat, "id"))):
            return Standing(state="unknown", reason=_OTHER_CHANNEL)
        path = f"c/{where.removeprefix('-100')}" if where.startswith("-") else where.removeprefix("@")
        public = "everyone" if _username(chat) else None
        return Standing(state="live", handle=handle, address=f"https://t.me/{path}/{number}", who_can_see=public)

    def handle_at(self, address: str) -> str | None:
        post = _ADDRESS.fullmatch(address)
        if post is None:
            return None
        private, name, number = post.groups()
        if private is not None:
            where = f"-100{private}"
            return f"{where}/{number}" if where in (self._channel, str(found(self._chat_seen, "id"))) else None
        where = f"@{name.lower()}"
        seen = _username(self._chat_seen)
        known = (self._channel.lower(), f"@{seen}" if seen else None)
        return f"{where}/{number}" if where in known else None

    async def remove(self, handle: str) -> Standing:
        return Standing(state="unknown", reason="Please delete the post in the Telegram channel itself.")

    async def numbers(self, handle: str) -> Numbers:
        return Numbers(read_at=self._clock())

    # --- Asking

    async def _chat(self) -> object:
        chat = await self._ask("getChat", {"chat_id": self._channel})
        if not isinstance(found(chat, "id"), int):
            raise self._web.unreadable()
        self._chat_seen = chat
        return chat

    async def _ask(self, method: str, params: Mapping[str, str] | None = None) -> Any:
        """The result of a call that changes nothing."""
        answer = await self._request("GET", method, params=params)
        if answer.status == 400:
            raise Trouble("Telegram does not find that channel for this bot. Add the bot to it.", "needs_setup")
        if answer.status != 200 or found(answer.data, "ok") is not True:
            raise self._web.unreadable()
        return found(answer.data, "result")

    async def _request(
        self,
        verb: str,
        method: str,
        *,
        params: Mapping[str, str] | None = None,
        form: Mapping[str, str | list[str]] | None = None,
        files: Mapping[str, tuple[str, IO[bytes], str]] | None = None,
    ) -> Answer:
        """Call one method of the API. Raises for an outage and for a token or bot that is no longer let in."""
        if not self._token or not self._channel:
            raise Trouble("Telegram is not connected yet. Give a bot's token and a channel.", "needs_setup")
        if not _TOKEN.fullmatch(self._token):
            raise Trouble("TELEGRAM_BOT_TOKEN is not a bot's token. Copy it from BotFather.", "needs_setup")
        if not _CHANNEL.fullmatch(self._channel):
            raise Trouble("TELEGRAM_CHANNEL has to be the @name or the -100 number of a channel.", "needs_setup")
        address = self._web.address(_HOST, f"/bot{self._token}/{method}")
        answer = await self._web.ask(verb, address, params=params, form=form, files=files)
        busy = self._web.busy(answer)
        if busy is not None:
            wait = found(answer.data, "parameters", "retry_after")
            if isinstance(wait, int):
                busy.wait_seconds = float(wait)
            raise busy
        if answer.status in (401, 404):
            raise Trouble("Telegram does not accept the bot's token. Copy it again from BotFather.", "needs_setup")
        if answer.status == 403:
            raise Trouble("Telegram does not let the bot do this. Make it an administrator again.", "needs_setup")
        return answer


_CALLED = {"video": "video", "slide post": "slides"}


@asynccontextmanager
async def _honest(notes: Notes) -> AsyncIterator[None]:
    """Whatever goes wrong inside says whether there can be a post all the same."""
    try:
        yield
    except PlaceBroken as broken:
        kept = await notes.read()
        broken.may_have_sent = bool(kept.get("sent") or kept.get("post"))
        raise


def _setup(sentence: str) -> Usable:
    return Usable(problem=sentence, cause="needs_setup")


def _username(chat: object) -> str | None:
    name = word(chat, "username")
    return name.lower() if name else None


def _prefix(chat: object) -> str:
    """How the handles of a channel's posts begin: `@name`, or the number of a private one."""
    name = _username(chat)
    return f"@{name}" if name else str(found(chat, "id"))


def _length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _names_someone(text: str) -> tuple[str, ...]:
    return ("The text may name someone with @, and Telegram could tell them.",) if may_name_someone(text) else ()


def _text(post: Post) -> str:
    tags = dict.fromkeys(tag for tag in map(hashtag, post.tags) if tag is not None)
    label = _AI_LABEL if post.made_with_ai else ""
    return paragraphs(post.title, post.text, " ".join(tags), label, post.credits)
