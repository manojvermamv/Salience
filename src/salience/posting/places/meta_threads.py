"""Threads, the network of Meta: posts of words and threads of several, by the Threads API. (`threads.py` beside this
file is something else: what all places share that let several posts hang together.)

Words are put into a container first, which is no post yet and runs out after a day. A second call publishes it. When the
answer to that call is lost, or says that it failed, the container is asked: "If the status is PUBLISHED, the post has
already been published. Sending the request again with the same creation_id doesn't publish it again. Instead, it returns
the ID of the existing post." So one part has one container for as long as that can be a post, and never makes two.
https://developers.facebook.com/documentation/threads/troubleshooting

Meta's label for AI goes on the container, as `is_made_with_ai`. No answer of the API tells whether a post has it, so a
post for which the field is refused is not made without it.
https://developers.facebook.com/documentation/threads/posts#label-ai-generated-content

Who can see a post is not certain. An account that is a tester of the owner's app can post without Meta's review, and no
page about Threads says who sees that. The page about apps in general says: "Any data generated while an app is in
Development mode, such as test posts, can only be seen by role users." The posts of a private profile are for its
followers, and the API does not tell whether a profile is private. So a post is called public only when the owner has
looked and says so. https://developers.facebook.com/documentation/development/build-and-test/app-modes

Pictures and videos are fetched by Threads from a public address, which this installation does not have. Comments are left
out: an app without Meta's review may be shown the replies of its testers only, and then an empty list would be no promise
that there are none.

All pages were read on 2026-12-26. They name no codes of errors, so those of Meta's Graph API are taken.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from salience.posting.contracts import (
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
from salience.posting.kinds import part_note
from salience.posting.places.meta import Graph, NoRight, error_code, honest, may_tag
from salience.posting.places.outside import Trouble, entries, found, paragraphs, secret, whole, word
from salience.posting.places.threads import TakeBack, missing, not_there, partly, put_there, take_all_back, there

_NAME = "Threads"
_HOST = "graph.threads.com"
_VERSION = "v1.0"
_SECRETS = ("THREADS_TOKEN",)

_DOCS = "https://developers.facebook.com/documentation/threads"
_READ_ON = date(2026, 12, 26)
_TEXT = 500
_LINKS = 5
_POSTS_A_DAY = 250

# A container that was not published says so for 24 hours after it was made, and none is made before the first send. An hour
# of that is enough: what a container still tells after it is found by looking, and when it tells nothing, the owner
# should not have to wait a day to hear of it.
_SAME_KEY = timedelta(hours=1)
# How long a container may go on saying that it is not published after it was asked for. Meta advises to ask "for no more
# than 5 minutes".
_SETTLED_AFTER = timedelta(minutes=5)

# Each right, and a free question that Threads answers only with it. Meta's page for inspecting a token would tell all of
# them at once, but takes the token in the address, where it could be written down on the way.
_RIGHTS: tuple[tuple[str, str, Mapping[str, str]], ...] = (
    ("threads_content_publish", "threads_publishing_limit", {"fields": "quota_usage"}),
    ("threads_manage_replies", "threads_publishing_limit", {"fields": "reply_quota_usage"}),  # a thread's later parts
    ("threads_delete", "threads_publishing_limit", {"fields": "delete_quota_usage"}),
    ("threads_read_replies", "replies", {"fields": "id", "limit": "1"}),  # to find a thread's later parts again
)

_AI_LABEL = "Made with AI."
_NO_FILES = (
    "Threads fetches videos and pictures from a public address, and this installation has none for its files. "
    "Only words can be posted there."
)
_ONLY_EVERYONE = "Threads cannot be told to show a post to fewer people than the profile does."
_WHO_SEES_IT = (
    "It is not certain who can see this post. While your app is in development, perhaps only its testers can, and the "
    "posts of a private profile are for its followers. Open the post in a browser where you are not signed in. "
    "If you see it there, set THREADS_SEEN_BY to everyone."
)
_OTHER_ACCOUNT = "The post is on another Threads account than the one connected now."
_LOST = "The last answer from Threads was lost, and it does not say which post that call made."
_NOT_SHOWN = "Threads does not show this post, and may still have it."

_ADDRESS = re.compile(r"https://(?:www\.)?threads\.(?:com|net)/@([\w.]+)/post/([\w-]+)/?(?:[?#].*)?", re.ASCII)
_LINK = re.compile(r"(?:https?://|(?<![\w./@-])www\.)[^\s<>\"]+", re.IGNORECASE)
_PAGES = 5  # of 100 posts each, looked through for one that is not found by its number
_ITEM = "id,permalink,text,timestamp"


class MetaThreads:
    """`test_url` is a stand-in on this machine. `pause_seconds` lies before each question whether a container is ready:
    Meta advises to wait about 30 seconds before it is published. `patience_seconds` is how long one part waits."""

    def __init__(
        self,
        settings: Mapping[str, str],
        *,
        test_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        pause_seconds: float = 30.0,
        patience_seconds: float = 300.0,
    ) -> None:
        self._token = secret(settings, "THREADS_TOKEN")
        self._seen_by_everyone = settings.get("THREADS_SEEN_BY", "").strip().lower() == "everyone"
        self._graph = Graph(
            _NAME, self._token, self.card.hosts, test_url=test_url, home=_HOST, version=_VERSION, scheme="Bearer"
        )
        self._clock = clock
        self._pause_seconds = pause_seconds
        self._patience_seconds = patience_seconds

    @property
    def card(self) -> PlaceCard:
        def limit(name: str, value: int | tuple[str, ...], page: str) -> Limit:
            return Limit.model_validate(
                {"name": name, "value": value, "source_url": f"{_DOCS}/{page}", "checked_on": _READ_ON}
            )

        return PlaceCard(
            place_id="threads",
            version=_VERSION,
            name=_NAME,
            limits=(
                limit("post_characters", _TEXT, "posts#limitations"),
                limit("posts_a_day", _POSTS_A_DAY, "overview#posts"),
                # No field of a container narrows who sees the post, except to countries.
                limit("who_can_see", ("everyone",), "reference/publishing"),
            ),
            same_key_seconds=int(_SAME_KEY.total_seconds()),
            can_take_down=True,
            gives_numbers=True,
            judged_by="views",
            has_ai_label=True,
            takes_video=False,
            takes_text=True,
            takes_threads=True,
            price_micros=0,
            secrets=_SECRETS,
            hosts=(_HOST,),
        )

    async def aclose(self) -> None:
        await self._graph.web.aclose()

    async def check(self) -> Usable:
        lacking = []
        try:
            _, name = await self._account()
            for right, path, asked in _RIGHTS:
                try:
                    await self._graph.read(f"/me/{path}", **asked)
                except NoRight:
                    lacking.append(right)
        except Trouble as trouble:
            return trouble.usable()
        if lacking:
            return Usable(problem=_lacks(lacking), cause="needs_setup")
        return Usable(account=name)

    # --- Videos, which cannot go there

    def shown(self, post: Post) -> Shown:
        text = paragraphs(post.title, post.text, _AI_LABEL if post.made_with_ai else "", post.credits)
        return Shown(title=None, text=text, title_length=0, text_length=_length(text))

    async def problems(self, post: Post) -> tuple[str, ...]:
        return (_NO_FILES,)

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        return _refused(_NO_FILES)

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        if handle is not None:
            return await self._where(handle)
        await self._account()
        return Standing(state="not_there")  # no video was ever sent

    # --- How words read

    def shown_words(self, words: Words) -> ShownWords:
        first, *rest = words.parts
        # The text says it beside Meta's label, as in the other places of Meta.
        parts = (paragraphs(first, _AI_LABEL if words.made_with_ai else ""), *rest)
        return ShownWords(parts=parts, lengths=tuple(map(_length, parts)))

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        said = []
        for number, text in enumerate(words.parts, 1):
            links = len({link.rstrip(".,;:!?)]}'\"") for link in _LINK.findall(text)})
            if links > _LINKS:
                which = "The post" if len(words.parts) == 1 else f"Part {number} of the thread"
                said.append(f"{which} has {links} links; Threads allows {_LINKS}.")
        if any(map(may_tag, words.parts)):
            said.append("The text may tag somebody with @, and Threads would tell them.")
        return tuple(said)

    # --- Sending

    async def send_words(self, words: Words, key: str, notes: Notes) -> Standing:
        if words.who_can_see != "everyone":
            return _refused(_ONLY_EVERYONE)
        parts = self.shown_words(words).parts

        async def ready(text: str, before: tuple[str, ...]) -> Standing | None:
            if not before and not await self._has_room(len(parts)):
                sentence = "Threads takes no more posts from this account today."
                return Standing(state="refused", reason=sentence, again="later", wait_seconds=3_600)
            return await self._ready(text, before, words.made_with_ai, notes)

        async def make(part_key: str, text: str, before: tuple[str, ...]) -> str | Standing:
            return await self._publish(len(before) + 1, notes)

        async with honest(notes, "asked", part_note(1)):
            standing = await self._settle(parts, notes)
            if standing is not None:
                return standing
            account, _ = await self._account()
            await notes.write("account", account)
            made = await put_there(parts, key, notes, _NAME, make=make, take_back=self._back(notes), ready=ready)
            if isinstance(made, Standing):
                return made
            handle = f"{account}/{' '.join(made)}"
            try:
                standing = await self._where(handle)
            except PlaceBroken:
                standing = None
            # The posts are made, also when Threads cannot show them yet.
            return standing if standing is not None and standing.state == "live" else self._live(handle, None)

    async def _has_room(self, count: int) -> bool:
        """Whether the day has room for all parts, so that no thread is cut off by it. Later parts count as replies."""
        fields = "quota_usage,config" + (",reply_quota_usage,reply_config" if count > 1 else "")
        first = next(iter(entries((await self._graph.read("/me/threads_publishing_limit", fields=fields)).get("data"))), None)

        def left(used: str, most: str) -> int:
            taken, total = whole(first, used), whole(first, most, "quota_total")
            return count if taken is None or total is None else total - taken

        return left("quota_usage", "config") >= 1 and left("reply_quota_usage", "reply_config") >= count - 1

    async def _ready(self, text: str, before: tuple[str, ...], made_with_ai: bool, notes: Notes) -> Standing | None:
        """Have a container that can be published for this part. The one that is noted is used for as long as it can be."""
        number = len(before) + 1
        container = _of_part(await notes.read(), "container", number)
        status = None if container is None else await self._status(container)
        if container is None or status not in ("FINISHED", "PUBLISHED", "IN_PROGRESS"):
            made = await self._contain(text, before, made_with_ai)
            if isinstance(made, Standing):
                return made
            container, status = made, "IN_PROGRESS"
            await notes.write("container", f"{number} {container}")
        loop = asyncio.get_running_loop()
        until = loop.time() + self._patience_seconds
        while status == "IN_PROGRESS":
            if loop.time() >= until:
                raise Trouble("Threads is still working on the post.")
            await asyncio.sleep(self._pause_seconds)
            status = await self._status(container)
        if status in ("FINISHED", "PUBLISHED"):  # published only by a call that Threads said had failed
            return None
        await notes.write("container", "")
        if status == "ERROR":
            return _refused("Threads could not make a post of these words.")
        raise Trouble("Threads no longer has the words that were sent to it.")

    async def _contain(self, text: str, before: tuple[str, ...], made_with_ai: bool) -> str | Standing:
        form = {"media_type": "TEXT", "text": text}
        if made_with_ai:
            form["is_made_with_ai"] = "true"
        if before:
            form["reply_to_id"] = before[-1]
        answer = await self._graph.ask("POST", "/me/threads", form=form)
        if error_code(answer) is not None:
            if before and await self._item(before[-1]) is None:
                sentence = "A part of the thread was taken down while the rest was on its way."
                return Standing(state="refused", reason=sentence, again="later")
            return _refused("Threads did not accept the words.")
        number = word(self._graph.data(answer), "id")
        if number is None or not number.isdigit():
            raise self._graph.web.unreadable()
        return number

    async def _publish(self, number: int, notes: Notes) -> str | Standing:
        """Ask once for the part's container to be published. An error is not believed before the container was asked:
        a sister network has answered with an error and made the comment all the same."""
        container = _of_part(await notes.read(), "container", number)
        if container is None:
            raise self._graph.web.unreadable()
        await notes.write("asked", f"{number} {self._clock().isoformat()}")  # from here on there can be a post
        try:
            answer = await self._graph.ask("POST", "/me/threads_publish", form={"creation_id": container})
        except Trouble as trouble:
            trouble.may_have_sent = trouble.sent
            if not trouble.sent:
                await notes.write("asked", "")
            raise
        post = word(answer.data, "id")
        if answer.status == 200 and post is not None:
            return post
        try:
            status = await self._status(container)
            if status == "PUBLISHED":
                return await self._published(container)
            if error_code(answer) is None or status not in ("FINISHED", "ERROR"):
                raise self._graph.web.unreadable()
        except PlaceBroken as broken:
            broken.may_have_sent = True
            raise
        # Both say no. The container stays noted when it can still be used, so that no second one is made beside it.
        await notes.write("asked", "")
        if status == "ERROR":
            await notes.write("container", "")
            return _refused("Threads could not make a post of these words.")
        return Standing(state="refused", reason="Threads did not publish the post.", again="later")

    async def _published(self, container: str) -> str:
        """The number of the post that a container became. Only for one that says PUBLISHED: then the same call "doesn't
        publish it again", and nothing else tells the number."""
        post = word(
            self._graph.data(await self._graph.ask("POST", "/me/threads_publish", form={"creation_id": container})), "id"
        )
        if post is None:
            raise self._graph.web.unreadable()
        return post

    async def _status(self, container: str) -> str | None:
        """What a container says of itself, or None when Threads does not know it."""
        answer = await self._graph.ask("GET", f"/{container}", params={"fields": "status"})
        if error_code(answer) == 100:
            return None
        status = word(self._graph.data(answer), "status")
        if status is None:
            raise self._graph.web.unreadable()
        return status

    def _back(self, notes: Notes) -> TakeBack:
        async def take_back(number: str) -> bool:
            await notes.write("asked", "")
            await notes.write("container", "")  # it may answer a post that is gone in a moment
            return await self._delete(number)

        return take_back

    async def take_back_words(self, words: Words, key: str, notes: Notes) -> Standing:
        parts = self.shown_words(words).parts
        async with honest(notes, "asked", part_note(1)):
            standing = await self._settle(parts, notes)
            if standing is not None:
                return standing
            if len(await there(notes, len(parts))) == len(parts):
                return await self.look_words(words, key, notes, None, self._clock())
            return await take_all_back(len(parts), notes, _NAME, take_back=self._back(notes))

    # --- A call whose answer was lost

    async def _settle(self, parts: Sequence[str], notes: Notes) -> Standing | None:
        """Find out what became of the last try, and note the post if it made one. Gives a Standing when nobody can tell,
        and then nothing may be sent or taken back."""
        if await self._is_of_another(notes):
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        tried = await self._last_try(len(parts), notes)
        if tried == "unclear":
            return await self._cannot_tell(parts, notes)
        if tried == "made":
            number = len(await there(notes, len(parts))) + 1
            container = _of_part(await notes.read(), "container", number) or ""
            await notes.write(part_note(number), await self._published(container))
        await not_there(notes)  # nothing is in doubt any more, so a no that comes now takes back all of it
        return None

    async def _last_try(self, count: int, notes: Notes) -> Literal["nothing", "made", "unclear"]:
        """Whether the part after those that are noted was published. Only asks."""
        kept, number = await notes.read(), len(await there(notes, count)) + 1
        asked, container = _of_part(kept, "asked", number), _of_part(kept, "container", number)
        if asked is None:
            return "nothing"
        status = None if container is None else await self._status(container)
        if status == "PUBLISHED":
            return "made"
        if status in ("FINISHED", "IN_PROGRESS") and self._clock() - datetime.fromisoformat(asked) < _SETTLED_AFTER:
            raise Trouble("Threads may still be at work on the last call.")
        if status not in ("FINISHED", "EXPIRED"):
            return "unclear"
        await notes.write("asked", "")
        return "nothing"

    async def _cannot_tell(self, parts: Sequence[str], notes: Notes) -> Standing:
        """What to say of a part that may be there, with the posts that could be it."""
        ids = await there(notes, len(parts))
        asked = _of_part(await notes.read(), "asked", len(ids) + 1)
        since = self._clock() if asked is None else datetime.fromisoformat(asked)
        items, _ = await self._own("replies" if ids else "threads", since=since - timedelta(minutes=5))  # clocks differ
        alike = [
            each for each in items
            if _reads(each) == _bare(parts[len(ids)]) and (not ids or word(each, "replied_to", "id") == ids[-1])
        ]
        could_be = tuple(filter(None, (word(each, "permalink") for each in alike)))[:5]
        if not ids:
            return Standing(state="unknown", could_be=could_be, reason=_LOST)
        only = await self._only(ids, len(parts), why="The answer to the next one was lost, so it may be there too.")
        return only.model_copy(update={"could_be": (*only.could_be, *could_be)[:5]})

    async def _only(self, ids: Sequence[str], of: int, *, why: str = "") -> Standing:
        return partly(_NAME, len(ids), of, why=why, address=word(await self._item(ids[0]), "permalink"))

    async def _is_of_another(self, notes: Notes) -> bool:
        """Whether the notes are about posts of another account, which this one may not see."""
        account, _ = await self._account()
        return (await notes.read()).get("account", account) != account

    # --- Looking

    async def look_words(
        self, words: Words, key: str, notes: Notes, handle: str | None, since: datetime
    ) -> Standing:
        parts = self.shown_words(words).parts
        async with honest(notes, "asked", part_note(1)):
            if handle is not None:
                return await self._where(handle, parts)
            if await self._is_of_another(notes):
                return Standing(state="unknown", reason=_OTHER_ACCOUNT)
            tried = await self._last_try(len(parts), notes)
            if tried != "nothing":
                # Of a post that was made only the number is missing. The next send gets it, and makes no second one.
                standing = await self._cannot_tell(parts, notes)
                return standing.model_copy(update={"can_go_on": tried == "made"})
            ids = await there(notes, len(parts))
            if len(ids) == len(parts):
                return await self._where(f"{(await self._account())[0]}/{' '.join(ids)}")
            if ids:
                return (await self._only(ids, len(parts))).model_copy(update={"can_go_on": True})
            return Standing(state="not_there")  # nothing was published, as that is noted first

    async def _where(self, handle: str, parts: Sequence[str] = ()) -> Standing:
        """`parts` is what should be there, when the handle may name only the first post of it."""
        account, name = await self._account()
        if handle.partition("/")[0] not in (account, name.lower()):
            return Standing(state="unknown", reason=_OTHER_ACCOUNT)
        ids, searched_all = await self._numbers_in(handle)
        if not ids:
            return Standing(state="not_there") if searched_all else Standing(state="unknown", reason=_NOT_SHOWN)
        if len(ids) < len(parts):
            ids = await self._with_the_rest(ids, parts)
        items = [item for item in [await self._item(number) for number in ids] if item is not None]
        if not items:
            gone = await self._are_gone(ids)
            return Standing(state="not_there") if gone else Standing(state="unknown", reason=_NOT_SHOWN)
        count = max(len(ids), len(parts))
        lacks = missing(_NAME, len(items), count) if len(items) < count else ""
        # The handle goes on naming every part, so that whichever is there is taken down with the others.
        return self._live(f"{account}/{' '.join(ids)}", word(items[0], "permalink"), lacks)

    def _live(self, handle: str, address: str | None, lacks: str = "") -> Standing:
        reason = " ".join(filter(None, [lacks, "" if self._seen_by_everyone else _WHO_SEES_IT]))
        return Standing(
            state="live",
            handle=handle,
            address=address,
            who_can_see="everyone" if self._seen_by_everyone else None,
            reason=reason or None,
        )

    async def _numbers_in(self, handle: str) -> tuple[list[str], bool]:
        """The numbers of the posts that a handle names. An address does not hold one, so its post is looked for among
        those of the account; the second value tells whether these were all of them."""
        rest = handle.partition("/")[2]
        if not rest.startswith("link:"):
            return rest.split(), False
        items, searched_all = await self._own("threads")
        code = rest.removeprefix("link:")
        for item in items:
            address, number = _ADDRESS.fullmatch(word(item, "permalink") or ""), word(item, "id")
            if address is not None and address[2] == code and number is not None:
                return [number], searched_all
        return [], searched_all

    async def _with_the_rest(self, ids: list[str], parts: Sequence[str]) -> list[str]:
        """The posts and those that follow them in the thread, up to the first that cannot be told for sure."""
        items, _ = await self._own("replies")
        for text in parts[len(ids) :]:
            fitting = [
                number for each in items
                if word(each, "replied_to", "id") == ids[-1]
                and _reads(each) == _bare(text)
                and (number := word(each, "id")) is not None
            ]
            if len(fitting) != 1:
                break
            ids = [*ids, fitting[0]]
        return ids

    async def _item(self, number: str) -> dict[str, Any] | None:
        answer = await self._graph.ask("GET", f"/{number}", params={"fields": _ITEM})
        if error_code(answer) == 100:  # gone, or not to be seen; the lists of the account tell which
            return None
        return self._graph.data(answer)

    async def _are_gone(self, ids: Sequence[str]) -> bool:
        """Whether the account's whole lists, of posts and of replies, have none of these."""
        for kind in ("threads", "replies"):
            items, searched_all = await self._own(kind)
            if not searched_all or any(word(each, "id") in ids for each in items):
                return False
        return True

    async def _own(self, kind: str, *, since: datetime | None = None) -> tuple[list[object], bool]:
        """What the account posted, or replied, newest first, and whether this is all of it."""
        asked = {"fields": f"{_ITEM},replied_to" if kind == "replies" else _ITEM, "limit": "100"}
        if since is not None:
            asked["since"] = str(int(since.timestamp()))
        items: list[object] = []
        for _ in range(_PAGES):
            page, cursor = await self._graph.page(f"/me/{kind}", **asked)
            items += page
            if cursor is None:
                return items, True
            asked["after"] = cursor
        return items, False

    def handle_at(self, address: str) -> str | None:
        post = _ADDRESS.fullmatch(address)
        return None if post is None else f"@{post[1].lower()}/link:{post[2]}"

    async def remove(self, handle: str) -> Standing:
        standing = await self._where(handle)
        if standing.state == "not_there":
            return Standing(state="removed")
        if standing.handle is None:
            return standing
        # The last part first, so that none is left under one that is gone.
        gone = [await self._delete(number) for number in reversed(standing.handle.partition("/")[2].split())]
        if all(gone):
            return Standing(state="removed")
        after = await self._where(standing.handle)
        return after.model_copy(update={"reason": "Threads still has the post."}) if after.state == "live" else after

    async def _delete(self, number: str) -> bool:
        """Take one post down. True only when Threads says that it is gone."""
        answer = await self._graph.ask("DELETE", f"/{number}")
        if error_code(answer) != 100:
            self._graph.data(answer)
        if await self._item(number) is not None:
            return False
        return found(answer.data, "success") is True or await self._are_gone([number])

    async def numbers(self, handle: str) -> Numbers:
        """Of a thread, the numbers of its first post. Its replies are all under it, without the thread's own parts."""
        ids, _ = await self._numbers_in(handle)
        if not ids:
            raise Trouble(_NOT_SHOWN)
        counted: dict[str, int | None] = {}
        try:  # needs the right threads_manage_insights, which posting does not
            data = await self._graph.read(f"/{ids[0]}/insights", metric="views,likes,replies,reposts")
        except Trouble as trouble:
            if trouble.cause != "needs_setup":
                raise
        else:
            for metric in entries(data.get("data")):
                first = next(iter(entries(found(metric, "values"))), None)
                counted[word(metric, "name") or ""] = whole(first, "value")
        replies = counted.get("replies")
        return Numbers(
            read_at=self._clock(),
            views=counted.get("views"),
            likes=counted.get("likes"),
            comments=None if replies is None else max(0, replies - (len(ids) - 1)),
            shares=counted.get("reposts"),
        )

    async def there_since(self, handle: str) -> datetime | None:
        ids, _ = await self._numbers_in(handle)
        try:
            return datetime.fromisoformat(word(await self._item(ids[0]), "timestamp") or "") if ids else None
        except ValueError:
            return None

    # --- Asking

    async def _account(self) -> tuple[str, str]:
        """The connected account's number and its name. Every call begins with it, so that a token that is missing, old or
        of another account is found out first."""
        if not self._token:
            raise Trouble("Threads is not connected yet. Put an access token in THREADS_TOKEN.", "needs_setup")
        try:
            data = await self._graph.read("/me", fields="id,username")
        except NoRight:
            raise Trouble(_lacks(["threads_basic"]), "needs_setup") from None
        except Trouble as trouble:
            if trouble.cause != "needs_setup":
                raise
            sentence = "Threads no longer accepts the access token. One lasts 60 days: make a new one for THREADS_TOKEN."
            raise Trouble(sentence, "needs_setup") from None
        number, name = word(data, "id"), word(data, "username")
        if number is None or name is None:
            raise self._graph.web.unreadable()
        return number, f"@{name}"


def _lacks(rights: Sequence[str]) -> str:
    one = len(rights) == 1
    return (
        f"The access token for Threads lacks the right{'' if one else 's'} {' and '.join(rights)}. "
        f"Add {'it' if one else 'them'} to your app at Meta and make a new token."
    )


def _refused(sentence: str) -> Standing:
    return Standing(state="refused", reason=sentence, again="never")


def _of_part(kept: Mapping[str, str], name: str, number: int) -> str | None:
    """What is noted under a name for this part of the thread, and not for another one."""
    of, _, value = kept.get(name, "").partition(" ")
    return value if of == str(number) and value else None


def _length(text: str) -> int:
    """How long Threads counts a text to be, or a little longer. "Emojis are counted as the number of UTF-8 bytes"; the
    page does not say what else is one character, so every sign counts, also a mark on a letter."""
    return sum(len(char.encode()) if _is_of_an_emoji(char) else 1 for char in text)


def _is_of_an_emoji(char: str) -> bool:
    """A picture, or what joins or colours pictures. Plain letters of some scripts have joiners too and count longer."""
    return unicodedata.category(char) in ("So", "Sm", "Sk", "Cf", "Me") or char in "\ufe0f‼⁉〰ℹ"


def _reads(item: object) -> str:
    return _bare(word(item, "text") or "")


def _bare(text: str) -> str:
    """A text without what Threads may change: spaces, and the hash sign of the word that it makes the post's topic."""
    return "".join(unicodedata.normalize("NFC", text).replace("#", "").split())
