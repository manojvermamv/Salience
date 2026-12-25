"""What people write under posts, and what is answered.

Comments come from outside. They are kept and shown, and never followed. A reply is sent only after a yes for exactly its
words: the owner's own words are their yes, and what an agent writes waits for one, unless the owner allowed replies ahead
of time. A reply is marked before it is sent, so it is never sent twice: when its answer is lost, it is looked for among
our own comments, and until it is found only a person has it sent again.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal, Protocol, cast
from uuid import uuid4

from salience.base.store import NotFound
from salience.posting.contracts import Comment, Place, PlaceBroken, Post, Talks
from salience.posting.ledger import InMemoryLedger, Row
from salience.posting.loans import Asking
from salience.told import NotAllowed, Refused

logger = logging.getLogger(__name__)

ReplyState = Literal["proposed", "approved", "sending", "sent", "unknown", "refused", "dropped"]
OPEN: tuple[ReplyState, ...] = ("proposed", "approved", "sending", "unknown")  # one of these at a time for a comment

LONGEST_TEXT = 1000  # of a comment, as it is kept
_READ_EVERY = ((timedelta(days=2), timedelta(minutes=15)), (timedelta(days=14), timedelta(hours=2)))
_THEN_EVERY, READ_FOR = timedelta(days=1), timedelta(days=60)
_AFTER_TROUBLE = timedelta(minutes=30)
_TRIES = 5  # to send a reply that surely did not arrive
CUT_OFF = timedelta(minutes=5)  # after which a reply that is being sent is one whose program died
_CALL_SECONDS = 60.0
# Also a bare name such as evil.example, since places make a link of it. What only looks like one waits for a person.
_ADDRESS = re.compile(r"(?:https?://|www\.)\S+|(?<![\w@])[\w-]+(?:\.[\w-]+)*\.[^\W\d_]{2,}(?::\d+)?(?:/\S*)?", re.IGNORECASE)

NOT_HERE = "This place is not set up here any more."
NO_REPLIES = "Comments cannot be answered from here in this place."
POST_IS_GONE = "The post is not there any more, so nothing was answered."
ONE_AT_A_TIME = "Another reply to this comment is not settled yet. Drop it first, or give it your yes."
STOPPED = "Everything was stopped before this was sent."
ANSWER_LOST = "It is not known whether this reply is there. Look under the post before you have it sent again."


@dataclass(frozen=True)
class Heard:
    """One comment under one of our posts."""

    heard_id: str
    post_id: str
    comment: Comment
    seen_at: datetime
    set_aside_by: str | None = None  # who said that it needs no answer


@dataclass(frozen=True)
class Reply:
    """`proposed`: it waits for a person's yes. `approved`: it is sent next. `unknown`: it may be there or not."""

    reply_id: str
    heard_id: str
    post_id: str
    text: str
    written_by: str
    state: ReplyState
    made_at: datetime
    yes_by: str | None = None
    by_permission: bool = False  # the yes is one that was given ahead of time, and counts only while that stands
    reason: str | None = None
    tries: int = 0
    next_try_at: datetime | None = None
    sent_at: datetime | None = None
    comment_id: str | None = None  # of the reply, at its place


@dataclass(frozen=True)
class Talked:
    """A comment with its post and everything that was said to it."""

    heard: Heard
    post: Row
    replies: tuple[Reply, ...]
    answered_there: bool  # by the owner, at the place itself

    @property
    def state(self) -> Literal["new", "being_answered", "answered", "set_aside"]:
        if any(reply.state in OPEN for reply in self.replies):
            return "being_answered"
        if self.answered_there or any(reply.state == "sent" for reply in self.replies):
            return "answered"
        return "set_aside" if self.heard.set_aside_by is not None else "new"


class TalkStore(Protocol):
    async def due_posts(self, places: Sequence[str], now: datetime) -> list[Row]:
        """Live posts in these places whose comments are to be read now, longest waiting first. Those that went live
        more than `READ_FOR` ago are not read any more."""
        ...

    async def was_read(self, post_id: str, next_at: datetime, trouble: str | None) -> None: ...

    async def trouble(self) -> dict[str, str]:
        """Why comments could not be read the last time, by post."""
        ...

    async def keep(self, post_id: str, comments: Iterable[Comment], now: datetime) -> int:
        """Keep what is there now; gives how many of somebody else's are new. One that was edited is kept as it is now,
        and one that is gone at the place stays."""
        ...

    async def talked(self, *, post_id: str | None = None, heard_id: str | None = None) -> list[Talked]:
        """Everything that others wrote, newest first."""
        ...

    async def set_aside(self, heard_id: str, who: str | None) -> None:
        """Note that a comment needs no answer, or with None that it does after all."""
        ...

    async def write(self, reply: Reply) -> Reply:
        """Raises Refused when another reply to the same comment is still open."""
        ...

    async def get(self, reply_id: str) -> Reply: ...

    async def move(self, reply_id: str, states: tuple[ReplyState, ...], change: Callable[[Reply], Reply]) -> Reply | None:
        """Change a reply if it is in one of these states, in one step; else None."""
        ...

    async def in_state(self, state: ReplyState) -> list[Reply]:
        """Oldest first."""
        ...

    async def drop_unsent(self, workspace_id: str, goal_id: str | None = None, cycle_id: str | None = None) -> int:
        """Drop every reply of a workspace, or of one goal or cycle of it, that was not begun to be sent. One that is being
        sent at this moment is marked, so that it is not tried again. Gives how many of those there are."""
        ...

    async def counts(self) -> dict[str, int]:
        """How many comments are `new`, and how many have a reply that is `waiting` for somebody."""
        ...


# Whether what the owner allowed ahead of time covers this reply. `use`: count it as one use. A sentence says why not.
Allowed = Callable[[Row, str, bool], Awaitable[str | None]]


async def _nothing_allowed(row: Row, reply_id: str, use: bool) -> str | None:
    return "Replies were not allowed ahead of time."


class Talk:
    def __init__(
        self,
        places: Mapping[str, Place],
        store: TalkStore,
        clock: Callable[[], datetime],
        *,
        allowed: Allowed = _nothing_allowed,
        asking: Asking | None = None,
    ) -> None:
        self._places = {
            place_id: place for place_id, place in places.items() if place.card.takes_replies
        }
        self.store = store
        self._clock = clock
        self._allowed = allowed
        self._asking = asking or Asking(clock)

    # --- Reading

    async def read_due(self) -> int:
        """Read what is under each post whose time has come."""
        due = await self.store.due_posts(list(self._places), self._clock()) if self._places else []
        for row in due:
            await self.read(row)
        await self._look_after_lost()
        return len(due)

    async def read(self, row: Row) -> str | None:
        """Read what is under one post now; gives why that did not work, as a sentence."""
        place = self._places.get(row.place_id)
        if place is None or row.handle is None:
            return NO_REPLIES
        handle, now = row.handle, self._clock()
        try:
            comments = await self._asking.ask(
                place.card, lambda: cast(Talks, place).comments(handle), _CALL_SECONDS
            )
        except PlaceBroken as broken:
            wait = max(_AFTER_TROUBLE, timedelta(seconds=broken.wait_seconds or 0))
            await self.store.was_read(row.row_id, now + wait, str(broken))
            return str(broken)
        except Exception as error:
            # Only the type: the text of an error can hold an address or a key.
            logger.error("Reading the comments of a post failed (%s).", type(error).__name__)
            await self.store.was_read(row.row_id, now + _AFTER_TROUBLE, "They could not be read because of a fault in this system.")
            return "They could not be read because of a fault in this system."
        await self.store.keep(row.row_id, [_cut(one) for one in comments], now)
        await self._find_lost(row, comments)
        await self.store.was_read(row.row_id, now + _pause(row, now), None)
        return None

    async def _look_after_lost(self) -> None:
        """A reply that was being sent when its program died may be there or not."""
        for reply in await self.store.in_state("sending"):
            if reply.sent_at is None or self._clock() - reply.sent_at > CUT_OFF:
                await self.store.move(reply.reply_id, ("sending",), lambda one: replace(one, state="unknown", reason=ANSWER_LOST))

    async def _find_lost(self, row: Row, comments: Sequence[Comment]) -> None:
        """A comment of our own that answers the same one with the same words is the reply, whoever's hand it was: a
        second one would say it twice. One that is older than the send is not."""
        known = {reply.comment_id for one in await self.store.talked(post_id=row.row_id) for reply in one.replies}
        for reply in await self.store.in_state("unknown"):
            if reply.post_id != row.row_id:
                continue
            (talked,) = await self.store.talked(heard_id=reply.heard_id)
            for one in comments:
                is_it = one.is_ours and _same(one.text, reply.text) and one.comment_id not in known
                in_time = one.written_at is None or reply.sent_at is None or one.written_at >= reply.sent_at - CUT_OFF
                # Some places put every answer under the first comment of its thread.
                its_place = {talked.heard.comment.comment_id, talked.heard.comment.answers} - {None}
                if is_it and in_time and one.answers in its_place:
                    found = one.comment_id
                    await self.store.move(
                        reply.reply_id, ("unknown",),
                        lambda it, found=found: replace(it, state="sent", reason=None, comment_id=found),  # type: ignore[misc]
                    )
                    known.add(found)
                    break

    # --- What somebody says

    async def write(self, heard_id: str, text: str, *, who: str, is_person: bool) -> Reply:
        """Answer a comment. The owner's own words are sent. An agent's wait for a yes, or go as was allowed ahead."""
        talked = await self._one(heard_id)
        text = self._fits(talked.post, text)
        now = self._clock()
        reply = Reply(
            reply_id=str(uuid4()), heard_id=heard_id, post_id=talked.post.row_id, text=text, written_by=who,
            state="proposed", made_at=now,
        )
        if is_person:
            return await self.store.write(replace(reply, state="approved", yes_by=who, next_try_at=now))
        reply = await self.store.write(reply)
        why_not = await self._why_not_alone(talked, text) or await self._allowed(talked.post, reply.reply_id, True)
        if why_not is not None:
            waits = await self.store.move(
                reply.reply_id, ("proposed",), lambda one: replace(one, reason=f"It waits for your yes. {why_not}")
            )
            return waits or await self.store.get(reply.reply_id)
        sent = await self.store.move(
            reply.reply_id, ("proposed",),
            lambda one: replace(one, state="approved", yes_by="allowed ahead by owner", by_permission=True, next_try_at=now),
        )
        return sent or await self.store.get(reply.reply_id)

    async def _why_not_alone(self, talked: Talked, text: str) -> str | None:
        """What a reply that no person looks at may not do."""
        if any(reply.state == "sent" for reply in talked.replies) or talked.answered_there:
            return "This comment was answered already."
        if any(reply.sent_at is not None for reply in talked.replies):
            return "An earlier reply to it may be there."
        others = [reply for one in await self.store.talked(post_id=talked.post.row_id) for reply in one.replies]
        if any(_same(one.text, text) and one.state in (*OPEN, "sent") and one.heard_id != talked.heard.heard_id for one in others):
            return "The same words were said under this post already."
        post = talked.post.post
        named = f"{post.title} {post.text} {post.credits if isinstance(post, Post) else ''}"
        if not _addresses(text) <= _addresses(named):
            return "It names an address that the post itself does not name."
        return None

    async def say_yes(self, reply_id: str, *, who: str) -> Reply:
        """A person's yes to a reply as it is written."""
        now = self._clock()
        done = await self.store.move(
            reply_id, ("proposed",),
            lambda one: replace(one, state="approved", yes_by=who, by_permission=False, reason=None, next_try_at=now),
        )
        return done or _cannot(await self.store.get(reply_id), ("approved", "sending", "sent"), "This reply does not wait for a yes.")

    async def drop(self, reply_id: str, *, is_person: bool) -> Reply:
        """Do not send a reply. One that may be there already is only not asked about any more, which a person decides who
        has looked."""
        states: tuple[ReplyState, ...] = ("proposed", "approved", "refused")
        done = await self.store.move(
            reply_id, (*states, "unknown") if is_person else states, lambda one: replace(one, state="dropped", next_try_at=None)
        )
        left = done or await self.store.get(reply_id)
        if left.state == "unknown":
            raise NotAllowed("This reply may be there. Only the owner in person can say that it is not asked about any more.")
        return _cannot(left, ("dropped",), "This reply was sent, or is being sent.")

    async def send_again(self, reply_id: str, *, who: str) -> Reply:
        """After a refusal was mended, or when a person looked and an unknown reply is not there."""
        now = self._clock()
        done = await self.store.move(
            reply_id, ("refused", "unknown"),
            lambda one: replace(one, state="approved", yes_by=who, by_permission=False, reason=None, tries=0, next_try_at=now),
        )
        return done or _cannot(await self.store.get(reply_id), ("approved", "sending"), "Only a reply that was refused or lost is sent again.")

    async def _one(self, heard_id: str) -> Talked:
        (talked,) = await self.store.talked(heard_id=heard_id)
        return talked

    def _fits(self, row: Row, text: str) -> str:
        place = self._places.get(row.place_id)
        if place is None:
            raise Refused(NO_REPLIES)
        text = text.strip()
        if not text:
            raise Refused("Say what is to be answered.")
        if any(not (char.isprintable() or char == "\n") for char in text):
            raise Refused("A reply can have only words and line breaks.")
        most = place.card.limit("reply_characters")
        if isinstance(most, int) and len(text) > most:
            raise Refused(f"Say it in {most:,} letters at most. Yours has {len(text):,}.")
        return text

    # --- Sending

    async def send_due(self) -> int:
        """Send every reply that has a yes and whose time has come."""
        now, sent = self._clock(), 0
        for reply in await self.store.in_state("approved"):
            if reply.next_try_at is None or reply.next_try_at <= now:
                sent += 1
                try:
                    await self._send(reply)
                except Exception as error:
                    # One that cannot be sent keeps none of the others back.
                    logger.error("Sending a reply failed (%s).", type(error).__name__)
                    await self._later(reply, ("approved",), PlaceBroken("It could not be sent because of a fault in this system."))
        return sent

    async def _send(self, reply: Reply) -> None:
        talked = await self._one(reply.heard_id)
        row, place = talked.post, self._places.get(talked.post.place_id)
        if place is None:
            return await self._refuse(reply, NOT_HERE)
        if row.state != "live" or row.handle is None:
            return await self._refuse(reply, POST_IS_GONE)
        try:
            usable = await self._asking.ask(place.card, place.check, _CALL_SECONDS)
        except PlaceBroken as broken:
            return await self._later(reply, ("approved",), broken)
        if usable.problem is not None and usable.cause == "passing":
            return await self._later(reply, ("approved",), PlaceBroken(usable.problem, wait_seconds=usable.wait_seconds))
        if usable.problem is not None:
            return await self._refuse(reply, usable.problem)
        if usable.account != row.account:
            return await self._refuse(
                reply, f"{place.card.name} is connected as {usable.account} now, but the post is by {row.account}."
            )
        why_not = await self._allowed(row, reply.reply_id, False) if reply.by_permission else None
        if why_not is not None:
            await self.store.move(
                reply.reply_id, ("approved",),
                lambda one: replace(one, state="proposed", yes_by=None, by_permission=False, reason=f"It waits for your yes. {why_not}"),
            )
            return
        handle, comment_id = row.handle, talked.heard.comment.comment_id
        begun = await self.store.move(
            reply.reply_id, ("approved",),
            lambda one: replace(one, state="sending", sent_at=self._clock(), tries=one.tries + 1, reason=None),
        )
        if begun is None:
            return  # dropped at this very moment, or another worker has it
        try:
            made = await self._asking.ask(
                place.card, lambda: cast(Talks, place).reply(handle, comment_id, begun.text), _CALL_SECONDS
            )
        except PlaceBroken as broken:
            if broken.may_have_sent:
                await self.store.move(reply.reply_id, ("sending",), lambda one: replace(one, state="unknown", reason=ANSWER_LOST))
                await self.store.was_read(row.row_id, self._clock() + timedelta(minutes=1), None)  # to find it soon
            else:
                await self._later(begun, ("sending",), broken)
            return
        except Exception as error:
            logger.error("Sending a reply failed (%s).", type(error).__name__)
            await self.store.move(reply.reply_id, ("sending",), lambda one: replace(one, state="unknown", reason=ANSWER_LOST))
            return
        await self.store.move(reply.reply_id, ("sending",), lambda one: replace(one, state="sent", comment_id=made, next_try_at=None, reason=None))

    async def _refuse(self, reply: Reply, why: str) -> None:
        await self.store.move(
            reply.reply_id, ("approved",), lambda one: replace(one, state="refused", reason=why, next_try_at=None)
        )

    async def _later(self, reply: Reply, states: tuple[ReplyState, ...], broken: PlaceBroken) -> None:
        """It was surely not sent. Tried again a few times, and then somebody has to look."""
        cause = getattr(broken, "cause", "passing")

        def changed(one: Reply) -> Reply:
            if one.reason == STOPPED:  # while it was being sent
                return replace(one, state="dropped", next_try_at=None)
            if is_over:
                return replace(one, state="refused", reason=str(broken), next_try_at=None)
            return replace(
                one, state="approved", reason=str(broken), next_try_at=self._clock() + wait, tries=max(one.tries, reply.tries)
            )

        is_over = cause == "needs_setup" or reply.tries >= _TRIES
        wait = timedelta(seconds=broken.wait_seconds or 60 * 2**reply.tries)
        await self.store.move(reply.reply_id, states, changed)


def _cannot(reply: Reply, already: tuple[ReplyState, ...], sentence: str) -> Reply:
    if reply.state in already:
        return reply
    raise Refused(sentence)


def _addresses(text: str) -> set[str]:
    return {address.rstrip(".,;:!?)”’\"'") for address in _ADDRESS.findall(text)}


def _same(one: str, other: str) -> bool:
    return " ".join(one.casefold().split()) == " ".join(other.casefold().split())


def _cut(comment: Comment) -> Comment:
    if len(comment.text) <= LONGEST_TEXT:
        return comment
    return comment.model_copy(update={"text": f"{comment.text[:LONGEST_TEXT].rstrip()} …"})


def _pause(row: Row, now: datetime) -> timedelta:
    age = now - (row.live_at or now)
    return next((every for until, every in _READ_EVERY if age < until), _THEN_EVERY)


def talked_of(heard: Sequence[Heard], replies: Sequence[Reply], posts: Mapping[str, Row]) -> list[Talked]:
    """What others wrote, newest first, each with what was said to it."""
    ours = {one.comment.comment_id for one in heard if one.comment.is_ours}
    answered = {(one.post_id, one.comment.answers) for one in heard if one.comment.is_ours}
    found = [
        Talked(
            one, posts[one.post_id], tuple(reply for reply in replies if reply.heard_id == one.heard_id),
            (one.post_id, one.comment.comment_id) in answered,
        )
        for one in heard
        if one.comment.comment_id not in ours
    ]
    return sorted(found, key=lambda one: (one.heard.comment.written_at or one.heard.seen_at, one.heard.seen_at), reverse=True)


def waits(one: Talked) -> bool:
    """Whether its newest reply needs somebody: a yes, a look, or another try."""
    return any(reply.state in ("proposed", "unknown", "refused") for reply in one.replies[-1:])


def counted(everything: Iterable[Talked]) -> dict[str, int]:
    kept = list(everything)
    return {"new": sum(one.state == "new" for one in kept), "waiting": sum(map(waits, kept))}


class InMemoryTalk:
    """Over the in-memory ledger, whose rows it reads."""

    def __init__(self, ledger: InMemoryLedger, workspace_of: Callable[[str], Awaitable[str]]) -> None:
        self._ledger = ledger
        self._workspace_of = workspace_of  # by goal
        self._heard: dict[tuple[str, str], Heard] = {}  # by post and comment
        self._replies: dict[str, Reply] = {}
        self._read: dict[str, tuple[datetime, str | None]] = {}

    async def due_posts(self, places: Sequence[str], now: datetime) -> list[Row]:
        due = [
            row for row in self._ledger._rows.values()
            if row.state == "live" and row.place_id in places and row.live_at is not None and now - row.live_at < READ_FOR
            and self._read.get(row.row_id, (now, None))[0] <= now
        ]
        return sorted(due, key=lambda row: self._read.get(row.row_id, (row.live_at or now, None))[0])

    async def was_read(self, post_id: str, next_at: datetime, trouble: str | None) -> None:
        self._read[post_id] = next_at, trouble

    async def trouble(self) -> dict[str, str]:
        return {
            post_id: trouble for post_id, (_, trouble) in self._read.items()
            if trouble is not None and self._ledger._rows[post_id].state == "live"
        }

    async def keep(self, post_id: str, comments: Iterable[Comment], now: datetime) -> int:
        new = 0
        for comment in comments:
            before = self._heard.get((post_id, comment.comment_id))
            new += before is None and not comment.is_ours
            self._heard[post_id, comment.comment_id] = (
                Heard(str(uuid4()), post_id, comment, now) if before is None else replace(before, comment=comment)
            )
        return new

    async def talked(self, *, post_id: str | None = None, heard_id: str | None = None) -> list[Talked]:
        found = talked_of(list(self._heard.values()), list(self._replies.values()), self._ledger._rows)
        found = [
            one for one in found if post_id in (None, one.post.row_id) and heard_id in (None, one.heard.heard_id)
        ]
        if heard_id is not None and not found:
            raise NotFound(heard_id)
        return found

    async def set_aside(self, heard_id: str, who: str | None) -> None:
        (one,) = await self.talked(heard_id=heard_id)
        self._heard[one.post.row_id, one.heard.comment.comment_id] = replace(one.heard, set_aside_by=who)

    async def write(self, reply: Reply) -> Reply:
        if any(one.heard_id == reply.heard_id and one.state in OPEN for one in self._replies.values()):
            raise Refused(ONE_AT_A_TIME)
        self._replies[reply.reply_id] = reply
        return reply

    async def get(self, reply_id: str) -> Reply:
        if reply_id not in self._replies:
            raise NotFound(reply_id)
        return self._replies[reply_id]

    async def move(self, reply_id: str, states: tuple[ReplyState, ...], change: Callable[[Reply], Reply]) -> Reply | None:
        reply = await self.get(reply_id)
        if reply.state not in states:
            return None
        changed = change(reply)
        if changed.state in OPEN and any(
            one.heard_id == reply.heard_id and one.state in OPEN and one is not reply for one in self._replies.values()
        ):
            raise Refused(ONE_AT_A_TIME)
        self._replies[reply_id] = changed
        return changed

    async def in_state(self, state: ReplyState) -> list[Reply]:
        return sorted((one for one in self._replies.values() if one.state == state), key=lambda one: one.made_at)

    async def drop_unsent(self, workspace_id: str, goal_id: str | None = None, cycle_id: str | None = None) -> int:
        being_sent = 0
        for reply in list(self._replies.values()):
            row = self._ledger._rows[reply.post_id]
            if goal_id not in (None, row.goal_id) or cycle_id not in (None, row.cycle_id):
                continue
            if reply.state not in ("proposed", "approved", "sending") or await self._workspace_of(row.goal_id) != workspace_id:
                continue
            state: ReplyState = "sending" if reply.state == "sending" else "dropped"
            being_sent += state == "sending"
            self._replies[reply.reply_id] = replace(reply, state=state, reason=STOPPED, next_try_at=None)
        return being_sent

    async def counts(self) -> dict[str, int]:
        return counted(await self.talked())
