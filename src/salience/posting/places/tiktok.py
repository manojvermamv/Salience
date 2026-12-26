"""TikTok, by its Content Posting API: as a direct post, or into the owner's inbox.

A send is announced first and gets a publish_id, which is written down before the first byte goes. The video is posted
when its last byte arrives, so that is the step that is asked about. After it, nothing new is ever announced for the
same send: TikTok is asked what became of that publish_id.

TikTok can give a new refresh token when the old one is used. This place can only keep it in memory, because it cannot
change the settings. After a restart it starts from the one in the settings again, and if TikTok has ended that one,
the owner has to connect the account again.

An app that TikTok has not checked can post only for the owner of a private account. Such a post is refused, and who
can see it is never changed to get it through.

With TIKTOK_WAY=inbox the video goes to the owner's inbox in the app instead, which an app that was not checked may do too.
Only the file travels. The owner writes the text, chooses who can see it and publishes it, so until TikTok says that this
was done, the post waits for them and is called nothing else. From these pages, as the search of developers.tiktok.com
quoted them on 2026-12-26 and as the notes in docs/research/2026-12-26-posting.md have them from archived copies, because the
pages themselves did not open: content-posting-api-reference-upload-video (the call, the right video.upload, five drafts in
24 hours), content-posting-api-reference-get-video-status (SEND_TO_USER_INBOX, then PUBLISH_COMPLETE) and
tiktok-api-v2-get-user-info (the name, which needs user.info.profile, as creator info asks for video.publish).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx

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
from salience.posting.places.files import cover_milliseconds, unreadable
from salience.posting.places.mastodon_text import hashtag, may_name_someone, too_many_hashtags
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

_API = "open.tiktokapis.com"
_UPLOADS = "open-upload.tiktokapis.com"
_SECRETS = ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET", "TIKTOK_REFRESH_TOKEN")

_DOCS = "https://developers.tiktok.com/docs/en/content-posting-api-"
_READ_ON = date(2026, 12, 25)
_CAPTION_LIMIT = 2_200  # UTF-16 units
# The app takes 5 since the middle of 2025, and from the sixth on they are plain words. No page of TikTok's own that says
# so was found; this is from a study of 9.5 million posts, in which 3 to 5 of them went with the most views.
_HASHTAGS = 5
_ABOUT_HASHTAGS = "https://buffer.com/resources/tiktok-hashtags-data/"
_BYTES_LIMIT = 4_000_000_000
_SECONDS_LIMIT = 600  # each account has its own, which creator info tells

# A part is 5 to 64 MB, and the last one takes what is left, up to 128 MB. With parts of this size a video under two
# of them goes whole.
_PART_BYTES = 32_000_000

_PRIVACY: Mapping[WhoCanSee, str] = {"only_me": "SELF_ONLY", "everyone": "PUBLIC_TO_EVERYONE"}

_AI_LABEL = "Made with AI."
_RIGHTS = {"direct": ("video.publish",), "inbox": ("video.upload", "user.info.profile")}
_INBOX = ", inbox"  # after the account's name, so that a yes for the one way is none for the other
_INBOX_SECONDS = 900.0  # between looks at a draft, which can wait for days

_UNCHECKED = (
    "TikTok has not checked this app, so it can post only for yourself, to an account that is set to private. "
    "Ask for the post to be seen only by you, have the app checked, or set TIKTOK_WAY to inbox and publish the video "
    "yourself in the app."
)
_NOT_OFFERED = "This TikTok account does not offer that choice of who can see the video."
_OTHER_ACCOUNT = "The post is on another TikTok account than the one connected now."
_NOT_CONNECTED = "TikTok is not connected yet. Set its three keys."
_REFUSED_KEY = "TikTok no longer accepts the connection to this account. Connect it again with a new refresh token."
_NO_WAY = "TIKTOK_WAY has to be direct or inbox."
_NOT_SEEN_YET = "TikTok says that the video was published, and has not said that everyone can see it."

# What TikTok says when it will not start a post, and whether later could work.
_REFUSALS = {
    "unaudited_client_can_only_post_to_private_accounts": (_UNCHECKED, "never"),
    "privacy_level_option_mismatch": (_NOT_OFFERED, "never"),
    "spam_risk_too_many_posts": ("This account has posted as much as TikTok allows for one day.", "later"),
    "spam_risk_too_many_pending_share": (
        "Five videos wait in your TikTok inbox already, and it takes no more in 24 hours. "
        "Publish or delete some of them in the app.",
        "later",
    ),
    "spam_risk_user_banned_from_posting": ("TikTok does not let this account post at the moment.", "later"),
    "reached_active_user_cap": ("TikTok takes no more posts through this app today.", "later"),
}
_FAILED_LATER = frozenset(
    {"internal", "auth_removed", "spam_risk_too_many_posts", "spam_risk_user_banned_from_posting"}
)


class _Web(Web):
    """TikTok gives upload addresses on hosts of its own that it does not list, all under tiktokapis.com."""

    def is_own(self, address: str) -> bool:
        if super().is_own(address):
            return True
        try:
            url = httpx.URL(address)
        except httpx.InvalidURL:
            return False
        if self._test_url is not None:
            return False
        return url.scheme == "https" and url.port is None and not url.userinfo and url.host.endswith(".tiktokapis.com")


class TikTok:
    """`test_url` is a stand-in on this machine; `part_bytes` is the size of an upload's parts."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        part_bytes: int = _PART_BYTES,
    ) -> None:
        self._way = settings.get("TIKTOK_WAY", "").strip().lower() or "direct"
        self._name: str | None = None  # the account that answered last
        self._secrets = {name: secret(settings, name) for name in _SECRETS}
        self._refresh_token = self._secrets["TIKTOK_REFRESH_TOKEN"]
        self._web = _Web("TikTok", self.card.hosts, test_url=test_url)
        self._clock = clock
        self._part_bytes = part_bytes
        self._token: tuple[str, datetime] | None = None
        self._signing_in = asyncio.Lock()

    @property
    def card(self) -> PlaceCard:
        def limit(name: str, value: int | tuple[str, ...], page: str) -> Limit:
            return Limit.model_validate(
                {"name": name, "value": value, "source_url": _DOCS + page, "checked_on": _READ_ON}
            )

        return PlaceCard(
            place_id="tiktok",
            version="v1",
            name="TikTok",
            limits=(
                limit("text_characters", _CAPTION_LIMIT, "reference-direct-post"),
                Limit(name="tags", value=_HASHTAGS, source_url=_ABOUT_HASHTAGS, checked_on=date(2026, 12, 26)),
                limit("max_seconds", _SECONDS_LIMIT, "media-transfer-guide"),
                limit("max_bytes", _BYTES_LIMIT, "media-transfer-guide"),
                limit("who_can_see", tuple(_PRIVACY), "reference-query-creator-info"),
            ),
            same_key_seconds=0,  # TikTok has no key that makes a second send safe
            can_take_down=False,  # its API cannot delete
            gives_numbers=True,
            judged_by="views",
            has_ai_label=not self._is_inbox,  # it is a field of the direct post, and nothing goes along into the inbox
            price_micros=0,
            secrets=_SECRETS,
            hosts=(_API, _UPLOADS),
        )

    @property
    def _is_inbox(self) -> bool:
        return self._way == "inbox"

    async def aclose(self) -> None:
        await self._web.aclose()

    async def check(self) -> Usable:
        try:
            name = await self._account()
        except Trouble as trouble:
            return trouble.usable()
        return Usable(account=f"{name}{_INBOX}" if self._is_inbox else name)

    def is_also(self, account: str) -> bool:
        """A post that went the other way is on the same account, so it can still be asked after."""
        return self._name is not None and account.removesuffix(_INBOX) == self._name

    def shown(self, post: Post) -> Shown:
        """In the inbox way this is the text that the owner copies into the app."""
        text = self._caption(post)
        return Shown(title=None, text=text, title_length=0, text_length=_length(text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        # Who can see a draft and how long it may be is settled in the app.
        creator = None if self._is_inbox else await self._creator()
        said = []
        longest = whole(creator, "max_video_post_duration_sec")
        if longest is not None and post.seconds > longest:
            said.append(f"This TikTok account can post videos of at most {longest} seconds.")
        if creator is not None and post.who_can_see in _PRIVACY and not _offers(creator, post.who_can_see):
            only_oneself = entries(found(creator, "privacy_level_options")) == ["SELF_ONLY"]
            said.append(_UNCHECKED if only_oneself else _NOT_OFFERED)
        if may_name_someone(self._caption(post)):
            said.append("The text may name someone with @, and TikTok could tell them.")
        return (*said, *too_many_hashtags(self._caption(post), "TikTok", _HASHTAGS))

    # --- Sending

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            creator = None if self._is_inbox else await self._creator()
            account = await self._account() if creator is None else _account(creator)
            publish = kept.get("publish")
            if publish and kept.get("finishing") == publish:
                return await self._status(account, publish, kept, post)
            if post.who_can_see not in _PRIVACY:
                return _refused("TikTok has no videos that only people with the link can see.", "never")
            if creator is not None and not _offers(creator, post.who_can_see):
                return _refused(_NOT_OFFERED, "never")
            try:
                size = post.video.stat().st_size
            except OSError:
                raise unreadable("video") from None
            started = await self._start(size, None if creator is None else self._info(post, creator))
            if isinstance(started, Standing):
                return started
            publish, address, part = started
            if self._is_inbox:
                await notes.write("inbox", publish)
            await notes.write("publish", publish)
            await self._upload(post, address, size, part, publish, notes)
            await notes.write("arrived", publish)
            sent = Standing(state="delivered", handle=f"{account}/{publish}")
            try:
                standing = await self._status(account, publish, await notes.read(), post)
            except Trouble as trouble:
                return sent.model_copy(update={"wait_seconds": trouble.wait_seconds})
            return sent if standing.state == "unknown" else standing

    def _info(self, post: Post, creator: object) -> dict[str, object]:
        """What a direct post is told besides the file."""
        return {
            "title": self._caption(post),
            "privacy_level": _PRIVACY[post.who_can_see],
            "disable_comment": found(creator, "comment_disabled") is True,
            "disable_duet": found(creator, "duet_disabled") is True,
            "disable_stitch": found(creator, "stitch_disabled") is True,
            "is_aigc": post.made_with_ai,
            # Paid for by a brand, or for a business of one's own. Neither is known of any post here. The page calls both
            # required, though its own example leaves them out.
            "brand_content_toggle": False,
            "brand_organic_toggle": False,
            "video_cover_timestamp_ms": cover_milliseconds(post),
        }

    async def _start(self, size: int, info: dict[str, object] | None) -> Standing | tuple[str, str, int]:
        """Announce the video. That is no post: without its bytes it comes to nothing. `info` is None for the inbox, which
        takes the file alone."""
        count = max(1, size // self._part_bytes)
        part = self._part_bytes if count > 1 else size
        source = {
            "source": "FILE_UPLOAD",
            "video_size": size,
            "chunk_size": part,
            "total_chunk_count": count,
        }
        if info is None:
            answer = await self._api("/v2/post/publish/inbox/video/init/", {"source_info": source})
        else:
            answer = await self._api("/v2/post/publish/video/init/", {"post_info": info, "source_info": source})
        code = word(answer.data, "error", "code") or ""
        if code in _REFUSALS:
            return _refused(*_REFUSALS[code])
        # The pages about posting write it without the last letter, and the general guide on errors with it.
        if code in ("invalid_param", "invalid_params"):
            return _refused("TikTok did not accept the post.", "never")
        data = self._data(answer)
        publish, address = word(data, "publish_id"), word(data, "upload_url")
        if publish is None or address is None or "/" in publish:
            raise self._web.unreadable()
        if not self._web.is_own(address):
            raise Trouble("TikTok pointed to an address that is not its own.")
        return publish, address, part

    async def _upload(self, post: Post, address: str, size: int, part: int, publish: str, notes: Notes) -> None:
        count = max(1, size // part)
        for number in range(count):
            start = number * part
            end = size if number == count - 1 else start + part
            try:
                content = await asyncio.to_thread(read_part, post.video, start, end - start)
            except OSError:
                raise unreadable("video") from None
            if end == size:
                await notes.may_post()
                await notes.write("finishing", publish)  # from here on there can be a post
            try:
                answer = await self._web.ask(
                    "PUT",
                    address,
                    headers={"Content-Type": "video/mp4", "Content-Range": f"bytes {start}-{end - 1}/{size}"},
                    content=content,
                )
            except Trouble as trouble:
                if end == size and not trouble.sent:
                    await notes.write("finishing", "")
                raise
            busy = self._web.busy(answer)
            if busy is not None and not (end == size and answer.status == 429):
                raise busy
            if answer.status != (201 if end == size else 206):
                if answer.status in (400, 403, 404, 429):  # turned away, so these bytes are not there
                    await notes.write("finishing", "")
                raise Trouble("TikTok did not take a part of the video.", sent=True)

    # --- Looking

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        async with _honest(notes):
            kept = await notes.read()
            account = await self._account()
            if handle is None:
                publish = kept.get("publish")
                if not publish or kept.get("finishing") != publish:
                    return Standing(state="not_there")  # the last byte never left, so there is no post
                return await self._status(account, publish, kept, post)
            owner, publish, number = [*handle.split("/"), "", ""][:3]
            if owner != account:
                return Standing(state="unknown", reason=_OTHER_ACCOUNT)
            if publish:
                return await self._status(account, publish, kept, post)
            if await self._video(number) is None:
                reason = "TikTok shows no public video with this number. One that not everyone can see is not listed."
                return Standing(state="unknown", reason=reason)
            return _live(account, "", number)

    async def _status(self, account: str, publish: str, kept: Mapping[str, str], post: Post) -> Standing:
        answer = await self._api("/v2/post/publish/status/fetch/", {"publish_id": publish})
        if word(answer.data, "error", "code") in (
            "invalid_publish_id",
            "token_not_authorized_for_specified_publish_id",
        ):
            return Standing(state="unknown", reason="TikTok no longer says what became of this upload.")
        data = self._data(answer)
        status = word(data, "status")
        handle = f"{account}/{publish}"
        if status == "SEND_TO_USER_INBOX":
            return Standing(
                state="delivered", handle=handle, reason=_waits(account, post), waits_for_owner=True,
                wait_seconds=_INBOX_SECONDS,
            )
        if status == "PUBLISH_COMPLETE":
            # TikTok gives the number only of a public post, and only after its own review.
            numbers = entries(found(data, "publicaly_available_post_id"))
            number = whole({"id": numbers[0]}, "id") if numbers else None
            live = _live(account, publish, "" if number is None else str(number))
            if number is None and kept.get("inbox") == publish:
                # The owner chose who can see it, so nothing is known of that.
                return live.model_copy(update={"reason": _NOT_SEEN_YET})
            return live
        if status == "FAILED":
            why = word(data, "fail_reason") or ""
            later = why in _FAILED_LATER
            sentence = "TikTok could not post the video." if later else "TikTok did not accept the video."
            return _refused(sentence, "later" if later else "never", handle=handle)
        if status in ("PROCESSING_UPLOAD", "PROCESSING_DOWNLOAD"):
            try:
                size = post.video.stat().st_size
            except OSError:
                size = None
            received = whole(data, "uploaded_bytes")
            all_there = size is not None and received is not None and received >= size
            if kept.get("arrived") == publish or all_there:
                return Standing(state="delivered", handle=handle)
            return Standing(state="unknown", reason="TikTok has not said that the whole video arrived.")
        raise self._web.unreadable()

    async def _video(self, number: str) -> object:
        """A public video of this account, or None when TikTok lists none with this number, which proves no absence."""
        answer = await self._api(
            "/v2/video/query/",
            {"filters": {"video_ids": [number]}},
            fields="id,view_count,like_count,comment_count,share_count",
        )
        videos = entries(found(self._data(answer), "videos"))
        return next((video for video in videos if word(video, "id") == number), None)

    def handle_at(self, address: str) -> str | None:
        try:
            parts = urlsplit(address)
        except ValueError:
            return None
        way = parts.path.strip("/").split("/")
        if parts.scheme != "https" or parts.hostname not in ("tiktok.com", "www.tiktok.com") or len(way) != 3:
            return None
        if not way[0].startswith("@") or way[1] != "video" or not (way[2].isascii() and way[2].isdigit()):
            return None
        return f"{way[0]}//{way[2]}"

    async def remove(self, handle: str) -> Standing:
        return Standing(state="unknown", reason="TikTok does not let posts be taken down from here.")

    async def numbers(self, handle: str) -> Numbers:
        """Counts exist only for a public video, and need the video.list right."""
        account = await self._account()
        owner, publish, number = [*handle.split("/"), "", ""][:3]
        video = None
        if owner == account and publish and not number:
            data = found((await self._api("/v2/post/publish/status/fetch/", {"publish_id": publish})).data, "data")
            public = entries(found(data, "publicaly_available_post_id"))
            number = str(public[0]) if public else ""
        if owner == account and number:
            try:
                video = await self._video(number)
            except Trouble as trouble:
                if trouble.cause != "needs_setup":
                    raise
        return Numbers(
            read_at=self._clock(),
            views=whole(video, "view_count"),
            likes=whole(video, "like_count"),
            comments=whole(video, "comment_count"),
            shares=whole(video, "share_count"),
        )

    # --- Asking

    async def _account(self) -> str:
        if not self._is_inbox:
            return _account(await self._creator())
        answer = await self._api("/v2/user/info/", None, method="GET", fields="username")
        name = word(self._data(answer), "user", "username")
        if name is None or "/" in name:
            raise self._web.unreadable()
        self._name = f"@{name}"
        return self._name

    async def _creator(self) -> object:
        """What the connected account may do now. Free."""
        answer = await self._api("/v2/post/publish/creator_info/query/", {})
        code = word(answer.data, "error", "code") or ""
        if code in _REFUSALS:  # said with 200 too, when the account may not post any more today
            raise Trouble(_REFUSALS[code][0], wait_seconds=3_600.0)
        data: object = self._data(answer)
        if word(data, "creator_username") is None:
            raise self._web.unreadable()
        self._name = _account(data)
        return data

    def _data(self, answer: Answer) -> Any:
        if answer.status == 200 and word(answer.data, "error", "code") == "ok":
            return found(answer.data, "data")
        raise self._web.unreadable()

    async def _api(
        self, path: str, body: object | None, *, method: str = "POST", fields: str | None = None
    ) -> Answer:
        """Ask as the account. Raises for an outage, a pause and a connection that is no longer accepted."""
        for renew in (False, True):
            token = await self._access(renew)
            answer = await self._web.ask(
                method,
                self._web.address(_API, path),
                params=None if fields is None else {"fields": fields},
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"},
                json=body,
            )
            code = word(answer.data, "error", "code")
            if code == "scope_not_authorized":
                raise self._no_right()
            if answer.status != 401:
                break
        else:
            raise Trouble(_REFUSED_KEY, "needs_setup")
        busy = self._web.busy(answer)
        if busy is not None:
            raise busy
        return answer

    async def _access(self, renew: bool) -> str:
        async with self._signing_in:
            if self._token is not None and not renew and self._clock() < self._token[1]:
                return self._token[0]
            self._token = None
            if not all(self._secrets.values()):
                raise Trouble(_NOT_CONNECTED, "needs_setup")
            if self._way not in _RIGHTS:
                raise Trouble(_NO_WAY, "needs_setup")
            answer = await self._web.ask(
                "POST",
                self._web.address(_API, "/v2/oauth/token/"),
                form={
                    "client_key": self._secrets["TIKTOK_CLIENT_KEY"],
                    "client_secret": self._secrets["TIKTOK_CLIENT_SECRET"],
                    "grant_type": "refresh_token",
                    "refresh_token": self._refresh_token,
                },
            )
            busy = self._web.busy(answer)
            if busy is not None:
                raise busy
            # A refusal can come with status 200, so the word "error" decides.
            if word(answer.data, "error") in ("invalid_grant", "invalid_client", "invalid_request"):
                raise Trouble(_REFUSED_KEY, "needs_setup")
            token = word(answer.data, "access_token")
            if answer.status != 200 or token is None:
                raise self._web.unreadable()
            self._refresh_token = word(answer.data, "refresh_token") or self._refresh_token
            scope = word(answer.data, "scope")
            if scope is not None and not set(_RIGHTS[self._way]) <= set(scope.split(",")):
                raise self._no_right()
            lasts = whole(answer.data, "expires_in") or 0
            self._token = (token, self._clock() + timedelta(seconds=max(0, lasts - 60)))
            return token

    def _no_right(self) -> Trouble:
        rights = _RIGHTS[self._way]
        lacks = f"the {rights[0]} right" if len(rights) == 1 else f"one of the rights {' and '.join(rights)}"
        return Trouble(f"The connection to TikTok lacks {lacks}. Connect it again and allow that.", "needs_setup")

    def _caption(self, post: Post) -> str:
        tags = dict.fromkeys(tag for tag in map(hashtag, post.tags) if tag is not None)
        label = _AI_LABEL if post.made_with_ai and self._is_inbox else ""
        return paragraphs(post.title, post.text, " ".join(tags), label, post.credits)


@asynccontextmanager
async def _honest(notes: Notes) -> AsyncIterator[None]:
    """Whatever goes wrong inside says whether there can be a post all the same."""
    try:
        yield
    except PlaceBroken as broken:
        kept = await notes.read()
        broken.may_have_sent = bool(kept.get("publish")) and kept.get("finishing") == kept.get("publish")
        raise


def _account(creator: object) -> str:
    return f"@{word(creator, 'creator_username')}"


def _offers(creator: object, who: WhoCanSee) -> bool:
    return _PRIVACY[who] in entries(found(creator, "privacy_level_options"))


def _waits(account: str, post: Post) -> str:
    label = " Turn on TikTok's own label for AI there." if post.made_with_ai else ""
    return (
        f"The video waits in the TikTok inbox of {account} and is not public. Open it in the TikTok app and publish it "
        f"there. Its text did not go with it: copy it from this post, where `content base post show` gives it.{label}"
    )


def _length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _live(account: str, publish: str, number: str) -> Standing:
    if not number:
        return Standing(state="live", handle=f"{account}/{publish}")
    return Standing(
        state="live",
        handle=f"{account}/{publish}/{number}",
        address=f"https://www.tiktok.com/{account}/video/{number}",
        who_can_see="everyone",
    )


def _refused(reason: str, again: str, *, handle: str | None = None) -> Standing:
    return Standing(state="refused", reason=reason, again="never" if again == "never" else "later", handle=handle)
