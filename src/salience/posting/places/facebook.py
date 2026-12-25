"""Facebook: videos of a Page, by the chunked upload of the Page's videos.

Page videos and not Reels: Page videos take every shape, and the Reels calls only 9:16 and 3 to 90 seconds. An upload
is started, which already gives the video's number; the parts are sent; and the last call publishes it. After a lost
answer the number tells what became of it, and the last call is never made twice.
https://developers.facebook.com/docs/graph-api/reference/page/videos/
"""

from __future__ import annotations

import io
import re
from collections.abc import Callable, Mapping
from contextlib import suppress
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

from salience.posting.contracts import (
    Comment,
    Limit,
    NotAllowedNow,
    Notes,
    Numbers,
    PlaceBroken,
    PlaceCard,
    Post,
    Shown,
    Standing,
    Usable,
)
from salience.posting.places.files import unreadable
from salience.posting.places.mastodon_text import hashtag
from salience.posting.places.meta import GRAPH, VERSION, Graph, NoRight, error_code, honest, may_tag
from salience.posting.places.meta_talk import REPLY_CHARACTERS, facebook_comments, refuse_words, say
from salience.posting.places.outside import Answer, Trouble, entries, found, paragraphs, read_part, secret, whole, word

_NAME = "Facebook"
_VIDEOS = "graph-video.facebook.com"
_SECRETS = ("FACEBOOK_PAGE", "FACEBOOK_PAGE_TOKEN")
_READ_ON = date(2026, 12, 25)
_REELS = "https://developers.facebook.com/docs/video-api/guides/reels-publishing"
_SHAPES = "https://developers.facebook.com/documentation/video-api/reference"
_COMMENTS = "https://developers.facebook.com/docs/graph-api/reference/object/comments"

_OTHER_PAGE = "The video is on another Facebook Page than the one connected now."
_LOST = "The last answer from Facebook was lost, and it does not show the video as published."
# Codes that say clearly that the call did nothing: a bad parameter, a file too small, a file it cannot use.
_NO = frozenset({100, 352, 382, 6000})
_UNREAD = "Facebook does not show this video, and may still have it."
_PAGES = 20  # of 100 videos each; a longer list is not read to its end, and then nothing is called gone


class Facebook:
    """`test_url` is a stand-in on this machine."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._page = secret(settings, "FACEBOOK_PAGE")
        self._token = secret(settings, "FACEBOOK_PAGE_TOKEN")
        self._graph = Graph(_NAME, self._token, self.card.hosts, test_url=test_url)
        self._clock = clock

    @property
    def card(self) -> PlaceCard:
        def limit(name: str, value: int | tuple[str, ...], source: str) -> Limit:
            return Limit.model_validate({"name": name, "value": value, "source_url": source, "checked_on": _READ_ON})

        return PlaceCard(
            place_id="facebook",
            version=VERSION,
            name=_NAME,
            # No official page gives a size or a length for this call, so there is none here.
            limits=(
                limit("aspects", ("16:9", "9:16"), _SHAPES),
                limit("who_can_see", ("everyone",), _REELS),
                limit("reply_characters", REPLY_CHARACTERS, _COMMENTS),  # that page gives no number
            ),
            same_key_seconds=0,
            can_take_down=True,
            gives_numbers=True,
            judged_by="views",
            has_ai_label=False,  # documented for Reels only, not for this call
            takes_replies=True,
            price_micros=0,
            secrets=_SECRETS,
            hosts=(GRAPH, _VIDEOS),
        )

    async def aclose(self) -> None:
        await self._graph.web.aclose()

    async def check(self) -> Usable:
        try:
            return Usable(account=await self._account())
        except Trouble as trouble:
            return trouble.usable()

    def shown(self, post: Post) -> Shown:
        text = _text(post)
        return Shown(title=post.title, text=text, title_length=len(post.title), text_length=len(text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        if may_tag(post.title) or may_tag(_text(post)):
            return ("The title or the text may tag somebody with @, and Facebook would tell them.",)
        return ()

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        if post.who_can_see != "everyone":
            return _refused("A video of a Facebook Page is public.")
        async with honest(notes, "sent", "post"):
            kept = await notes.read()
            if kept.get("post") or kept.get("sent"):
                handle = kept.get("post") or f"{self._page}/{kept.get('video')}"
                return await self._where(handle, bool(kept.get("post")))
            await self._account()
            session = await self._upload(post, notes)
            if isinstance(session, Standing):
                return session
            try:
                await notes.may_post()
            except NotAllowedNow:
                with suppress(PlaceBroken):
                    await self._phase({"upload_phase": "cancel", "upload_session_id": session})
                raise
            await notes.write("sent", self._clock().isoformat())  # from here on there can be a post
            return await self._finish(post, session, notes)

    async def _upload(self, post: Post, notes: Notes) -> str | Standing:
        """Send the whole file; gives the number of the upload. Nothing is posted by this."""
        try:
            size = post.video.stat().st_size
        except OSError:
            raise unreadable("video") from None
        answer = await self._phase({"upload_phase": "start", "file_size": str(size)})
        if error_code(answer) in _NO:
            return _refused("Facebook did not accept the video file.")
        data = self._graph.data(answer)
        session, video = word(data, "upload_session_id"), word(data, "video_id")
        start, end = whole(data, "start_offset"), whole(data, "end_offset")
        if session is None or video is None or not video.isdigit():
            raise self._graph.web.unreadable()
        await notes.write("video", video)
        while start is not None and end is not None and start < end <= size:
            try:
                part = read_part(post.video, start, end - start)
            except OSError:
                raise unreadable("video") from None
            answer = await self._phase(
                {"upload_phase": "transfer", "upload_session_id": session, "start_offset": str(start)},
                part,
            )
            if error_code(answer) in _NO:
                return _refused("Facebook did not accept the video file.")
            data = self._graph.data(answer)
            after, end = whole(data, "start_offset"), whole(data, "end_offset")
            if after is None or after <= start:
                raise self._graph.web.unreadable()
            start = after
        if start != size:
            raise self._graph.web.unreadable()
        return session

    async def _finish(self, post: Post, session: str, notes: Notes) -> Standing:
        form = {"upload_phase": "finish", "upload_session_id": session, "title": post.title, "description": _text(post)}
        try:
            answer = await self._phase(form)
        except Trouble as trouble:
            if not trouble.sent:
                await notes.write("sent", "")
            raise
        if error_code(answer) in _NO:
            await notes.write("sent", "")
            return _refused("Facebook did not accept the video.")
        if self._graph.data(answer).get("success") is not True:
            raise self._graph.web.unreadable()
        handle = f"{self._page}/{(await notes.read())['video']}"
        await notes.write("post", handle)
        try:
            standing = await self._where(handle, True)
        except PlaceBroken:
            standing = Standing(state="unknown")
        if standing.state in ("live", "delivered", "refused"):
            return standing
        return Standing(state="delivered", handle=handle, address=_watch(handle), who_can_see="everyone")

    async def _phase(self, form: dict[str, str], part: bytes | None = None) -> Answer:
        files = None if part is None else {
            "video_file_chunk": ("video.mp4", io.BytesIO(part), "application/octet-stream")
        }
        return await self._graph.ask(
            "POST", f"/{self._page}/videos", host=_VIDEOS, form=dict(form), files=files
        )

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        async with honest(notes, "sent", "post"):
            kept = await notes.read()
            handle = handle if handle is not None else kept.get("post") or None
            if handle is not None:
                return await self._where(handle, True)
            if kept.get("sent"):
                return await self._where(f"{self._page}/{kept.get('video')}", False)
            await self._account()
            return Standing(state="not_there")  # Nothing was published, as that is noted first.

    async def _where(self, handle: str, finished: bool) -> Standing:
        """Where a video stands. `finished`: the last call is known to have worked, or the owner named the video."""
        await self._account()
        page, _, video = handle.partition("/")
        if page != self._page:
            return Standing(state="unknown", reason=_OTHER_PAGE)
        data = await self._video(video, "id,published,status,permalink_url,from")
        if data is None:
            # Without the last call known to have worked, a video that cannot be read proves nothing.
            if not finished:
                return Standing(state="unknown", reason=_LOST)
            # The same error says that a right is missing, so only the Page's whole list can tell that it is gone.
            if await self._is_listed(video) is False:
                return Standing(state="not_there")
            return Standing(state="unknown", reason=_UNREAD)
        owner = word(data, "from", "id")
        if owner is not None and owner != self._page:
            return Standing(state="unknown", reason=_OTHER_PAGE)
        state = word(data, "status", "video_status")
        published = word(data, "status", "publishing_phase", "publish_status") == "published"
        published = published or (data.get("published") is True and state == "ready")
        address = word(data, "permalink_url")
        address = f"https://www.facebook.com{address}" if address and address.startswith("/") else address
        address = address or _watch(handle)
        if state == "error" and finished:
            return _refused("Facebook could not process the video.")
        if not finished and not published:
            return Standing(state="unknown", could_be=(address,), reason=_LOST)
        live = state == "ready" and data.get("published") is True
        return Standing(
            state="live" if live else "delivered", handle=handle, address=address, who_can_see="everyone"
        )

    async def _is_listed(self, video: str) -> bool | None:
        """Whether the Page's list of its videos has this one; None when the list is too long to be read to its end."""
        cursor: str | None = None
        for _ in range(_PAGES):
            after = {} if cursor is None else {"after": cursor}
            items, cursor = await self._graph.page(
                f"/{self._page}/videos", type="uploaded", fields="id", limit="100", **after
            )
            if any(word(item, "id") == video for item in items):
                return True
            if cursor is None:
                return False
        return None

    async def _video(self, video: str, fields: str) -> dict[str, Any] | None:
        """A video as Facebook describes it, or None when this Page sees none."""
        answer = await self._graph.ask("GET", f"/{video}", params={"fields": fields})
        return None if error_code(answer) == 100 else self._graph.data(answer)

    def handle_at(self, address: str) -> str | None:
        try:
            url = urlsplit(address)
        except ValueError:
            return None
        if url.scheme != "https" or url.netloc not in ("facebook.com", "www.facebook.com"):
            return None
        post = re.fullmatch(r"/(?:reel|[\w.]+/videos(?:/[^/]+)?)/(\d+)/?", url.path, re.ASCII)
        number = post[1] if post else None
        if url.path in ("/watch", "/watch/"):
            number = next(iter(parse_qs(url.query).get("v", [])), None)
        return f"{self._page}/{number}" if number and number.isdigit() else None

    async def remove(self, handle: str) -> Standing:
        page, _, video = handle.partition("/")
        await self._account()
        if page != self._page:
            return Standing(state="unknown", reason=_OTHER_PAGE)
        answer = await self._graph.ask("DELETE", f"/{video}")
        if error_code(answer) != 100:
            self._graph.data(answer)
        standing = await self._where(handle, True)
        if standing.state == "not_there":
            return Standing(state="removed")
        if standing.state == "unknown":
            return standing
        return standing.model_copy(update={"reason": "Facebook still has the video."})

    async def numbers(self, handle: str) -> Numbers:
        video = handle.partition("/")[2]
        data = await self._video(video, "likes.summary(true).limit(0),comments.summary(true).limit(0)")
        views = None
        try:  # needs the right read_insights, which posting does not
            answer = await self._graph.ask("GET", f"/{video}/video_insights", params={"metric": "total_video_views"})
        except Trouble as trouble:
            if trouble.cause != "needs_setup":
                raise
        else:
            metric = next(iter(entries(found(answer.data, "data"))), None)
            views = whole(next(iter(entries(found(metric, "values"))), None), "value")
        return Numbers(
            read_at=self._clock(),
            views=views,
            likes=whole(data, "likes", "summary", "total_count"),
            comments=whole(data, "comments", "summary", "total_count"),
        )

    async def there_since(self, handle: str) -> datetime | None:
        data = await self._video(handle.partition("/")[2], "created_time")
        try:
            return datetime.fromisoformat(word(data, "created_time") or "")
        except ValueError:
            return None

    # --- Comments

    async def comments(self, handle: str) -> tuple[Comment, ...]:
        video = await self._own_video(handle)
        try:
            return await facebook_comments(self._graph, video, self._page)
        except NoRight:
            raise _no_comment_right() from None

    async def reply(self, handle: str, comment_id: str, text: str) -> str:
        refuse_words(_NAME, text)
        if not re.fullmatch(r"\d+(_\d+)?", comment_id, re.ASCII):
            raise PlaceBroken("This is not a comment on Facebook.")
        await self._own_video(handle)
        try:
            return await say(self._graph, _NAME, f"/{comment_id}/comments", text)
        except NoRight:
            raise _no_comment_right() from None

    async def _own_video(self, handle: str) -> str:
        await self._account()
        page, _, video = handle.partition("/")
        if page != self._page:
            raise PlaceBroken(_OTHER_PAGE)
        return video

    # --- Asking

    async def _account(self) -> str:
        """The Page by its number, which stays when its name changes."""
        if not self._page or not self._token:
            raise Trouble(
                "Facebook is not connected yet. Put the Page's number and its Page access token in the settings.",
                "needs_setup",
            )
        if not re.fullmatch(r"\d+", self._page, re.ASCII):
            raise Trouble("FACEBOOK_PAGE has to be the number of the Page.", "needs_setup")
        data = await self._graph.read("/me", fields="id,name")
        if word(data, "id") != self._page:
            raise Trouble(
                "This token is not one of the Page in FACEBOOK_PAGE. Put that Page's access token in the settings.",
                "needs_setup",
            )
        return f"Facebook Page {self._page}"


def _no_comment_right() -> Trouble:
    return Trouble(
        "Comments on Facebook need the rights pages_read_user_content and pages_manage_engagement. "
        "Make a new Page access token that has them.",
        "needs_setup",
    )


def _text(post: Post) -> str:
    tags = dict.fromkeys(tag for tag in map(hashtag, post.tags) if tag is not None)
    # This call has no label for it, so the text says it.
    label = "Made with AI." if post.made_with_ai else ""
    return paragraphs(post.text, " ".join(tags), label, post.credits)


def _refused(sentence: str) -> Standing:
    return Standing(state="refused", reason=sentence, again="never")


def _watch(handle: str) -> str:
    page, _, video = handle.partition("/")
    return f"https://www.facebook.com/{page}/videos/{video}/"
