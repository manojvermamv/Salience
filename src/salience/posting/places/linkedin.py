"""LinkedIn, by its versioned REST API: the Videos API, the Documents API and the Posts API.

The video is uploaded first and is no post. One call makes the post, and LinkedIn promises no key that would make it
safe to repeat. So once that call was made it is never made again for the same send. A post whose answer was lost is
found only by the uploaded video, which no other post was given, and only where the account's posts can be read: for a
member that takes a right that LinkedIn gives to few apps. Otherwise this place says that it cannot tell.

Slides are uploaded as one PDF document, which readers leaf through. All that holds for a video holds for it too.

Words are a post with no content but its text. Nothing in such a post is ours alone, so after a lost answer the posts
that read the same are only named, and never taken for it.

A token lasts 60 days and there is no way to renew it here, so an old one needs the owner.
"""

from __future__ import annotations

import asyncio
import io
import re
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from itertools import takewhile
from json import dumps
from typing import IO, NamedTuple
from urllib.parse import quote, unquote

import httpx

from salience.posting.contracts import (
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
from salience.posting.places.files import captions_problem, picture_problem, picture_type, slides_problem, unreadable
from salience.posting.places.mastodon_text import hashtag
from salience.posting.places.outside import (
    Answer,
    Trouble,
    Web,
    entries,
    found,
    paragraphs,
    read_part,
    secret,
    whole,
    word,
)
from salience.posting.places.slide_document import document_of

_API = "api.linkedin.com"
_UPLOADS = "www.linkedin.com"
_SECRETS = ("LINKEDIN_TOKEN", "LINKEDIN_AUTHOR")
# The month of the API that this was written for. LinkedIn serves each for at least a year.
_VERSION = "202611"

_DOCS = "https://learn.microsoft.com/en-us/linkedin/"
_VIDEOS = "marketing/community-management/shares/videos-api"
# "The maximum length of the text of a UGC Post is 3000 characters." The newer pages on the Posts API give no number.
_LENGTHS = "compliance/integrations/shares/ugc-post-api"
_DOCUMENTS = "marketing/community-management/shares/documents-api"
_READ_ON = date(2026, 12, 25)
_READ_ON_DOCUMENTS = date(2026, 12, 26)
_DOCUMENT_PAGES, _DOCUMENT_BYTES = 300, 100_000_000  # "The file size can't exceed 100MB and 300 pages."
_TEXT_LIMIT = 3_000
# The page gives 500 MB in its specifications and 5 GB in a table. The lower one holds.
_BYTES_LIMIT = 500_000_000
_BYTES_LEAST = 75_000

_RESERVED = re.compile(r"[\\|{}@\[\]()<>#*_~]")
_AUTHOR = re.compile(r"urn:li:(person|organization):([A-Za-z0-9_-]+)")
_POST = r"urn:li:(?:share|ugcPost):\d+"
# Where a hashtag can begin: at the start of a word. The one in the address of a page is none.
_TAG_BEGINS = re.compile(r"(?<![^\s(\[{\"'“‘„«])#")
_TAG = re.compile(r"\{hashtag\|\\?([#＃])\|((?:\\.|[^\\}])*)\}", re.DOTALL)
_AI_LABEL = "Made with AI."

_NOT_CONNECTED = "LinkedIn is not connected yet. Set LINKEDIN_TOKEN and LINKEDIN_AUTHOR."
_BAD_AUTHOR = "LINKEDIN_AUTHOR has to look like urn:li:person:abc or urn:li:organization:123."
_REFUSED_TOKEN = "LinkedIn no longer accepts the token. It lasts 60 days: make a new one and set LINKEDIN_TOKEN."
_NO_RIGHT = "The LinkedIn token lacks a right to post as LINKEDIN_AUTHOR. Make a new one that allows it."
_OTHER_MEMBER = "The LinkedIn token is for another member than LINKEDIN_AUTHOR. Set the two so that they go together."
_NOT_ADMIN = "The LinkedIn token is not of an administrator of the page in LINKEDIN_AUTHOR. Use one that is."
_CANNOT_READ = "LinkedIn does not let this connection read posts, so it cannot be asked."


class _Upload(NamedTuple):
    video: str
    parts: list[tuple[str, int, int]]  # address, first byte and last
    token: str
    captions: str | None
    picture: str | None


class _Web(Web):
    """LinkedIn gives upload addresses on hosts of its own that it does not list, all under linkedin.com."""

    def is_own(self, address: str) -> bool:
        if super().is_own(address):
            return True
        try:
            url = httpx.URL(address)
        except httpx.InvalidURL:
            return False
        if self._test_url is not None:
            return False
        return url.scheme == "https" and url.port is None and not url.userinfo and url.host.endswith(".linkedin.com")


class LinkedIn:
    """`test_url` is a stand-in on this machine. `patience_seconds` is how long one send waits for LinkedIn to get a
    video ready before it leaves the rest for later."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        pause_seconds: float = 3.0,
        patience_seconds: float = 300.0,
    ) -> None:
        self._token = secret(settings, "LINKEDIN_TOKEN")
        self._author = secret(settings, "LINKEDIN_AUTHOR")
        self._web = _Web("LinkedIn", self.card.hosts, test_url=test_url)
        self._clock = clock
        self._pause_seconds = pause_seconds
        self._patience_seconds = patience_seconds
        # Posts this program took down, for an account whose posts cannot be read back.
        self._removed: set[str] = set()

    @property
    def card(self) -> PlaceCard:
        def limit(name: str, value: int | tuple[str, ...], page: str = _VIDEOS, on: date = _READ_ON) -> Limit:
            return Limit.model_validate({"name": name, "value": value, "source_url": _DOCS + page, "checked_on": on})

        return PlaceCard(
            place_id="linkedin",
            version="v1",
            name="LinkedIn",
            limits=(
                limit("text_characters", _TEXT_LIMIT, _LENGTHS),
                limit("post_characters", _TEXT_LIMIT, _LENGTHS),
                limit("slides", _DOCUMENT_PAGES, _DOCUMENTS, _READ_ON_DOCUMENTS),
                limit("slides_characters", _TEXT_LIMIT, _LENGTHS),
                limit("min_seconds", 3),
                limit("max_seconds", 30 * 60),
                limit("max_bytes", _BYTES_LIMIT),
                limit("who_can_see", ("everyone",), "marketing/community-management/shares/post-api-schema"),
            ),
            same_key_seconds=0,
            can_take_down=True,
            gives_numbers=False,  # they take rights that posting does not
            has_ai_label=False,
            takes_picture=True,
            takes_text=True,
            takes_slides=True,
            price_micros=0,
            secrets=_SECRETS,
            hosts=(_API, _UPLOADS),
        )

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> Usable:
        try:
            return Usable(account=await self._account())
        except Trouble as trouble:
            return trouble.usable()

    def shown(self, post: Post) -> Shown:
        # The length is that of what is sent, escapes and all: LinkedIn does not say that it leaves them out.
        return Shown(
            title=None,
            text=_text(post, lambda part: part, lambda tag: tag),
            title_length=0,
            text_length=_length(_commentary(post)),
        )

    async def problems(self, post: Post) -> tuple[str, ...]:
        said = []
        try:
            size = post.video.stat().st_size
        except OSError:
            raise unreadable("video") from None
        if size < _BYTES_LEAST:
            said.append("LinkedIn takes no video file under 75 KB.")
        if post.captions is not None and not _is_english(post) and post.captions_in_picture is not True:
            said.append("LinkedIn takes captions in English only, and these words are not in the picture either.")
        return (*said, *captions_problem(post), *picture_problem(post))

    def shown_words(self, words: Words) -> ShownWords:
        text = _words(words)
        return ShownWords(parts=(text,), lengths=(_length(_little(text)),))

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        return ()  # an @ is escaped, so it names nobody

    def shown_slides(self, slides: Slides) -> ShownWords:
        text = _beside(slides)
        return ShownWords(parts=(text,), lengths=(_length(_little(text)),))

    async def slides_problems(self, slides: Slides) -> tuple[str, ...]:
        said = list(slides_problem(slides))
        try:
            size = sum(slide.file.stat().st_size for slide in slides.slides)
        except OSError:
            raise unreadable("picture") from None
        if size > _DOCUMENT_BYTES * 0.99:  # what holds the pictures together takes a little too
            said.append("All slides together have more than the 100 MB that LinkedIn allows for a document.")
        return tuple(said)

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        return await self._send_file(
            post, _commentary(post), notes, lambda video: self._ready_video(post, video, notes)
        )

    async def send_slides(self, slides: Slides, key: str, notes: Notes) -> Standing:
        return await self._send_file(
            slides, _little(_beside(slides)), notes, lambda document: self._ready_document(slides, document, notes)
        )

    async def _send_file(
        self,
        post: Post | Slides,
        commentary: str,
        notes: Notes,
        ready_file: Callable[[str | None], Awaitable[str | Standing]],
    ) -> Standing:
        """Make one post of a file that is uploaded first. The note `video` names it, also when it is a document."""
        async with _honest(notes):
            kept = await notes.read()
            await self._account()
            if kept.get("post"):
                return await self._where(kept["post"], kept)
            if kept.get("sent"):
                return await self._search(post, kept, notes, None)
            if post.who_can_see != "everyone":
                what = "videos" if isinstance(post, Post) else "slides"
                return _never(f"LinkedIn takes {what} from here only for everyone to see.")
            ready = await ready_file(kept.get("video"))
            if isinstance(ready, Standing):
                return ready
            await notes.may_post()
            await notes.write("sent", ready)  # from here on there can be a post
            content = {"content": {"media": {"title": post.title, "id": ready}}}
            return await self._publish(commentary, content, notes)

    async def send_words(self, words: Words, key: str, notes: Notes) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            await self._account()
            if kept.get("post"):
                return await self._where(kept["post"], kept)
            if kept.get("sent"):
                return await self._alike(words, datetime.fromisoformat(kept["sent"]))
            if words.who_can_see != "everyone":
                return _never("LinkedIn takes posts from here only for everyone to see.")
            await notes.may_post()
            await notes.write("sent", self._clock().isoformat())  # from here on there can be a post
            return await self._publish(_little(_words(words)), {}, notes)

    async def _publish(self, commentary: str, content: Mapping[str, object], notes: Notes) -> Standing:
        try:
            answer = await self._api(
                "POST",
                "/rest/posts",
                json={
                    "author": self._author,
                    "commentary": commentary,
                    "visibility": "PUBLIC",
                    "distribution": {
                        "feedDistribution": "MAIN_FEED",
                        "targetEntities": [],
                        "thirdPartyDistributionChannels": [],
                    },
                    **content,
                    "lifecycleState": "PUBLISHED",
                    "isReshareDisabledByAuthor": False,
                },
            )
        except Trouble as trouble:
            if not trouble.sent:
                await notes.write("sent", "")
            raise
        if answer.status in (400, 403, 409, 422):  # turned down, so there is no post
            await notes.write("sent", "")
            if answer.status == 403:
                raise Trouble(_NO_RIGHT, "needs_setup")
            if answer.status == 409:
                raise Trouble("LinkedIn could not write the post at that moment.")
            if "duplicate" in (word(answer.data, "message") or "").lower():
                return _never("LinkedIn says that the same post is already there.")
            return _never("LinkedIn did not accept the post.")
        urn = answer.headers.get("x-restli-id", "")
        if answer.status != 201 or not re.fullmatch(_POST, urn):
            raise self._web.unreadable()
        await notes.write("post", urn)
        return _live(urn, "everyone")

    async def _ready_video(self, post: Post, video: str | None, notes: Notes) -> str | Standing:
        """The uploaded video once a post can carry it, or why there will be none."""
        return await self._ready("videos", "video", video, lambda: self._upload(post, notes))

    async def _ready_document(self, slides: Slides, document: str | None, notes: Notes) -> str | Standing:
        return await self._ready("documents", "document", document, lambda: self._upload_document(slides, notes))

    async def _ready(self, kind: str, called: str, file: str | None, upload: Callable[[], Awaitable[str]]) -> str | Standing:
        state = "" if not file else await self._state(kind, file)
        if not file or state in ("", "WAITING_UPLOAD"):
            file = await upload()
            state = "PROCESSING"
        loop = asyncio.get_running_loop()
        until = loop.time() + self._patience_seconds
        while state == "PROCESSING":
            state = await self._state(kind, file)
            if state == "PROCESSING":
                if loop.time() >= until:
                    raise Trouble(f"LinkedIn is still working on the {called}.")
                await asyncio.sleep(self._pause_seconds)
        if state == "PROCESSING_FAILED":
            return _never(f"LinkedIn could not read the {called} file.")
        if state != "AVAILABLE":
            raise self._web.unreadable()
        return file

    async def _state(self, kind: str, file: str) -> str:
        """What became of an upload, or nothing when LinkedIn no longer has it."""
        answer = await self._api("GET", f"/rest/{kind}/{quote(file, safe='')}")
        if answer.status == 404:
            return ""
        state = word(answer.data, "status")
        if answer.status != 200 or state is None:
            raise self._web.unreadable()
        return state

    async def _upload(self, post: Post, notes: Notes) -> str:
        try:
            size = post.video.stat().st_size
            captions = None if post.captions is None or not _is_english(post) else _srt(post.captions.read_bytes())
            picture = None if post.picture is None else post.picture.read_bytes()
        except (OSError, UnicodeDecodeError):
            raise unreadable("video, captions or picture") from None
        upload = await self._initialize(size, captions is not None, picture is not None)
        await notes.write("video", upload.video)
        parts = []
        for address, first, last in upload.parts:
            try:
                content = await asyncio.to_thread(read_part, post.video, first, last - first + 1)
            except OSError:
                raise unreadable("video") from None
            answer = await self._put("PUT", address, content=content)
            etag = answer.headers.get("ETag")
            if answer.status != 200 or not etag:
                raise Trouble("LinkedIn did not take a part of the video.")
            parts.append(etag)
        if captions is not None:
            await self._add_captions(upload.captions, captions)
        if picture is not None and post.picture is not None:
            answer = await self._put(
                "PUT",
                upload.picture,
                headers={"media-type-family": "STILLIMAGE", "Content-Type": picture_type(post.picture) or "image/jpeg"},
                content=picture,
            )
            if answer.status not in (200, 201):
                raise Trouble("LinkedIn did not take the picture.")
        answer = await self._api(
            "POST",
            "/rest/videos",
            params={"action": "finalizeUpload"},
            json={
                "finalizeUploadRequest": {"video": upload.video, "uploadToken": upload.token, "uploadedPartIds": parts}
            },
        )
        if answer.status != 200:
            raise Trouble("LinkedIn did not take the uploaded video.")
        return upload.video

    async def _upload_document(self, slides: Slides, notes: Notes) -> str:
        try:
            pictures = [await asyncio.to_thread(slide.file.read_bytes) for slide in slides.slides]
            content = document_of(pictures)
        except (OSError, ValueError):
            raise unreadable("picture") from None
        answer = await self._api(
            "POST",
            "/rest/documents",
            params={"action": "initializeUpload"},
            json={"initializeUploadRequest": {"owner": self._author}},
        )
        if answer.status == 403:
            raise Trouble(_NO_RIGHT, "needs_setup")
        value = found(answer.data, "value")
        document, address = word(value, "document"), word(value, "uploadUrl")
        if answer.status != 200 or document is None:
            raise self._web.unreadable()
        await notes.write("video", document)
        # The page on documents sends the token along here, and the address is one of LinkedIn's own or is not asked.
        taken = await self._put("PUT", address, headers={"Authorization": f"Bearer {self._token}"}, content=content)
        if taken.status not in (200, 201):
            raise Trouble("LinkedIn did not take the document.")
        return document

    async def _initialize(self, size: int, captions: bool, picture: bool) -> _Upload:
        answer = await self._api(
            "POST",
            "/rest/videos",
            params={"action": "initializeUpload"},
            json={
                "initializeUploadRequest": {
                    "owner": self._author,
                    "fileSizeBytes": size,
                    "uploadCaptions": captions,
                    "uploadThumbnail": picture,
                }
            },
        )
        if answer.status == 403:
            raise Trouble(_NO_RIGHT, "needs_setup")
        value = found(answer.data, "value")
        video, token = word(value, "video"), found(value, "uploadToken")
        parts, expected = [], 0
        for part in entries(found(value, "uploadInstructions")):
            address, first, last = word(part, "uploadUrl"), whole(part, "firstByte"), whole(part, "lastByte")
            if address is None or first != expected or last is None or not first <= last < size:
                raise self._web.unreadable()
            parts.append((address, first, last))
            expected = last + 1
        if answer.status != 200 or video is None or not isinstance(token, str) or expected != size:
            raise self._web.unreadable()
        return _Upload(video, parts, token, word(value, "captionsUploadUrl"), word(value, "thumbnailUploadUrl"))

    async def _add_captions(self, address: str | None, track: bytes) -> None:
        about = {
            "format": "SRT",
            "formattedForEasyReader": False,
            "largeText": False,
            "source": "USER_PROVIDED",
            "locale": {"country": "US", "language": "EN"},
            "transcriptType": "CLOSED_CAPTION",
        }
        file = ("captions.srt", io.BytesIO(track), "text/plain")
        answer = await self._put("POST", address, form={"metadata": dumps(about)}, files={"file": file})
        if answer.status not in (200, 201):
            raise Trouble("LinkedIn did not take the captions.")

    async def _put(
        self,
        method: str,
        address: str | None,
        *,
        headers: Mapping[str, str] | None = None,
        form: Mapping[str, str | list[str]] | None = None,
        files: Mapping[str, tuple[str, IO[bytes], str]] | None = None,
        content: bytes | None = None,
    ) -> Answer:
        """Send a file to an address LinkedIn gave. That of a video carries its own permission, so no token goes along."""
        if address is None:
            raise self._web.unreadable()
        headers = {"Content-Type": "application/octet-stream", **(headers or {})} if files is None else headers
        answer = await self._web.ask(method, address, headers=headers, form=form, files=files, content=content)
        busy = self._web.busy(answer)
        if busy is not None:
            raise busy
        return answer

    # --- Looking and taking down

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        return await self._look(post, notes, handle, since)

    async def look_slides(
        self, slides: Slides, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        return await self._look(slides, notes, handle, since)

    async def _look(self, post: Post | Slides, notes: Notes, handle: str | None, since: datetime) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            await self._account()
            handle = handle if handle is not None else kept.get("post")
            if handle:
                return await self._where(handle, kept)
            if not kept.get("sent"):
                return Standing(state="not_there")  # the call that makes the post was never made
            return await self._search(post, kept, notes, since)

    async def look_words(
        self, words: Words, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            await self._account()
            handle = handle if handle is not None else kept.get("post")
            if handle:
                return await self._where(handle, kept)
            if not kept.get("sent"):
                return Standing(state="not_there")  # the call that makes the post was never made
            return await self._alike(words, since)

    async def _where(self, urn: str, kept: Mapping[str, str]) -> Standing:
        # As the author: what readers cannot see yet would look missing otherwise.
        answer = await self._api("GET", f"/rest/posts/{quote(urn, safe='')}", params={"viewContext": "AUTHOR"})
        if answer.status == 404:
            return Standing(state="not_there")
        if answer.status == 403:
            if urn in self._removed:
                return Standing(state="not_there")
            if kept.get("post") == urn:  # what LinkedIn said when it made it
                return _live(urn, "everyone")
            return Standing(state="unknown", reason=_CANNOT_READ)
        state = word(answer.data, "lifecycleState")
        if answer.status != 200 or state is None:
            raise self._web.unreadable()
        if word(answer.data, "author") != self._author:
            return Standing(state="unknown", reason="The post is of another LinkedIn account than the one set now.")
        if state == "PUBLISH_FAILED":
            return Standing(state="refused", reason="LinkedIn could not publish the post.", again="never", handle=urn)
        standing = _live(urn, "everyone" if word(answer.data, "visibility") == "PUBLIC" else None)
        return standing if state == "PUBLISHED" else standing.model_copy(update={"state": "delivered"})

    async def _search(
        self, post: Post | Slides, kept: Mapping[str, str], notes: Notes, since: datetime | None
    ) -> Standing:
        """Find a post whose answer was lost, by the uploaded file that only it was given. A list can be late, so a post that
        is not in it is not known to be missing."""
        listed = await self._newest()
        if listed is None:
            return Standing(state="unknown", reason=_CANNOT_READ)
        alike = []
        for urn, each in listed:
            if word(each, "content", "media", "id") == kept.get("sent"):
                await notes.write("post", urn)
                return _live(urn, "everyone")
            if _is_recent(each, since) and (word(each, "commentary") or "").startswith(_escaped(post.title)):
                alike.append(_address(urn))
        return Standing(
            state="unknown",
            could_be=tuple(alike[:5]),
            reason="The last answer from LinkedIn was lost, and its list does not show the post.",
        )

    async def _alike(self, words: Words, since: datetime) -> Standing:
        """Where words whose answer was lost may be. The same words can have been posted by hand, so nothing is sure."""
        listed = await self._newest()
        if listed is None:
            return Standing(state="unknown", reason=_CANNOT_READ)
        text = _words(words).split()
        alike = [
            _address(urn)
            for urn, each in listed
            if _is_recent(each, since) and _read(word(each, "commentary") or "").split() == text
        ]
        return Standing(
            state="unknown",
            could_be=tuple(alike[:5]),
            reason="The last answer from LinkedIn was lost, and words alone do not show which post is this one.",
        )

    async def _newest(self) -> list[tuple[str, object]] | None:
        """The author's newest posts, or None when they may not be read."""
        answer = await self._api(
            "GET",
            "/rest/posts",
            params={"author": self._author, "q": "author", "count": "100", "sortBy": "CREATED"},
            headers={"X-RestLi-Method": "FINDER"},
        )
        if answer.status == 403:
            return None
        if answer.status != 200 or not isinstance(found(answer.data, "elements"), list):
            raise self._web.unreadable()
        listed = ((word(each, "id") or "", each) for each in entries(found(answer.data, "elements")))
        return [(urn, each) for urn, each in listed if re.fullmatch(_POST, urn)]

    def handle_at(self, address: str) -> str | None:
        post = re.fullmatch(rf"https://(?:www\.)?linkedin\.com/feed/update/({_POST})/?(?:\?.*)?", unquote(address))
        return None if post is None else post[1]

    async def remove(self, handle: str) -> Standing:
        answer = await self._api(
            "DELETE", f"/rest/posts/{quote(handle, safe='')}", headers={"X-RestLi-Method": "DELETE"}
        )
        if answer.status in (204, 404):
            self._removed.add(handle)
        elif answer.status != 403:
            raise self._web.unreadable()
        standing = await self._where(handle, {"post": handle})
        if standing.state == "not_there":
            return Standing(state="removed")
        return standing.model_copy(update={"reason": "LinkedIn still has the post."})

    async def numbers(self, handle: str) -> Numbers:
        return Numbers(read_at=self._clock())

    # --- Asking

    async def _account(self) -> str:
        """The author to post as, once LinkedIn agrees that the token may."""
        if not self._token or not self._author:
            raise Trouble(_NOT_CONNECTED, "needs_setup")
        author = _AUTHOR.fullmatch(self._author)
        if author is None:
            raise Trouble(_BAD_AUTHOR, "needs_setup")
        kind, number = author[1], author[2]
        if kind == "person":
            answer = await self._api("GET", "/v2/userinfo", versioned=False)
            if answer.status == 403:
                raise Trouble("The LinkedIn token needs the openid and profile rights too.", "needs_setup")
            if answer.status != 200 or word(answer.data, "sub") is None:
                raise self._web.unreadable()
            if word(answer.data, "sub") != number:
                raise Trouble(_OTHER_MEMBER, "needs_setup")
        else:
            answer = await self._api("GET", f"/rest/organizations/{quote(number, safe='')}")
            if answer.status in (403, 404):
                raise Trouble(_NOT_ADMIN, "needs_setup")
            if answer.status != 200 or whole(answer.data, "id") is None:
                raise self._web.unreadable()
        return self._author

    async def _api(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        json: object | None = None,
        versioned: bool = True,
    ) -> Answer:
        """Ask with the token. Raises for an outage, a pause and a token that is no longer accepted."""
        told = {"Linkedin-Version": _VERSION, "X-Restli-Protocol-Version": "2.0.0"} if versioned else {}
        answer = await self._web.ask(
            method,
            self._web.address(_API, path),
            params=params,
            headers={**told, **(headers or {}), "Authorization": f"Bearer {self._token}"},
            json=json,
        )
        busy = self._web.busy(answer)
        if busy is not None:
            raise busy
        if answer.status == 401:
            raise Trouble(_REFUSED_TOKEN, "needs_setup")
        if answer.status == 426:
            raise Trouble(f"LinkedIn no longer serves API version {_VERSION}. Update this program.", "needs_setup")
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


def _text(post: Post, plain: Callable[[str], str], tag: Callable[[str], str]) -> str:
    tags = dict.fromkeys(each for each in map(hashtag, post.tags) if each is not None)
    # LinkedIn's API has no label for this, so the text says it.
    label = _AI_LABEL if post.made_with_ai else ""
    return paragraphs(plain(post.title), plain(post.text), " ".join(map(tag, tags)), plain(label), plain(post.credits))


def _commentary(post: Post) -> str:
    """The text in LinkedIn's "little" format: every sign that could mean something is escaped, and only the post's own
    tags are marked up."""
    return _text(post, _escaped, _marked_up)


def _words(words: Words) -> str:
    return paragraphs(words.text, _AI_LABEL if words.made_with_ai else "")


def _beside(slides: Slides) -> str:
    return paragraphs(slides.text, _AI_LABEL if slides.made_with_ai else "")


def _little(text: str) -> str:
    """Words in the "little" format: a hashtag that the author typed stays one, and all else is plain text."""
    parts, done = [], 0
    for begins in _TAG_BEGINS.finditer(text):
        name = "".join(takewhile(_in_a_tag, map(text.__getitem__, range(begins.end(), len(text)))))
        if hashtag(name) == f"#{name}":  # one without a letter, such as "#1", is none
            parts += [_escaped(text[done : begins.start()]), _marked_up(f"#{name}")]
            done = begins.end() + len(name)
    return "".join([*parts, _escaped(text[done:])])


def _in_a_tag(char: str) -> bool:
    return char.isalnum() or char == "_" or unicodedata.category(char).startswith("M")


def _read(commentary: str) -> str:
    """The "little" format as a reader sees it."""
    return re.sub(r"\\(.)", r"\1", _TAG.sub(r"\1\2", commentary))


def _marked_up(tag: str) -> str:
    return f"{{hashtag|\\#|{_escaped(tag[1:])}}}"


def _escaped(text: str) -> str:
    return _RESERVED.sub(r"\\\g<0>", text)


def _length(commentary: str) -> int:
    return len(commentary.encode("utf-16-le")) // 2


def _is_recent(listed: object, since: datetime | None) -> bool:
    made = whole(listed, "createdAt")
    return since is None or made is None or made >= (since - timedelta(minutes=5)).timestamp() * 1000


def _is_english(post: Post) -> bool:
    return re.split("[-_]", post.language)[0].lower() == "en"


def _srt(track: bytes) -> bytes:
    """WebVTT captions as SubRip, which is what LinkedIn's example uploads."""
    cues: list[str] = []
    for block in re.split(r"\n\s*\n", track.decode("utf-8-sig").replace("\r\n", "\n")):
        lines = block.strip().split("\n")
        at = next((number for number, line in enumerate(lines) if "-->" in line), None)
        if at is None:
            continue
        times = [_srt_time(time) for time in re.findall(r"(?:\d+:)?\d\d:\d\d\.\d{3}", lines[at])[:2]]
        words = [re.sub(r"<[^>]*>", "", line) for line in lines[at + 1 :]]
        cues.append("\n".join([str(len(cues) + 1), " --> ".join(times), *words]))
    return ("\n\n".join(cues) + "\n").encode()


def _srt_time(time: str) -> str:
    return (time if time.count(":") == 2 else f"00:{time}").replace(".", ",")


def _address(urn: str) -> str:
    return f"https://www.linkedin.com/feed/update/{urn}/"


def _live(urn: str, who: str | None) -> Standing:
    return Standing(
        state="live", handle=urn, address=_address(urn), who_can_see="everyone" if who == "everyone" else None
    )


def _never(sentence: str) -> Standing:
    return Standing(state="refused", reason=sentence, again="never")
