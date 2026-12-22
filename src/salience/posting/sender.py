"""Puts each planned post in its place once, finds out what became of it, and takes it down when asked.

The rule everything here follows: a row that is `planned` is known not to be in the place, and one that is `sending`
may be. Only the first is sent freely. The second is looked for first, and sent again only when the place says that it
is not there, or while the place itself promises that the same key cannot make a second post.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal, NamedTuple, TypeVar
from urllib.parse import urlsplit

from salience.base.store import utcnow
from salience.posting import rules
from salience.posting.contracts import Place, PlaceBroken, PlaceCard, Post, Standing
from salience.posting.ledger import (
    LATEST,
    STOPPED,
    InTheWay,
    Ledger,
    LoanLost,
    Notice,
    Purpose,
    Row,
    cancelled,
    file_digest,
    new_key,
    post_digest,
)

logger = logging.getLogger(__name__)
T = TypeVar("T")

FIRST_WAITS = (5.0, 15.0, 60.0)  # seconds between looks that change nothing
EVERY = 300.0  # and from then on
TRY_AGAIN_AFTER = (timedelta(hours=1), timedelta(hours=2), timedelta(hours=4))
SLOW = timedelta(hours=6)
DAY = timedelta(days=1)
# About an hour of tries or looks. Nothing is given up after less, also when the system was off for days before.
MANY = 15

NOT_SET_UP = "This place is not set up here."
SOME_PLACE = "the place it was sent to"
NEW_TIME = "Give it a new time to send it."


@dataclass(frozen=True)
class Problem:
    """Why a post cannot go to a place now. `passing`: it may be over by itself in a while."""

    place_id: str
    sentence: str
    passing: bool = False


class _Obstacle(NamedTuple):
    sentence: str
    # `final`: this post is not sent there. `setup`: the owner has something to do. `passing`: wait.
    kind: Literal["final", "setup", "passing"]
    wait_seconds: float | None = None


class _Notes:
    """A place's notes for one row, written to the ledger before the place goes on."""

    def __init__(self, ledger: Ledger, row: Row) -> None:
        self._ledger = ledger
        self._row = row
        self._kept = dict(row.notes)

    async def read(self) -> dict[str, str]:
        return dict(self._kept)

    async def write(self, name: str, value: str) -> None:
        await self._ledger.note(self._row, name, value)
        self._kept[name] = value


class Sender:
    """`send_seconds` and `call_seconds` limit one send and any other call to a place; loans are always longer.

    Several senders can work on one ledger, and `send_due` can be called again while an earlier call still sends.
    """

    def __init__(
        self,
        places: Mapping[str, Place],
        ledger: Ledger,
        clock: Callable[[], datetime] = utcnow,
        *,
        send_seconds: float = 1800.0,
        call_seconds: float = 60.0,
        at_once: int = 4,
    ) -> None:
        self._places = places
        self._ledger = ledger
        self._clock = clock
        self._send_seconds = send_seconds
        self._call_seconds = call_seconds
        # The longest row of calls under one loan is five: to take a post down, and look before and after.
        self._loan = 6 * call_seconds
        self._at_once = at_once

    # --- What others call

    async def preflight(self, post: Post, place_ids: Iterable[str]) -> tuple[Problem, ...]:
        """Everything known now that would keep the post out of these places. Free, and sends nothing."""
        found = await asyncio.gather(*(self._problems(post, place_id) for place_id in dict.fromkeys(place_ids)))
        return tuple(problem for problems in found for problem in problems)

    async def send_due(self) -> int:
        """Send what is due, and look after sends that were cut off; returns how many rows were dealt with."""
        return await self._work_on("send", self._send_turn)

    async def look_due(self) -> int:
        """Ask after posts that are not settled yet. Never sends; returns how many rows were dealt with."""
        return await self._work_on("look", self._look_turn)

    async def look(self, row_id: str) -> Row:
        """Ask the place now where a post stands, also a live one. Never sends."""
        await self._lend(row_id, "look", self._look_turn)
        return await self._ledger.get(row_id)

    async def cancel(self, row_id: str) -> Row:
        """Do not send a planned post. One that was sent, or may have been, stays as it is."""
        sentence = "This was cancelled before the video was sent."
        await self._ledger.change(row_id, ("planned",), lambda row: cancelled(row, sentence))
        return await self._ledger.get(row_id)

    async def take_down(self, row_id: str) -> Row:
        """Take a post down. It is `removed` once the place no longer has it; until then `look_due` goes on."""
        now = self._clock()

        def begin(row: Row) -> Row:
            cannot = self._cannot_take_down(row)
            if cannot is not None:
                return replace(row, reason=cannot)
            return replace(row, state="removing", reason=None, looks=0, next_look_at=now)

        await self._ledger.change(row_id, ("delivered", "live"), begin)
        if (await self._ledger.get(row_id)).state == "removing":
            await self._lend(row_id, "look", self._look_turn)
        return await self._ledger.get(row_id)

    def _cannot_take_down(self, row: Row) -> str | None:
        place = self._places.get(row.place_id)
        if place is None:
            return NOT_SET_UP
        name = place.card.name
        if not place.card.can_take_down:
            return f"{name} does not let posts be taken down from here. Please take it down there."
        if row.handle is None:
            return (
                f"You named this post yourself, so {name} cannot be asked to take it down. Please take it down there."
            )
        return None

    async def settle_unknown(self, row_id: str, *, address: str | None) -> Row:
        """The owner's answer about an unknown post: where it is, or None when it is not there.

        Not there allows one new send, now, with a new key and without the notes of the old one.
        """
        if address is not None and not _is_address(address):
            raise ValueError("Give the whole address of the post, starting with https:// or http://.")
        now = self._clock()

        def settle(row: Row) -> Row:
            row = replace(row, address=address, handle=None, who_can_see=None, reason=None, looks=0)
            if address is not None:
                return replace(row, state="live", live_at=now, next_look_at=None)
            # Its planned time is over and done with: the owner wants it sent now.
            return replace(
                row, state="planned", key=new_key(), planned_at=now, send_at=None, next_look_at=now, tries=0
            )

        await self._ledger.change(row_id, ("unknown",), settle)
        return await self._ledger.get(row_id)

    # --- Lending rows and calling places

    async def _work_on(self, purpose: Purpose, turn: Callable[[Row], Awaitable[None]]) -> int:
        gate = asyncio.Semaphore(self._at_once)

        async def one(row_id: str) -> bool:
            async with gate:
                return await self._lend(row_id, purpose, turn, only_if_due=True)

        return sum(await asyncio.gather(*(one(id_) for id_ in await self._ledger.due(purpose, self._clock()))))

    async def _lend(
        self, row_id: str, purpose: Purpose, turn: Callable[[Row], Awaitable[None]], *, only_if_due: bool = False
    ) -> bool:
        try:
            row = await self._ledger.take(row_id, self._loan, to=purpose)
            if row is None:
                return False
            if only_if_due and (row.next_look_at is None or row.next_look_at > self._clock()):
                # Another worker finished with it after this one had listed what is due.
                await self._give_back(row)
                return False
            await turn(row)
            return True
        except LoanLost:
            logger.warning("A post was taken over by another worker or a command; what this one found is dropped.")
        except Exception as error:
            # Only the type: the text of an error can hold an address or a key. The row keeps its state and its loan,
            # so it is taken up again when the loan ends, and a send that may have happened is looked for first.
            logger.error("Posting had a fault of its own (%s); the post is taken up again.", type(error).__name__)
        return False

    async def _ask(self, place: Place, call: Awaitable[T], seconds: float | None = None) -> T:
        try:
            async with asyncio.timeout(self._call_seconds if seconds is None else seconds):
                return await call
        except TimeoutError:
            raise PlaceBroken(f"{place.card.name} did not answer in time.", may_have_sent=True) from None

    async def _where(self, row: Row, place: Place) -> Standing:
        """Where the row's post stands. Raises PlaceBroken when the place cannot say."""
        usable = await self._ask(place, place.check())
        if usable.problem is not None:
            raise PlaceBroken(usable.problem)
        if usable.account != row.account:
            # Another account does not see the post, so "not there" would prove nothing.
            raise PlaceBroken(
                f"{place.card.name} is connected as {usable.account} now, but the video was sent as {row.account}."
            )
        since = row.sent_at or row.planned_at
        return await self._ask(
            place, place.look(row.post, row.key, _Notes(self._ledger, row), row.handle, since)
        )

    # --- What stands in the way of sending

    async def _problems(self, post: Post, place_id: str) -> list[Problem]:
        place = self._places.get(place_id)
        if place is None:
            return [Problem(place_id, NOT_SET_UP)]
        try:
            found = await self._obstacles(place, post)
        except Exception as error:
            logger.error("Checking a place had a fault of its own (%s).", type(error).__name__)
            return [Problem(place_id, f"{place.card.name} could not be checked because of a fault in this system.")]
        return [Problem(place_id, obstacle.sentence, obstacle.kind == "passing") for obstacle in found]

    async def _obstacles(self, place: Place, post: Post, row: Row | None = None) -> list[_Obstacle]:
        card = place.card
        found = [
            _Obstacle(sentence, "final")
            for sentence in (_price_problem(card), await asyncio.to_thread(_file_problem, post, row))
            if sentence is not None
        ]
        shown = place.shown(post)
        broken = rules.problems(card, post, sent_last_day=0, shown=shown)
        found += [_Obstacle(sentence, "final") for sentence in broken]
        sent = await self._sent_lately(card, row)
        for sentence in rules.problems(card, post, sent_last_day=len(sent), shown=shown):
            if sentence not in broken:
                found.append(_Obstacle(sentence, "passing", self._until_room(card, sent)))
        try:
            usable = await self._ask(place, place.check())
            if usable.problem is not None:
                kind: Literal["setup", "passing"] = "setup" if usable.cause == "needs_setup" else "passing"
                found.append(_Obstacle(usable.problem, kind, usable.wait_seconds))
            elif row is not None and usable.account != row.account:
                sentence = f"{card.name} is connected as {usable.account} now, but the yes was for {row.account}."
                found.append(_Obstacle(sentence, "final"))
            else:
                found += [_Obstacle(says, "final") for says in await self._ask(place, place.problems(post))]
        except PlaceBroken as broken_place:
            found.append(_Obstacle(str(broken_place), "passing"))
        return found

    async def _sent_lately(self, card: PlaceCard, row: Row | None) -> list[datetime]:
        """Sends to the place in the last day, without the row's own."""
        start = self._clock() - DAY
        sent = [at for at in await self._ledger.sent_since(card.place_id, start) if at > start]
        if row is not None and row.sent_at in sent:
            sent.remove(row.sent_at)
        return sent

    def _until_room(self, card: PlaceCard, sent: list[datetime]) -> float | None:
        most = card.limit("posts_a_day")
        if not isinstance(most, int) or not 0 < most <= len(sent):
            return None
        return (sent[-most] + DAY - self._clock()).total_seconds()

    # --- Sending

    async def _send_turn(self, row: Row) -> None:
        now = self._clock()
        place = self._places.get(row.place_id)
        going_on = row.state == "sending"
        if row.state == "planned" and self._too_late(row, now):
            return await self._hold(row, self._late(place))
        if place is None:
            return await self._wait(row, SOME_PLACE, _Obstacle(NOT_SET_UP, "setup"))
        if row.state == "planned" and row.send_at is not None and now < row.send_at:
            return await self._check_ahead(row, place, row.send_at)
        if going_on:
            found = await self._after_cut_off(row, place)
            if found is None:
                return None
            row = found
        obstacles = await self._obstacles(place, row.post, row)
        final = " ".join(obstacle.sentence for obstacle in obstacles if obstacle.kind == "final")
        if final and row.state == "planned":
            await self._refuse(row, final)
        elif final:
            await self._ask_owner(row, place.card.name, final)
        elif obstacles:
            # What the owner has to do comes first; the rest only takes time.
            first = next((obstacle for obstacle in obstacles if obstacle.kind == "setup"), obstacles[0])
            await self._wait(row, place.card.name, first)
        else:
            await self._send(row, place, going_on=going_on)

    async def _check_ahead(self, row: Row, place: Place, send_at: datetime) -> None:
        """An hour before its time: tell a problem while there is time to act. Nothing is decided yet."""
        obstacles = await self._obstacles(place, row.post, row)
        told = [obstacle for obstacle in obstacles if obstacle.kind != "passing"] or obstacles
        reason = " ".join(obstacle.sentence for obstacle in told) or None
        next_look_at = send_at
        if reason is not None and told[0].kind == "passing":
            # What it kept from being checked may still be found before the time.
            next_look_at = min(send_at, self._next(row.looks, told[0].wait_seconds))
        await self._ledger.save(
            replace(row, reason=reason, looks=row.looks + 1, next_look_at=next_look_at),
            Notice("post_problem", reason) if reason is not None and told[0].kind != "passing" else None,
        )

    async def _after_cut_off(self, row: Row, place: Place) -> Row | None:
        """The row if it may be sent (again), `planned` when it is certain that the post is not there; else None."""
        now = self._clock()
        name = place.card.name
        given_up = self._worn_out(row, row.sent_at or row.planned_at)
        by_key = self._key_left(row, place.card) > 0 and not self._too_late(row, now) and not given_up
        try:
            standing = await self._where(row, place)
        except PlaceBroken as broken:
            if by_key:
                return row
            await self._unanswered(row, name, str(broken))
            return None
        if standing.state == "not_there":
            row = replace(row, state="planned")
            if self._too_late(row, now):
                await self._hold(row, self._late(place))
            elif given_up:
                await self._refuse(row, f"Sending the video to {name} was cut off again and again for a day.")
            else:
                return row
        elif standing.state != "unknown":
            await self._record(row, place, standing)
        elif by_key:
            return row
        else:
            await self._ask_owner(row, name, standing.reason, standing.could_be)
        return None

    async def _send(self, row: Row, place: Place, *, going_on: bool) -> None:
        now = self._clock()
        certain = row.state == "planned"
        seconds = self._send_seconds
        if not certain:
            # Past this time the key no longer protects from a second post, so the call must be over by then.
            seconds = min(seconds, self._key_left(row, place.card))
            if seconds <= 0:
                return await self._later(row, row.reason, None)
        begun = replace(row, reason=None, next_look_at=now)
        if not going_on:
            begun = replace(begun, tries=row.tries + 1, sent_at=now, looks=0)
        try:
            started = await self._ledger.start(begun, seconds + self._loan)
        except InTheWay as in_the_way:
            return await self._refuse(row, str(in_the_way))
        if started is None:
            return None
        name = place.card.name
        notes = _Notes(self._ledger, started)
        try:
            standing = await self._ask(place, place.send(row.post, row.key, notes), seconds)
        except PlaceBroken as broken:
            if certain and not broken.may_have_sent:
                # Nothing got there, so this does not count as a try, and the waits go on growing.
                unsent = replace(
                    started, state="planned", tries=started.tries - 1, sent_at=row.sent_at, looks=row.looks
                )
                return await self._wait(unsent, name, _Obstacle(str(broken), "passing"))
            return await self._cut_off(started, str(broken))
        if standing.state in ("unknown", "not_there"):
            return await self._cut_off(started, f"{name} did not say whether it has the video.")
        if standing.state == "refused" and not certain:
            # It says no to this call. The one before may still have put the video there.
            return await self._ask_owner(started, name, standing.reason)
        await self._record(started, place, standing)

    async def _cut_off(self, row: Row, sentence: str) -> None:
        await self._ledger.save(
            replace(row, reason=sentence, looks=row.looks + 1, next_look_at=self._next(row.looks, None))
        )

    def _key_left(self, row: Row, card: PlaceCard) -> float:
        """For how many seconds from now the row's key still makes a repeated send safe."""
        return card.same_key_seconds - (self._clock() - (row.sent_at or row.planned_at)).total_seconds()

    # --- Looking

    async def _look_turn(self, row: Row) -> None:
        place = self._places.get(row.place_id)
        if place is None:
            return await self._later(row, row.reason, None)
        if row.state == "removing":
            return await self._remove_turn(row, place)
        if row.state == "live" and row.handle is None:
            # The owner said where it is, because the place could not tell. It still cannot.
            return await self._give_back(row)
        try:
            standing = await self._where(row, place)
        except PlaceBroken as broken:
            return await self._not_told(row, place, str(broken), None)
        if standing.state == "unknown":
            await self._not_told(row, place, None, standing)
        elif standing.state == "not_there":
            await self._gone(row, place)
        else:
            await self._record(row, place, standing)

    async def _not_told(self, row: Row, place: Place, sentence: str | None, standing: Standing | None) -> None:
        """The place could not be asked (`sentence`), or cannot tell (`standing`)."""
        name = place.card.name
        if row.state == "delivered":
            await self._delivered(row, name, None, sentence)
        elif row.state == "live":
            await self._give_back(row)
        elif standing is not None:
            await self._ask_owner(row, name, standing.reason, standing.could_be)
        elif row.state == "sending":
            await self._unanswered(row, name, sentence)
        else:
            await self._later(row, row.reason, None)

    async def _gone(self, row: Row, place: Place) -> None:
        name = place.card.name
        if row.state == "sending":
            # Only rows of a stopped goal are looked at here while they are being sent.
            await self._ledger.save(cancelled(row, STOPPED))
        elif row.state == "delivered":
            await self._refuse(row, f"{name} took the video and then no longer had it.")
        elif row.state == "live":
            await self._ledger.save(
                replace(row, state="removed", reason=f"The video is no longer on {name}.", next_look_at=None)
            )
        else:
            sentence = f"{name} now says that the video is not there. It is only sent again if you say so."
            await self._later(row, sentence, None)

    async def _record(self, row: Row, place: Place, standing: Standing) -> None:
        """Write down what the place says for certain about a post."""
        name = place.card.name
        row = replace(
            row,
            handle=standing.handle or row.handle,
            address=standing.address or row.address,
            who_can_see=standing.who_can_see or row.who_can_see,
        )
        if standing.state == "delivered":
            await self._delivered(row, name, standing.wait_seconds)
        elif standing.state == "live":
            await self._live(row, name)
        elif standing.state == "removed":
            sentence = f"{name} says that the video was taken down."
            await self._ledger.save(replace(row, state="removed", reason=sentence, next_look_at=None))
        elif standing.again == "later" and row.state in ("sending", "delivered"):
            await self._try_again(row, name, standing)
        else:
            await self._refuse(row, standing.reason or f"{name} refused the video.")

    async def _delivered(
        self, row: Row, name: str, wait_seconds: float | None, not_asked: str | None = None
    ) -> None:
        now = self._clock()
        new = row.state != "delivered"
        looks = 0 if new else row.looks
        since = now if new or row.delivered_at is None else row.delivered_at
        reason = None if new else row.reason
        notice = None
        if now - since >= SLOW:
            slow = f"{name} has had the video for more than 6 hours and "
            # What the row said until now shows whether the owner was told.
            told = reason is not None and reason.startswith(slow)
            reason = slow + (f"cannot be asked about it. {not_asked}" if not_asked else "is not done with it yet.")
            notice = None if told else Notice("post_slow", reason)
        await self._ledger.save(
            replace(
                row,
                state="delivered",
                delivered_at=since,
                reason=reason,
                looks=looks + 1,
                next_look_at=self._next(looks, wait_seconds),
            ),
            notice,
        )

    async def _live(self, row: Row, name: str) -> None:
        reason = notice = None
        asked = row.post.who_can_see
        if row.who_can_see not in (None, asked):
            reason = (
                f"The video is on {name}, but {rules.SEEN_BY[row.who_can_see or asked]} can see it. "
                f"It was meant for {rules.SEEN_BY[asked]}."
            )
            notice = Notice("post_seen_by", reason) if row.reason != reason else None
        await self._ledger.save(
            replace(row, state="live", live_at=row.live_at or self._clock(), reason=reason, looks=0, next_look_at=None),
            notice,
        )

    # --- Taking down

    async def _remove_turn(self, row: Row, place: Place) -> None:
        name = place.card.name
        try:
            if (await self._where(row, place)).state in ("removed", "not_there"):
                return await self._removed(row)
            answer = await self._ask(place, place.remove(row.handle or ""))
            after = await self._where(row, place)
        except PlaceBroken as broken:
            return await self._later(row, str(broken), None)
        if after.state in ("removed", "not_there"):
            await self._removed(row)
        elif answer.state == "refused" and answer.again == "never":
            reason = answer.reason or f"{name} would not take the video down."
            still = replace(row, state="live", live_at=row.live_at or self._clock(), next_look_at=None)
            if after.state == "delivered":
                still = replace(row, state="delivered", next_look_at=self._next(0, None))
            await self._ledger.save(replace(still, reason=reason, looks=0), Notice("post_not_taken_down", reason))
        else:
            sentence = f"{name} was asked to take the video down, but it is still there. It is asked again."
            await self._later(row, sentence, answer.wait_seconds)

    async def _removed(self, row: Row) -> None:
        await self._ledger.save(replace(row, state="removed", reason=None, looks=0, next_look_at=None))

    # --- Ends and waits

    async def _give_back(self, row: Row) -> None:
        await self._ledger.save(row)

    async def _later(self, row: Row, reason: str | None, wait_seconds: float | None) -> None:
        """Nothing is settled: the same state, and another look after a while."""
        next_look_at = self._next(row.looks, wait_seconds)
        await self._ledger.save(replace(row, reason=reason, looks=row.looks + 1, next_look_at=next_look_at))

    async def _refuse(self, row: Row, reason: str) -> None:
        await self._ledger.save(replace(row, state="refused", reason=reason, next_look_at=None))

    async def _hold(self, row: Row, reason: str) -> None:
        await self._ledger.save(
            replace(row, state="planned", reason=reason, next_look_at=None), Notice("post_held", reason)
        )

    async def _try_again(self, row: Row, name: str, standing: Standing) -> None:
        reason = standing.reason or f"{name} refused the video."
        if row.tries > len(TRY_AGAIN_AFTER):
            return await self._refuse(row, reason)
        if row.state == "delivered":
            # The place has a refused post for the old key, and the notes lead to it. The next try is a new post.
            row = replace(row, key=new_key(), handle=None, address=None, who_can_see=None, delivered_at=None)
        wait = TRY_AGAIN_AFTER[max(row.tries, 1) - 1].total_seconds()
        at = self._next(0, wait if standing.wait_seconds is None else standing.wait_seconds)
        await self._plan_again(replace(row, looks=0), reason, at)

    async def _wait(self, row: Row, name: str, obstacle: _Obstacle) -> None:
        """The post could not be sent just now."""
        if row.state == "sending":
            return await self._unanswered(row, name, obstacle.sentence)
        if row.send_at is None and self._worn_out(row, row.planned_at):
            return await self._refuse(row, f"{_capital(name)} could not be used for a whole day. {obstacle.sentence}")
        new = obstacle.kind == "setup" and row.reason != obstacle.sentence
        at = self._next(row.looks, obstacle.wait_seconds)
        notice = Notice("post_waits", obstacle.sentence) if new else None
        await self._plan_again(replace(row, looks=row.looks + 1), obstacle.sentence, at, notice)

    async def _plan_again(self, row: Row, reason: str, at: datetime, notice: Notice | None = None) -> None:
        if self._too_late(row, at):
            sentence = "The next try would come more than 2 hours after the planned time, so the video was not sent."
            return await self._hold(row, f"{reason} {sentence} {NEW_TIME}")
        await self._ledger.save(replace(row, state="planned", reason=reason, next_look_at=at), notice)

    async def _unanswered(self, row: Row, name: str, sentence: str | None) -> None:
        """Whether a cut-off send got there could not be asked."""
        if row.looks >= MANY:
            return await self._ask_owner(row, name, sentence)
        await self._later(row, sentence, None)

    async def _ask_owner(self, row: Row, name: str, cause: str | None, could_be: tuple[str, ...] = ()) -> None:
        """Nobody can tell whether the post is there. The owner is told once, and nothing is sent meanwhile."""
        parts = [
            cause,
            f"It is not known whether the video is on {name}. Please look there and say whether it is.",
            f"It could be one of these: {', '.join(could_be)}" if could_be else None,
        ]
        reason = " ".join(part for part in parts if part)
        new = row.state != "unknown"
        looks = 0 if new else row.looks
        await self._ledger.save(
            replace(row, state="unknown", reason=reason, looks=looks + 1, next_look_at=self._next(looks, None)),
            Notice("post_unknown", reason, could_be) if new else None,
        )

    def _next(self, looks: int, wait_seconds: float | None) -> datetime:
        """When to do something again. A place's own wish is followed up to a day, so no answer can lose a row."""
        if wait_seconds is None:
            wait_seconds = FIRST_WAITS[looks] if looks < len(FIRST_WAITS) else EVERY
        return self._clock() + timedelta(seconds=min(wait_seconds, DAY.total_seconds()))

    @staticmethod
    def _too_late(row: Row, at: datetime) -> bool:
        return row.send_at is not None and at > row.send_at + LATEST

    def _worn_out(self, row: Row, since: datetime) -> bool:
        """Whether it has been tried for a day, and often enough in it."""
        return row.looks >= MANY and self._clock() - since >= DAY

    @staticmethod
    def _late(place: Place | None) -> str:
        where = place.card.name if place is not None else "this place"
        return f"The planned time for {where} passed more than 2 hours ago, so the video was not sent. {NEW_TIME}"


def _price_problem(card: PlaceCard) -> str | None:
    if card.price_micros is None:
        return f"What a post on {card.name} costs is not known, so it is not used."
    if card.price_micros > 0:
        return f"A post on {card.name} costs money, and posting has no budget, so it is not used."
    return None


def _file_problem(post: Post, row: Row | None) -> str | None:
    """Whether the files are still the ones that were agreed to."""
    try:
        if file_digest(post.video, "video") != post.video_sha256:
            return "The video file was changed after it was finished."
        digest = post_digest(post)
    except ValueError as missing:
        return str(missing)
    if row is not None and digest != row.post_sha256:
        return "The captions or the picture were changed after the yes."
    return None


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _is_address(text: str) -> bool:
    try:
        parts = urlsplit(text)
        host = parts.hostname
    except ValueError:
        return False
    return parts.scheme in ("https", "http") and bool(host) and not any(c.isspace() for c in text)
