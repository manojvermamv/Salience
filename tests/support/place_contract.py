"""The suite every place must pass, run against a stand-in for its service.

A place brings two things. `cases()` gives a fresh stand-in service with nothing in it, as a `Case`, for each check.
`make(case)` gives a new place that talks to that service, as a program that has just started would have.

    left_out = await check_place(lambda case: MyPlace(case.url, case.key), MyCase)
    assert left_out == ()

A place that takes words runs all of it once more with `check_words`, and a thread has checks of its own.

A failed check raises AssertionError with a sentence. What a service cannot stage is returned by name, never passed
over in silence. Sends that are cut off are checked with the real sender, so what is proven is what will happen.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, TypeVar
from uuid import uuid4

from salience.base.contracts import GoalSpec
from salience.base.store_memory import InMemoryBaseStore
from salience.posting import kinds, rules
from salience.posting.contracts import (
    Anything,
    NotAllowedNow,
    Numbers,
    Place,
    PlaceBroken,
    Post,
    Shown,
    ShownWords,
    Slides,
    Standing,
    Usable,
    Words,
)
from salience.posting.ledger import InMemoryLedger, Notice, Row
from salience.posting.sender import Sender

T = TypeVar("T")
THERE = ("delivered", "live")
MOST_NOTES = 20


class CannotStage(Exception):
    """This service has no such thing, so the check is left out and named."""


class Case:
    """One fresh stand-in service, and what the suite does to it. Fill in what the service has."""

    post: Anything  # one that the place takes
    words: Words  # the same without a video, for `check_words`
    slides: Slides  # pictures with words beside them, for `check_slides`
    parts: int = 1  # how many posts the service makes of `post`. `check_words` sets it
    secrets: tuple[str, ...] = ()  # the values that must never be seen in answers, notes, errors or logs

    def posts(self) -> int:
        """How many posts the service holds now, whoever made them."""
        raise NotImplementedError

    def writes(self) -> int:
        """How many calls that make or change something the service has had so far."""
        raise NotImplementedError

    async def finish(self) -> None:
        """The service gets done with everything it was given, so that posts are live."""

    def is_live(self) -> bool:
        """Whether others can see the newest post by now, or the service is still working on it."""
        raise CannotStage

    async def pass_time(self, seconds: float) -> None:
        """So much more time goes by on the service's clock. It forgets keys and uploads when the real one would."""
        raise CannotStage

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

    async def meets(self, call: int, what: Literal["lost", "refused"]) -> None:
        """What the nth call that makes a post meets, counted from now: it works and its answer is lost, or the service
        says no to it for good."""
        raise CannotStage

    async def thread(self) -> list[str]:
        """The texts of the thread that is there, as the service shows them, from its first post on along the answers."""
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
    left_out: list[str] = []
    for name, check in _CHECKS.items():
        try:
            async with _staged(make, cases) as stage:
                await check(stage)
        except CannotStage:
            left_out.append(name)
    await _ends_when_told(make, cases)
    left_out += await _cuts(make, cases, alike=False)
    if "a post that only looks alike" not in left_out:
        await _cuts(make, cases, alike=True)
    return tuple(left_out)


async def check_words(make: Make, cases: Cases) -> tuple[str, ...]:
    """The same for a place that takes words, with the case's `words` as its post: first as one text and then, where the
    place has threads, as they are. Returns what could not be staged, with a mark for what belongs to a thread."""

    async def of(parts: int) -> Any:
        case = await _value(cases())
        case.post = case.words.model_copy(update={"parts": case.words.parts[:parts]})
        case.parts = parts
        return case

    first = await _value(cases())
    count = len(first.words.parts)
    place = await _value(make(first))
    has_threads = place.card.takes_threads
    await place.aclose()
    await first.close()
    _must(count >= 3, "The case's words need three parts at least, so that a thread has a middle.")
    left_out = list(await check_place(make, lambda: of(1)))
    if not has_threads:
        return tuple(left_out)
    left_out += [f"thread: {name}" for name in await check_place(make, lambda: of(count))]
    for name, check in _THREAD_CHECKS.items():
        try:
            async with _staged(make, lambda: of(count)) as stage:
                await check(stage)
        except CannotStage:
            left_out.append(f"thread: {name}")
    return tuple(left_out)


async def check_slides(make: Make, cases: Cases) -> tuple[str, ...]:
    """The same for a place that takes slides, with the case's `slides` as its post. They are one post there."""

    async def of() -> Any:
        case = await _value(cases())
        case.post, case.parts = case.slides, 1
        return case

    return await check_place(make, of)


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
        self.no: BaseException | None = None
        self.no_at = 1  # the question that is answered so, and all after it
        self.asked = 0

    async def read(self) -> dict[str, str]:
        return dict(self.kept)

    async def write(self, name: str, value: str) -> None:
        self.kept[name] = value

    async def may_post(self) -> None:
        self.asked += 1
        if self.no is not None and self.asked >= self.no_at:
            raise self.no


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

    def shown_words(self, words: Words) -> ShownWords:
        return kinds.writer(self._place).shown_words(words)

    async def words_problems(self, words: Words) -> tuple[str, ...]:
        return await self._call("words_problems", kinds.writer(self._place).words_problems(words))

    async def send_words(self, words: Words, key: str, notes: Any) -> Standing:
        return await self._call("send_words", kinds.writer(self._place).send_words(words, key, notes))

    async def look_words(self, words: Words, key: str, notes: Any, handle: str | None, since: datetime) -> Standing:
        return await self._call("look_words", kinds.writer(self._place).look_words(words, key, notes, handle, since))

    def shown_slides(self, slides: Slides) -> ShownWords:
        shown: ShownWords = self._place.shown_slides(slides)  # type: ignore[attr-defined]
        return shown

    async def slides_problems(self, slides: Slides) -> tuple[str, ...]:
        return await self._call("problems", self._place.slides_problems(slides))  # type: ignore[attr-defined]

    async def send_slides(self, slides: Slides, key: str, notes: Any) -> Standing:
        return await self._call("send", self._place.send_slides(slides, key, notes))  # type: ignore[attr-defined]

    async def look_slides(self, slides: Slides, key: str, notes: Any, handle: str | None, since: datetime) -> Standing:
        return await self._call("look", self._place.look_slides(slides, key, notes, handle, since))  # type: ignore[attr-defined]

    async def take_back_words(self, words: Words, key: str, notes: Any) -> Standing:
        return await self._call("take_back_words", kinds.take_back(self._place, words, key, notes))

    def handle_at(self, address: str) -> str | None:
        return self._place.handle_at(address)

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
        return await kinds.send(place, self.case.post, self.key, self.notes)

    async def look(self, place: _Watched, handle: str | None = None) -> Standing:
        return await kinds.look(place, self.case.post, self.key, self.notes, handle, self.since)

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
    shown = kinds.shown(place, case.post)
    _must(kinds.shown(place, case.post) == shown, "The same post reads differently each time; the yes would mean nothing.")
    broken = rules.problems(place.card, case.post, sent_last_day=0, shown=shown)
    _must(broken == (), f"The case's own post breaks the card's limits: {' '.join(broken)}")
    says = await kinds.problems(place, case.post)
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
    _must(case.posts() == case.parts, f"One send made {case.posts()} posts.")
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
            _must(case.posts() == case.parts, "The same key and notes made a second post within the time the card names.")


async def _no_at_the_last_moment(stage: _Stage) -> None:
    """Told no right before the post is made, a place makes none, and says that none can be there."""
    place = await stage.place()
    stage.notes.no = NotAllowedNow(is_over=True)
    try:
        await stage.send(place)
    except NotAllowedNow as no:
        _must(not no.may_have_sent, "The place says that there may be a post, although it was told not to make one.")
    else:
        _must(False, "The place did not ask its notes whether it may still post, so a stop cannot reach it.")
    await stage.case.finish()
    _must(stage.case.posts() == 0, "The place made a post after it was told not to.")
    _must((await stage.look(place)).state != "live", "The place says that a post is there which was never made.")
    stage.notes.no = None
    await stage.sent(await stage.place())
    _must(stage.case.posts() == stage.case.parts, "After a no at the last moment, a new send did not make one post.")


async def _safe_key(stage: _Stage) -> None:
    """The same key once more, right before the time on the card is over by the service's own clock."""
    case, place = stage.case, await stage.place()
    safe = place.card.same_key_seconds
    if safe == 0:
        return
    try:
        await case.lose_answer()  # The harder way: there is no note of the post.
    except CannotStage:
        pass
    try:
        await stage.send(place)
    except PlaceBroken:
        pass
    await case.pass_time(max(safe - 1, 0))
    try:
        await stage.send(await stage.place())
    except PlaceBroken:
        pass
    _must(case.posts() <= case.parts, "The same key and notes made a second post within the time the card names.")


async def _live_when_it_is(stage: _Stage) -> None:
    case, place = stage.case, await stage.place()
    standing = await stage.send(place)
    for answered in ("send", "look"):
        _must(
            standing.state != "live" or case.is_live(),
            f"{answered} said that the post is live while the service was still working on it.",
        )
        standing = await stage.look(place, standing.handle)
    case.is_live()  # A service that cannot tell is named, also when the place never said live.


async def _address(stage: _Stage) -> None:
    case, place = stage.case, await stage.place()
    standing = await stage.send(place)
    if standing.address is None:
        standing = await stage.look(place, standing.handle)
    if standing.address is None:
        return
    await case.finish()
    handle = (await stage.place()).handle_at(standing.address)
    _must(
        handle is not None and (await stage.look(place, handle)).state == "live",
        "handle_at does not find a post of this place by its own address.",
    )
    for elsewhere in ("https://elsewhere.example/1", "https://elsewhere.example/", "nowhere"):
        _must(place.handle_at(elsewhere) is None, "handle_at took an address from elsewhere for one of this place.")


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
        case.posts() == others + case.parts and sent.address != address,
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
    try:
        answer = await kinds.send(place, case.post, uuid4().hex, _DictNotes())
    except PlaceBroken:
        pass
    else:
        _must(
            answer.state == "unknown" or (answer.state == "refused" and answer.again == "later"),
            f"send answered {answer.state}{' for good' if answer.state == 'refused' else ''} "
            "when the service could not be asked.",
        )
    if place.card.gives_numbers:
        try:
            told = _told(await place.numbers(handle))
        except PlaceBroken:
            told = []
        _must(told == [], f"The place gives a number for {', '.join(told)} when the service could not be asked.")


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
    told = _told(await place.numbers(handle))
    _must(told == [], f"The service did not say {', '.join(told)}, but the place gives a number for it.")


def _told(numbers: Numbers) -> list[str]:
    counts = numbers.model_dump(exclude={"read_at", "counted_until"})
    return [name for name, value in counts.items() if value is not None]


async def _ends_when_told(make: Make, cases: Cases) -> None:
    """Cancel a send after more and more steps, until one is over before it can be cancelled."""
    for steps in (1, 2, 3, 5, 8, 13, 21, 34, 55, 89):
        async with _staged(make, cases) as stage:
            call = asyncio.create_task(stage.send(await stage.place()))
            for _ in range(steps):
                await asyncio.sleep(0)
            if call.done():
                call.exception()  # Looked at, so that nothing is said about it later.
                return
            call.cancel()
            await asyncio.wait({call}, timeout=10)
            _must(
                call.done() and call.cancelled(),
                "send went on after it was told to end. A place never holds back a CancelledError.",
            )


# --- Threads


async def _reads_in_order(stage: _Stage) -> None:
    place = await stage.place()
    handle = await stage.sent(place)
    shown = kinds.shown(place, stage.case.post)
    assert isinstance(shown, ShownWords)
    _must(await stage.case.thread() == list(shown.parts), "The thread does not read as it was shown, part after part.")
    if place.card.takes_replies:
        said = await stage.places[-1]._place.comments(handle)  # type: ignore[attr-defined]
        _must(said == (), "The thread's own posts are told as comments under it.")


async def _no_in_the_middle(stage: _Stage) -> None:
    place = await stage.place()
    stage.notes.no, stage.notes.no_at = NotAllowedNow(is_over=True), stage.case.parts
    try:
        await stage.send(place)
    except NotAllowedNow as no:
        _must(not no.may_have_sent, "All parts were taken back, but the place says that some may be there.")
    else:
        _must(False, "The place did not ask before the last part whether it may still post.")
    _must(stage.case.posts() == 0, "After a no in the middle of a thread, its first parts are still there.")
    stage.notes.no = None
    await stage.sent(await stage.place())
    _must(stage.case.posts() == stage.case.parts, "After a no in the middle, a new send did not make the whole thread.")


async def _refused_in_the_middle(stage: _Stage) -> None:
    await stage.case.meets(stage.case.parts, "refused")
    standing = await stage.send(await stage.place())
    _must(standing.state == "refused", f"send answered {standing.state} when a part was refused.")
    _must(stage.case.posts() == 0, "After a part was refused, the parts before it are still there.")


async def _stuck_in_the_middle(stage: _Stage) -> None:
    """Told no in the middle, and what is there does not go away."""
    place = await stage.place()
    await stage.case.keep_removed()
    stage.notes.no, stage.notes.no_at = NotAllowedNow(is_over=True), stage.case.parts
    try:
        await stage.send(place)
    except NotAllowedNow as no:
        _must(no.may_have_sent, "Parts of the thread are still there, but the place does not say so.")
    standing = await stage.look(await stage.place())
    _must(
        standing.state == "unknown" and standing.reason is not None,
        f"look answered {standing.state} about a thread of which only a part is there, or did not say how much is.",
    )


async def _lost_in_the_middle(stage: _Stage) -> None:
    await stage.case.meets(2, "lost")
    await _Run(stage).to_the_end("the answer to the second part was lost")


async def _found_by_its_address(stage: _Stage) -> None:
    """The owner gave the address of its first post. Taking it down takes down all of it."""
    place = await stage.place()
    standing = await stage.send(place)
    handle = (await stage.place()).handle_at(standing.address or "")
    if handle is None:
        raise CannotStage
    found = await stage.look(place, handle)
    await place.remove(found.handle or handle)
    _must(stage.case.posts() == 0, "Only a part of a thread that was found by its address is taken down.")


async def _half(stage: _Stage) -> _Watched:
    """A program that died right before the last part. Gives the place as the next program has it."""
    stage.notes.no, stage.notes.no_at = _Died(), stage.case.parts
    try:
        await stage.send(await stage.place())
    except _Died:
        pass
    _must(stage.case.posts() == stage.case.parts - 1, "The parts before the last are not there.")
    stage.notes.no = None
    return await stage.place()


async def _half_that_is_there(stage: _Stage) -> None:
    """The owner says that a half thread is there, and takes it down later."""
    place = await _half(stage)
    standing = await stage.look(place)
    _must(standing.state == "unknown" and bool(standing.could_be), "look does not say where a half thread is.")
    handle = place.handle_at(standing.could_be[0])
    found = await stage.look(place, handle)
    _must(
        found.state in THERE and found.reason is not None,
        f"look answered {found.state} by the address of a half thread, or did not say that something is missing.",
    )
    await place.remove(found.handle or "")
    _must(stage.case.posts() == 0, "Only a part of a half thread is taken down, and the rest stays unsaid.")


async def _half_that_is_taken_back(stage: _Stage) -> None:
    place = await _half(stage)
    standing = await place.take_back_words(stage.case.post, stage.key, stage.notes)
    _must(standing.state == "not_there" and stage.case.posts() == 0, "A half thread is not all taken back.")
    await stage.sent(await stage.place())
    _must(stage.case.posts() == stage.case.parts, "After a half thread was taken back, a new send did not make all of it.")


async def _stopped_half(stage: _Stage) -> None:
    run = await _half_run(stage)
    await run.stop()
    for _ in range(4):
        row = await run.work()
        await run.pass_time(300)
    _must(row.state == "cancelled", f"A thread that was stopped in the middle ended as {row.state}.")
    _must(stage.case.posts() == 0, "After a stop in the middle of a thread, its first parts stay there.")


async def _half_said_not_to_be_there(stage: _Stage) -> None:
    """The owner says that it is not there, although a part is. No part may come twice."""
    run = await _half_run(stage)
    # As after a time in which nobody could tell. Some places go on by themselves, and then nobody is asked.
    row = run.ledger._put(replace(await run.ledger.get(run.row_id), state="unknown", under_way=False, taken_until=None))
    await (await run.sender()).settle_unknown(row.row_id, address=None)
    for _ in range(4):
        row = await run.work()
        await stage.case.finish()
        await run.pass_time(300)
    _must(
        row.state == "live" and stage.case.posts() == stage.case.parts,
        f"After the owner said that it is not there, {stage.case.posts()} posts are there, and it is {row.state}.",
    )


async def _half_run(stage: _Stage) -> _Run:
    """The real sender, whose program dies right before the last part."""
    run = _Run(stage)
    run.ledger.die_before_part = stage.case.parts
    await run.plan()
    try:
        await run.work()
    except _Died:
        pass
    _must(stage.case.posts() == stage.case.parts - 1, "The parts before the last are not there.")
    until = (await run.ledger.get(run.row_id)).taken_until
    if until is not None:
        await run.pass_time((until - run.now).total_seconds())
    return run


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
        self.die_before_part = 0
        self.asked = 0

    def _die(self) -> None:
        self.die_at = None
        raise _Died

    async def start(self, row: Row, seconds: float) -> Row | None:
        self.sending = True
        return await super().start(row, seconds)

    async def may_go_on(self, row: Row) -> Any:
        self.asked += 1
        if self.asked == self.die_before_part:
            self._die()
        return await super().may_go_on(row)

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

    def __init__(self, stage: _Stage, alike: str | None = None) -> None:
        self.stage = stage
        self.alike = alike  # the address of somebody else's post that was there before
        self.others = stage.case.posts()
        self.now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
        self.store = InMemoryBaseStore(lambda: self.now)
        self.ledger = _DyingLedger(self.store, lambda: self.now)
        self.row_id = ""

    async def plan(self) -> None:
        spec = GoalSpec(workspace_id=str(uuid4()), content_program_id=str(uuid4()), niche="Bees")
        goal = await self.store.create_goal(spec)
        cycle = await self.store.create_cycle(goal.goal_id, [])
        cycle = await self.store.save_cycle(replace(cycle, stage="publication"), [])
        place = await self.stage.place()
        row = await self.ledger.plan(
            goal_id=goal.goal_id,
            cycle_id=cycle.cycle_id,
            place_id=place.card.place_id,
            account=(await place.check()).account or "",
            post=self.stage.case.post,
        )
        self.row_id = row.row_id

    async def sender(self) -> Sender:
        place = await self.stage.place()
        return Sender({place.card.place_id: place}, self.ledger, lambda: self.now)

    async def stop(self) -> None:
        row = await self.ledger.get(self.row_id)
        await self.store.stop_goal(row.goal_id)

    async def work(self) -> Row:
        """One round of a program that has just started."""
        sender = await self.sender()
        await sender.send_due()
        await sender.look_due()
        return await self.ledger.get(self.row_id)

    async def pass_time(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        try:
            await self.stage.case.pass_time(seconds)
        except CannotStage:
            pass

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
        posts, whole = self.stage.case.posts() - self.others, self.stage.case.parts
        _must(
            row.state != "live" or self.alike is None or (posts == whole and row.address != self.alike),
            f"After {what}, another's post that was there before is taken for this one.",
        )
        _must(posts <= whole, f"After {what}, going on made a second post.")
        _must(
            row.state in ("live", "unknown"), f"After {what}, the post ended as {row.state} and not live or unknown."
        )
        _must(row.state != "live" or posts == whole, f"After {what}, the post is called live but is not all there.")
        return True


async def _cuts(make: Make, cases: Cases, *, alike: bool) -> tuple[str, ...]:
    """Let the program die at every point that matters, each time with a service of its own.

    With `alike`, another's post with the same title is there all the while. Gives the names of what was left out.
    """

    async def cut(die_at: Any, what: str, wait: float = 0) -> bool:
        async with _staged(make, cases) as stage:
            run = _Run(stage, await stage.case.look_alike() if alike else None)
            run.ledger.die_at = die_at
            return await run.to_the_end(what, wait)

    await cut("save", "a program that died before it wrote down that the post was sent")
    # Longer than most places remember a key, so only looking can help.
    await cut("save", "a program that died and came back after three days", wait=3 * 86_400)
    sides: tuple[Literal["before", "after"], ...] = ("before", "after")
    for number in range(1, MOST_NOTES + 1):
        reached = [
            await cut((number, side), f"a program that died just {side} note {number} was kept") for side in sides
        ]
        if not any(reached):
            return ()
    return (f"dying at a note after the {MOST_NOTES}th",)


_CHECKS: dict[str, Callable[[_Stage], Awaitable[None]]] = {
    "free calls": _free_calls,
    "sending once": _sent_once,
    "a no at the last moment": _no_at_the_last_moment,
    "the time a key is safe": _safe_key,
    "live only when it is": _live_when_it_is,
    "the address of a post": _address,
    "a post that only looks alike": _look_alike,
    "another account": _other_account,
    "an outage": _outage,
    "a lost answer": _lost_answer,
    "going on after a lost answer": _lost_answer_goes_on,
    "taking down": _taking_down,
    "taking down in vain": _taking_down_in_vain,
    "numbers": _numbers,
}
_THREAD_CHECKS: dict[str, Callable[[_Stage], Awaitable[None]]] = {
    "reading in order": _reads_in_order,
    "a no in the middle": _no_in_the_middle,
    "a part that is refused": _refused_in_the_middle,
    "parts that stay": _stuck_in_the_middle,
    "a lost answer in the middle": _lost_in_the_middle,
    "found by its address": _found_by_its_address,
    "half of it that is there": _half_that_is_there,
    "half of it that is taken back": _half_that_is_taken_back,
    "a stop with half of it there": _stopped_half,
    "half of it said not to be there": _half_said_not_to_be_there,
}
