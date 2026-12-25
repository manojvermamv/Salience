"""Puts each planned post in its place once, finds out what became of it, and takes it down when asked.

The rule everything here follows: a row that is `planned` is known not to be in the place, and one that is `sending`
may be. Only the first is sent freely. The second is looked for first, and sent again only when the place says that it
is not there, or while the place itself promises that the same key cannot make a second post.

This part decides what to ask and in which order. `loans` keeps two workers apart, `checks` says what stands in the
way of a post, and `outcomes` says what is written down.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import replace
from datetime import datetime
from typing import TypeVar

from salience.shared.clock import in_utc, utcnow
from salience.posting import kinds, outcomes
from salience.posting.checks import NOT_SET_UP, Checks, Obstacle, Problem, is_address
from salience.posting.contracts import Anything, Notes, NotAllowedNow, Place, PlaceBroken, PlaceCard, Standing
from salience.posting.ledger import (
    InTheWay,
    Ledger,
    LoanLost,
    Purpose,
    Row,
    cancelled,
    first_look,
    stopped,
    with_new_key,
)
from salience.posting.loans import Ask, Asking, Loan, LoanNotes, NoNotes, lent, once
from salience.posting.outcomes import SOME_PLACE, Written
from salience.told import Refused

__all__ = ["Problem", "Sender"]

logger = logging.getLogger(__name__)
T = TypeVar("T")

GONE = ("not_there", "removed")
# Rows for which this program has a call of `send` open, whichever sender made it. After a long sleep the loan of such
# a row may be over while its call still goes on.
_SENDING: set[str] = set()


class _NeedsOwner(PlaceBroken):
    """The place cannot be asked until the owner has done something. `to_do` says what, to begin a sentence."""

    def __init__(self, sentence: str, to_do: str, wait_seconds: float | None = None) -> None:
        super().__init__(sentence, wait_seconds=wait_seconds)
        self.to_do = to_do


class Sender:
    """`send_seconds` and `call_seconds` limit one send and any other call to a place.

    A row is lent for `loan_seconds`, renewed while the work goes on, so that a program that died is noticed soon.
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
        loan_seconds: float = 180.0,
        at_once: int = 4,
        asking: Asking | None = None,
    ) -> None:
        self._places = places
        self._ledger = ledger
        self._clock = clock
        self._send_seconds = send_seconds
        self._call_seconds = call_seconds
        self._loan_seconds = loan_seconds
        self._at_once = at_once
        self._asking = asking or Asking(clock)
        self._checks = Checks(places, ledger, clock, self._asking, call_seconds)
        self._sending = _SENDING
        # Posts to one place are counted and begun one after the other, so that a day's limit holds among them.
        self._begin_in: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    # --- What others call

    async def preflight(self, post: Anything, place_ids: Iterable[str]) -> tuple[Problem, ...]:
        """Everything known now that would keep the post out of these places. Free, and sends nothing."""
        return await self._checks.problems(post, place_ids)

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

    async def cancel(self, row_id: str, *, by: str = "owner") -> Row:
        """Do not send a planned post. One that was sent, or may have been, stays as it is."""
        def drop(row: Row) -> Row:
            return cancelled(row, f"This was cancelled before the {row.post.called} was sent.")

        await self._ledger.change(row_id, ("planned",), drop, by=by)
        return await self._ledger.get(row_id)

    async def move(self, row_id: str, send_at: datetime | None, *, by: str = "owner") -> Row | None:
        """Give a planned post another time, or None for at once. None when it is not planned any more. A time that is
        over is refused, since nobody means it."""
        now, send_at = self._clock(), in_utc(send_at) if send_at is not None else None
        if send_at is not None and send_at <= now:
            raise Refused("This time is over. Give one that lies ahead, or none to post it at once.")

        def moved(row: Row) -> Row:
            return replace(row, send_at=send_at, next_look_at=first_look(now, send_at), reason=None, looks=0, moved=True)

        return await self._ledger.change(row_id, ("planned",), moved, by=by)

    async def try_again(self, row_id: str, *, by: str = "owner") -> Row:
        """Send a refused post anew, now, after its cause was mended. Any other post stays as it is.

        Raises InTheWay when the cycle has another version for this place that is planned, on its way or there.
        """
        await self._ledger.change(row_id, ("refused",), self._anew, only_version=True, by=by)
        return await self._ledger.get(row_id)

    async def take_down(self, row_id: str, *, by: str = "owner") -> Row:
        """Take a post down. It is `removed` once the place no longer has it; until then `look_due` goes on."""
        now = self._clock()

        def begin(row: Row) -> Row:
            place = self._places.get(row.place_id)
            if place is None:
                return replace(row, reason=NOT_SET_UP)
            if not place.card.can_take_down:
                name = place.card.name
                sentence = f"{name} does not let posts be taken down from here. Please take it down there."
                return replace(row, reason=sentence)
            return replace(row, state="removing", reason=None, told=None, looks=0, next_look_at=now)

        await self._ledger.change(row_id, ("delivered", "live"), begin, by=by)
        if (await self._ledger.get(row_id)).state == "removing":
            await self._lend(row_id, "look", self._look_turn)
        return await self._ledger.get(row_id)

    async def settle_unknown(self, row_id: str, *, address: str | None, sent_at: datetime | None = None) -> Row:
        """The owner's answer about an unknown post: where it is, or None when it is not there.

        Not there allows one new send, now, with a new key and without the notes of the old one. An address that is
        not one of the place's posts raises ValueError with a sentence. `sent_at` says which send the answer is about,
        as the row had it when the owner was asked, or else it is the one that is unknown now. An answer about an
        earlier send changes nothing.
        """
        row = await self._ledger.get(row_id)
        about = row.sent_at if sent_at is None else sent_at
        if row.state != "unknown" or row.sent_at != about:
            return row
        there = await self._post_at(row, address) if address is not None else None
        if there is None and kinds.parts_there(row.post, row.notes):
            await self._clear_away(row)

        def settle(row: Row) -> Row:
            if row.sent_at != about:
                return row
            return self._anew(row) if there is None else there(row)

        await self._ledger.change(row_id, ("unknown",), settle)
        return await self._ledger.get(row_id)

    async def _clear_away(self, row: Row) -> None:
        """Take down what is there of a thread that its owner says is not there, so that no part comes twice. Raises
        Refused when something stays. One that turns out to be there whole is written down as that."""
        why_not: str | None = "It is looked at just now. Say it again in a moment."

        async def clear(loan: Loan) -> None:
            nonlocal why_not
            place = self._places.get(loan.row.place_id)
            if place is None:
                why_not = NOT_SET_UP
                return await loan.give_back(loan.row)
            notes, now = LoanNotes(loan), self._clock()
            try:
                standing = await self._where(place, loan.row, loan.ask, notes)
                if standing.state == "unknown":
                    standing = await self._take_back(loan, place, notes)
            except PlaceBroken as broken:
                why_not = f"{broken} Some of it is there, so nothing is sent anew until that is taken down."
                return await loan.give_back(loan.row)
            why_not = standing.reason if standing.state == "unknown" else None
            if standing.state in ("live", "delivered"):
                return await loan.save(*outcomes.recorded(loan.row, place.card.name, now, standing))
            await loan.give_back(loan.row)

        await self._lend(row.row_id, "look", clear)
        if why_not is not None:
            raise Refused(why_not)

    async def _take_back(self, loan: Loan, place: Place, notes: Notes) -> Standing:
        post, key = loan.row.post, loan.row.key
        return await loan.ask(place.card, lambda: kinds.take_back(place, post, key, notes), self._send_seconds)

    def _anew(self, row: Row) -> Row:
        """As if planned now, to be sent at once: a time it once had is over and done with."""
        now = self._clock()
        row = replace(with_new_key(row), state="planned", planned_at=now, send_at=None, next_look_at=now)
        row = replace(row, handle=None, address=None, who_can_see=None)
        row = replace(row, delivered_at=None, not_yet_at=None, live_at=None)
        return replace(row, reason=None, again=None, remark=None, told=None, tries=0, looks=0, faults=0)

    async def _post_at(self, row: Row, address: str) -> Callable[[Row], Row]:
        """What the row becomes when its post is the one at `address`."""
        if not is_address(address):
            raise Refused("Give the whole address of the post, starting with https:// or http://.")
        place = self._places.get(row.place_id)
        if place is None:
            raise Refused(NOT_SET_UP)
        name = place.card.name
        handle = place.handle_at(address)
        if handle is None:
            raise Refused(f"This is not the address of a post on {name}.")
        try:
            standing = await self._where(place, replace(row, handle=handle), self._asking.ask, NoNotes())
        except PlaceBroken:
            standing = Standing(state="unknown")
        if standing.state in GONE:
            raise Refused(f"{name} has no post at this address.")
        if standing.state == "unknown":
            standing = Standing(state="live", handle=handle)  # The place cannot say, so the owner's word counts.
        for other in await self._ledger.there_in(row.place_id):
            # A place can know one post by a longer handle than its address gives, so the addresses are compared too.
            same = other.handle in (handle, standing.handle) or (
                other.address is not None and place.handle_at(other.address) == handle
            )
            if same and other.row_id != row.row_id:
                raise Refused(
                    f"This is the address of another post of yours, “{other.post.title}”. Give the one of this post."
                )
        now = self._clock()

        def become(row: Row) -> Row:
            found = replace(row, handle=handle, address=address, reason=None)
            return replace(outcomes.recorded(found, name, now, standing)[0], address=address)

        return become

    # --- Lending rows and asking places

    async def _work_on(self, purpose: Purpose, turn: Callable[[Loan], Awaitable[None]]) -> int:
        gate = asyncio.Semaphore(self._at_once)

        async def one(row_id: str) -> bool:
            async with gate:
                return await self._lend(row_id, purpose, turn, only_if_due=True)

        return sum(await asyncio.gather(*(one(id_) for id_ in await self._ledger.due(purpose, self._clock()))))

    async def _lend(
        self, row_id: str, purpose: Purpose, turn: Callable[[Loan], Awaitable[None]], *, only_if_due: bool = False
    ) -> bool:
        if purpose == "send" and row_id in self._sending:
            return False
        try:
            async with lent(
                self._ledger, row_id, purpose, self._loan_seconds, self._clock, self._asking
            ) as loan:
                if loan is None:
                    return False
                row = loan.row
                if only_if_due and (row.next_look_at is None or row.next_look_at > self._clock()):
                    # Another worker finished with it after this one had listed what is due.
                    await loan.give_back(row)
                    return False
                try:
                    await turn(loan)
                    return True
                except LoanLost:
                    raise
                except Exception as error:
                    # Only the type: the text of an error can hold an address or a key.
                    logger.error("Posting had a fault of its own (%s) with a post.", type(error).__name__)
                    await self._note_fault(loan)
        except LoanLost:
            logger.warning("A post was taken over by another worker or a command; what this one found is dropped.")
        except Exception as error:
            logger.error("Posting could not reach its own records (%s).", type(error).__name__)
        return False

    async def _note_fault(self, loan: Loan) -> None:
        row = await self._ledger.get(loan.row.row_id)
        if row.loan != loan.row.loan:
            raise LoanLost
        place = self._places.get(row.place_id)
        name = place.card.name if place is not None else SOME_PLACE
        await self._ledger.save(*once(*outcomes.faulty(row, name, self._clock())))

    async def _where(self, place: Place, row: Row, ask: Ask, notes: Notes) -> Standing:
        """Where the row's post stands. Raises PlaceBroken when the place cannot say."""
        name = place.card.name
        usable = await ask(place.card, place.check, self._call_seconds)
        if usable.problem is not None and usable.cause == "needs_setup":
            raise _NeedsOwner(usable.problem, f"Connect {name} again", usable.wait_seconds)
        if usable.problem is not None:
            raise PlaceBroken(usable.problem, wait_seconds=usable.wait_seconds)
        # A place may say that another name of it is the same account, as the own page does after a move.
        is_the_same = getattr(place, "is_also", None)
        if usable.account != row.account and not (is_the_same is not None and is_the_same(row.account)):
            # Another account does not see the post, so "not there" would prove nothing.
            raise _NeedsOwner(
                f"{name} is connected as {usable.account} now, but the {row.post.called} was sent as {row.account}.",
                f"Connect {name} as {row.account} again",
            )
        since = row.sent_at or row.planned_at
        return await ask(
            place.card, lambda: kinds.look(place, row.post, row.key, notes, row.handle, since), self._call_seconds
        )

    # --- Sending

    async def _send_turn(self, loan: Loan) -> None:
        row, now = loan.row, self._clock()
        place = self._places.get(row.place_id)
        name = place.card.name if place is not None else SOME_PLACE
        if row.state == "planned" and outcomes.too_late(row, now):
            return await loan.save(*outcomes.held_as_late(row, name))
        if place is None:
            return await loan.save(*outcomes.waiting(row, name, now, Obstacle(NOT_SET_UP, "setup")))
        if row.state == "planned" and row.send_at is not None and now < row.send_at:
            obstacles = await self._checks.obstacles(place, row.post, loan.ask, row)
            return await loan.save(*outcomes.checked_ahead(row, self._clock(), row.send_at, obstacles))
        going_on = row.state == "sending"
        if going_on:
            found = await self._after_cut_off(loan, place)
            if isinstance(found, tuple):
                return await loan.save(*found)
            row = found
        async with self._begin_in[row.place_id]:
            obstacles = await self._checks.obstacles(place, row.post, loan.ask, row)
            if obstacles:
                return await loan.save(*outcomes.obstructed(row, name, self._clock(), obstacles))
            begun = self._begin(row, place.card, new_try=not going_on)
            if isinstance(begun, tuple):
                return await loan.save(*begun)
            try:
                started = await loan.start(begun)
            except InTheWay as in_the_way:
                return await loan.save(*outcomes.refused(row, str(in_the_way)))
        if started is not None:
            await self._send(loan, place, before=row)

    async def _after_cut_off(self, loan: Loan, place: Place) -> Row | Written:
        """The row if it may be sent again, `planned` when it is certain that the post is not there.

        Otherwise what is to be written instead.
        """
        row, name = loan.row, place.card.name
        try:
            standing = await self._where(place, row, loan.ask, LoanNotes(loan))
            broken = None
        except PlaceBroken as error:
            standing, broken = Standing(state="unknown"), error
        now = self._clock()
        if standing.can_go_on:
            row = replace(row, key_since=now)  # what the key is for was found out by looking
        given_up = outcomes.worn_out(row, row.sent_at or row.planned_at, now)
        by_key = self._key_left(row, place.card) > 0 and not outcomes.too_late(row, now) and not given_up
        # The key only helps where it may be sent with. Otherwise it is as if there were none, and the owner is asked.
        by_key = by_key and await self._ledger.may_be_sent(row)
        if standing.state not in ("unknown", "not_there"):
            return outcomes.recorded(row, name, now, standing)
        if row.under_way and (standing.state == "not_there" or by_key):
            # The worker that began this send never said that its call is over. It may only have slept, so it gets a
            # moment to notice that its loan is over, before anything is sent again.
            return outcomes.later(row, now, row.reason)
        if standing.state == "not_there":
            row = replace(row, state="planned")
            if outcomes.too_late(row, now):
                return outcomes.held_as_late(row, name)
            if given_up:
                return outcomes.refused(row, f"Sending the {row.post.called} to {name} was cut off again and again for a day.")
            return row
        if by_key:
            return row
        if broken is not None:
            return outcomes.unanswered(row, name, now, str(broken), broken.wait_seconds)
        return outcomes.owner_asked(row, name, now, standing.reason, standing.could_be)

    def _begin(self, row: Row, card: PlaceCard, *, new_try: bool) -> Row | Written:
        """The row as its send begins. The time is asked once more: the checks may have taken long."""
        now = self._clock()
        if row.state == "planned":
            if outcomes.too_late(row, now):
                return outcomes.held_as_late(row, card.name)
            if card.same_key_seconds and row.key_since is not None and self._key_left(row, card) <= 0:
                row = with_new_key(row)  # The old one protects from nothing any more, and nothing is there.
        elif outcomes.too_late(row, now) or self._key_left(row, card) <= 0:
            return outcomes.later(row, now, row.reason)
        row = replace(row, reason=None, again=None, remark=None, told=None, next_look_at=now)
        row = replace(row, key_since=row.key_since or now)
        return replace(row, tries=row.tries + 1, looks=0, sent_at=now) if new_try else row

    async def _send(self, loan: Loan, place: Place, *, before: Row) -> None:
        """Ask the place to send. `before` is the row as it was before that was put on record."""
        row, name = loan.row, place.card.name
        certain = before.state == "planned"  # Nothing is there yet, so what the place answers is the whole truth.
        seconds = self._send_seconds
        if not certain:
            # Past this time the key no longer protects from a second post, so the call must be over by then.
            seconds = min(seconds, self._key_left(row, place.card))
        standing = Standing(state="unknown")
        sentence, wait_seconds = f"{name} did not say whether it has the {row.post.called}.", None
        self._sending.add(row.row_id)
        try:
            standing = await loan.ask(place.card, lambda: kinds.send(place, row.post, row.key, LoanNotes(loan)), seconds)
        except NotAllowedNow as no:
            sentence = str(no)
            if certain and not no.may_have_sent and not loan.over:
                # Nothing was made of it, and what was uploaded belongs to the old key.
                if no.is_over:
                    sentence = f"This was stopped while the {row.post.called} was on its way, so no post was made of it."
                    return await loan.save(cancelled(with_new_key(row), sentence))
                return await loan.save(*self._unsent(with_new_key(row), before, name, no))
        except PlaceBroken as broken:
            sentence, wait_seconds = str(broken), broken.wait_seconds
            if certain and not broken.may_have_sent and not loan.over:
                return await loan.save(*self._unsent(row, before, name, broken))
        finally:
            self._sending.discard(row.row_id)
        now = self._clock()
        if loan.over:
            # The computer slept, or nothing could be renewed. Much may have happened since, so the place is asked
            # again. What it said helps to find the post.
            row = outcomes.known(row, standing)
            return await loan.give_back(outcomes.later(replace(row, looks=0), now, row.reason)[0])
        if standing.state in ("unknown", "not_there"):
            return await loan.save(*outcomes.later(row, now, sentence, wait_seconds))
        if standing.state == "refused" and not certain and not (place.card.takes_threads and kinds.parts_of(row.post) > 1):
            # It says no to this call. The one before may still have put the video there. A thread is told as refused only
            # when nothing of it is left.
            return await loan.save(*outcomes.owner_asked(row, name, now, standing.reason))
        await loan.save(*outcomes.recorded(row, name, now, standing))

    def _unsent(self, row: Row, before: Row, name: str, broken: PlaceBroken) -> Written:
        """Nothing got there, so this does not count as a try, and the waits go on growing."""
        row = replace(row, state="planned", tries=row.tries - 1, looks=before.looks, sent_at=before.sent_at)
        row = replace(row, key_since=before.key_since if row.key == before.key else None)
        return outcomes.waiting(row, name, self._clock(), Obstacle(str(broken), "passing", broken.wait_seconds))

    def _key_left(self, row: Row, card: PlaceCard) -> float:
        """For how many seconds from now the row's key still makes a repeated send safe."""
        return card.same_key_seconds - (self._clock() - (row.key_since or row.planned_at)).total_seconds()

    # --- Looking and taking down

    async def _look_turn(self, loan: Loan) -> None:
        row = loan.row
        place = self._places.get(row.place_id)
        if place is None:
            return await loan.save(*self._not_told(row, SOME_PLACE, _NeedsOwner(NOT_SET_UP, "Set it up again")))
        name = place.card.name
        if row.state == "removing":
            return await loan.save(*await self._take_down_turn(loan, place))
        notes = LoanNotes(loan)
        try:
            standing = await self._where(place, row, loan.ask, notes)
            if standing.state == "unknown" and row.state in ("sending", "unknown"):
                if kinds.parts_there(row.post, await notes.read()) and await self._ledger.stopped(row.goal_id, row.cycle_id):
                    if row.under_way:
                        return await loan.save(*outcomes.later(row, self._clock(), row.reason))  # as in `_after_cut_off`
                    standing = await self._take_back(loan, place, notes)
                    if standing.state == "not_there":
                        says = "This was stopped in the middle of the thread, and the posts that were there are taken down."
                        return await loan.save(cancelled(with_new_key(row), says))
        except PlaceBroken as broken:
            return await loan.save(*self._not_told(row, name, broken))
        if standing.state == "unknown":
            await loan.save(*self._not_told(row, name, standing))
        elif standing.state == "not_there":
            await loan.save(*await self._gone(row, name))
        else:
            await loan.save(*outcomes.recorded(row, name, self._clock(), standing))

    def _not_told(self, row: Row, name: str, answer: PlaceBroken | Standing) -> Written:
        """The place could not be asked, or it cannot tell."""
        now = self._clock()
        broken = answer if isinstance(answer, PlaceBroken) else None
        wait_seconds = broken.wait_seconds if broken is not None else None
        if row.state == "live":
            return outcomes.live(row, name, now, wait_seconds) if row.remark else (row, None)
        if row.state == "delivered":
            return outcomes.delivered(row, name, now, wait_seconds, str(broken) if broken else None)
        if isinstance(answer, Standing):
            return outcomes.owner_asked(row, name, now, answer.reason, answer.could_be)
        if row.state == "sending":
            return outcomes.unanswered(row, name, now, str(broken), wait_seconds)
        if row.state == "removing":
            to_do = broken.to_do if isinstance(broken, _NeedsOwner) else None
            return outcomes.not_taken_down_yet(row, now, str(broken), to_do, wait_seconds)
        return outcomes.later(row, now, row.reason, wait_seconds)

    async def _gone(self, row: Row, name: str) -> Written:
        """The place says that it has no such post."""
        now = self._clock()
        if row.state == "sending":
            if row.under_way:
                return outcomes.later(row, now, row.reason)  # As in `_after_cut_off`.
            if await self._ledger.stopped(row.goal_id, row.cycle_id):
                return stopped(row), None
            return replace(row, state="planned", reason=None, next_look_at=now), None
        if row.state == "delivered":
            return outcomes.refused(row, f"{name} took the {row.post.called} and then no longer had it.")
        if row.state == "live":
            return outcomes.removed(row, f"The {row.post.called} is no longer on {name}.")
        sentence = f"{name} now says that the {row.post.called} is not there. It is only sent again if you say so."
        return outcomes.later(row, now, sentence)

    async def _take_down_turn(self, loan: Loan, place: Place) -> Written:
        row, name, handle = loan.row, place.card.name, loan.row.handle or ""
        try:
            if (await self._where(place, row, loan.ask, LoanNotes(loan))).state in GONE:
                return outcomes.removed(row)
            answer = await loan.ask(place.card, lambda: place.remove(handle), self._call_seconds)
            after = await self._where(place, row, loan.ask, LoanNotes(loan))
        except PlaceBroken as broken:
            return self._not_told(row, name, broken)
        if after.state in GONE:
            return outcomes.removed(row)
        return outcomes.still_there(row, name, self._clock(), answer, after)
