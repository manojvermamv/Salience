"""Facebook: videos of a Page, by the chunked upload of the Page's videos, and words in its feed.

Page videos and not Reels: Page videos take every shape, and the Reels calls only 9:16 and 3 to 90 seconds. An upload
is started, which already gives the video's number; the parts are sent; and the last call publishes it. After a lost
answer the number tells what became of it, and the last call is never made twice.
https://developers.facebook.com/docs/graph-api/reference/page/videos/

Words are posted by one call that takes no key and gives no number before. When its answer is lost, the posts that read
the same are only named, and never taken for it.
https://developers.facebook.com/docs/graph-api/reference/page/feed/

Slides are such a post with photos: each is uploaded first and not published, and the call names them as `attached_media`. A
photo that no post takes is deleted after about 24 hours.
https://developers.facebook.com/docs/graph-api/reference/page/photos/, read on 2026-12-26

Meta's label for AI cannot go along with either call: neither page has a field for it. It is set afterwards, as an edit of
the Page's post (POST /{page_post_id} with `is_ai_generated`, a yes or no, which answers `success`).
https://developers.facebook.com/docs/graph-api/reference/page-post/ under "Updating", read on 2026-12-26. The page says no
more than that, and names no field that tells whether a post has the label. Three things are not from a page of Meta's: the
number of a video's own post is the video's `post_id`, which Meta's list of fields for its SDKs has
(github.com/facebook/facebook-business-sdk-codegen, api_specs/specs/AdVideo.json); it comes without the Page's number; and
the edit is refused until the video is processed, while one of the video itself is taken and does nothing. The last two are
what the open project Postiz has met. So the label waits until the video is live, and both ways to write the number work.

A handle is the Page's number, "/" and the number of the video, or that of the post. A post's number has the Page's in
front and a "_", as in 104/104_77, and a video's has none. That tells the two apart wherever a handle comes in.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from datetime import UTC, date, datetime, timedelta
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
    ShownWords,
    Slides,
    Standing,
    Usable,
    Words,
)
from salience.posting.places.files import slides_problem, unreadable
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
_FEED = "https://developers.facebook.com/docs/graph-api/reference/page/feed/"
# No official page gives the most characters of a post. 63,206 is what others report, so this stays far below it.
_POST_CHARACTERS = 10_000
_PHOTOS = "https://developers.facebook.com/docs/graph-api/reference/page/photos/"
_READ_ON_PHOTOS = date(2026, 12, 26)
# That page says how large a photo may be and not how many a post may have. No deck here has more than this.
_MOST_PHOTOS, _PHOTO_BYTES = 10, 10_000_000
_PHOTOS_LAST = timedelta(hours=20)  # of the "about 24 hours" that one is kept without a post
_AI_LABEL = "Made with AI."
# Posting ends a look after a minute, and then nobody would learn that the post is live.
_LABEL_SECONDS = 15.0

_LOST = "The last answer from Facebook was lost, and it does not show the video as published."
# Codes that say clearly that the call did nothing: a bad parameter, a file too small, a file it cannot use.
_NO = frozenset({100, 352, 382, 6000})
_DUPLICATE = 506  # "Duplicate posts cannot be published consecutively."
_PAGES = 20  # of 100 videos each; a longer list is not read to its end, and then nothing is called gone
# The same for posts. Facebook lists about 600 of a year, so from a longer list some may be left out.
_PAGES_OF_POSTS = 5
_LOST_WORDS = "The last answer from Facebook was lost, and words alone do not show which post is this one."
_CANNOT_LIST = (
    "The last answer from Facebook was lost, and the access token lacks the right to list the Page's posts, "
    "pages_read_engagement or pages_read_user_content."
)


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
        def limit(name: str, value: int | tuple[str, ...], source: str, on: date = _READ_ON) -> Limit:
            return Limit.model_validate({"name": name, "value": value, "source_url": source, "checked_on": on})

        return PlaceCard(
            place_id="facebook",
            version=VERSION,
            name=_NAME,
            # No official page gives a size or a length for this call, so there is none here.
            limits=(
                limit("aspects", ("16:9", "9:16"), _SHAPES),
                limit("who_can_see", ("everyone",), _REELS),
                limit("reply_characters", REPLY_CHARACTERS, _COMMENTS),  # that page gives no number
                limit("post_characters", _POST_CHARACTERS, _FEED),  # nor does this one
                limit("slides", _MOST_PHOTOS, _PHOTOS, _READ_ON_PHOTOS),
                limit("slides_characters", _POST_CHARACTERS, _FEED),
                limit("slide_bytes", _PHOTO_BYTES, _PHOTOS, _READ_ON_PHOTOS),
            ),
            same_key_seconds=0,
            can_take_down=True,
            gives_numbers=True,
            judged_by="views",
            has_ai_label=True,  # set once the post is there; the text says it as well
            takes_replies=True,
            takes_text=True,
            takes_slides=True,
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

    def shown_words(self, words: Words) -> ShownWords:
        text = _words(words)
        return ShownWords(parts=(text,), lengths=(len(text),))

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        if may_tag(words.text):
            return ("The text may tag somebody with @, and Facebook would tell them.",)
        return ()

    def shown_slides(self, slides: Slides) -> ShownWords:
        text = _words(slides)
        return ShownWords(parts=(text,), lengths=(len(text),))

    async def slides_problems(self, slides: Slides) -> tuple[str, ...]:
        tags = ("The text may tag somebody with @, and Facebook would tell them.",) if may_tag(slides.text) else ()
        return (*tags, *slides_problem(slides))

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        if post.who_can_see != "everyone":
            return _refused("A video of a Facebook Page is public.")
        async with honest(notes, "sent", "post"):
            kept = await notes.read()
            if kept.get("post") or kept.get("sent"):
                handle = kept.get("post") or f"{self._page}/{kept.get('video')}"
                return await self._labelled(post, await self._where(handle, bool(kept.get("post"))), notes)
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
            return await self._labelled(post, await self._finish(post, session, notes), notes)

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
        return await self._made(f"{self._page}/{(await notes.read())['video']}", notes)

    async def _made(self, handle: str, notes: Notes) -> Standing:
        """Note what the last call made, and tell where it stands."""
        await notes.write("post", handle)
        try:
            standing = await self._where(handle, True)
        except PlaceBroken:
            standing = Standing(state="unknown")
        if standing.state in ("live", "delivered", "refused"):
            return standing
        return Standing(state="delivered", handle=handle, address=_page_of(handle), who_can_see="everyone")

    async def send_words(self, words: Words, key: str, notes: Notes) -> Standing:
        return await self._send_words(words, notes)

    async def send_slides(self, slides: Slides, key: str, notes: Notes) -> Standing:
        return await self._send_words(slides, notes, lambda: self._upload_photos(slides, notes))

    async def _send_words(
        self, words: Words | Slides, notes: Notes, uploaded: Callable[[], Awaitable[list[str] | Standing]] | None = None
    ) -> Standing:
        """Make one post in the feed, with the photos that `uploaded` gives."""
        if words.who_can_see != "everyone":
            return _refused("A post of a Facebook Page is public.")
        async with honest(notes, "sent", "post"):
            kept = await notes.read()
            if kept.get("post"):
                return await self._labelled(words, await self._where(kept["post"], True), notes)
            await self._account()
            if kept.get("sent"):
                return await self._alike(words, datetime.fromisoformat(kept["sent"]))
            photos = [] if uploaded is None else await uploaded()
            if isinstance(photos, Standing):
                return photos
            try:
                await notes.may_post()
            except NotAllowedNow:
                await notes.write("photos", "")
                with suppress(PlaceBroken):  # those that stay are deleted by Facebook within a day
                    for photo in photos:
                        await self._graph.ask("DELETE", f"/{photo}")
                raise
            await notes.write("sent", self._clock().isoformat())  # from here on there can be a post
            return await self._labelled(words, await self._write(words, photos, notes), notes)

    async def _upload_photos(self, slides: Slides, notes: Notes) -> list[str] | Standing:
        """The numbers of all photos, none of them published. Those of an earlier try are used while Facebook has them."""
        kept = json.loads((await notes.read()).get("photos") or "{}")
        if not kept or self._clock() - datetime.fromisoformat(kept["since"]) > _PHOTOS_LAST:
            kept = {"since": self._clock().isoformat(), "numbers": []}
        numbers: list[str] = kept["numbers"]
        for slide in slides.slides[len(numbers) :]:
            try:
                content = await asyncio.to_thread(slide.file.read_bytes)
            except OSError:
                raise unreadable("picture") from None
            try:
                answer = await self._graph.ask(
                    "POST",
                    f"/{self._page}/photos",
                    form={"published": "false", "alt_text_custom": slide.says},
                    files={"source": ("slide.jpg", io.BytesIO(content), "image/jpeg")},
                )
            except NoRight:
                raise _no_posting_right() from None
            if error_code(answer) in _NO:
                return _refused("Facebook did not accept a picture.")
            number = word(self._graph.data(answer), "id") or ""
            if not re.fullmatch(r"\d+", number, re.ASCII):
                raise self._graph.web.unreadable()
            numbers.append(number)
            await notes.write("photos", json.dumps(kept))
        return numbers

    async def _write(self, words: Words | Slides, photos: list[str], notes: Notes) -> Standing:
        form = {"message": _words(words)}
        form |= {f"attached_media[{at}]": json.dumps({"media_fbid": photo}) for at, photo in enumerate(photos)}
        try:
            answer = await self._graph.ask("POST", f"/{self._page}/feed", form=form)
        except Trouble as trouble:
            if not trouble.sent:
                await notes.write("sent", "")
            if isinstance(trouble, NoRight):
                raise _no_posting_right() from None
            raise
        code = error_code(answer)
        if code in _NO or code == _DUPLICATE:
            await notes.write("sent", "")
            await notes.write("photos", "")  # one of them may be what it says no to
            if code == _DUPLICATE:
                return _refused("Facebook says that the same post is already there.")
            return _refused("Facebook did not accept the post.")
        number = word(self._graph.data(answer), "id") or ""
        if not re.fullmatch(rf"{self._page}_\d+", number, re.ASCII):
            raise self._graph.web.unreadable()
        return await self._made(f"{self._page}/{number}", notes)

    async def _labelled(self, post: Post | Words | Slides, standing: Standing, notes: Notes) -> Standing:
        """Give a live post Meta's own label when it was made with AI, and say so when that did not work.

        `look` does this too, though it sends nothing else: a video has to be processed first, and one short fault would
        lose the label for good otherwise. Setting it twice does no harm. The post stays as it is, whatever comes of this.
        """
        handle = standing.handle
        if not post.made_with_ai or standing.state != "live" or handle is None:
            return standing
        kept = await notes.read()
        if kept.get("label") == handle:
            return standing
        # Only what this place has made itself. That a post which its owner named is this one is not known here.
        if handle in (kept.get("post"), f"{self._page}/{kept.get('video')}") and await self._set_label(handle):
            await notes.write("label", handle)
            return standing
        return standing.model_copy(update={"reason": _no_label(handle)})

    async def _set_label(self, handle: str) -> bool:
        number: str | None = handle.partition("/")[2]
        try:
            async with asyncio.timeout(_LABEL_SECONDS):
                if not _is_words(handle):
                    number = word(await self._item(str(number), "post_id"), "post_id")
                    if number is not None and number.isdigit():
                        number = f"{self._page}_{number}"
                if number is None or not re.fullmatch(rf"{self._page}_\d+", number, re.ASCII):
                    return False
                answer = await self._graph.ask("POST", f"/{number}", form={"is_ai_generated": "true"})
        except (PlaceBroken, TimeoutError):
            return False
        return answer.status == 200 and found(answer.data, "success") is True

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
            if handle is not None and _is_words(handle):
                await self._account()
                return Standing(state="not_there")  # Taking such a post down could leave the video on the Page.
            if handle is not None:
                return await self._labelled(post, await self._where(handle, True), notes)
            if kept.get("sent"):
                standing = await self._where(f"{self._page}/{kept.get('video')}", False)
                return await self._labelled(post, standing, notes)
            await self._account()
            return Standing(state="not_there")  # Nothing was published, as that is noted first.

    async def look_words(
        self, words: Words, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        return await self._look_words(words, notes, handle, since)

    async def look_slides(
        self, slides: Slides, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        return await self._look_words(slides, notes, handle, since)

    async def _look_words(
        self, words: Words | Slides, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        async with honest(notes, "sent", "post"):
            kept = await notes.read()
            handle = handle if handle is not None else kept.get("post") or None
            if handle is not None and _is_words(handle):
                return await self._labelled(words, await self._where(handle, True), notes)
            await self._account()
            if handle is None and kept.get("sent"):
                return await self._alike(words, since)
            return Standing(state="not_there")  # Nothing was sent, or it is a video and not these words.

    async def _alike(self, words: Words | Slides, since: datetime) -> Standing:
        """Where words whose answer was lost may be. The same words can have been posted by hand, so nothing is sure."""
        fields = "id,message,created_time,permalink_url"
        try:
            items, _ = await self._graph.page(f"/{self._page}/published_posts", fields=fields, limit="100")
        except NoRight:
            return Standing(state="unknown", reason=_CANNOT_LIST)
        text = _words(words).split()
        alike = []
        for item in items:
            made = _time(item)
            recent = made is None or made.utcoffset() is None or made >= since - timedelta(minutes=5)
            if recent and (word(item, "message") or "").split() == text:
                alike.append(word(item, "permalink_url") or _page_of(f"{self._page}/{word(item, 'id')}"))
        return Standing(state="unknown", could_be=tuple(alike[:5]), reason=_LOST_WORDS)

    async def _where(self, handle: str, finished: bool) -> Standing:
        """Where a video or a post of words stands. `finished`: the last call is known to have worked, or the owner
        named the video. A post of words has a handle only then."""
        await self._account()
        page, _, video = handle.partition("/")
        if not self._is_ours(handle):
            return Standing(state="unknown", reason=_other_page(handle))
        if _is_words(handle):
            return await self._where_words(handle)
        data = await self._item(video, "id,published,status,permalink_url,from")
        if data is None:
            # Without the last call known to have worked, a video that cannot be read proves nothing.
            if not finished:
                return Standing(state="unknown", reason=_LOST)
            # The same error says that a right is missing, so only the Page's whole list can tell that it is gone.
            if await self._is_listed(video) is False:
                return Standing(state="not_there")
            return Standing(state="unknown", reason=_unread(handle))
        owner = word(data, "from", "id")
        if owner is not None and owner != self._page:
            return Standing(state="unknown", reason=_other_page(handle))
        state = word(data, "status", "video_status")
        published = word(data, "status", "publishing_phase", "publish_status") == "published"
        published = published or (data.get("published") is True and state == "ready")
        address = word(data, "permalink_url")
        address = f"https://www.facebook.com{address}" if address and address.startswith("/") else address
        address = address or _page_of(handle)
        if state == "error" and finished:
            return _refused("Facebook could not process the video.")
        if not finished and not published:
            return Standing(state="unknown", could_be=(address,), reason=_LOST)
        live = state == "ready" and data.get("published") is True
        return Standing(
            state="live" if live else "delivered", handle=handle, address=address, who_can_see="everyone"
        )

    async def _where_words(self, handle: str) -> Standing:
        number = handle.partition("/")[2]
        data = await self._item(number, "id,is_published,permalink_url,from")
        if data is None:
            try:  # as for a video, only the whole list can tell
                gone = await self._is_listed(number) is False
            except NoRight:
                gone = False
            return Standing(state="not_there") if gone else Standing(state="unknown", reason=_unread(handle))
        owner = word(data, "from", "id")
        if owner is not None and owner != self._page:
            return Standing(state="unknown", reason=_other_page(handle))
        return Standing(
            state="live" if data.get("is_published") is True else "delivered",
            handle=handle,
            address=word(data, "permalink_url") or _page_of(handle),
            who_can_see="everyone",
        )

    def _is_ours(self, handle: str) -> bool:
        page, _, number = handle.partition("/")
        return page == self._page and (not _is_words(handle) or number.startswith(f"{self._page}_"))

    async def _is_listed(self, number: str) -> bool | None:
        """Whether the Page's list of its videos, or of its posts, has this one; None when the list is too long to be
        read to its end."""
        words = "_" in number
        edge = "published_posts" if words else "videos"
        only = {} if words else {"type": "uploaded"}
        cursor: str | None = None
        for _ in range(_PAGES_OF_POSTS if words else _PAGES):
            after = {} if cursor is None else {"after": cursor}
            items, cursor = await self._graph.page(
                f"/{self._page}/{edge}", **only, fields="id", limit="100", **after
            )
            if any(word(item, "id") == number for item in items):
                return True
            if cursor is None:
                return False
        return None

    async def _item(self, number: str, fields: str) -> dict[str, Any] | None:
        """A video or a post as Facebook describes it, or None when this Page sees none."""
        answer = await self._graph.ask("GET", f"/{number}", params={"fields": fields})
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
        asked = {name: values[0] for name, values in parse_qs(url.query).items()}
        if url.path in ("/watch", "/watch/"):
            number = asked.get("v")
        if number is not None:
            return f"{self._page}/{number}" if number.isdigit() else None
        return self._words_at(url.path, asked)

    def _words_at(self, path: str, asked: Mapping[str, str]) -> str | None:
        """The handle of a post of words. Many addresses hide its number behind "pfbid", and no page tells how to read
        that, so they are not taken."""
        at = re.fullmatch(r"/(?:([\w.]+)/posts/(?:[^/]+/)?|(\d+)_)(\d+)/?", path, re.ASCII)
        if at is not None:
            page, number = at[1] or at[2], at[3]
        elif path in ("/permalink.php", "/story.php"):
            page, number = asked.get("id", ""), asked.get("story_fbid", "")
            if not page.isdigit():
                return None
        else:
            return None
        # A Page's name in the address says nothing about its number, so the post is looked for on the connected one.
        page = page if page.isdigit() else self._page
        handle = f"{page}/{page}_{number}"
        return handle if re.fullmatch(r"\d+/\d+_\d+", handle, re.ASCII) else None

    async def remove(self, handle: str) -> Standing:
        number = handle.partition("/")[2]
        await self._account()
        if not self._is_ours(handle):
            return Standing(state="unknown", reason=_other_page(handle))
        answer = await self._graph.ask("DELETE", f"/{number}")
        if error_code(answer) != 100:
            done = self._graph.data(answer).get("success") is True
            # Facebook said that it took the post down, and shows none: no list has to tell it once more.
            if done and _is_words(handle) and await self._item(number, "id") is None:
                return Standing(state="removed")
        standing = await self._where(handle, True)
        if standing.state == "not_there":
            return Standing(state="removed")
        if standing.state == "unknown":
            return standing
        return standing.model_copy(update={"reason": f"Facebook still has the {_called(handle)}."})

    async def numbers(self, handle: str) -> Numbers:
        number, words = handle.partition("/")[2], _is_words(handle)
        fields = "likes.summary(true).limit(0),comments.summary(true).limit(0)"
        data = await self._item(number, f"{fields},shares" if words else fields)
        edge, counted = ("insights", "post_media_view") if words else ("video_insights", "total_video_views")
        views = None
        try:  # needs the right read_insights, which posting does not
            answer = await self._graph.ask("GET", f"/{number}/{edge}", params={"metric": counted})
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
            shares=whole(data, "shares", "count"),
        )

    async def there_since(self, handle: str) -> datetime | None:
        return _time(await self._item(handle.partition("/")[2], "created_time"))

    # --- Comments

    async def comments(self, handle: str) -> tuple[Comment, ...]:
        number = await self._own(handle)
        try:
            return await facebook_comments(self._graph, number, self._page)
        except NoRight:
            raise _no_comment_right() from None

    async def reply(self, handle: str, comment_id: str, text: str) -> str:
        refuse_words(_NAME, text)
        if not re.fullmatch(r"\d+(_\d+)?", comment_id, re.ASCII):
            raise PlaceBroken("This is not a comment on Facebook.")
        await self._own(handle)
        try:
            return await say(self._graph, _NAME, f"/{comment_id}/comments", text)
        except NoRight:
            raise _no_comment_right() from None

    async def _own(self, handle: str) -> str:
        """The number of one of the Page's own videos or posts."""
        await self._account()
        if not self._is_ours(handle):
            raise PlaceBroken(_other_page(handle))
        return handle.partition("/")[2]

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


def _no_posting_right() -> Trouble:
    return Trouble(
        "Posts on Facebook need the rights pages_manage_posts and pages_read_engagement. "
        "Make a new Page access token that has them.",
        "needs_setup",
    )


def _is_words(handle: str) -> bool:
    return "_" in handle.partition("/")[2]


def _called(handle: str) -> str:
    return "post" if _is_words(handle) else "video"


def _other_page(handle: str) -> str:
    return f"The {_called(handle)} is on another Facebook Page than the one connected now."


def _no_label(handle: str) -> str:
    what = _called(handle)
    return (
        f"The {what} does not have Facebook's own label for AI, because it could not be set from here. Set it on Facebook: "
        f"without it, Facebook may show the {what} to fewer people."
    )


def _unread(handle: str) -> str:
    return f"Facebook does not show this {_called(handle)}, and may still have it."


def _time(item: object) -> datetime | None:
    try:
        return datetime.fromisoformat(word(item, "created_time") or "")
    except ValueError:
        return None


def _words(words: Words | Slides) -> str:
    return paragraphs(words.text, _AI_LABEL if words.made_with_ai else "")


def _text(post: Post) -> str:
    tags = dict.fromkeys(tag for tag in map(hashtag, post.tags) if tag is not None)
    # This call has no label for it, so the text says it, also for as long as the label is not set.
    label = _AI_LABEL if post.made_with_ai else ""
    return paragraphs(post.text, " ".join(tags), label, post.credits)


def _refused(sentence: str) -> Standing:
    return Standing(state="refused", reason=sentence, again="never")


def _page_of(handle: str) -> str:
    """Where a person can see it, when Facebook does not say."""
    page, _, number = handle.partition("/")
    if _is_words(handle):
        return f"https://www.facebook.com/{page}/posts/{number.partition('_')[2]}"
    return f"https://www.facebook.com/{page}/videos/{number}/"
