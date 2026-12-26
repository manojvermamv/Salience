"""Bluesky, by the AT Protocol.

A post is a record in the account's own store, under a key that the sender of it may choose. The key is chosen and
written down before the post is made, so one send makes one post, and that post can always be looked up: the store
says whether it has a record under the key. The video is processed by a service of its own first. The pictures of slides
are uploaded one by one, and the post names them.

Words are such a post without a video, and each further part of a thread is a reply to the one before. A handle is the
account and the record keys of all parts, with a "/" between them.

Only accounts that Bluesky itself hosts are served. Their requests all go to bsky.social, so the app password never
travels to a server that is learnt while running. The facts are from bsky.network/docs and from the lexicons in
github.com/bluesky-social.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Container, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, NamedTuple

from salience.posting.contracts import (
    Comment,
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
from salience.posting.places.files import SLIDE_SHAPE, captions_problem, slides_problem, unreadable

# A private name, shared on purpose: it counts a text as a person would, which Bluesky's "graphemes" are too.
from salience.posting.places.mastodon_text import _as_a_person_counts as graphemes
from salience.posting.places.mastodon_text import hashtag, may_name_someone
from salience.posting.places.outside import (
    Answer,
    Trouble,
    Web,
    entries,
    found,
    paragraphs,
    secret,
    whole,
    word,
)
from salience.posting.kinds import part_note
from salience.posting.places.threads import TakeBack, missing, not_there, partly, put_there, take_all_back, there

_SIGN_IN = "bsky.social"
_VIDEOS = "video.bsky.app"
_IDENTITIES = "plc.directory"
_PUBLIC = "public.api.bsky.app"
_SECRETS = ("BLUESKY_HANDLE", "BLUESKY_APP_PASSWORD")
_POSTS = "app.bsky.feed.post"

_READ_ON = date(2026, 12, 25)
_LEXICONS = "https://github.com/bluesky-social/bsky/blob/main/lexicons/app/bsky"
_POST_SOURCE = f"{_LEXICONS}/feed/post.json"
_VIDEO_SOURCE = f"{_LEXICONS}/embed/video.json"
_IMAGE_SOURCE = f"{_LEXICONS}/embed/images.json"
_PICTURES, _PICTURE_BYTES = 4, 2_000_000  # the images lexicon
_TEXT_GRAPHEMES = 300  # the post lexicon
_TEXT_BYTES = 3_000  # the post lexicon
_TAG_GRAPHEMES = 64  # the post lexicon
_CAPTION_BYTES = 20_000  # the video lexicon
_TOKEN_SECONDS = 1_800  # for the video service, as its tutorial advises
_SAME_KEY_SECONDS = 86_400  # The key stays for as long as the notes do. A day is time enough.
_DEPTH = 1_000  # the most that the getPostThread lexicon allows
_MOST_COMMENTS = 200
_MIXED = 60_000_000 << 10  # so many record keys lie in one minute

_HANDLE = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")
_DID = re.compile(r"did:plc:[a-z2-7]{24}")
_OWN_HOSTS = re.compile(r"bsky\.social|(?:[a-z0-9-]+\.){1,2}host\.bsky\.network")
_TID_LETTERS = "234567abcdefghijklmnopqrstuvwxyz"
_LINK = re.compile(r"https?://[^\s<>\"]+")
_HASHTAG = re.compile(r"(?<!\S)#([^\s#]+)")
_ADDRESS = re.compile(r"https://bsky\.app/profile/([^/?#]+)/post/([2-7a-z]{13})/?(?:[?#].*)?")

_AI_LABEL = "Made with AI."  # Bluesky has no label for this, so the text says it.
_ONLY_PUBLIC = "Every post on Bluesky can be seen by everyone."
_OTHER_ACCOUNT = "The post is on another Bluesky account than the one connected now."
_ELSEWHERE = "This Bluesky account is hosted on another server. Only accounts hosted by Bluesky itself can be used."


class _Session(NamedTuple):
    token: str
    did: str
    handle: str
    host: str  # where the account is hosted, which the video service is told


class Bluesky:
    """`test_url` is a stand-in on this machine. `patience_seconds` is how long one send waits for the video to be
    processed before it leaves the rest for later."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        pause_seconds: float = 3.0,
        patience_seconds: float = 600.0,
    ) -> None:
        self._handle = secret(settings, "BLUESKY_HANDLE").removeprefix("@").lower()
        self._password = secret(settings, "BLUESKY_APP_PASSWORD")
        self._web = Web("Bluesky", self.card.hosts, test_url=test_url)
        self._clock = clock
        self._pause_seconds = pause_seconds
        self._patience_seconds = patience_seconds
        self._session: _Session | None = None  # kept in memory only

    @property
    def card(self) -> PlaceCard:
        def limit(name: str, value: int | tuple[str, ...], source: str) -> Limit:
            return Limit.model_validate({"name": name, "value": value, "source_url": source, "checked_on": _READ_ON})

        return PlaceCard(
            place_id="bluesky",
            version="v1",
            name="Bluesky",
            limits=(
                limit("text_characters", _TEXT_GRAPHEMES, _POST_SOURCE),
                limit("reply_characters", _TEXT_GRAPHEMES, _POST_SOURCE),
                limit("post_characters", _TEXT_GRAPHEMES, _POST_SOURCE),
                limit("slides", _PICTURES, _IMAGE_SOURCE),
                limit("slides_characters", _TEXT_GRAPHEMES, _POST_SOURCE),
                limit("slide_bytes", _PICTURE_BYTES, _IMAGE_SOURCE),
                limit("max_bytes", 300_000_000, _VIDEO_SOURCE),
                # Said by Bluesky's own account on 2026-08-25; the documents give no length.
                limit("max_seconds", 600, "https://bsky.app/profile/bsky.app/post/3mtwf7gxkwc2r"),
                limit("who_can_see", ("everyone",), "https://bsky.network/docs/about-bluesky-content/posts"),
            ),
            same_key_seconds=_SAME_KEY_SECONDS,
            can_take_down=True,
            gives_numbers=True,
            judged_by="likes",  # it counts no views
            has_ai_label=False,
            takes_replies=True,
            takes_text=True,
            takes_threads=True,
            takes_slides=True,
            price_micros=0,
            secrets=_SECRETS,
            hosts=(_SIGN_IN, _VIDEOS, _IDENTITIES, _PUBLIC),
        )

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> Usable:
        try:
            # A session is kept and only asked about: Bluesky allows few sign-ins a day.
            answer = await self._call("GET", "com.atproto.server.getSession")
            handle = word(answer.data, "handle")
            if answer.status != 200 or handle is None:
                raise self._web.unreadable()
            return Usable(account=f"@{handle.lower()}")
        except Trouble as trouble:
            return trouble.usable()

    def shown(self, post: Post) -> Shown:
        text = _text(post)
        return Shown(title=None, text=text, title_length=0, text_length=graphemes(text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        said = []
        size = len(_text(post).encode())
        if size > _TEXT_BYTES:
            said.append(f"The whole text takes {size:,} bytes; Bluesky allows {_TEXT_BYTES:,}.")
        if any(graphemes(tag) > _TAG_GRAPHEMES for tag in map(hashtag, post.tags) if tag is not None):
            said.append(f"A tag is longer than the {_TAG_GRAPHEMES} characters that Bluesky allows.")
        if post.captions is not None:
            said.extend(captions_problem(post))
            try:
                captions = post.captions.stat().st_size
            except OSError:
                raise unreadable("captions") from None
            if captions > _CAPTION_BYTES:
                said.append(f"The captions file has {captions:,} bytes; Bluesky allows {_CAPTION_BYTES:,}.")
        return tuple(said)

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        async def record() -> dict[str, object] | Standing:
            video = await self._video(post, notes)
            if isinstance(video, Standing):
                return video
            captions = None if post.captions is None else await self._captions(post.captions)
            return self._with_video(post, video, captions)

        return await self._send_one(post, notes, record, uploaded=("video", "job"))

    async def _send_one(
        self,
        post: Post | Slides,
        notes: Notes,
        prepared: Callable[[], Awaitable[dict[str, object] | Standing]],
        *,
        uploaded: Sequence[str],
    ) -> Standing:
        """Make one post of what `prepared` uploads and gives. `uploaded` are the notes about that."""
        if post.who_can_see != "everyone":
            return Standing(state="refused", reason=_ONLY_PUBLIC, again="never")
        async with _honest(notes):
            kept = await notes.read()
            if kept.get("post"):
                return await self._where_it_stands(kept["post"])
            session = await self._connect()
            rkey = kept.get("rkey")
            if rkey and kept.get("sent"):
                standing = await self._where_it_stands(f"{session.did}/{rkey}")
                if standing.state != "not_there":
                    return standing
                await notes.write("sent", "")
            record = await prepared()
            if isinstance(record, Standing):
                return record
            if not rkey:
                rkey = self._new_key()
                await notes.write("rkey", rkey)
            await notes.may_post()
            await notes.write("sent", self._clock().isoformat())  # from here on there can be a post
            return await self._post(rkey, record, notes, uploaded)

    def _with_video(self, post: Post, video: object, captions: object | None) -> dict[str, object]:
        width, height = map(int, post.aspect.split(":"))
        embed: dict[str, object] = {
            "$type": "app.bsky.embed.video",
            "video": video,
            "alt": post.title,
            "aspectRatio": {"width": width, "height": height},
        }
        language = post.language.replace("_", "-")
        if captions is not None:
            embed["captions"] = [{"lang": language, "file": captions}]
        return {**self._record_of(_text(post)), "langs": [language], "embed": embed}

    async def _post(self, rkey: str, record: Mapping[str, object], notes: Notes, uploaded: Sequence[str]) -> Standing:
        session = await self._connect()
        try:
            answer = await self._create(session, rkey, record)
        except Trouble as trouble:
            if not trouble.sent:
                await notes.write("sent", "")
            raise
        handle = f"{session.did}/{rkey}"
        if answer.status == 200 and word(answer.data, "uri") == f"at://{session.did}/{_POSTS}/{rkey}":
            await notes.write("post", handle)
            return _live(handle)
        if answer.status != 400:
            raise self._web.unreadable()
        standing = await self._where_it_stands(handle)  # the key may be taken by an earlier try of this send
        if standing.state != "not_there":
            return standing
        for name in ("sent", *uploaded):  # what was uploaded may be gone by now
            await notes.write(name, "")
        return Standing(state="refused", reason="Bluesky did not accept the post.", again="later")

    def _record_of(self, text: str) -> dict[str, object]:
        record: dict[str, object] = {"$type": _POSTS, "text": text, "createdAt": self._now()}
        facets = _facets(text)
        return {**record, "facets": facets} if facets else record

    async def _create(self, session: _Session, rkey: str, record: Mapping[str, object]) -> Answer:
        return await self._call(
            "POST",
            "com.atproto.repo.createRecord",
            json={"repo": session.did, "collection": _POSTS, "rkey": rkey, "record": record},
        )

    async def _video(self, post: Post, notes: Notes) -> object:
        """The processed video as the record names it, or the refusal that says why there is none."""
        kept = await notes.read()
        if kept.get("video"):
            return json.loads(kept["video"])
        job, blob = kept.get("job"), None
        if not job:
            answer = await self._upload(post)
            told = found(answer.data, "jobStatus") or answer.data
            job, blob = word(told, "jobId"), found(told, "blob")
            if job is None and blob is None:
                if answer.status < 400:
                    raise self._web.unreadable()
                return Standing(state="refused", reason="Bluesky did not take the video file.", again="later")
            if job:
                await notes.write("job", job)
        loop = asyncio.get_running_loop()
        until = loop.time() + self._patience_seconds
        while blob is None:
            answer = await self._web.ask(
                "GET", self._address(_VIDEOS, "app.bsky.video.getJobStatus"), params={"jobId": job or ""}
            )
            if busy := self._web.busy(answer):
                raise busy
            told = found(answer.data, "jobStatus")
            blob = found(told, "blob")
            if blob is not None:
                break
            state = word(told, "state")
            if answer.status != 200 or state is None:
                await notes.write("job", "")  # the service no longer knows it
                raise self._web.unreadable()
            if state == "JOB_STATE_FAILED":
                await notes.write("job", "")
                wrong_file = word(told, "failureCode") == "validation_failure"
                return Standing(
                    state="refused",
                    reason="Bluesky could not process the video.",
                    again="never" if wrong_file else "later",
                )
            if loop.time() >= until:
                raise Trouble("Bluesky is still working on the video.")
            await asyncio.sleep(self._pause_seconds)
        await notes.write("video", json.dumps(blob))
        return blob

    async def _upload(self, post: Post) -> Answer:
        session = await self._connect()
        allowed = await self._call(
            "GET",
            "com.atproto.server.getServiceAuth",
            params={
                "aud": f"did:web:{session.host}",
                "lxm": "com.atproto.repo.uploadBlob",
                "exp": str(int(self._clock().timestamp()) + _TOKEN_SECONDS),
            },
        )
        token = word(allowed.data, "token")
        if allowed.status != 200 or token is None:
            raise self._web.unreadable()
        try:
            content = await asyncio.to_thread(post.video.read_bytes)
        except OSError:
            raise unreadable("video") from None
        answer = await self._web.ask(
            "POST",
            self._address(_VIDEOS, "app.bsky.video.uploadVideo"),
            params={"did": session.did, "name": f"{post.video_sha256[:32]}.mp4"},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "video/mp4"},
            content=content,
        )
        if busy := self._web.busy(answer):
            raise busy
        if answer.status in (401, 403):
            raise Trouble("Bluesky's video service does not let this account upload.", "needs_setup")
        return answer

    async def _captions(self, path: Path) -> object:
        return await self._blob(path, "captions", "text/vtt")

    async def _blob(self, path: Path, what: str, media_type: str) -> object:
        """A small file as a record names it, once it is uploaded."""
        try:
            content = await asyncio.to_thread(path.read_bytes)
        except OSError:
            raise unreadable(what) from None
        answer = await self._call(
            "POST", "com.atproto.repo.uploadBlob", content=content, headers={"Content-Type": media_type}
        )
        blob = found(answer.data, "blob")
        if answer.status != 200 or blob is None:
            raise self._web.unreadable()
        return blob

    def _new_key(self) -> str:
        """A timestamp identifier, as posts have: the time in microseconds and ten random bits, in 13 letters."""
        return _tid(self._microseconds() << 10 | secrets.randbits(10))

    def _microseconds(self) -> int:
        return int(self._clock().timestamp() * 1_000_000)

    # --- Slides

    def shown_slides(self, slides: Slides) -> ShownWords:
        text = paragraphs(slides.text, _AI_LABEL if slides.made_with_ai else "")
        return ShownWords(parts=(text,), lengths=(graphemes(text),))

    async def slides_problems(self, slides: Slides) -> tuple[str, ...]:
        size = len(self.shown_slides(slides).parts[0].encode())
        too_long = f"The words beside the slides take {size:,} bytes; Bluesky allows {_TEXT_BYTES:,}."
        return (*([too_long] if size > _TEXT_BYTES else []), *slides_problem(slides))

    async def send_slides(self, slides: Slides, key: str, notes: Notes) -> Standing:
        names = [f"picture {number}" for number in range(1, len(slides.slides) + 1)]

        async def record() -> dict[str, object]:
            kept, images = await notes.read(), []
            for name, slide in zip(names, slides.slides, strict=True):
                blob = json.loads(kept[name]) if kept.get(name) else None
                if blob is None:
                    blob = await self._blob(slide.file, "picture", "image/jpeg")
                    await notes.write(name, json.dumps(blob))
                images.append({"image": blob, "alt": slide.says, "aspectRatio": SLIDE_SHAPE})
            text = self.shown_slides(slides).parts[0]
            embed = {"$type": "app.bsky.embed.images", "images": images}
            return {**self._record_of(text), "langs": [slides.language.replace("_", "-")], "embed": embed}

        return await self._send_one(slides, notes, record, uploaded=names)

    async def look_slides(
        self, slides: Slides, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        return await self._look(notes, handle)

    # --- Words

    def shown_words(self, words: Words) -> ShownWords:
        first, *rest = words.parts
        parts = (paragraphs(first, _AI_LABEL if words.made_with_ai else ""), *rest)
        return ShownWords(parts=parts, lengths=tuple(map(graphemes, parts)))

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        said = []
        for number, text in enumerate(self.shown_words(words).parts, 1):
            size = len(text.encode())
            if size > _TEXT_BYTES:
                which = "The post" if len(words.parts) == 1 else f"Part {number} of the thread"
                said.append(f"{which} takes {size:,} bytes; Bluesky allows {_TEXT_BYTES:,}.")
        return tuple(said)

    async def send_words(self, words: Words, key: str, notes: Notes) -> Standing:
        if words.who_can_see != "everyone":
            return Standing(state="refused", reason=_ONLY_PUBLIC, again="never")
        parts = self.shown_words(words).parts
        standing = await self._go_on(len(parts), notes)
        if standing is not None:
            return standing
        began = (await notes.read())["began"]
        langs = [words.language.replace("_", "-")]

        async def make(part_key: str, text: str, before: tuple[str, ...]) -> str | Standing:
            record = {**self._record_of(text), "langs": langs}
            if before:
                record["reply"] = {"root": _reference(before[0]), "parent": _reference(before[-1])}
            return await self._part(_key_for(began, part_key), record, notes)

        made = await put_there(parts, key, notes, "Bluesky", make=make, take_back=self._back(notes))
        return made if isinstance(made, Standing) else _live(_joined(made))

    def _back(self, notes: Notes) -> TakeBack:
        async def take_back(part: str) -> bool:
            await self._begin_anew(notes)
            return (await self.remove(part.split()[0])).state == "removed"

        return take_back

    async def take_back_words(self, words: Words, key: str, notes: Notes) -> Standing:
        count = len(words.parts)
        standing = await self._go_on(count, notes)
        if standing is not None and (standing.state == "live" or standing.reason == _OTHER_ACCOUNT):
            return standing
        return await take_all_back(count, notes, "Bluesky", take_back=self._back(notes))

    async def _go_on(self, count: int, notes: Notes) -> Standing | None:
        """Bring the notes in line with what is there, before a try. Gives where the words stand when none may follow.

        A part whose answer was lost is noted now. So the thread goes on after it, and it is taken back with the others.
        """
        noted, tried = await self._noted(count, notes)
        try:
            session = await self._connect()
            handles = [*noted, *tried]
            if handles and _named(handles[0])[0] != session.did:
                return Standing(state="unknown", reason=_OTHER_ACCOUNT)
            for handle in tried:
                record = await self._record(session, _named(handle)[1][0])
                if record is not None:
                    await notes.write(part_note(len(noted) + 1), self._part_id(handle, record))
                    noted = (*noted, handle)
            await not_there(notes)  # so a no that comes now takes back all of it
            _, keys = _named(_joined(noted))
            still = await self._still_there(session, keys)
        except PlaceBroken as broken:
            broken.may_have_sent = bool(noted or tried)
            raise
        if still and (still != keys or len(keys) == count):
            return _so_far(session.did, keys, still, count)
        if noted and not still:
            await self._begin_anew(notes)
            for number in range(len(noted), 0, -1):
                await notes.write(part_note(number), "")
        elif not (await notes.read()).get("began"):
            await self._begin_anew(notes)
        return None

    async def _begin_anew(self, notes: Notes) -> None:
        """From the next try on, parts get other keys: that of a record that was deleted is not used again."""
        await notes.write("began", str(self._microseconds()))

    async def _noted(self, count: int, notes: Notes) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """The handles of the parts that are noted, and of the one that was tried and never noted, if there is one."""
        noted = tuple(part.split()[0] for part in await there(notes, count))
        tried = (await notes.read()).get("tried")
        return noted, (tried,) if tried and tried not in noted and len(noted) < count else ()

    async def _part(self, rkey: str, record: Mapping[str, object], notes: Notes) -> str | Standing:
        """Make one part and give its handle and its version, which the next part needs to name it."""
        session = await self._connect()
        handle = f"{session.did}/{rkey}"
        await notes.write("tried", handle)  # from here on it can be there
        try:
            answer = await self._create(session, rkey, record)
        except Trouble as trouble:
            trouble.may_have_sent = trouble.sent
            raise
        if answer.status == 400:
            try:
                made = await self._record(session, rkey)  # the key may be taken by an earlier try
            except PlaceBroken as broken:
                broken.may_have_sent = True
                raise
            if made is None:
                return Standing(state="refused", reason="Bluesky did not accept the post.", again="never")
            return self._part_id(handle, made)
        if answer.status != 200 or word(answer.data, "uri") != _uri(handle):
            lost = self._web.unreadable()
            lost.may_have_sent = True
            raise lost
        return self._part_id(handle, answer.data)

    def _part_id(self, handle: str, record: object) -> str:
        cid = word(record, "cid")
        if cid is None:
            lost = self._web.unreadable()
            lost.may_have_sent = True
            raise lost
        return f"{handle} {cid}"

    async def look_words(
        self, words: Words, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        count = len(words.parts)
        if handle is None:
            noted, tried = await self._noted(count, notes)
            if not (noted or tried):
                return await self._never_sent()
            session = await self._connect()
            owner, keys = _named(_joined((*noted, *tried)))
            if owner != session.did:
                return Standing(state="unknown", reason=_OTHER_ACCOUNT)
            return _so_far(owner, keys, await self._still_there(session, keys), count)
        if len(_named(handle)[1]) < count:  # from an address, which names the first post alone
            standing = await self._where_it_stands(handle)
            if standing.state != "live" or standing.handle is None:
                return standing
            handle = await self._with_the_rest(standing.handle, self.shown_words(words).parts)
        return await self._where_it_stands(handle, count)

    async def _with_the_rest(self, handle: str, parts: tuple[str, ...]) -> str:
        """The handle with the parts that hang under the first post, up to the first that cannot be told for sure."""
        session, keys = await self._own_posts(handle)
        node = await self._thread(_uri(handle))
        if node is None:
            raise self._web.unreadable()
        found_keys = keys[:1]
        for text in parts[1:]:
            fitting = [
                (below, uri)
                for below in self._replies(node)
                if word(below, "post", "author", "did") == session.did
                and found(below, "post", "record", "text") == text
                and (uri := word(below, "post", "uri")) is not None
            ]
            if len(fitting) != 1:
                break
            node, uri = fitting[0]
            found_keys.append(uri.rpartition("/")[2])
        return "/".join((session.did, *found_keys))

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        return await self._look(notes, handle)

    async def _look(self, notes: Notes, handle: str | None) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            handle = handle or kept.get("post")
            if handle:
                return await self._where_it_stands(handle)
            if kept.get("rkey") and kept.get("sent"):
                return await self._where_it_stands(f"{(await self._connect()).did}/{kept['rkey']}")
            return await self._never_sent()

    async def _never_sent(self) -> Standing:
        """No key was ever sent. Still asked, because "not there" is only said when the service could answer."""
        answer = await self._call("GET", "com.atproto.server.getSession")
        if answer.status != 200:
            raise self._web.unreadable()
        return Standing(state="not_there")

    async def _where_it_stands(self, handle: str, count: int | None = None) -> Standing:
        """`count` is how many posts there should be, when the handle may name fewer."""
        owner, keys = _named(handle)
        session = await self._connect()
        if owner not in (session.did, session.handle):
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        still = await self._still_there(session, keys)
        if not still:
            return Standing(state="not_there")
        # The handle goes on naming every part, so that whichever is there is taken down with the others.
        there_now = _live("/".join((session.did, *keys)), at=still[0])
        if len(still) < (count or len(keys)):
            return there_now.model_copy(update={"reason": missing("Bluesky", len(still), count or len(keys))})
        return there_now

    async def _still_there(self, session: _Session, keys: list[str]) -> list[str]:
        return [rkey for rkey in keys if await self._record(session, rkey) is not None]

    async def _record(self, session: _Session, rkey: str) -> object | None:
        """What the store has under a key, or None when it says that there is nothing."""
        answer = await self._call(
            "GET", "com.atproto.repo.getRecord", params={"repo": session.did, "collection": _POSTS, "rkey": rkey}
        )
        if answer.status == 400 and word(answer.data, "error") == "RecordNotFound":
            return None
        if answer.status != 200 or found(answer.data, "value") is None:
            raise self._web.unreadable()
        return answer.data

    def handle_at(self, address: str) -> str | None:
        post = _ADDRESS.fullmatch(address)
        if post is None or not (_DID.fullmatch(post[1]) or post[1].lower() == self._handle):
            return None
        return f"{post[1].lower()}/{post[2]}"

    async def remove(self, handle: str) -> Standing:
        owner, keys = _named(handle)
        session = await self._connect()
        if owner not in (session.did, session.handle):
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        for rkey in reversed(keys):  # the last part first, so that none hangs under one that is gone
            answer = await self._call(
                "POST", "com.atproto.repo.deleteRecord", json={"repo": session.did, "collection": _POSTS, "rkey": rkey}
            )
            if answer.status != 200:
                raise self._web.unreadable()
        standing = await self._where_it_stands(handle)
        if standing.state == "not_there":
            return Standing(state="removed")
        return standing.model_copy(update={"reason": "Bluesky still has the post."})

    async def numbers(self, handle: str) -> Numbers:
        """Of a thread, the numbers of its first post."""
        # Public reading, so no key goes with it.
        answer = await self._web.ask(
            "GET", self._address(_PUBLIC, "app.bsky.feed.getPosts"), params={"uris": _uri(handle)}
        )
        if busy := self._web.busy(answer):
            raise busy
        if answer.status != 200:
            raise self._web.unreadable()
        told: Any = next(iter(entries(found(answer.data, "posts"))), None)
        comments = whole(told, "replyCount")
        if comments and len(_named(handle)[1]) > 1:
            comments -= 1  # the second part, which is a reply to the first
        return Numbers(
            read_at=self._clock(),
            likes=whole(told, "likeCount"),
            comments=comments,
            shares=whole(told, "repostCount"),
        )

    # --- Talking

    async def comments(self, handle: str) -> tuple[Comment, ...]:
        """The newest comments under a post, those under comments included, oldest first."""
        session, keys = await self._own_posts(handle)
        own = {_uri(f"{session.did}/{rkey}"): rkey for rkey in keys}
        seen: set[str] = set()
        written: list[tuple[datetime, Comment]] = []
        for uri, rkey in own.items():
            if uri in seen:
                continue
            # The first post's thread holds the other parts, unless one between them was deleted.
            thread = await self._thread(uri)
            if thread is None:
                if rkey == keys[0] or await self._record(session, rkey) is not None:
                    raise self._web.unreadable()
                continue
            waiting = [(node, 1) for node in self._replies(thread)]
            while waiting:
                node, depth = waiting.pop()
                if found(node, "notFound") is True or found(node, "blocked") is True:
                    continue
                at = word(node, "post", "uri")
                if at in own:
                    seen.add(at)
                else:
                    written.append(self._comment(found(node, "post"), own, session))
                if depth >= _DEPTH and whole(node, "post", "replyCount"):
                    raise self._web.unreadable()  # cut here, so the list would not be whole
                waiting += [(below, depth + 1) for below in self._replies(node)]
        written.sort(key=lambda each: each[0])
        return tuple(comment for _, comment in written[-_MOST_COMMENTS:])

    async def _thread(self, uri: str) -> object | None:
        """A post with all that hangs under it, or None when Bluesky knows no such post."""
        answer = await self._call(
            "GET",
            "app.bsky.feed.getPostThread",
            params={"uri": uri, "depth": str(_DEPTH), "parentHeight": "0"},
        )
        if answer.status == 400 and word(answer.data, "error") == "NotFound":
            return None
        thread: object = found(answer.data, "thread")
        if answer.status != 200 or word(thread, "post", "uri") != uri:
            raise self._web.unreadable()
        return thread

    def _replies(self, node: object) -> list[object]:
        replies = found(node, "replies")
        if replies is not None and not isinstance(replies, list):
            raise self._web.unreadable()
        return entries(replies)

    def _comment(self, post: object, own: Container[str], session: _Session) -> tuple[datetime, Comment]:
        """One comment, with when Bluesky took it in. `own` is where the post itself is, with all its parts."""
        uri, author = word(post, "uri"), word(post, "author", "did")
        text, parent = found(post, "record", "text"), word(post, "record", "reply", "parent", "uri")
        seen = _time(word(post, "indexedAt"))
        if uri is None or author is None or parent is None or seen is None or not isinstance(text, str):
            raise self._web.unreadable()
        name = word(post, "author", "handle")
        return seen, Comment(
            comment_id=uri,
            answers=None if parent in own else parent,
            author=f"@{name}"[:300] if name else author[:300],
            text=text[:10_000],
            is_ours=author == session.did,
            written_at=_time(word(post, "record", "createdAt")),
            address=f"https://bsky.app/profile/{author}/post/{uri.rpartition('/')[2]}",
        )

    async def reply(self, handle: str, comment_id: str, text: str) -> str:
        """Answer one comment, once. A lost answer says so with `may_have_sent`; nothing is tried again here."""
        if not text.strip():
            raise PlaceBroken("A reply needs words.")
        if may_name_someone(text):
            raise PlaceBroken("Leave out the @ name: Bluesky could tell people beyond the one answered.")
        if graphemes(text) > _TEXT_GRAPHEMES or len(text.encode()) > _TEXT_BYTES:
            raise PlaceBroken(f"The reply is too long; Bluesky allows {_TEXT_GRAPHEMES} characters.")
        session, keys = await self._own_posts(handle)
        uri = _uri(f"{session.did}/{keys[0]}")  # the root of every comment, also of one under a later part
        answer = await self._call("GET", "app.bsky.feed.getPosts", params={"uris": comment_id})
        posts = found(answer.data, "posts")
        if answer.status != 200 or not isinstance(posts, list):
            raise self._web.unreadable()
        comment: object = next(iter(posts), None)
        cid, root = word(comment, "cid"), found(comment, "record", "reply", "root")
        if word(comment, "uri") != comment_id or cid is None or word(root, "uri") != uri or not word(root, "cid"):
            raise PlaceBroken("Bluesky has no such comment under this post any more.")
        answers = {"root": {"uri": uri, "cid": word(root, "cid")}, "parent": {"uri": comment_id, "cid": cid}}
        rkey = self._new_key()
        try:
            answer = await self._create(session, rkey, {**self._record_of(text), "reply": answers})
        except Trouble as trouble:
            trouble.may_have_sent = trouble.sent
            raise
        said = f"at://{session.did}/{_POSTS}/{rkey}"
        if answer.status == 400:
            raise PlaceBroken("Bluesky did not accept the reply.")
        if answer.status != 200 or word(answer.data, "uri") != said:
            lost = self._web.unreadable()
            lost.may_have_sent = True
            raise lost
        return said

    async def _own_posts(self, handle: str) -> tuple[_Session, list[str]]:
        owner, keys = _named(handle)
        session = await self._connect()
        if owner not in (session.did, session.handle):
            raise PlaceBroken(_OTHER_ACCOUNT)
        return session, keys

    # --- Asking

    def _now(self) -> str:
        return self._clock().astimezone(UTC).isoformat().replace("+00:00", "Z")

    def _address(self, host: str, method: str) -> str:
        return self._web.address(host, f"/xrpc/{method}")

    async def _connect(self) -> _Session:
        if self._session is None:
            self._session = await self._sign_in()
        return self._session

    async def _sign_in(self) -> _Session:
        if not self._handle or not self._password:
            raise Trouble("Bluesky is not connected yet. Give the handle and an app password.", "needs_setup")
        if not _HANDLE.fullmatch(self._handle):
            raise Trouble("The Bluesky handle has to look like name.bsky.social.", "needs_setup")
        resolve = self._address(_SIGN_IN, "com.atproto.identity.resolveHandle")
        answer = await self._open("GET", resolve, params={"handle": self._handle})
        did = word(answer.data, "did")
        if answer.status == 400:
            raise Trouble("Bluesky knows no account with this handle. Check the handle.", "needs_setup")
        if answer.status != 200 or did is None:
            raise self._web.unreadable()
        # Where the account is hosted is asked before the password is sent anywhere.
        if not _DID.fullmatch(did):
            raise Trouble(_ELSEWHERE, "needs_setup")
        host = await self._host_of(did)
        answer = await self._open(
            "POST",
            self._address(_SIGN_IN, "com.atproto.server.createSession"),
            json={"identifier": did, "password": self._password},
        )
        if answer.status in (400, 401, 403):
            raise Trouble("Bluesky did not accept the app password. Make a new one and give that.", "needs_setup")
        token, handle = word(answer.data, "accessJwt"), word(answer.data, "handle")
        if answer.status != 200 or token is None or handle is None or word(answer.data, "did") != did:
            raise self._web.unreadable()
        if found(answer.data, "active") is False:
            raise Trouble("This Bluesky account is not active.", "needs_setup")
        if found(answer.data, "emailConfirmed") is False:
            raise Trouble("Confirm the email address of the Bluesky account; video needs that.", "needs_setup")
        return _Session(token, did, handle.lower(), host)

    async def _host_of(self, did: str) -> str:
        answer = await self._open("GET", self._web.address(_IDENTITIES, f"/{did}"))
        if answer.status != 200:
            raise self._web.unreadable()
        for service in entries(found(answer.data, "service")):
            if (word(service, "id") or "").endswith("#atproto_pds"):
                address = word(service, "serviceEndpoint") or ""
                host = address.removeprefix("https://").rstrip("/")
                if address.startswith("https://") and _OWN_HOSTS.fullmatch(host):
                    return host
                raise Trouble(_ELSEWHERE, "needs_setup")
        raise self._web.unreadable()

    async def _open(
        self, method: str, address: str, *, params: Mapping[str, str] | None = None, json: object | None = None
    ) -> Answer:
        answer = await self._web.ask(method, address, params=params, json=json)
        if busy := self._web.busy(answer):
            raise busy
        return answer

    async def _call(
        self,
        method: str,
        name: str,
        *,
        params: Mapping[str, str] | None = None,
        json: object | None = None,
        content: bytes | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Answer:
        """Ask as the account. A session that ran out is made again once; such a request was not acted on."""
        for again in (False, True):
            session = await self._connect()
            answer = await self._web.ask(
                method,
                self._address(_SIGN_IN, name),
                params=params,
                headers={**(headers or {}), "Authorization": f"Bearer {session.token}"},
                json=json,
                content=content,
            )
            if busy := self._web.busy(answer):
                raise busy
            over = answer.status == 401 or word(answer.data, "error") in ("ExpiredToken", "InvalidToken")
            if not over:
                break
            self._session = None
            if again:
                raise Trouble("Bluesky no longer accepts the connection to this account.", "needs_setup")
        if answer.status == 403:
            raise Trouble("Bluesky does not let the connected account do this.", "needs_setup")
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


def _time(written: str | None) -> datetime | None:
    try:
        when = datetime.fromisoformat(written or "")
    except ValueError:
        return None
    return when if when.tzinfo else None


def _tid(number: int) -> str:
    return "".join(_TID_LETTERS[number >> shift & 31] for shift in range(60, -1, -5))


def _key_for(began: str, part_key: str) -> str:
    """The record key of a part, the same in every try. It names a time, as such keys do: one in the minute before the
    words were first sent."""
    mixed = int.from_bytes(hashlib.sha256(part_key.encode()).digest()[:8]) % _MIXED
    return _tid((int(began) << 10) - mixed)


def _named(handle: str) -> tuple[str, list[str]]:
    """Whose posts a handle names, and their record keys, the first post's first."""
    owner, *keys = handle.split("/")
    return owner, keys


def _joined(parts: Sequence[str]) -> str:
    """One handle for the parts of a thread, each given by its own handle, with its version or without."""
    handles = [part.split()[0] for part in parts]
    return "/".join([*handles[:1], *(handle.rpartition("/")[2] for handle in handles[1:])])


def _uri(handle: str) -> str:
    """Where the network has the post that a handle names, or the first of several."""
    owner, keys = _named(handle)
    return f"at://{owner}/{_POSTS}/{keys[0]}"


def _reference(part: str) -> dict[str, str]:
    handle, cid = part.split()
    return {"uri": _uri(handle), "cid": cid}


def _page(owner: str, rkey: str) -> str:
    return f"https://bsky.app/profile/{owner}/post/{rkey}"


def _live(handle: str, *, at: str | None = None) -> Standing:
    owner, keys = _named(handle)
    return Standing(state="live", handle=handle, address=_page(owner, at or keys[0]), who_can_see="everyone")


def _so_far(owner: str, keys: list[str], still: list[str], count: int) -> Standing:
    """Where a thread stands whose sending may not be done: there should be `count` posts, and `still` are there."""
    if not still:
        return Standing(state="not_there")
    if len(still) == count:
        return _live("/".join((owner, *still)))
    address = _page(owner, still[0])
    if still == keys[: len(still)]:
        return partly("Bluesky", len(still), count, address=address)
    return Standing(state="unknown", reason=missing("Bluesky", len(still), count), could_be=(address,))


def _text(post: Post) -> str:
    tags = dict.fromkeys(tag for tag in map(hashtag, post.tags) if tag is not None)
    label = _AI_LABEL if post.made_with_ai else ""
    return paragraphs(post.title, post.text, " ".join(tags), label, post.credits)


def _facets(text: str) -> list[dict[str, object]]:
    """Links and hashtags, by where their UTF-8 bytes lie. A name with @ is left as plain words, so nobody is told."""
    marked = []
    for match in _LINK.finditer(text):
        link = _trimmed(match[0])
        marked.append((match.start(), link, {"$type": "app.bsky.richtext.facet#link", "uri": link}))
    for match in _HASHTAG.finditer(text):
        tag = _trimmed(match[1])
        if any(char.isalpha() for char in tag) and graphemes(tag) <= _TAG_GRAPHEMES:
            marked.append((match.start(), f"#{tag}", {"$type": "app.bsky.richtext.facet#tag", "tag": tag}))
    facets: list[dict[str, object]] = []
    for start, words, feature in sorted(marked, key=lambda each: each[0]):
        first = len(text[:start].encode())
        index = {"byteStart": first, "byteEnd": first + len(words.encode())}
        facets.append({"index": index, "features": [feature]})
    return facets


def _trimmed(words: str) -> str:
    """Without the punctuation of the sentence around it."""
    while words and (words[-1] in ".,;:!?'\"" or (words[-1] == ")" and words.count("(") < words.count(")"))):
        words = words[:-1]
    return words
