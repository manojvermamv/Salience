"""Instagram: Reels of a professional account, by the Content Publishing API with Facebook Login.

A video is uploaded into a container, which is no post yet and runs out after a day. One call publishes it, and the
container's status then says PUBLISHED. It does not say which media it became, so when the answer to that call is lost
this place never publishes again and leaves it to the owner to say which post it is.

Meta's label for AI goes on the container, as `is_ai_generated` ("a self-disclosure of AI usage in the post", in the
reference of IG User media). A media tells whether it has the label in a field of the same name, and it cannot be changed
there afterwards (reference of IG Media, "Updating"). Both were read on 2026-12-26:
https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media and
https://developers.facebook.com/docs/instagram-platform/reference/instagram-media
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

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
from salience.posting.places.files import cover_milliseconds, unreadable
from salience.posting.places.mastodon_text import hashtag, too_many_hashtags
from salience.posting.places.meta import GRAPH, VERSION, Graph, NoRight, error_code, honest, may_tag
from salience.posting.places.meta_talk import REPLY_CHARACTERS, instagram_comments, refuse_words, say
from salience.posting.places.outside import Answer, Trouble, entries, found, paragraphs, read_part, secret, whole, word

_NAME = "Instagram"
_UPLOAD = "rupload.facebook.com"
_SECRETS = ("INSTAGRAM_ACCOUNT", "INSTAGRAM_TOKEN")
_RIGHTS = ("instagram_basic", "instagram_content_publish")

_DOCS = "https://developers.facebook.com/docs/instagram-platform"
_MEDIA = f"{_DOCS}/instagram-graph-api/reference/ig-user/media"
_READ_ON = date(2026, 12, 25)
_CAPTION = 2_200
# The app takes 5 since 18 December 2025. Its Help Center is said to name that number, but does not open for a program, so
# it is known from others only. The API's own page still says 30, and not what happens with more than 5.
_HASHTAGS = 5
_ABOUT_HASHTAGS = "https://help.instagram.com/351460621611097/"
_MEGABYTE = 1_000_000

_AI_LABEL = "Made with AI."
_OTHER_ACCOUNT = "The post is on another Instagram account than the one connected now."
_LOST = "The last answer from Instagram was lost, and it does not say which post the video became."
_NO_TEXT = "Instagram posted the video without its text, so the credits are missing. Add them in the app."
_NO_LABEL = (
    "The reel does not have Instagram's own label for AI, because it could not be set from here. Set it in the app: "
    "without it, Instagram may show the reel to fewer people."
)
_PAGES = 4  # of 50 posts each, looked through for one that is not found by its number


class Instagram:
    """`test_url` is a stand-in on this machine. `patience_seconds` is how long one send waits for Instagram to get a
    video ready before it leaves the rest for later."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        pause_seconds: float = 30.0,
        patience_seconds: float = 300.0,
    ) -> None:
        self._account_number = secret(settings, "INSTAGRAM_ACCOUNT")
        self._token = secret(settings, "INSTAGRAM_TOKEN")
        self._graph = Graph(_NAME, self._token, self.card.hosts, test_url=test_url)
        self._clock = clock
        self._pause_seconds = pause_seconds
        self._patience_seconds = patience_seconds

    @property
    def card(self) -> PlaceCard:
        def limit(
            name: str, value: int | tuple[str, ...], source: str = _MEDIA, checked_on: date = _READ_ON
        ) -> Limit:
            return Limit.model_validate(
                {"name": name, "value": value, "source_url": source, "checked_on": checked_on}
            )

        return PlaceCard(
            place_id="instagram",
            version=VERSION,
            name=_NAME,
            limits=(
                limit("text_characters", _CAPTION),
                limit("tags", _HASHTAGS, _ABOUT_HASHTAGS, date(2026, 12, 26)),
                limit("min_seconds", 3),
                limit("max_seconds", 900),
                limit("max_bytes", 300 * _MEGABYTE),
                # Other pages say 100; the account's own answer and this page say 50.
                limit("posts_a_day", 50, f"{_MEDIA}_publish"),
                limit("who_can_see", ("everyone",), f"{_DOCS}/content-publishing"),
                # No official number for comments; the page for captions comes closest.
                limit("reply_characters", REPLY_CHARACTERS),
            ),
            # A lost answer cannot be matched to a post for sure, so nothing is promised.
            same_key_seconds=0,
            can_take_down=True,
            gives_numbers=True,
            judged_by="views",
            has_ai_label=True,
            takes_replies=True,
            price_micros=0,
            secrets=_SECRETS,
            hosts=(GRAPH, _UPLOAD),
        )

    async def aclose(self) -> None:
        await self._graph.web.aclose()

    async def check(self) -> Usable:
        try:
            name = await self._account()
            granted = await self._rights()
        except Trouble as trouble:
            return trouble.usable()
        if granted is not None and not set(_RIGHTS) <= granted:
            return Usable(
                problem=f"The access token for Instagram needs the rights {' and '.join(_RIGHTS)}. Make a new one.",
                cause="needs_setup",
            )
        return Usable(account=name)

    def shown(self, post: Post) -> Shown:
        text = _caption(post)
        return Shown(title=None, text=text, title_length=0, text_length=len(text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        said = []
        text = _caption(post)
        if may_tag(text):
            said.append("The text may tag somebody with @, and Instagram would tell them.")
        return (*said, *too_many_hashtags(text, _NAME, _HASHTAGS))

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        if post.who_can_see != "everyone":
            return _refused("Instagram shows a reel to everyone who may see the account.")
        async with honest(notes, "sent", "post"):
            kept = await notes.read()
            if kept.get("post"):
                return await self._where(kept["post"], notes, post)
            if kept.get("sent"):
                return await self._after_publish(post, notes, None)
            await self._account()
            container = kept.get("container")
            if container:
                status = await self._container(container)
                if word(status, "status_code") == "PUBLISHED":
                    await notes.write("sent", "yes")
                    return await self._after_publish(post, notes, None)
                if word(status, "status_code") in ("EXPIRED", "ERROR", None):
                    container = None
            if not container:
                made = await self._new_container(post, notes)
                if isinstance(made, Standing):
                    return made
                container = made
                await notes.write("container", container)
            ended = await self._make_ready(post, container, notes)
            if ended is not None:
                return ended
            if await self._day_is_full():
                return _later("Instagram takes no more posts from this account today.", 3_600)
            try:
                await notes.may_post()
            except NotAllowedNow:
                await notes.write("container", "")  # It cannot be deleted and runs out by itself.
                raise
            await notes.write("sent", self._clock().isoformat())  # from here on there can be a post
            return await self._publish(post, container, notes)

    async def _new_container(self, post: Post, notes: Notes) -> str | Standing:
        path = f"/{self._account_number}/media"
        form = {
            "media_type": "REELS",
            "upload_type": "resumable",
            "caption": _caption(post),
            "thumb_offset": str(cover_milliseconds(post)),
        }
        label = {"is_ai_generated": "true"} if post.made_with_ai else {}
        answer = await self._graph.ask("POST", path, form={**form, **label})
        bare = bool(label) and error_code(answer) == 100
        if bare:
            # A bad parameter, and it does not say which. A container is no post, so asking once more is safe. If it was
            # the label, the post goes without it, and the owner is told to set it.
            answer = await self._graph.ask("POST", path, form=form)
        if error_code(answer) is not None:
            return _refused("Instagram did not accept the text or the video.")
        number = word(self._graph.data(answer), "id")
        if number is None or not number.isdigit():
            raise self._graph.web.unreadable()
        await notes.write("no_label", "yes" if bare else "")
        return number

    async def _make_ready(self, post: Post, container: str, notes: Notes) -> Standing | None:
        """Upload what Instagram does not have yet and wait until it can be published; a Standing if it never can."""
        loop = asyncio.get_running_loop()
        until = loop.time() + self._patience_seconds
        uploaded = False
        while True:
            status = await self._container(container)
            code = word(status, "status_code")
            if code == "FINISHED":
                return None
            if code == "ERROR":
                await notes.write("container", "")
                return _refused("Instagram could not process the video file.")
            if code != "IN_PROGRESS":
                await notes.write("container", "")
                raise Trouble("Instagram no longer has the video that was uploaded.")
            if not uploaded and word(status, "video_status", "uploading_phase", "status") != "complete":
                have = whole(status, "video_status", "uploading_phase", "bytes_transferred") or 0
                ended = await self._upload(post, container, have)
                if ended is not None:
                    await notes.write("container", "")
                    return ended
                uploaded = True
                continue
            if loop.time() >= until:
                raise Trouble("Instagram is still working on the video.")
            await asyncio.sleep(self._pause_seconds)

    async def _upload(self, post: Post, container: str, offset: int) -> Standing | None:
        try:
            size = post.video.stat().st_size
            content = read_part(post.video, offset, size - offset)
        except OSError:
            raise unreadable("video") from None
        answer = await self._graph.ask(
            "POST",
            f"/ig-api-upload/{VERSION}/{container}",
            host=_UPLOAD,
            version=False,
            headers={"offset": str(offset), "file_size": str(size), "Content-Type": "application/octet-stream"},
            content=content,
        )
        if found(answer.data, "success") is True:
            return None
        failed = found(answer.data, "debug_info")
        if word(failed, "type") == "ProcessingFailedError" and found(failed, "retriable") is False:
            return _refused("Instagram could not process the video file.")
        raise Trouble("The video did not arrive at Instagram as a whole.")

    async def _day_is_full(self) -> bool:
        data = await self._graph.read(f"/{self._account_number}/content_publishing_limit", fields="config,quota_usage")
        first = next(iter(entries(data.get("data"))), None)
        used, total = whole(first, "quota_usage"), whole(first, "config", "quota_total")
        return used is not None and total is not None and used >= total

    async def _publish(self, post: Post, container: str, notes: Notes) -> Standing:
        try:
            answer = await self._graph.ask(
                "POST", f"/{self._account_number}/media_publish", form={"creation_id": container}
            )
        except Trouble as trouble:
            if not trouble.sent:
                await notes.write("sent", "")
            raise
        code = error_code(answer)
        if code in (9, 24, 25, 100, 352, 9007, 36004):  # a clear no, so there is no post
            await notes.write("sent", "")
            if code == 25:
                raise Trouble("Instagram has restricted the account. Open the app and see why.", "needs_setup")
            if code in (9, 24, 9007):
                return _later("Instagram could not publish the video yet.", 3_600 if code == 9 else None)
            return _refused("Instagram did not accept the post.")
        media = word(self._graph.data(answer), "id")
        if media is None:
            raise self._graph.web.unreadable()
        handle = f"{self._account_number}/{media}"
        await notes.write("post", handle)
        if word(answer.data, "config_issue") == "CAPTION_NOT_ATTACHED":
            await notes.write("no_text", "yes")
        try:
            return await self._where(handle, notes, post)
        except PlaceBroken:
            # The post is made; only its address could not be asked for.
            reason = _lacks(await notes.read(), None, post)
            return Standing(state="live", handle=handle, who_can_see="everyone", reason=reason)

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        async with honest(notes, "sent", "post"):
            kept = await notes.read()
            handle = handle if handle is not None else kept.get("post") or None
            if handle is not None:
                return await self._where(handle, notes, post)
            if kept.get("sent"):
                return await self._after_publish(post, notes, since)
            await self._account()
            return Standing(state="not_there")  # Nothing was published, as that is noted first.

    async def _after_publish(self, post: Post, notes: Notes, since: datetime | None) -> Standing:
        """Publishing was asked for and no post is noted. Only the container can say, and only that there is one."""
        await self._account()
        container = (await notes.read()).get("container", "")
        answer = await self._graph.ask("GET", f"/{container}", params={"fields": "status_code"})
        code = word(answer.data, "status_code")
        if answer.status == 200 and code in ("EXPIRED", "ERROR"):
            await notes.write("sent", "")
            await notes.write("container", "")
            return Standing(state="not_there")
        alike = _alike(post, (await self._pages(1))[0], since) if code == "PUBLISHED" else ()
        return Standing(state="unknown", could_be=alike, reason=_LOST)

    async def _where(self, handle: str, notes: Notes | None = None, post: Post | None = None) -> Standing:
        """`notes` and `post` tell what the reel should have, so that what it lacks can be said."""
        await self._account()
        account, _, number = handle.partition("/")
        if account != self._account_number:
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        searched_all = False
        if number.startswith("link:"):
            code = number.removeprefix("link:")
            item, searched_all = await self._find(lambda each: _shortcode(word(each, "permalink") or "") == code)
        else:
            item = await self._item(number)
            if item is None:
                item, searched_all = await self._find(lambda each: word(each, "id") == number)
        if item is None:
            if searched_all:
                return Standing(state="not_there")
            return Standing(state="unknown", reason="Instagram does not show this post, and may still have it.")
        kept = {} if notes is None else await notes.read()
        return Standing(
            state="live",
            handle=f"{self._account_number}/{word(item, 'id')}",
            address=word(item, "permalink"),
            who_can_see="everyone",
            reason=_lacks(kept, item, post),
        )

    async def _item(self, number: str) -> dict[str, Any] | None:
        answer = await self._graph.ask("GET", f"/{number}", params={"fields": "id,permalink,caption,timestamp,is_ai_generated"})
        if error_code(answer) == 100:  # gone, or not to be seen; the list of the account tells which
            return None
        return self._graph.data(answer)

    async def _find(self, fits: Callable[[object], bool]) -> tuple[object, bool]:
        """The newest post that fits, and whether all posts were looked at."""
        items, searched_all = await self._pages(_PAGES)
        return next((each for each in items if fits(each)), None), searched_all

    async def _pages(self, pages: int) -> tuple[list[object], bool]:
        """The account's posts, newest first, and whether these are all of them."""
        items: list[object] = []
        after: dict[str, str] = {}
        for _ in range(pages):
            page, cursor = await self._graph.page(
                f"/{self._account_number}/media", fields="id,permalink,caption,timestamp", limit="50", **after
            )
            items += page
            if cursor is None:
                return items, True
            after = {"after": cursor}
        return items, False

    def handle_at(self, address: str) -> str | None:
        code = _shortcode(address)
        return None if code is None else f"{self._account_number}/link:{code}"

    async def remove(self, handle: str) -> Standing:
        standing = await self._where(handle)
        if standing.state == "not_there":
            return Standing(state="removed")
        if standing.handle is None:
            return standing
        answer = await self._graph.ask("DELETE", f"/{standing.handle.partition('/')[2]}")
        if error_code(answer) != 100:
            self._graph.data(answer)
        after = await self._where(standing.handle)
        if after.state == "not_there":
            return Standing(state="removed")
        return after.model_copy(update={"reason": "Instagram still has the post."})

    async def numbers(self, handle: str) -> Numbers:
        number = handle.partition("/")[2]
        item = await self._graph.read(f"/{number}", fields="like_count,comments_count")
        counted: dict[str, int | None] = {}
        try:  # needs the right instagram_manage_insights, which posting does not
            answer = await self._graph.ask("GET", f"/{number}/insights", params={"metric": "views,shares"})
        except Trouble as trouble:
            if trouble.cause != "needs_setup":
                raise
        else:
            for metric in entries(found(answer.data, "data")):
                first = next(iter(entries(found(metric, "values"))), None)
                counted[word(metric, "name") or ""] = whole(first, "value")
        return Numbers(
            read_at=self._clock(),
            views=counted.get("views"),
            shares=counted.get("shares"),
            likes=whole(item, "like_count"),
            comments=whole(item, "comments_count"),
        )

    async def there_since(self, handle: str) -> datetime | None:
        item = await self._item(handle.partition("/")[2])
        return _time(word(item, "timestamp"))

    # --- Comments

    async def comments(self, handle: str) -> tuple[Comment, ...]:
        media = await self._media_of(handle)
        try:
            await self._may_talk()
            return await instagram_comments(self._graph, media, (await self._account()).removeprefix("@"))
        except NoRight:
            raise _no_comment_right() from None

    async def reply(self, handle: str, comment_id: str, text: str) -> str:
        refuse_words(_NAME, text)
        ids = re.fullmatch(r"(\d+)(?:/\d+)?", comment_id, re.ASCII)
        if ids is None:
            raise PlaceBroken("This is not a comment on Instagram.")
        await self._media_of(handle)
        try:
            await self._may_talk()
            # Instagram puts an answer to an answer under the top comment, so that is the one asked.
            return f"{ids[1]}/{await say(self._graph, _NAME, f'/{ids[1]}/replies', text)}"
        except NoRight:
            raise _no_comment_right() from None

    async def _media_of(self, handle: str) -> str:
        standing = await self._where(handle)
        if standing.state != "live" or standing.handle is None:
            raise PlaceBroken("Instagram does not show this post now, so its comments cannot be reached.")
        return standing.handle.partition("/")[2]

    async def _may_talk(self) -> None:
        """Asked first, because a list read without the right may look empty."""
        granted = await self._rights()
        if granted is not None and "instagram_manage_comments" not in granted:
            raise _no_comment_right()

    # --- Asking

    def _connected(self) -> None:
        if not self._account_number or not self._token:
            raise Trouble(
                "Instagram is not connected yet. Put the account's number and its access token in the settings.",
                "needs_setup",
            )
        if not re.fullmatch(r"\d+", self._account_number, re.ASCII):
            raise Trouble("INSTAGRAM_ACCOUNT has to be the number of the professional account.", "needs_setup")

    async def _account(self) -> str:
        self._connected()
        answer = await self._graph.ask("GET", f"/{self._account_number}", params={"fields": "id,username"})
        if error_code(answer) is not None:
            raise Trouble(
                "Instagram does not show this account to the token. Check INSTAGRAM_ACCOUNT and INSTAGRAM_TOKEN.",
                "needs_setup",
            )
        name = word(self._graph.data(answer), "username")
        if name is None:
            raise self._graph.web.unreadable()
        return f"@{name}"

    async def _rights(self) -> set[str] | None:
        """What the token may do, or None for a kind of token that does not say."""
        answer = await self._graph.ask("GET", "/me/permissions")
        data = found(answer.data, "data")
        if answer.status != 200 or not isinstance(data, list):
            return None
        return {word(each, "permission") or "" for each in data if word(each, "status") == "granted"}

    async def _container(self, number: str) -> dict[str, Any]:
        answer = await self._graph.ask("GET", f"/{number}", params={"fields": "status_code,video_status"})
        return {} if error_code(answer) == 100 else self._graph.data(answer)


def _no_comment_right() -> Trouble:
    return Trouble(
        "Comments on Instagram need the right instagram_manage_comments. Make a new access token that has it.",
        "needs_setup",
    )


def _caption(post: Post) -> str:
    tags = dict.fromkeys(tag for tag in map(hashtag, post.tags) if tag is not None)
    # The text says it beside Meta's label, so that it is told also when the label could not be set.
    label = _AI_LABEL if post.made_with_ai else ""
    return paragraphs(post.title, post.text, " ".join(tags), label, post.credits)


def _lacks(kept: Mapping[str, str], item: object, post: Post | None) -> str | None:
    """What the reel should have and does not. `item` is the reel as Instagram shows it, or None when it could not be
    asked."""
    said = []
    if kept.get("no_text") and not word(item, "caption"):
        said.append(_NO_TEXT)
    if post is not None and post.made_with_ai:
        labelled = found(item, "is_ai_generated")
        if labelled is False or (labelled is not True and kept.get("no_label")):
            said.append(_NO_LABEL)
    return " ".join(said) or None


def _refused(sentence: str) -> Standing:
    return Standing(state="refused", reason=sentence, again="never")


def _later(sentence: str, wait_seconds: float | None) -> Standing:
    return Standing(state="refused", reason=sentence, again="later", wait_seconds=wait_seconds)


def _shortcode(address: str) -> str | None:
    post = re.fullmatch(
        r"https://(?:www\.)?instagram\.com/(?:[\w.]+/)?(?:reel|p)/([\w-]+)/?(?:\?.*)?", address, re.ASCII
    )
    return post[1] if post else None


def _time(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value or "")
    except ValueError:
        return None


def _alike(post: Post, items: list[object], since: datetime | None) -> tuple[str, ...]:
    """The addresses of posts that begin with the same title. They could be this one, or not."""
    addresses = []
    for item in items:
        address, when = word(item, "permalink"), _time(word(item, "timestamp"))
        if address is None or not (word(item, "caption") or "").startswith(post.title.strip()):
            continue
        if since is None or when is None or when >= since - timedelta(minutes=5):  # clocks can differ a little
            addresses.append(address)
    return tuple(addresses[:5])
