"""Bluesky, by the AT Protocol.

A post is a record in the account's own store, under a key that the sender of it may choose. The key is chosen and
written down before the post is made, so one send makes one post, and that post can always be looked up: the store
says whether it has a record under the key. The video is processed by a service of its own first.

Only accounts that Bluesky itself hosts are served. Their requests all go to bsky.social, so the app password never
travels to a server that is learnt while running. The facts are from bsky.network/docs and from the lexicons in
github.com/bluesky-social.
"""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from collections.abc import AsyncIterator, Callable, Mapping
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
    Standing,
    Usable,
)
from salience.posting.places.files import captions_problem, unreadable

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
_TEXT_GRAPHEMES = 300  # the post lexicon
_TEXT_BYTES = 3_000  # the post lexicon
_TAG_GRAPHEMES = 64  # the post lexicon
_CAPTION_BYTES = 20_000  # the video lexicon
_TOKEN_SECONDS = 1_800  # for the video service, as its tutorial advises
_SAME_KEY_SECONDS = 86_400  # The key stays for as long as the notes do. A day is time enough.
_DEPTH = 1_000  # the most that the getPostThread lexicon allows
_MOST_COMMENTS = 200

_HANDLE = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")
_DID = re.compile(r"did:plc:[a-z2-7]{24}")
_OWN_HOSTS = re.compile(r"bsky\.social|(?:[a-z0-9-]+\.){1,2}host\.bsky\.network")
_TID_LETTERS = "234567abcdefghijklmnopqrstuvwxyz"
_LINK = re.compile(r"https?://[^\s<>\"]+")
_HASHTAG = re.compile(r"(?<!\S)#([^\s#]+)")
_ADDRESS = re.compile(r"https://bsky\.app/profile/([^/?#]+)/post/([2-7a-z]{13})/?(?:[?#].*)?")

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
        if post.who_can_see != "everyone":
            return Standing(state="refused", reason="Every post on Bluesky can be seen by everyone.", again="never")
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
            video = await self._video(post, notes)
            if isinstance(video, Standing):
                return video
            captions = None if post.captions is None else await self._captions(post.captions)
            if not rkey:
                rkey = self._new_key()
                await notes.write("rkey", rkey)
            await notes.may_post()
            await notes.write("sent", self._clock().isoformat())  # from here on there can be a post
            return await self._post(post, rkey, video, captions, notes)

    async def _post(self, post: Post, rkey: str, video: object, captions: object | None, notes: Notes) -> Standing:
        session = await self._connect()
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
        text = _text(post)
        record: dict[str, object] = {
            "$type": _POSTS,
            "text": text,
            "createdAt": self._now(),
            "langs": [language],
            "embed": embed,
        }
        facets = _facets(text)
        if facets:
            record["facets"] = facets
        try:
            answer = await self._call(
                "POST",
                "com.atproto.repo.createRecord",
                json={"repo": session.did, "collection": _POSTS, "rkey": rkey, "record": record},
            )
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
        for name in ("sent", "video", "job"):  # what was uploaded may be gone by now
            await notes.write(name, "")
        return Standing(state="refused", reason="Bluesky did not accept the post.", again="later")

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
        try:
            content = path.read_bytes()
        except OSError:
            raise unreadable("captions") from None
        answer = await self._call(
            "POST", "com.atproto.repo.uploadBlob", content=content, headers={"Content-Type": "text/vtt"}
        )
        blob = found(answer.data, "blob")
        if answer.status != 200 or blob is None:
            raise self._web.unreadable()
        return blob

    def _new_key(self) -> str:
        """A timestamp identifier, as posts have: the time in microseconds and ten random bits, in 13 letters."""
        number = int(self._clock().timestamp() * 1_000_000) << 10 | secrets.randbits(10)
        return "".join(_TID_LETTERS[number >> shift & 31] for shift in range(60, -1, -5))

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            handle = handle or kept.get("post")
            if handle:
                return await self._where_it_stands(handle)
            if kept.get("rkey") and kept.get("sent"):
                return await self._where_it_stands(f"{(await self._connect()).did}/{kept['rkey']}")
            # No key was ever sent. Still asked, because "not there" is only said when the service could answer.
            answer = await self._call("GET", "com.atproto.server.getSession")
            if answer.status != 200:
                raise self._web.unreadable()
            return Standing(state="not_there")

    async def _where_it_stands(self, handle: str) -> Standing:
        owner, _, rkey = handle.rpartition("/")
        session = await self._connect()
        if owner not in (session.did, session.handle):
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        answer = await self._call(
            "GET", "com.atproto.repo.getRecord", params={"repo": session.did, "collection": _POSTS, "rkey": rkey}
        )
        if answer.status == 400 and word(answer.data, "error") == "RecordNotFound":
            return Standing(state="not_there")
        if answer.status != 200 or found(answer.data, "value") is None:
            raise self._web.unreadable()
        return _live(f"{session.did}/{rkey}")

    def handle_at(self, address: str) -> str | None:
        post = _ADDRESS.fullmatch(address)
        if post is None or not (_DID.fullmatch(post[1]) or post[1].lower() == self._handle):
            return None
        return f"{post[1].lower()}/{post[2]}"

    async def remove(self, handle: str) -> Standing:
        owner, _, rkey = handle.rpartition("/")
        session = await self._connect()
        if owner not in (session.did, session.handle):
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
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
        owner, _, rkey = handle.rpartition("/")
        uri = f"at://{owner}/{_POSTS}/{rkey}"
        # Public reading, so no key goes with it.
        answer = await self._web.ask("GET", self._address(_PUBLIC, "app.bsky.feed.getPosts"), params={"uris": uri})
        if busy := self._web.busy(answer):
            raise busy
        if answer.status != 200:
            raise self._web.unreadable()
        told: Any = next(iter(entries(found(answer.data, "posts"))), None)
        return Numbers(
            read_at=self._clock(),
            likes=whole(told, "likeCount"),
            comments=whole(told, "replyCount"),
            shares=whole(told, "repostCount"),
        )

    # --- Talking

    async def comments(self, handle: str) -> tuple[Comment, ...]:
        """The newest comments under a post, those under comments included, oldest first."""
        session, uri = await self._own_post(handle)
        answer = await self._call(
            "GET",
            "app.bsky.feed.getPostThread",
            params={"uri": uri, "depth": str(_DEPTH), "parentHeight": "0"},
        )
        thread = found(answer.data, "thread")
        if answer.status != 200 or word(thread, "post", "uri") != uri:
            raise self._web.unreadable()
        written: list[tuple[datetime, Comment]] = []
        waiting = [(node, 1) for node in self._replies(thread)]
        while waiting:
            node, depth = waiting.pop()
            if found(node, "notFound") is True or found(node, "blocked") is True:
                continue
            written.append(self._comment(found(node, "post"), uri, session))
            if depth >= _DEPTH and whole(node, "post", "replyCount"):
                raise self._web.unreadable()  # cut here, so the list would not be whole
            waiting += [(below, depth + 1) for below in self._replies(node)]
        written.sort(key=lambda each: each[0])
        return tuple(comment for _, comment in written[-_MOST_COMMENTS:])

    def _replies(self, node: object) -> list[object]:
        replies = found(node, "replies")
        if replies is not None and not isinstance(replies, list):
            raise self._web.unreadable()
        return entries(replies)

    def _comment(self, post: object, root: str, session: _Session) -> tuple[datetime, Comment]:
        """One comment, with when Bluesky took it in."""
        uri, author = word(post, "uri"), word(post, "author", "did")
        text, parent = found(post, "record", "text"), word(post, "record", "reply", "parent", "uri")
        seen = _time(word(post, "indexedAt"))
        if uri is None or author is None or parent is None or seen is None or not isinstance(text, str):
            raise self._web.unreadable()
        name = word(post, "author", "handle")
        return seen, Comment(
            comment_id=uri,
            answers=None if parent == root else parent,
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
        session, uri = await self._own_post(handle)
        answer = await self._call("GET", "app.bsky.feed.getPosts", params={"uris": comment_id})
        posts = found(answer.data, "posts")
        if answer.status != 200 or not isinstance(posts, list):
            raise self._web.unreadable()
        comment: object = next(iter(posts), None)
        cid, root = word(comment, "cid"), found(comment, "record", "reply", "root")
        if word(comment, "uri") != comment_id or cid is None or word(root, "uri") != uri or not word(root, "cid"):
            raise PlaceBroken("Bluesky has no such comment under this post any more.")
        record: dict[str, object] = {
            "$type": _POSTS,
            "text": text,
            "createdAt": self._now(),
            "reply": {
                "root": {"uri": uri, "cid": word(root, "cid")},
                "parent": {"uri": comment_id, "cid": cid},
            },
        }
        facets = _facets(text)
        if facets:
            record["facets"] = facets
        rkey = self._new_key()
        try:
            answer = await self._call(
                "POST",
                "com.atproto.repo.createRecord",
                json={"repo": session.did, "collection": _POSTS, "rkey": rkey, "record": record},
            )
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

    async def _own_post(self, handle: str) -> tuple[_Session, str]:
        owner, _, rkey = handle.rpartition("/")
        session = await self._connect()
        if owner not in (session.did, session.handle):
            raise PlaceBroken(_OTHER_ACCOUNT)
        return session, f"at://{session.did}/{_POSTS}/{rkey}"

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


def _live(handle: str) -> Standing:
    owner, _, rkey = handle.rpartition("/")
    address = f"https://bsky.app/profile/{owner}/post/{rkey}"
    return Standing(state="live", handle=handle, address=address, who_can_see="everyone")


def _text(post: Post) -> str:
    tags = dict.fromkeys(tag for tag in map(hashtag, post.tags) if tag is not None)
    # Bluesky has no label for this, so the text says it.
    label = "Made with AI." if post.made_with_ai else ""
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
