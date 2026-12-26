"""Pinterest, by its API v5.

A video is registered, uploaded to the storage that Pinterest names, and made into a pin once it is processed. Pinterest
promises nothing about a second call that makes a pin. So the call is noted before it is made, and when its answer is
lost, no other is made: this place says that it cannot tell, and shows the pins that look like it.

With trial access, "all Pins and Boards created with Trial access are only visible to their creator", and no answer of the
API tells which access an app has. So a pin is called public only when the owner has said that it is standard access.
https://developers.pinterest.com/docs/key-concepts/access-tiers/, read on 2026-12-26.

The facts are from Pinterest's description of its API (github.com/pinterest/api-description) and its pages.
"""

from __future__ import annotations

import asyncio
import base64
import re
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from salience.posting.contracts import (
    Limit,
    Notes,
    Numbers,
    PlaceBroken,
    PlaceCard,
    Post,
    Shown,
    Standing,
    Usable,
    WhoCanSee,
)
from salience.posting.places.files import picture_problem, picture_type, unreadable
from salience.posting.places.mastodon_text import hashtag, may_name_someone
from salience.posting.places.outside import (
    Answer,
    Files,
    Trouble,
    Web,
    entries,
    found,
    paragraphs,
    secret,
    whole,
    word,
)

_API = "api.pinterest.com"
_STORAGE = "pinterest-media-upload.s3-accelerate.amazonaws.com"  # the upload address in the API's description
_SECRETS = ("PINTEREST_TOKEN", "PINTEREST_BOARD")

_READ_ON = date(2026, 12, 25)
_PIN_SPECS = "https://help.pinterest.com/en/article/review-pin-specs"
_AD_SPECS = "https://help.pinterest.com/en/business/article/pinterest-product-specs"

# Who sees a pin is set by its board. A protected board is neither of the two.
_WHO: Mapping[str, WhoCanSee] = {"PUBLIC": "everyone", "SECRET": "only_me"}
_ADDRESS = re.compile(r"https://(?:(?:www|[a-z]{2})\.)?pinterest\.com/pin/(\d+)/?(?:[?#].*)?", re.ASCII)

_OTHER_ACCOUNT = "The pin is on another Pinterest account than the one connected now."
_MAYBE_TRIAL = (
    "Not everyone may see this pin: with Pinterest's trial access only you do. "
    "If your app has standard access, set PINTEREST_ACCESS to standard."
)
_LOST = "The last answer from Pinterest was lost, and it cannot be asked which pin that call made."


class Pinterest:
    """`test_url` is a stand-in on this machine. `patience_seconds` is how long one send waits for Pinterest to process
    a video before it leaves the rest for later."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        pause_seconds: float = 5.0,
        patience_seconds: float = 600.0,
    ) -> None:
        self._token = secret(settings, "PINTEREST_TOKEN")
        self._board = secret(settings, "PINTEREST_BOARD")
        self._is_standard = settings.get("PINTEREST_ACCESS", "").strip().lower() == "standard"
        self._web = Web("Pinterest", self.card.hosts, test_url=test_url)
        self._clock = clock
        self._pause_seconds = pause_seconds
        self._patience_seconds = patience_seconds

    @property
    def card(self) -> PlaceCard:
        def limit(name: str, value: int | tuple[str, ...], source: str = _PIN_SPECS) -> Limit:
            return Limit.model_validate({"name": name, "value": value, "source_url": source, "checked_on": _READ_ON})

        return PlaceCard(
            place_id="pinterest",
            version="v5",
            name="Pinterest",
            limits=(
                limit("title_characters", 100),
                limit("text_characters", 800),
                limit("min_seconds", 4),
                limit("max_seconds", 300),
                limit("max_bytes", 2 * 10**9, _AD_SPECS),  # the pin page names no size
                limit("who_can_see", ("only_me", "everyone"), "https://help.pinterest.com/en/article/secret-boards"),
            ),
            same_key_seconds=0,
            can_take_down=True,
            gives_numbers=True,
            has_ai_label=True,
            takes_picture=True,
            price_micros=0,
            secrets=_SECRETS,
            hosts=(_API, _STORAGE),
        )

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> Usable:
        try:
            name = await self._username()
            await self._privacy()
        except Trouble as trouble:
            return trouble.usable()
        # The board is part of what the yes is for: it decides where the pin goes and who sees it.
        return Usable(account=f"@{name}, board {self._board}")

    def shown(self, post: Post) -> Shown:
        text = _text(post)
        return Shown(title=post.title, text=text, title_length=len(post.title), text_length=len(text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        said = []
        if may_name_someone(f"{post.title}\n{_text(post)}"):
            said.append("The text may name someone with @, and Pinterest could tell them.")
        wrong = await self._wrong_board(post)
        if wrong:
            said.append(wrong)
        return (*said, *picture_problem(post))

    async def _wrong_board(self, post: Post) -> str | None:
        """Why the board does not show the pin to those it is meant for."""
        if post.who_can_see == "with_link" or _WHO.get(await self._privacy()) == post.who_can_see:
            return None
        if post.who_can_see == "only_me":
            return "The Pinterest board is not secret, so others would see the pin."
        return "The Pinterest board is not public, so not everyone would see the pin."

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        if post.who_can_see == "with_link":
            return _never("Pinterest has no pins that only people with the link can see.")
        async with _honest(notes):
            kept = await notes.read()
            if kept.get("pin"):
                return await self._where_it_stands(kept["pin"])
            if kept.get("sent"):
                return await self._cannot_tell(post, datetime.fromisoformat(kept["sent"]))
            wrong = await self._wrong_board(post)
            if wrong:
                return _never(wrong)
            name = await self._username()
            media = await self._ready_video(post, notes)
            if isinstance(media, Standing):
                return media
            body = self._pin(post, media)
            await notes.may_post()
            await notes.write("sent", self._clock().isoformat())  # from here on there can be a pin
            return await self._create(name, body, notes)

    def _pin(self, post: Post, media: str) -> dict[str, object]:
        source: dict[str, object] = {"source_type": "video_id", "media_id": media}
        if post.picture is None:
            source["cover_image_key_frame_time"] = min(1, int(post.seconds))
        else:
            try:
                picture = post.picture.read_bytes()
            except OSError:
                raise unreadable("picture") from None
            source["cover_image_content_type"] = picture_type(post.picture) or "image/jpeg"
            source["cover_image_data"] = base64.b64encode(picture).decode()
        body: dict[str, object] = {
            "board_id": self._board,
            "title": post.title,
            "description": _text(post),
            "alt_text": post.title,
            "media_source": source,
        }
        if post.made_with_ai:
            body["ai_disclosures"] = {"values": ["AI_MODIFIED"]}
        return body

    async def _create(self, name: str, body: dict[str, object], notes: Notes) -> Standing:
        try:
            answer = await self._signed("POST", "/v5/pins", json=body)
        except Trouble as trouble:
            if not trouble.sent:
                await notes.write("sent", "")
            raise
        if answer.status in (400, 404):  # turned down, so no pin was made
            await notes.write("sent", "")
            await notes.write("media", "")
            if answer.status == 400:
                return _never("Pinterest did not accept the pin.")
            return Standing(state="refused", reason="Pinterest did not find the board or the video.", again="later")
        pin = word(answer.data, "id")
        if answer.status not in (200, 201) or pin is None or not pin.isdigit():
            raise self._web.unreadable()
        handle = f"{name}/{pin}"
        await notes.write("pin", handle)
        return await self._live(handle)

    async def _ready_video(self, post: Post, notes: Notes) -> str | Standing:
        """The number of the uploaded video once it is processed, or why there will be no pin."""
        kept = await notes.read()
        media = kept.get("media") if kept.get("uploaded") == kept.get("media") else None
        state = await self._media(media) if media else "gone"
        if not media or state == "gone":
            media = await self._upload(post, notes)
            state = "working"
        loop = asyncio.get_running_loop()
        until = loop.time() + self._patience_seconds
        while state == "working":
            state = await self._media(media)
            if state == "working":
                if loop.time() >= until:
                    raise Trouble("Pinterest is still working on the video.")
                await asyncio.sleep(self._pause_seconds)
        if state != "ready":
            await notes.write("media", "")
            return _never("Pinterest could not process the video file.")
        return media

    async def _upload(self, post: Post, notes: Notes) -> str:
        answer = await self._signed("POST", "/v5/media", json={"media_type": "video"})
        media, address = word(answer.data, "media_id"), word(answer.data, "upload_url")
        fields = found(answer.data, "upload_parameters")
        if answer.status not in (200, 201) or not (media and media.isdigit() and address and isinstance(fields, dict)):
            raise self._web.unreadable()
        await notes.write("media", media)
        # Every field goes as given, "Content-Type" too: Pinterest's guide says so, and the file goes after them.
        form: dict[str, str | list[str]] = {name: str(value) for name, value in fields.items()}
        try:
            with post.video.open("rb") as file:
                files: Files = {"file": ("video.mp4", file, "video/mp4")}
                # No key of the account goes to the storage; the fields are what lets the file in.
                stored = await self._web.ask("POST", address, form=form, files=files)
        except OSError:
            raise unreadable("video") from None
        if busy := self._web.busy(stored):
            raise busy
        if stored.status not in (200, 201, 204):
            raise Trouble("Pinterest's storage did not take the video file.")
        await notes.write("uploaded", media)
        return media

    async def _media(self, media: str) -> Literal["ready", "working", "broken", "gone"]:
        answer = await self._signed("GET", f"/v5/media/{media}")
        if answer.status == 404:
            return "gone"
        status = word(answer.data, "status")
        if answer.status != 200 or status not in ("registered", "processing", "succeeded", "failed"):
            raise self._web.unreadable()
        if status == "succeeded":
            return "ready"
        return "broken" if status == "failed" else "working"

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            handle = handle or kept.get("pin")
            if handle:
                return await self._where_it_stands(handle)
            if kept.get("sent"):
                return await self._cannot_tell(post, since)
            alike = await self._alike(post, since)
            return Standing(state="unknown", could_be=alike) if alike else Standing(state="not_there")

    async def _cannot_tell(self, post: Post, since: datetime) -> Standing:
        return Standing(state="unknown", could_be=await self._alike(post, since), reason=_LOST)

    async def _alike(self, post: Post, since: datetime) -> tuple[str, ...]:
        """Pins on the board with the same title. They could be this one, or not."""
        answer = await self._signed("GET", f"/v5/boards/{self._number()}/pins", params={"page_size": "250"})
        if answer.status != 200 or not isinstance(found(answer.data, "items"), list):
            raise self._web.unreadable()
        addresses = []
        for pin in entries(found(answer.data, "items")):
            number = word(pin, "id")
            if number is None or word(pin, "title") != post.title:
                continue
            try:
                early = datetime.fromisoformat(word(pin, "created_at") or "") < since - timedelta(minutes=5)
            except (ValueError, TypeError):
                early = False
            if not early:
                addresses.append(_address(number))
        return tuple(addresses[:5])

    async def _where_it_stands(self, handle: str) -> Standing:
        owner, _, number = handle.rpartition("/")
        name = await self._username()
        if owner and owner != name:
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        pin = await self._pin_at(number)
        if pin is None:
            if owner:
                return Standing(state="not_there")
            return Standing(state="unknown", reason="Pinterest shows this account no pin at that address.")
        if found(pin, "is_owner") is False:
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        return await self._live(f"{name}/{number}")

    async def _live(self, handle: str) -> Standing:
        who = _WHO.get(await self._privacy_or_nothing())
        maybe_trial = who == "everyone" and not self._is_standard
        return Standing(
            state="live",
            handle=handle,
            address=_address(handle.rpartition("/")[2]),
            who_can_see=None if maybe_trial else who,
            reason=_MAYBE_TRIAL if maybe_trial else None,
        )

    async def _pin_at(self, number: str, **params: str) -> object:
        """A pin as Pinterest describes it, or None when it has none for this account."""
        answer = await self._signed("GET", f"/v5/pins/{number}", params=params)
        if answer.status == 404:
            return None
        if answer.status != 200 or word(answer.data, "id") != number:
            raise self._web.unreadable()
        return answer.data

    def handle_at(self, address: str) -> str | None:
        """Only the number: an address does not say whose pin it is, which is asked when it is looked at."""
        pin = _ADDRESS.fullmatch(address)
        return None if pin is None else pin[1]

    async def remove(self, handle: str) -> Standing:
        owner, _, number = handle.rpartition("/")
        if owner != await self._username():
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        answer = await self._signed("DELETE", f"/v5/pins/{number}")
        if answer.status not in (200, 204, 404):
            raise self._web.unreadable()
        standing = await self._where_it_stands(handle)
        if standing.state == "not_there":
            return Standing(state="removed")
        return standing.model_copy(update={"reason": "Pinterest still has the pin."})

    async def numbers(self, handle: str) -> Numbers:
        pin = await self._pin_at(handle.rpartition("/")[2], pin_metrics="true")
        counts = found(pin, "pin_metrics", "lifetime_metrics")
        # It counts how often a pin was shown, which is not a view of the video.
        return Numbers(read_at=self._clock(), likes=whole(counts, "reaction"), comments=whole(counts, "comment"))

    # --- Asking

    async def _username(self) -> str:
        answer = await self._signed("GET", "/v5/user_account")
        name = word(answer.data, "username")
        if answer.status != 200 or name is None or "/" in name:
            raise self._web.unreadable()
        return name

    def _number(self) -> str:
        if not (self._board.isascii() and self._board.isdigit()):
            raise Trouble("Give the number of the Pinterest board, which is made of digits only.", "needs_setup")
        return self._board

    async def _privacy(self) -> str:
        answer = await self._signed("GET", f"/v5/boards/{self._number()}")
        if answer.status == 404:
            raise Trouble("Pinterest has no such board for this account. Check the board's number.", "needs_setup")
        privacy = word(answer.data, "privacy")
        if answer.status != 200 or privacy is None:
            raise self._web.unreadable()
        return privacy

    async def _privacy_or_nothing(self) -> str:
        """For what is said about a pin that is there, which must not fail for the sake of its board."""
        try:
            return await self._privacy()
        except Trouble:
            return ""

    async def _signed(
        self, method: str, path: str, *, params: Mapping[str, str] | None = None, json: object | None = None
    ) -> Answer:
        """Ask as the account. Raises for an outage and for a token that is not accepted."""
        if not self._token or not self._board:
            raise Trouble("Pinterest is not connected yet. Give an access token and a board.", "needs_setup")
        answer = await self._web.ask(
            method,
            self._web.address(_API, path),
            params=params,
            headers={"Authorization": f"Bearer {self._token}"},
            json=json,
        )
        if busy := self._web.busy(answer):
            raise busy
        if answer.status == 401:
            raise Trouble("Pinterest no longer accepts the access token. Make a new one.", "needs_setup")
        if answer.status == 403:
            raise Trouble(
                "Pinterest does not let this token do that. It needs to read the account, boards and pins and to write "
                "pins.",
                "needs_setup",
            )
        return answer


@asynccontextmanager
async def _honest(notes: Notes) -> AsyncIterator[None]:
    """Whatever goes wrong inside says whether there can be a pin all the same."""
    try:
        yield
    except PlaceBroken as broken:
        kept = await notes.read()
        broken.may_have_sent = bool(kept.get("sent") or kept.get("pin"))
        raise


def _text(post: Post) -> str:
    tags = dict.fromkeys(tag for tag in map(hashtag, post.tags) if tag is not None)
    # The title is a field of its own, and Pinterest has a label for what was made with AI.
    return paragraphs(post.text, " ".join(tags), post.credits)


def _address(number: str) -> str:
    return f"https://www.pinterest.com/pin/{number}/"


def _never(sentence: str) -> Standing:
    return Standing(state="refused", reason=sentence, again="never")
