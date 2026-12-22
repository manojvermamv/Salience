"""The suite every place must pass, run against a stand-in for its service.

A place brings two things. `cases()` gives a fresh stand-in service with nothing in it, as a `Case`, for each check.
`make(case)` gives a new place that talks to that service, as a program that has just started would have.

    left_out = await check_place(lambda case: MyPlace(case.url, case.key), MyCase)
    assert left_out == ()

A failed check raises AssertionError with a sentence. What a service cannot stage is returned by name, never passed
over in silence. Sends that are cut off are checked with the real sender, so what is proven is what will happen.
"""

from __future__ import annotations

import inspect
import logging
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, TypeVar
from uuid import uuid4

from salience.base.contracts import GoalSpec
from salience.base.store import InMemoryBaseStore
from salience.posting import rules
from salience.posting.contracts import Numbers, Place, PlaceBroken, Post, Shown, Standing, Usable
from salience.posting.ledger import InMemoryLedger, Notice, Row
from salience.posting.sender import Sender

T = TypeVar("T")
THERE = ("delivered", "live")


class CannotStage(Exception):
    """This service has no such thing, so the check is left out and named."""


class Case:
    """One fresh stand-in service, and what the suite does to it. Fill in what the service has."""

    post: Post  # one that the place takes
    secrets: tuple[str, ...] = ()  # the values that must never be seen in answers, notes, errors or logs

    def posts(self) -> int:
        """How many posts the service holds now, whoever made them."""
        raise NotImplementedError

    def writes(self) -> int:
        """How many calls that make or change something the service has had so far."""
        raise NotImplementedError

    async def finish(self) -> None:
        """The service gets done with everything it was given, so that posts are live."""

    async def pass_time(self, seconds: float) -> None:
        """Time goes by, after which a service may no longer know a key or an upload."""

    async def lose_answer(self) -> None:
        """The next call that makes a post works, but its answer never arrives."""
        raise CannotStage

    async def go_down(self) -> None:
        """From now on no call gets a useful answer: an error page, a refused key, or no connection."""
        raise CannotStage

    async def look_alike(self) -> str:
        """Somebody else's post with the same title and length appears; gives its address."""
        raise CannotStage

    async def other_account(self) -> None:
        """The same access now belongs to another account."""
        raise CannotStage

    async def keep_removed(self) -> None:
        """From now on the service says yes to a removal and keeps the post."""
        raise CannotStage

    async def forget_numbers(self) -> None:
        """From now on the service leaves every count out of its answers."""
        raise CannotStage

    async def close(self) -> None:
        """Clean up."""


Make = Callable[[Any], Any]  # a Case to a Place, or to an awaitable of one
Cases = Callable[[], Any]  # to a Case, or to an awaitable of one


async def check_place(make: Make, cases: Cases) -> tuple[str, ...]:
    """Run every check, each on a fresh service. Returns the names of those that could not be staged."""
    left_out = []
    for name, check in _CHECKS.items():
        try:
            async with _staged(make, cases) as stage:
                await check(stage)
        except CannotStage:
            left_out.append(name)
    await _cuts(make, cases)
    return tuple(left_out)


def _must(true: bool, sentence: str) -> None:
    if not true:
        raise AssertionError(sentence)


async def _value(made: Awaitable[T] | T) -> T:
    return await made if inspect.isawaitable(made) else made


# --- What is seen while a check runs


class _Seen(logging.Handler):
    """Everything a place let out during a check, to be searched for secrets."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.setFormatter(logging.Formatter("%(name)s %(message)s"))
        self.answers: list[str] = []
        self.logs: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.logs.append(self.format(record))


class _DictNotes:
    def __init__(self) -> None:
        self.kept: dict[str, str] = {}

    async def read(self) -> dict[str, str]:
        return dict(self.kept)

    async def write(self, name: str, value: str) -> None:
        self.kept[name] = value


class _Watched:
    """A place whose answers and errors are kept, and whose errors may only be PlaceBroken."""

    def __init__(self, place: Place, seen: _Seen) -> None:
        self._place = place
        self._seen = seen
        self.card = place.card

    async def _call(self, name: str, call: Awaitable[T]) -> T:
        try:
            answer = await call
        except PlaceBroken as broken:
            self._seen.answers.append("".join(traceback.format_exception(broken)))
            raise
        except Exception as error:
            raise AssertionError(
                f"{name} raised {type(error).__name__}; what goes wrong outside is told with PlaceBroken."
            ) from None
        self._seen.answers.append(repr(answer))
        return answer

    async def check(self) -> Usable:
        return await self._call("check", self._place.check())

    def shown(self, post: Post) -> Shown:
        return self._place.shown(post)

    async def problems(self, post: Post) -> tuple[str, ...]:
        return await self._call("problems", self._place.problems(post))

    async def send(self, post: Post, key: str, notes: Any) -> Standing:
        return await self._call("send", self._place.send(post, key, notes))

    async def look(self, post: Post, key: str, notes: Any, handle: str | None, since: datetime) -> Standing:
        return await self._call("look", self._place.look(post, key, notes, handle, since))

    async def remove(self, handle: str) -> Standing:
        return await self._call("remove", self._place.remove(handle))

    async def numbers(self, handle: str) -> Numbers:
        return await self._call("numbers", self._place.numbers(handle))

    async def aclose(self) -> None:
        await self._place.aclose()


@dataclass
class _Stage:
    case: Any
    seen: _Seen
    make: Make
    places: list[_Watched]
    notes: _DictNotes
    key: str
    since: datetime

    async def place(self) -> _Watched:
        """A new place over the same service, as after a restart."""
        place = _Watched(await _value(self.make(self.case)), self.seen)
        self.places.append(place)
        return place

    async def send(self, place: _Watched) -> Standing:
        return await place.send(self.case.post, self.key, self.notes)

    async def look(self, place: _Watched, handle: str | None = None) -> Standing:
        return await place.look(self.case.post, self.key, self.notes, handle, self.since)

    async def sent(self, place: _Watched) -> str:
        """Send, let the service finish, and give the handle."""
        standing = await self.send(place)
        _must(standing.state in THERE, f"A good post was not taken: send answered {standing.state}.")
        await self.case.finish()
        return standing.handle or ""


@asynccontextmanager
async def _staged(make: Make, cases: Cases) -> AsyncIterator[_Stage]:
    case = await _value(cases())
    seen = _Seen()
    stage = _Stage(case, seen, make, [], _DictNotes(), uuid4().hex, datetime.now(UTC))
    root = logging.getLogger()
    level = root.level
    root.addHandler(seen)
    root.setLevel(logging.DEBUG)
    try:
        yield stage
        for place in stage.places:
            await place.aclose()
    finally:
        root.removeHandler(seen)
        root.setLevel(level)
        await case.close()
    for where, texts in {
        "an answer or an error": seen.answers,
        "a note": [repr(stage.notes.kept)],
        "a log": seen.logs,
    }.items():
        _must(
            not any(secret in text for secret in case.secrets for text in texts), f"A secret was seen in {where}."
        )


# --- The checks


async def _free_calls(stage: _Stage) -> None:
    case, place = stage.case, await stage.place()
    writes = case.writes()
    usable = await place.check()
    _must(usable.problem is None, f"check found a problem in a service that works: {usable.problem}")
    _must(case.writes() == writes, "check changed something at the service; it must be free.")
    shown = place.shown(case.post)
    _must(place.shown(case.post) == shown, "The same post reads differently each time; the yes would mean nothing.")
    broken = rules.problems(place.card, case.post, sent_last_day=0, shown=shown)
    _must(broken == (), f"The case's own post breaks the card's limits: {' '.join(broken)}")
    says = await place.problems(case.post)
    _must(says == (), f"problems refuses the case's own post: {' '.join(says)}")
    _must(case.writes() == writes, "problems changed something at the service; it must be free.")
    standing = await stage.look(place)
    _must(case.writes() == writes, "look changed something at the service; it must never send.")
    _must(
        standing.state in ("not_there", "unknown"),
        f"look answered {standing.state} about a post that was never sent.",
    )
    _must(case.posts() == 0, "There is a post although nothing was sent.")


async def _sent_once(stage: _Stage) -> None:
    case, place = stage.case, await stage.place()
    handle = await stage.sent(place)
    _must(case.posts() == 1, f"One send made {case.posts()} posts.")
    writes = case.writes()
    for finder, found in (("its handle", handle), ("its key and notes", None)):
        standing = await stage.look(await stage.place(), found)
        _must(
            standing.state != "not_there",
            f"look by {finder} answered not_there about a post that is there, so it would be sent twice. "
            "A place that cannot tell answers unknown.",
        )
        _must(
            standing.state == "live" or (found is None and standing.state == "unknown"),
            f"look by {finder} answered {standing.state} about a live post.",
        )
    _must(case.writes() == writes, "look changed something at the service; it must never send.")
    if place.card.same_key_seconds > 0:
        for again in (place, await stage.place()):
            await stage.send(again)
            _must(case.posts() == 1, "The same key and notes made a second post within the time the card names.")


async def _look_alike(stage: _Stage) -> None:
    case, place = stage.case, await stage.place()
    address = await case.look_alike()
    others = case.posts()
    standing = await stage.look(place)
    _must(
        standing.state in ("not_there", "unknown"),
        f"look answered {standing.state} because of another's post that only looks alike.",
    )
    sent = await stage.send(place)
    _must(
        case.posts() == others + 1 and sent.address != address,
        "send took another's post that only looks alike for this one.",
    )


async def _other_account(stage: _Stage) -> None:
    before = await (await stage.place()).check()
    await stage.case.other_account()
    after = await (await stage.place()).check()
    _must(after.problem is not None or after.account != before.account, "check did not notice another account.")


async def _outage(stage: _Stage) -> None:
    case, place = stage.case, await stage.place()
    handle = await stage.sent(place)
    await case.go_down()
    try:
        usable = await place.check()
        _must(usable.problem is not None, "check found no problem in a service that does not work.")
    except PlaceBroken:
        pass
    for found in (handle, None):
        try:
            state = (await stage.look(place, found)).state
        except PlaceBroken:
            continue
        _must(state == "unknown", f"look answered {state} when the service could not be asked.")


async def _lost_answer(stage: _Stage) -> None:
    case, place = stage.case, await stage.place()
    await case.lose_answer()
    try:
        await stage.send(place)
    except PlaceBroken as broken:
        _must(
            broken.may_have_sent or case.posts() == 0,
            "The post is there, but the error about its lost answer does not say may_have_sent.",
        )


async def _lost_answer_goes_on(stage: _Stage) -> None:
    await stage.case.lose_answer()
    await _Run(stage).to_the_end("the answer to a send was lost")


async def _taking_down(stage: _Stage) -> None:
    place = await stage.place()
    if not place.card.can_take_down:
        raise CannotStage
    handle = await stage.sent(place)
    for _ in range(2):  # Asking twice does no harm.
        await place.remove(handle)
        state = (await stage.look(await stage.place(), handle)).state
        _must(state in ("removed", "not_there"), f"look answered {state} about a post that was taken down.")
    _must(stage.case.posts() == 0, "A post that was taken down is still there.")


async def _taking_down_in_vain(stage: _Stage) -> None:
    place = await stage.place()
    if not place.card.can_take_down:
        raise CannotStage
    handle = await stage.sent(place)
    await stage.case.keep_removed()
    try:
        await place.remove(handle)
    except PlaceBroken:
        pass
    for looking in (place, await stage.place()):
        state = (await stage.look(looking, handle)).state
        _must(state in THERE, f"look answered {state} about a post that is still there after its removal.")


async def _numbers(stage: _Stage) -> None:
    place = await stage.place()
    if not place.card.gives_numbers:
        raise CannotStage
    handle = await stage.sent(place)
    numbers = await place.numbers(handle)
    _must(numbers.read_at.utcoffset() is not None, "The time of the numbers has no time zone.")
    await stage.case.forget_numbers()
    unknown = (await place.numbers(handle)).model_dump(exclude={"read_at", "counted_until"})
    told = [name for name, value in unknown.items() if value is not None]
    _must(told == [], f"The service did not say {', '.join(told)}, but the place gives a number for it.")


# --- Sends that are cut off, with the real sender


class _Died(BaseException):
    """The program ends here. No `except Exception` of a place can catch it, as none would see a real end."""


class _DyingLedger(InMemoryLedger):
    """A ledger whose program dies around its nth note, or before what came of a send is written down."""

    def __init__(self, store: InMemoryBaseStore, clock: Callable[[], datetime]) -> None:
        super().__init__(store, clock)
        self.die_at: tuple[int, Literal["before", "after"]] | Literal["save"] | None = None
        self.notes = 0
        self.sending = False

    def _die(self) -> None:
        self.die_at = None
        raise _Died

    async def start(self, row: Row, seconds: float) -> Row | None:
        self.sending = True
        return await super().start(row, seconds)

    async def note(self, row: Row, name: str, value: str) -> None:
        self.notes += 1
        if self.die_at == (self.notes, "before"):
            self._die()
        await super().note(row, name, value)
        if self.die_at == (self.notes, "after"):
            self._die()

    async def save(self, row: Row, notice: Notice | None = None) -> Row:
        if self.sending and self.die_at == "save":
            self._die()
        return await super().save(row, notice)


class _Run:
    """One post on its way through the real sender, with a clock of its own."""

    def __init__(self, stage: _Stage) -> None:
        self.stage = stage
        self.now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
        self.store = InMemoryBaseStore(lambda: self.now)
        self.ledger = _DyingLedger(self.store, lambda: self.now)
        self.row_id = ""

    async def plan(self) -> None:
        spec = GoalSpec(workspace_id=str(uuid4()), content_program_id=str(uuid4()), niche="Bees")
        goal = await self.store.create_goal(spec)
        cycle = await self.store.create_cycle(goal.goal_id, [])
        place = await self.stage.place()
        row = await self.ledger.plan(
            goal_id=goal.goal_id,
            cycle_id=cycle.cycle_id,
            place_id=place.card.place_id,
            account=(await place.check()).account or "",
            post=self.stage.case.post,
        )
        self.row_id = row.row_id

    async def work(self) -> Row:
        """One round of a program that has just started."""
        place = await self.stage.place()
        sender = Sender({place.card.place_id: place}, self.ledger, lambda: self.now)
        await sender.send_due()
        await sender.look_due()
        return await self.ledger.get(self.row_id)

    async def pass_time(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        await self.stage.case.pass_time(seconds)

    async def to_the_end(self, what: str, wait: float = 0) -> bool:
        """Work until nothing changes any more. False when the program did not die where it was meant to."""
        await self.plan()
        try:
            await self.work()
        except _Died:
            pass
        else:
            if self.ledger.die_at is not None:
                return False
        until = (await self.ledger.get(self.row_id)).taken_until
        if until is not None:
            await self.pass_time((until - self.now).total_seconds())
        await self.pass_time(wait)
        for _ in range(12):
            row = await self.work()
            await self.stage.case.finish()
            await self.pass_time(300)
        self.stage.seen.answers.append(repr(dict(row.notes)) + str(row.reason))
        posts = self.stage.case.posts()
        _must(posts <= 1, f"After {what}, going on made a second post.")
        _must(
            row.state in ("live", "unknown"), f"After {what}, the post ended as {row.state} and not live or unknown."
        )
        _must(row.state != "live" or posts == 1, f"After {what}, the post is called live but is not there.")
        return True


async def _cuts(make: Make, cases: Cases) -> None:
    """Let the program die at every point that matters, each time with a service of its own."""

    async def cut(die_at: Any, what: str, wait: float = 0) -> bool:
        async with _staged(make, cases) as stage:
            run = _Run(stage)
            run.ledger.die_at = die_at
            return await run.to_the_end(what, wait)

    await cut("save", "a program that died before it wrote down that the post was sent")
    # Longer than any place remembers a key, so only looking can help.
    await cut("save", "a program that died and came back after three days", wait=3 * 86_400)
    sides: tuple[Literal["before", "after"], ...] = ("before", "after")
    for number in range(1, 21):
        reached = [
            await cut((number, side), f"a program that died just {side} note {number} was kept") for side in sides
        ]
        if not any(reached):
            break


_CHECKS: dict[str, Callable[[_Stage], Awaitable[None]]] = {
    "free calls": _free_calls,
    "sending once": _sent_once,
    "a post that only looks alike": _look_alike,
    "another account": _other_account,
    "an outage": _outage,
    "a lost answer": _lost_answer,
    "going on after a lost answer": _lost_answer_goes_on,
    "taking down": _taking_down,
    "taking down in vain": _taking_down_in_vain,
    "numbers": _numbers,
}
