"""Workers that sleep, hang, die or ignore their end never make a second post, and never lose sight of the first."""

import asyncio
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.posting.contracts import Notes, PlaceBroken, Post, Standing
from salience.posting.sender import Sender
from salience.shared.clock import utcnow
from support.desk import CUT_OFF, Desk
from support.places import DELIVERED, LIVE, NOT_THERE, PaperDown, PaperPlace, PaperService, ScriptedPlace


class SlowPaper(PaperPlace):
    """A good place. A test can let something happen between its last question and the call that makes the post."""

    def __init__(self, service: PaperService) -> None:
        super().__init__(service)
        self.pause: Any = None

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        draft = (await notes.read()).get("draft")
        try:
            if draft is None:
                draft = self.service.draft(self.token)
                await notes.write("draft", draft)
            made = self.service.draft_became(self.token, draft)
            if self.pause is not None:
                pause, self.pause = self.pause, None
                await pause()
            return self._standing(made or self.service.publish(self.token, post.title, draft=draft))
        except PaperDown:
            raise PlaceBroken("Paper stopped answering.", may_have_sent=True) from None


def another_program(desk: Desk) -> Sender:
    """A sender as in a program of its own: it does not know what calls this one has open."""
    sender = Sender({"paper": desk.place}, desk.ledger, desk.clock)
    sender._sending = set()
    return sender


@pytest.mark.asyncio
@pytest.mark.parametrize("other", ["the same program", "another program"])
@pytest.mark.parametrize("planned", [False, True])
@pytest.mark.parametrize("hours", [1, 3, 30])
async def test_a_computer_that_sleeps_inside_a_send_makes_one_post(
    tmp_path: Path, hours: int, planned: bool, other: str
) -> None:
    service = PaperService()
    place = SlowPaper(service)
    desk = Desk(tmp_path, place)
    at_waking = desk.sender if other == "the same program" else another_program(desk)

    async def asleep() -> None:
        desk.clock.forward(hours=hours)  # The lid is closed and opened. The clock that limits calls stood still.
        await at_waking.send_due()
        await at_waking.look_due()

    place.pause = asleep
    await desk.plan(send_at=desk.clock() + timedelta(hours=1) if planned else None)
    await desk.after(hours=1 if planned else 0)
    for post in service.posts.values():
        post["live"] = True
    for _ in range(3):
        row = await desk.after(minutes=5)
    assert (row.state, len(service.posts)) == ("live", 1)
    assert row.address in {f"https://paper.example/{post}" for post in service.posts}


@pytest.mark.asyncio
async def test_what_a_place_says_after_waking_is_asked_for_again_with_its_handle(tmp_path: Path) -> None:
    async def asleep() -> Standing:
        desk.clock.forward(hours=1)
        return LIVE

    desk = Desk(tmp_path, ScriptedPlace(send=asleep, look=LIVE))
    await desk.plan()
    row = await desk.after()
    assert (row.state, row.handle, row.under_way) == ("sending", "1", False)
    assert (await desk.after(seconds=5)).state == "live"
    assert (desk.place.count("send"), desk.place.handles) == (1, ["1"])


@pytest.mark.asyncio
async def test_a_call_that_goes_on_after_waking_is_ended_at_once(tmp_path: Path) -> None:
    async def asleep() -> Standing:
        desk.clock.forward(hours=1)
        await asyncio.Event().wait()
        return LIVE

    desk = Desk(tmp_path, ScriptedPlace(send=asleep, look=NOT_THERE), loan_seconds=2)
    await desk.plan()
    async with asyncio.timeout(1):
        row = await desk.after()
    assert (row.state, row.under_way, desk.place.count("send")) == ("sending", False, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["read", "write", "write, and sleep while it is kept"])
async def test_a_place_that_turns_to_its_notes_first_cannot_post_after_waking(tmp_path: Path, how: str) -> None:
    posts = 0

    class Careful(ScriptedPlace):
        async def send(self, post: Post, key: str, notes: Notes) -> Standing:
            nonlocal posts
            if "while" not in how:
                desk.clock.forward(hours=1)
            await (notes.read() if how == "read" else notes.write("posting", "now"))
            posts += 1
            return LIVE

    desk = Desk(tmp_path, Careful(look=NOT_THERE))
    keep = desk.ledger.note

    async def note(row: Any, name: str, value: str) -> None:
        await keep(row, name, value)
        if "while" in how:
            desk.clock.forward(hours=1)

    desk.ledger.note = note  # type: ignore[method-assign]
    await desk.plan()
    assert ((await desk.after()).state, posts) == ("sending", 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("hours", [1, 3, 30])
async def test_a_sleep_during_the_checks_sends_nothing_too_late(tmp_path: Path, hours: int) -> None:
    class Sleepy(ScriptedPlace):
        async def problems(self, post: Post) -> tuple[str, ...]:
            if self.count("check") == 2:
                desk.clock.forward(hours=hours)
            return ()

    desk = Desk(tmp_path, Sleepy())
    row = await desk.plan(send_at=desk.clock() + timedelta(hours=1))
    await desk.after()
    await desk.after(hours=1)
    assert desk.place.count("send") == 0
    row = await desk.after(minutes=5)
    assert (row.held, row.state) == ((False, "live") if hours == 1 else (True, "planned"))


@pytest.mark.asyncio
async def test_the_time_is_asked_again_right_before_the_send(tmp_path: Path) -> None:
    class Slow(ScriptedPlace):
        async def problems(self, post: Post) -> tuple[str, ...]:
            if self.count("check") == 2:
                desk.clock.forward(minutes=1)
            return ()

    desk = Desk(tmp_path, Slow())
    await desk.plan(send_at=desk.clock() + timedelta(hours=1))
    await desk.after()
    row = await desk.after(hours=2, minutes=59, seconds=30)
    assert (row.held, desk.place.count("send")) == (True, 0)


@pytest.mark.asyncio
async def test_a_clock_that_is_set_back_during_a_call_makes_no_loan_longer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def away(row: Any, seconds: float) -> None:
        raise ConnectionError("The database is away.")

    async def set_back() -> Standing:
        desk.clock.forward(hours=-1)
        monkeypatch.setattr(desk.ledger, "renew", away)
        await asyncio.sleep(2)
        return LIVE

    desk = Desk(tmp_path, ScriptedPlace(send=set_back), loan_seconds=0.2)
    await desk.plan()
    async with asyncio.timeout(1):
        row = await desk.after()
    assert (row.state, row.handle) == ("sending", None)


async def _keep_trying(sender: Sender, inside: "Inside", seconds: float) -> None:
    """Once the first call is under way, look for work again and again."""
    while not inside.now:
        await asyncio.sleep(0.001)
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        await sender.send_due()
        await sender.look_due()
        await asyncio.sleep(0.02)


class Inside:
    """How many calls of `send` are under way at the same time."""

    def __init__(self) -> None:
        self.now = self.most = 0

    def __enter__(self) -> None:
        self.now += 1
        self.most = max(self.most, self.now)

    def __exit__(self, *_: object) -> None:
        self.now -= 1


@pytest.mark.asyncio
async def test_a_long_send_keeps_its_short_loan_while_others_keep_trying(tmp_path: Path) -> None:
    """On real clocks: the send takes six times as long as the loan, which is renewed all the while."""
    inside = Inside()

    async def upload() -> Standing:
        with inside:
            await asyncio.sleep(1.2)
        return LIVE

    desk = Desk(tmp_path, ScriptedPlace(send=upload), clock=utcnow, loan_seconds=0.2)
    await desk.plan()
    working = asyncio.create_task(desk.sender.send_due())
    await _keep_trying(another_program(desk), inside, 1.0)
    assert (await working, inside.most, desk.place.count("send")) == (1, 1, 1)
    assert (await desk.row()).state == "live"


@pytest.mark.asyncio
async def test_two_workers_are_never_both_inside_a_send_when_the_first_one_hangs(tmp_path: Path) -> None:
    """On real clocks: the first call hangs until its limit, which is longer than the loan."""
    inside = Inside()

    async def hang() -> Standing:
        with inside:
            await asyncio.Event().wait()
        return LIVE

    desk = Desk(tmp_path, ScriptedPlace(send=hang, look=NOT_THERE), clock=utcnow, send_seconds=0.6, loan_seconds=0.2)
    await desk.plan()
    hanging = asyncio.create_task(desk.sender.send_due())
    await _keep_trying(another_program(desk), inside, 1.0)
    assert (await hanging, inside.most, desk.place.count("send")) == (1, 1, 1)
    row = await desk.row()
    assert (row.state, row.reason, row.taken_until) == ("sending", "Paper did not answer in time.", None)


@pytest.mark.asyncio
async def test_a_call_about_a_row_that_a_command_took_over_is_ended(tmp_path: Path) -> None:
    async def hang() -> Standing:
        desk.place.now_look([LIVE, NOT_THERE])
        assert (await desk.sender.take_down(desk.row_id)).state == "removed"
        await asyncio.Event().wait()
        return LIVE

    desk = Desk(tmp_path, ScriptedPlace(send=DELIVERED, look=hang), loan_seconds=2)
    await desk.plan()
    await desk.after()
    async with asyncio.timeout(1):
        assert (await desk.after(seconds=5)).state == "removed"


@pytest.mark.asyncio
@pytest.mark.parametrize("ignores_its_end", [False, True])
async def test_a_renewal_that_never_comes_back_does_not_keep_a_call_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ignores_its_end: bool
) -> None:
    """The first program's database hangs once its send began. The second program has a good connection."""
    inside = Inside()
    calls = 0

    async def upload() -> Standing:
        nonlocal calls
        calls += 1
        if calls > 1:
            assert inside.now == 0
            return LIVE
        with inside:
            await asyncio.sleep(4)
        return LIVE

    desk = Desk(tmp_path, ScriptedPlace(send=upload, look=NOT_THERE), clock=utcnow, loan_seconds=0.6)
    await desk.plan()
    renew = desk.ledger.renew

    async def hang(row: Any, seconds: float) -> None:
        if row.loan > 1 or not inside.now:
            return await renew(row, seconds)
        until = time.monotonic() + 3
        while time.monotonic() < until:
            try:
                await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                if not ignores_its_end:
                    raise

    monkeypatch.setattr(desk.ledger, "renew", hang)
    began = time.monotonic()
    working = asyncio.create_task(desk.sender.send_due())
    await _keep_trying(another_program(desk), inside, 1.0)
    assert (inside.now, inside.most) == (0, 1)
    await working
    assert time.monotonic() - began < 2


@pytest.mark.asyncio
async def test_no_place_is_called_while_the_loan_cannot_be_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hang(row: Any, seconds: float) -> None:
        await asyncio.Event().wait()

    desk = Desk(tmp_path, ScriptedPlace(), loan_seconds=0.4)
    await desk.plan()
    monkeypatch.setattr(desk.ledger, "renew", hang)
    async with asyncio.timeout(1):
        assert await desk.sender.send_due() == 0
    assert desk.place.calls == [] and (await desk.row()).state == "planned"


@pytest.mark.asyncio
@pytest.mark.parametrize("other", ["the same program", "another program"])
async def test_a_place_that_ignores_its_end_still_has_only_one_send_under_way(tmp_path: Path, other: str) -> None:
    inside = Inside()

    async def stubborn() -> Standing:
        with inside:
            until = time.monotonic() + 1
            while time.monotonic() < until:
                try:
                    await asyncio.sleep(0.05)
                except asyncio.CancelledError:
                    pass
        return LIVE

    desk = Desk(
        tmp_path, ScriptedPlace(send=stubborn, look=NOT_THERE), clock=utcnow, send_seconds=0.2, loan_seconds=0.2
    )
    await desk.plan()
    working = asyncio.create_task(desk.sender.send_due())
    await _keep_trying(desk.sender if other == "the same program" else another_program(desk), inside, 0.9)
    await working
    assert (inside.most, desk.place.count("send")) == (1, 1)


@pytest.mark.asyncio
async def test_a_program_never_sends_for_a_row_while_its_own_call_for_it_is_open(tmp_path: Path) -> None:
    """Even when the row was given to somebody else and back, as after a long sleep."""
    second = 0

    async def asleep() -> Standing:
        nonlocal second
        for _ in range(4):
            desk.clock.forward(hours=1)
            second += await Sender({"paper": desk.place}, desk.ledger, desk.clock).send_due()
        return LIVE

    desk = Desk(tmp_path, ScriptedPlace(send=[asleep, LIVE], look=NOT_THERE))
    await desk.plan()
    await desk.sender.send_due()
    assert (second, desk.place.count("send")) == (0, 1)


@pytest.mark.asyncio
async def test_a_stopped_send_whose_worker_never_came_back_is_not_called_unsent_at_the_first_look(
    tmp_path: Path,
) -> None:
    """The worker may have slept and be about to end its call, with the post made in the meantime."""
    desk = Desk(tmp_path, ScriptedPlace(send=asyncio.CancelledError(), look=NOT_THERE))
    await desk.plan()
    with pytest.raises(asyncio.CancelledError):
        await desk.sender.send_due()
    await desk.store.stop_goal(desk.goal_id)
    assert (await desk.after(minutes=5)).state == "sending"
    assert (await desk.after(seconds=5)).state == "cancelled"


@pytest.mark.asyncio
async def test_a_send_that_was_cut_off_properly_is_looked_at_once_before_it_goes_on(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace(send=[CUT_OFF, LIVE], look=NOT_THERE))
    await desk.plan()
    await desk.after()
    assert (await desk.after(seconds=5)).state == "live"
    assert desk.place.count("look") == 1
