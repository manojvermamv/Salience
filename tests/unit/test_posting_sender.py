"""How the sender puts a video in a place once, and always knows where it stands."""

import asyncio
import logging
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.base.store import NotFound
from salience.posting.contracts import Limit, PlaceBroken, Post, Standing, Usable
from salience.posting.ledger import InTheWay, Row
from salience.posting.sender import Problem, Sender
from support.desk import CUT_OFF, NOT_SENT, Desk, sent, unknown_desk
from support.places import (
    ACCOUNT,
    DELIVERED,
    LIVE,
    NOT_THERE,
    UNKNOWN,
    ScriptedPlace,
    make_post,
    refused,
)

# --- Sending


@pytest.mark.asyncio
async def test_a_post_is_sent_once_and_its_state_is_the_places_own(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace())
    planned = await desk.plan()
    on_record: list[Row] = []

    async def sending() -> Standing:
        on_record.append(await desk.row())
        return LIVE

    desk.place.now_send(sending)
    assert await desk.sender.send_due() == 1
    row = await desk.row()
    assert (row.state, row.handle, row.address, row.who_can_see) == ("live", "1", LIVE.address, "everyone")
    assert (row.sent_at, row.live_at, row.tries, row.reason) == (desk.clock(), desk.clock(), 1, None)
    assert (row.next_look_at, row.taken_until) == (None, None)
    # It was on record as being sent, with its key, before the place was asked.
    assert (on_record[0].state, on_record[0].key) == ("sending", planned.key) == ("sending", desk.place.keys[0])
    assert (await desk.after(days=1)).state == "live"
    assert await desk.sender.send_due() == 0
    assert desk.place.count("send") == 1
    assert await desk.notices() == []


@pytest.mark.asyncio
async def test_a_delivered_post_is_looked_at_after_5_15_and_60_seconds_and_then_every_5_minutes(tmp_path: Path) -> None:
    desk, row = await sent(tmp_path, ScriptedPlace(send=DELIVERED, look=DELIVERED))
    assert (row.state, row.handle, row.delivered_at) == ("delivered", "1", desk.clock())
    for wait in (5, 15, 60, 300, 300):
        looks = desk.place.count("look")
        await desk.after(seconds=wait - 1)
        assert desk.place.count("look") == looks
        await desk.after(seconds=1)
        assert desk.place.count("look") == looks + 1
    assert desk.place.handles == ["1"] * 5 and desk.place.since == [row.sent_at] * 5
    desk.place.now_look(LIVE)
    assert (await desk.after(minutes=5)).state == "live"
    assert desk.place.count("send") == 1


@pytest.mark.asyncio
async def test_a_place_can_say_when_to_look_again(tmp_path: Path) -> None:
    wait = Standing(state="delivered", handle="1", wait_seconds=40)
    desk, row = await sent(tmp_path, ScriptedPlace(send=wait, look=DELIVERED))
    assert row.next_look_at == desk.clock() + timedelta(seconds=40)
    forever = Standing(state="delivered", handle="1", wait_seconds=float("inf"))
    desk, row = await sent(tmp_path, ScriptedPlace(send=forever))
    # Never later than when the owner is to be told that it takes long.
    assert (row.state, row.next_look_at) == ("delivered", desk.clock() + timedelta(hours=6))


@pytest.mark.asyncio
async def test_a_place_that_cannot_be_asked_can_say_when_to_ask_again(tmp_path: Path) -> None:
    for send in (DELIVERED, CUT_OFF):
        desk, _ = await sent(tmp_path, ScriptedPlace(send=send))
        desk.place.usable = Usable(problem="Paper is busy.", cause="passing", wait_seconds=3600)
        row = await desk.after(seconds=5)
        assert row.next_look_at == desk.clock() + timedelta(hours=1)


@pytest.mark.asyncio
async def test_a_place_that_asked_to_be_left_alone_gets_no_call_until_then(tmp_path: Path) -> None:
    """Not about another post either, nor from the publish gate."""
    busy = PlaceBroken("Paper is asked too often.", wait_seconds=1800)
    place = ScriptedPlace(send=[DELIVERED, LIVE], look=[busy, LIVE])
    desk, first = await sent(tmp_path, place)
    row = await desk.after(seconds=5)
    assert (row.state, row.next_look_at) == ("delivered", desk.clock() + timedelta(seconds=1800))
    calls = len(place.calls)
    second = await desk.plan(cycle_id=await desk.new_cycle())
    row = await desk.after(minutes=10)
    assert (row.state, row.reason, row.next_look_at) == (
        "planned", "Paper is asked too often.", desk.clock() + timedelta(minutes=20)
    )
    assert await desk.sender.preflight(row.post, ["paper"]) == (
        Problem("paper", "Paper is asked too often.", passing=True),
    )
    assert (await desk.sender.take_down(first.row_id)).state == "removing"
    await desk.after(minutes=19)
    assert len(place.calls) == calls
    place.now_look([LIVE, NOT_THERE])
    await desk.after(minutes=1)
    states = [(await desk.ledger.get(each.row_id)).state for each in (first, second)]
    assert states == ["removed", "live"]


@pytest.mark.asyncio
@pytest.mark.parametrize("sent_already", [False, True])
async def test_a_send_that_broke_with_a_wait_is_taken_up_after_it(tmp_path: Path, sent_already: bool) -> None:
    broken = PlaceBroken("Paper is asked too often.", may_have_sent=sent_already, wait_seconds=2 * 86_400)
    desk, row = await sent(tmp_path, ScriptedPlace(send=[broken, LIVE], look=LIVE, same_key_seconds=10**7))
    assert (row.state, row.next_look_at) == (
        "sending" if sent_already else "planned", desk.clock() + timedelta(days=2)
    )
    calls = len(desk.place.calls)
    await desk.after(days=2, seconds=-1)
    assert len(desk.place.calls) == calls
    assert (await desk.after(seconds=1)).state == "live"


@pytest.mark.asyncio
async def test_a_delivered_post_of_a_place_that_is_gone_from_here_is_told_of(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=DELIVERED))
    desk.sender = Sender({}, desk.ledger, desk.clock)
    for _ in range(48):
        row = await desk.after(hours=1)
    sentence = (
        "The place it was sent to has had the video for more than 6 hours and cannot be asked about it. "
        "This place is not set up here."
    )
    assert (row.state, row.reason, await desk.notices()) == ("delivered", sentence, [("post_slow", sentence)])


@pytest.mark.asyncio
async def test_a_post_delivered_for_6_hours_gives_one_notice_and_stays_delivered(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=DELIVERED, look=DELIVERED))
    row = await desk.after(hours=5, minutes=59)
    assert (row.reason, await desk.notices()) == (None, [])
    # Also when the place cannot be asked just then.
    desk.place.now_look(NOT_SENT)
    row = await desk.after(minutes=5)
    not_asked = (
        "Paper has had the video for more than 6 hours and cannot be asked about it. Paper could not be reached."
    )
    assert (row.state, row.reason) == ("delivered", not_asked)
    desk.place.now_look(DELIVERED)
    for _ in range(3):
        row = await desk.after(hours=7)
    sentence = "Paper has had the video for more than 6 hours and is not done with it yet."
    assert (row.state, row.reason) == ("delivered", sentence)
    assert await desk.notices() == [("post_slow", not_asked)]


@pytest.mark.asyncio
async def test_a_post_that_waits_for_its_owner_says_so_at_once_and_is_never_called_slow(tmp_path: Path) -> None:
    sentence = "It waits in your drafts. Publish it there."
    waits = Standing(state="delivered", handle="1", reason=sentence, waits_for_owner=True, wait_seconds=900)
    desk, row = await sent(tmp_path, ScriptedPlace(send=DELIVERED, look=waits))
    assert (row.reason, await desk.notices()) == (None, [])
    for _ in range(5):
        row = await desk.after(hours=7)
        assert (row.state, row.reason, row.live_at) == ("delivered", sentence, None)
    assert row.next_look_at == desk.clock() + timedelta(seconds=900)
    assert await desk.notices() == [("post_waits", sentence)]
    # A place that cannot be asked for a while does not make the owner be told again.
    desk.place.now_look(NOT_SENT)
    await desk.after(hours=1)
    desk.place.now_look(waits)
    assert (await desk.after(hours=1)).reason == sentence
    assert [kind for kind, _ in await desk.notices()] == ["post_waits", "post_slow"]
    desk.place.now_look(LIVE)
    row = await desk.after(hours=1)
    assert (row.state, row.reason) == ("live", None)


def test_only_a_delivered_post_waits_for_its_owner_and_it_says_for_what() -> None:
    for told in ({"state": "live", "reason": "So."}, {"state": "delivered"}):
        with pytest.raises(ValueError, match="waits for its owner"):
            Standing(handle="1", waits_for_owner=True, **told)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_slow_post_is_told_of_even_when_its_row_said_something_else(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=DELIVERED, look=DELIVERED, can_take_down=False))
    row = await desk.sender.take_down(desk.row_id)
    assert row.state == "delivered" and row.reason is not None
    for _ in range(3):
        await desk.after(hours=6)
    assert [kind for kind, _ in await desk.notices()] == ["post_slow"]


@pytest.mark.asyncio
async def test_a_post_that_is_taken_and_refused_an_hour_later_is_refused(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=DELIVERED, look=DELIVERED))
    await desk.after(minutes=30)
    desk.place.now_look(refused("Paper found the music in another video."))
    row = await desk.after(minutes=30)
    assert (row.state, row.reason) == ("refused", "Paper found the music in another video.")
    assert (await desk.after(days=1)).state == "refused"
    assert desk.place.count("send") == 1


@pytest.mark.asyncio
async def test_a_post_that_the_place_took_and_then_lost_is_not_called_live_or_removed(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=DELIVERED, look=NOT_THERE))
    row = await desk.after(seconds=5)
    assert (row.state, row.reason) == ("refused", "Paper took the video and then no longer had it.")


@pytest.mark.asyncio
async def test_the_owner_is_told_when_others_can_see_a_post_than_was_asked(tmp_path: Path) -> None:
    private = Standing(state="live", handle="1", who_can_see="only_me")
    desk, row = await sent(tmp_path, ScriptedPlace(send=private))
    sentence = "The video is on Paper, but only you can see it. It was meant for everyone."
    assert (row.state, row.who_can_see, row.reason) == ("live", "only_me", sentence)
    assert await desk.notices() == [("post_seen_by", sentence)]


SAYS = "The captions could not be added yet."
LIVE_BUT = Standing(state="live", handle="1", reason=SAYS)


@pytest.mark.asyncio
async def test_what_a_place_could_not_do_yet_is_looked_at_for_a_day_and_then_told_once(tmp_path: Path) -> None:
    """After 5, 15 and 60 minutes, then every 6 hours, and a last time when the day is over."""
    delivered = Standing(state="delivered", handle="1", reason=SAYS)
    desk, row = await sent(tmp_path, ScriptedPlace(send=delivered, look=LIVE_BUT))
    assert (row.state, row.reason) == ("delivered", SAYS)
    row = await desk.after(seconds=5)
    assert (row.state, row.reason) == ("live", SAYS)
    waits = [timedelta(minutes=5), timedelta(minutes=15), timedelta(minutes=60), *[timedelta(hours=6)] * 3]
    waits.append(timedelta(days=1) - sum(waits, timedelta()))
    for wait in waits:
        assert await desk.notices() == [] and row.next_look_at == desk.clock() + wait
        looks = desk.place.count("look")
        row = await desk.after(seconds=wait.total_seconds())
        assert (row.state, row.reason, desk.place.count("look")) == ("live", SAYS, looks + 1)
    assert (row.next_look_at, await desk.notices()) == (None, [("post_remark", SAYS)])
    assert (await desk.sender.look(desk.row_id)).reason == SAYS
    assert (row.next_look_at, len(await desk.notices())) == (None, 1)


@pytest.mark.asyncio
async def test_a_place_that_mended_it_has_nothing_more_to_say(tmp_path: Path) -> None:
    desk, row = await sent(tmp_path, ScriptedPlace(send=LIVE_BUT, look=[LIVE_BUT, NOT_SENT, LIVE]))
    for minutes in (5, 15):
        row = await desk.after(minutes=minutes)
        assert (row.state, row.reason) == ("live", SAYS)
    row = await desk.after(minutes=60)
    assert (row.state, row.reason, row.next_look_at) == ("live", None, None)
    await desk.after(days=2)
    assert desk.place.count("look") == 3 and await desk.notices() == []


@pytest.mark.asyncio
async def test_a_live_post_that_lacks_something_is_left_alone_when_the_place_asks_for_it(tmp_path: Path) -> None:
    busy = PlaceBroken("Paper is asked too often.", wait_seconds=7200)
    desk, _ = await sent(tmp_path, ScriptedPlace(send=LIVE_BUT, look=busy))
    row = await desk.after(minutes=5)
    assert (row.state, row.reason, row.next_look_at) == ("live", SAYS, desk.clock() + timedelta(hours=2))


@pytest.mark.asyncio
@pytest.mark.parametrize("look", [NOT_SENT, UNKNOWN, KeyError("x")])
async def test_when_it_cannot_be_asked_for_a_day_the_owner_is_told_all_the_same(tmp_path: Path, look: Any) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=LIVE_BUT, look=look))
    for _ in range(26):
        row = await desk.after(hours=1)
    assert (row.state, row.reason, row.next_look_at) == ("live", SAYS, None)
    assert await desk.notices() == [("post_remark", SAYS)]


@pytest.mark.asyncio
async def test_a_different_audience_is_told_at_once_and_what_may_be_mended_only_later(tmp_path: Path) -> None:
    live = Standing(state="live", handle="1", reason=SAYS, who_can_see="only_me")
    desk, row = await sent(tmp_path, ScriptedPlace(send=live, look=live))
    seen = "The video is on Paper, but only you can see it. It was meant for everyone."
    assert row.reason == f"{SAYS} {seen}"
    for _ in range(26):
        await desk.after(hours=1)
    assert await desk.notices() == [("post_seen_by", seen), ("post_remark", SAYS)]


@pytest.mark.asyncio
async def test_a_slow_place_does_not_hold_up_another_post(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace())
    go_on = asyncio.Event()

    async def slow() -> Standing:
        await go_on.wait()
        return LIVE

    desk.place.now_send([slow, LIVE])
    first, second = await desk.plan(place_id="paper"), None
    desk.sender = Sender({"paper": desk.place, "other": desk.place}, desk.ledger, desk.clock)
    second = await desk.plan(place_id="other")
    working = asyncio.create_task(desk.sender.send_due())
    for _ in range(50):
        await asyncio.sleep(0.01)
        states = {(await desk.ledger.get(row.row_id)).state for row in (first, second)}
        if states == {"sending", "live"}:
            break
    assert states == {"sending", "live"}
    go_on.set()
    assert await working == 2


# --- Refusals


@pytest.mark.asyncio
async def test_a_refusal_for_good_is_never_sent_again(tmp_path: Path) -> None:
    desk, row = await sent(tmp_path, ScriptedPlace(send=refused()))
    assert (row.state, row.reason) == ("refused", "Paper does not take videos of bees.")
    await desk.after(days=2)
    assert desk.place.count("send") == 1


@pytest.mark.asyncio
async def test_a_refusal_for_now_is_tried_again_after_1_2_and_4_hours_and_then_stands(tmp_path: Path) -> None:
    desk, row = await sent(tmp_path, ScriptedPlace(send=refused("Paper is full.", "later")))
    for number, hours in enumerate((1, 2, 4), start=1):
        assert (row.state, row.reason, row.tries) == ("planned", "Paper is full.", number)
        await desk.after(minutes=hours * 60 - 1)
        assert desk.place.count("send") == number
        row = await desk.after(minutes=1)
        assert desk.place.count("send") == number + 1
    assert (row.state, row.reason) == ("refused", "Paper is full.")
    assert len(set(desk.place.keys)) == 1
    await desk.after(days=1)
    assert desk.place.count("send") == 4


@pytest.mark.asyncio
async def test_a_place_can_say_when_a_refusal_is_over(tmp_path: Path) -> None:
    desk, row = await sent(tmp_path, ScriptedPlace(send=[refused("Paper is full.", "later", wait_seconds=600), LIVE]))
    assert row.next_look_at == desk.clock() + timedelta(minutes=10)
    row = await desk.after(minutes=10)
    assert (row.state, row.tries, row.sent_at) == ("live", 2, desk.clock())


@pytest.mark.asyncio
async def test_a_post_that_was_taken_and_then_refused_for_now_is_sent_again_as_a_new_one(tmp_path: Path) -> None:
    """The place would give the refused post back for the old key, and its notes lead to it."""
    desk, first = await sent(tmp_path, ScriptedPlace(send=[DELIVERED, LIVE], look=refused("Try later.", "later")))
    row = await desk.after(seconds=5)
    assert (row.state, row.handle, row.delivered_at) == ("planned", None, None)
    assert row.key != first.key and dict(row.notes) == {}
    row = await desk.after(hours=1)
    assert (row.state, desk.place.keys) == ("live", [first.key, row.key])


@pytest.mark.asyncio
async def test_only_the_places_own_answer_is_a_refusal_never_the_words_of_an_error(tmp_path: Path) -> None:
    broken = PlaceBroken("Refused: 403 forbidden, never try again.")
    desk, row = await sent(tmp_path, ScriptedPlace(send=[broken, LIVE]))
    assert (row.state, row.reason, row.tries) == ("planned", str(broken), 0)
    assert (await desk.after(seconds=5)).state == "live"


# --- A send that was cut off


@pytest.mark.asyncio
async def test_after_a_lost_answer_the_place_is_asked_first(tmp_path: Path) -> None:
    desk, row = await sent(tmp_path, ScriptedPlace(send=CUT_OFF, look=LIVE))
    assert (row.state, row.reason) == ("sending", "Paper stopped answering.")
    row = await desk.after(seconds=5)
    assert (row.state, row.address, row.reason) == ("live", LIVE.address, None)
    assert (desk.place.count("send"), desk.place.handles, desk.place.since) == (1, [None], [row.sent_at])


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [UNKNOWN, NOT_THERE])
async def test_a_send_that_cannot_say_what_became_of_it_is_looked_after(tmp_path: Path, answer: Standing) -> None:
    desk, row = await sent(tmp_path, ScriptedPlace(send=answer, look=LIVE))
    assert row.state == "sending"
    assert (await desk.after(seconds=5)).state == "live"
    assert desk.place.count("send") == 1


@pytest.mark.asyncio
async def test_a_cut_off_send_goes_on_with_its_key_and_notes_when_the_post_is_not_there(tmp_path: Path) -> None:
    desk, first = await sent(tmp_path, ScriptedPlace(send=[CUT_OFF, LIVE], look=NOT_THERE))
    row = await desk.after(seconds=5)
    assert (row.state, row.tries, row.sent_at) == ("live", 1, first.sent_at)
    assert desk.place.keys == [first.key, first.key]
    assert desk.place.notes_seen == [{}, {"try": "1"}]
    assert desk.place.calls[-4:] == ["look", "check", "problems", "send"]


@pytest.mark.asyncio
async def test_a_send_that_keeps_being_cut_off_waits_longer_and_is_given_up_after_a_day(tmp_path: Path) -> None:
    desk, row = await sent(tmp_path, ScriptedPlace(send=CUT_OFF, look=NOT_THERE))
    for number, wait in enumerate((5, 15, 60, 300, 300), start=1):
        await desk.after(seconds=wait - 1)
        assert desk.place.count("send") == number
        await desk.after(seconds=1)
        assert desk.place.count("send") == number + 1
    for _ in range(23):
        assert (await desk.after(hours=1)).state == "sending"
    row = await desk.after(hours=1)
    assert desk.place.count("send") == 6 + 23
    assert (row.state, row.reason) == ("refused", "Sending the video to Paper was cut off again and again for a day.")


@pytest.mark.asyncio
async def test_a_send_that_was_cut_off_when_the_system_went_off_for_days_still_goes_on(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=[CUT_OFF, LIVE], look=NOT_THERE))
    assert (await desk.after(days=3)).state == "live"


@pytest.mark.asyncio
async def test_a_place_that_never_takes_the_call_is_not_called_every_few_seconds(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=NOT_SENT))
    for number, wait in enumerate((5, 15, 60, 300, 300), start=1):
        await desk.after(seconds=wait - 1)
        assert desk.place.count("send") == number
        row = await desk.after(seconds=1)
        assert (desk.place.count("send"), row.state, row.tries) == (number + 1, "planned", 0)


@pytest.mark.asyncio
async def test_the_time_a_key_is_safe_counts_from_the_first_send_with_it(tmp_path: Path) -> None:
    """The service may have counted since a send that it refused."""
    busy = refused("Paper is busy.", "later", wait_seconds=40 * 60)
    desk, first = await sent(tmp_path, ScriptedPlace(send=[busy, CUT_OFF, LIVE], look=NOT_SENT, same_key_seconds=3000))
    row = await desk.after(minutes=40)
    assert (row.state, row.tries, row.key, row.key_since) == ("sending", 2, first.key, first.sent_at)
    desk.place.now_look(UNKNOWN)
    assert (await desk.after(minutes=21)).state == "unknown"
    assert desk.place.count("send") == 2


@pytest.mark.asyncio
async def test_a_new_try_does_not_begin_with_a_key_whose_time_is_over(tmp_path: Path) -> None:
    place = ScriptedPlace(send=[refused("Paper is full.", "later"), CUT_OFF, LIVE], look=UNKNOWN, same_key_seconds=600)
    desk, first = await sent(tmp_path, place)
    row = await desk.after(hours=1)
    assert row.key != first.key and row.key_since == desk.clock()
    assert ((await desk.after(seconds=5)).state, place.keys) == ("live", [first.key, row.key, row.key])


@pytest.mark.asyncio
async def test_looking_at_a_cut_off_send_that_was_not_stopped_lets_it_go_on(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=[CUT_OFF, LIVE], look=NOT_THERE))
    row = await desk.sender.look(desk.row_id)
    assert (row.state, row.next_look_at, desk.place.count("send")) == ("planned", desk.clock(), 1)
    assert (await desk.after()).state == "live"
    desk, _ = await sent(tmp_path, ScriptedPlace(send=CUT_OFF, look=NOT_THERE))
    await desk.store.stop_goal(desk.goal_id)
    assert (await desk.sender.look(desk.row_id)).state == "cancelled"


@pytest.mark.asyncio
async def test_a_send_that_nobody_can_tell_about_is_not_repeated_for_more_than_a_day(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=CUT_OFF, look=UNKNOWN, same_key_seconds=10**9))
    for _ in range(23):
        assert (await desk.after(hours=1)).state == "sending"
    assert ((await desk.after(hours=1)).state, desk.place.count("send")) == ("unknown", 24)


@pytest.mark.asyncio
async def test_a_key_that_ran_out_during_the_checks_is_not_used(tmp_path: Path) -> None:
    class SlowChecks(ScriptedPlace):
        async def problems(self, post: Post) -> tuple[str, ...]:
            if self.count("send"):
                desk.clock.forward(seconds=60)
            return ()

    desk = Desk(tmp_path, SlowChecks(send=[CUT_OFF, LIVE], look=UNKNOWN, same_key_seconds=60))
    await desk.plan()
    await desk.after()
    assert (await desk.after(seconds=5)).state == "sending"
    assert (await desk.after(minutes=5)).state == "unknown"
    assert desk.place.count("send") == 1


@pytest.mark.asyncio
async def test_while_the_key_is_safe_a_send_nobody_can_tell_about_is_repeated_with_it(tmp_path: Path) -> None:
    desk, first = await sent(tmp_path, ScriptedPlace(send=[CUT_OFF, LIVE], look=UNKNOWN, same_key_seconds=60))
    row = await desk.after(seconds=59)
    assert (row.state, row.tries) == ("live", 1)
    assert desk.place.keys == [first.key, first.key]
    assert desk.place.calls.index("look") < desk.place.calls.index("send", desk.place.calls.index("send") + 1)


@pytest.mark.asyncio
async def test_a_repeated_send_never_runs_on_past_the_time_its_key_is_safe(tmp_path: Path) -> None:
    async def forever() -> Standing:
        await asyncio.Event().wait()
        return LIVE

    desk, _ = await sent(tmp_path, ScriptedPlace(send=[CUT_OFF, forever], look=UNKNOWN, same_key_seconds=60))
    desk.clock.forward(seconds=59.9)
    async with asyncio.timeout(1):
        row = await desk.after()
    assert (row.state, desk.place.count("send")) == ("sending", 2)


@pytest.mark.asyncio
async def test_when_nobody_can_tell_the_owner_is_asked_once_and_nothing_is_sent(tmp_path: Path) -> None:
    alike = ("https://paper.example/7", "https://paper.example/8")
    looks_like_it = Standing(state="unknown", reason="Two posts look alike.", could_be=alike)
    desk, _ = await sent(tmp_path, ScriptedPlace(send=CUT_OFF, look=looks_like_it, same_key_seconds=60))
    row = await desk.after(seconds=60)
    sentence = (
        "Two posts look alike. It is not known whether the video is on Paper. Please look there and say whether it is. "
        "It could be one of these: https://paper.example/7, https://paper.example/8"
    )
    assert (row.state, row.reason, row.address) == ("unknown", sentence, None)
    for _ in range(5):
        row = await desk.after(hours=1)
    assert (row.state, row.reason, desk.place.count("send")) == ("unknown", sentence, 1)
    assert await desk.notices() == [("post_unknown", sentence)]


@pytest.mark.asyncio
async def test_an_unknown_post_is_still_looked_for_and_found_but_not_sent_again_by_itself(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=CUT_OFF, look=UNKNOWN))
    assert (await desk.after(seconds=5)).state == "unknown"
    desk.place.now_look(NOT_THERE)
    row = await desk.after(minutes=5)
    assert (row.state, desk.place.count("send")) == ("unknown", 1)
    assert row.reason == "Paper now says that the video is not there. It is only sent again if you say so."
    desk.place.now_look(LIVE)
    row = await desk.after(minutes=5)
    assert (row.state, row.reason, row.address) == ("live", None, LIVE.address)
    assert len(await desk.notices()) == 1


@pytest.mark.asyncio
async def test_a_place_that_cannot_be_asked_is_asked_for_a_while_before_the_owner_is(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=CUT_OFF, look=NOT_SENT))
    for wait in (5, 15, 60, 300, 300):
        row = await desk.after(seconds=wait)
        assert (row.state, row.reason) == ("sending", "Paper could not be reached.")
    assert await desk.notices() == []
    for _ in range(12):
        row = await desk.after(minutes=5)
    assert row.state == "unknown" and [kind for kind, _ in await desk.notices()] == ["post_unknown"]
    assert desk.place.count("send") == 1


@pytest.mark.asyncio
async def test_a_cut_off_send_to_a_place_that_is_gone_from_here_ends_in_a_question(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=CUT_OFF))
    desk.sender = Sender({}, desk.ledger, desk.clock)
    row = await desk.after(seconds=5)
    assert (row.state, row.reason) == ("sending", "This place is not set up here.")
    for _ in range(16):
        row = await desk.after(minutes=5)
    assert row.state == "unknown" and len(await desk.notices()) == 1


@pytest.mark.asyncio
async def test_a_refusal_of_a_repeated_send_does_not_say_the_first_one_is_not_there(tmp_path: Path) -> None:
    place = ScriptedPlace(send=[CUT_OFF, refused("Your access has ended.")], look=UNKNOWN, same_key_seconds=600)
    desk, _ = await sent(tmp_path, place)
    row = await desk.after(seconds=5)
    assert row.state == "unknown"
    assert row.reason is not None and row.reason.startswith("Your access has ended. It is not known whether")
    assert desk.place.count("send") == 2


@pytest.mark.asyncio
async def test_a_repeated_send_that_did_not_start_does_not_say_the_first_one_is_not_there(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=[CUT_OFF, NOT_SENT], look=UNKNOWN, same_key_seconds=60))
    row = await desk.after(seconds=5)
    assert (row.state, desk.place.count("send")) == ("sending", 2)
    assert (await desk.after(minutes=5)).state == "unknown"


@pytest.mark.asyncio
async def test_a_changed_account_is_no_proof_that_a_post_is_not_there(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=CUT_OFF, look=NOT_THERE, same_key_seconds=600))
    desk.place.usable = Usable(account="Wasp Channel")
    row = await desk.after(seconds=5)
    assert (row.state, desk.place.count("send"), desk.place.count("look")) == ("unknown", 1, 0)
    assert row.reason is not None and "Wasp Channel" in row.reason


# --- Workers that die, hang or have a fault


@pytest.mark.asyncio
async def test_after_a_crash_inside_a_send_the_next_worker_waits_for_the_loan_and_then_looks(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace(send=[asyncio.CancelledError(), LIVE], look=NOT_THERE))
    await desk.plan()
    with pytest.raises(asyncio.CancelledError):
        await desk.sender.send_due()
    row = await desk.row()
    assert row.state == "sending" and row.taken_until is not None
    next_worker = Sender({"paper": desk.place}, desk.ledger, desk.clock)
    desk.clock.now = row.taken_until - timedelta(seconds=1)
    assert (await next_worker.send_due(), await next_worker.look_due()) == (0, 0)
    desk.clock.forward(seconds=1)
    assert await next_worker.send_due() == 1
    # The first worker may only have slept. It gets a moment to notice that its loan is over and to end its call.
    assert ((await desk.row()).state, desk.place.count("send")) == ("sending", 1)
    desk.clock.forward(seconds=5)
    assert await next_worker.send_due() == 1
    asked = ["check", "look"]
    assert desk.place.calls == ["check", "problems", "send", *asked, *asked, "check", "problems", "send"]
    assert (await desk.row()).state == "live"


@pytest.mark.asyncio
async def test_after_a_crash_inside_a_send_somebody_looks_within_5_minutes(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace(send=asyncio.CancelledError(), look=LIVE))
    await desk.plan()
    with pytest.raises(asyncio.CancelledError):
        await desk.sender.send_due()
    assert (await desk.after(minutes=5)).state == "live"


@pytest.mark.asyncio
@pytest.mark.parametrize("call", ["check", "problems", "look"])
async def test_every_call_to_a_place_has_a_time_limit(tmp_path: Path, call: str) -> None:
    class Hanging(ScriptedPlace):
        async def check(self) -> Usable:
            if call == "check":
                await asyncio.Event().wait()
            return await super().check()

        async def problems(self, post: Post) -> tuple[str, ...]:
            if call == "problems":
                await asyncio.Event().wait()
            return await super().problems(post)

    async def forever() -> Standing:
        await asyncio.Event().wait()
        return LIVE

    desk = Desk(tmp_path, Hanging(send=DELIVERED, look=forever), call_seconds=0.05)
    await desk.plan()
    async with asyncio.timeout(2):
        row = await desk.after()
        row = await desk.after(seconds=5)
    if call == "look":
        assert (row.state, row.looks) == ("delivered", 2)
    else:
        assert (row.state, row.reason) == ("planned", "Paper did not answer in time.")


@pytest.mark.asyncio
async def test_a_fault_of_our_own_leaves_the_state_and_logs_only_its_type(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    desk = Desk(tmp_path, ScriptedPlace(send=KeyError("token-123"), look=LIVE))
    await desk.plan()
    assert await desk.sender.send_due() == 0
    row = await desk.row()
    assert (row.state, row.reason, row.faults, row.next_look_at) == (
        "sending", None, 1, desk.clock() + timedelta(minutes=5)
    )
    assert "KeyError" in caplog.text and "token-123" not in caplog.text and row.key not in caplog.text
    row = await desk.after(minutes=5)
    assert (row.state, row.faults, desk.place.count("send")) == ("live", 0, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("look", [KeyError("x"), NOT_THERE])
async def test_after_3_faults_in_a_row_the_owner_is_asked_about_a_begun_send(tmp_path: Path, look: Any) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=KeyError("token-123"), look=look))
    row = await desk.after(minutes=5)
    assert (row.state, row.faults) == ("sending", 2)
    for _ in range(5):
        row = await desk.after(minutes=5)
        assert row.state == "unknown"
    ((kind, sentence),) = await desk.notices()
    assert kind == "post_unknown" and sentence.startswith("Something unexpected went wrong 3 times in a row. It is not")
    # When the fault is mended, what became of the post is still found out.
    desk.place.now_look(LIVE)
    assert (await desk.after(minutes=5)).state == "live"


@pytest.mark.asyncio
async def test_after_3_faults_in_a_row_before_a_send_the_post_is_refused_and_can_be_tried_again(tmp_path: Path) -> None:
    place = ScriptedPlace()
    place.usable = KeyError("token-123")
    desk, _ = await sent(tmp_path, place)
    for _ in range(4):
        row = await desk.after(minutes=5)
    sentence = "Something unexpected went wrong 3 times in a row, so the video was not sent to Paper."
    assert (row.state, row.reason, row.again) == ("refused", sentence, "later")
    assert await desk.notices() == [("post_fault", sentence)]
    place.usable = Usable(account=ACCOUNT)
    await desk.sender.try_again(desk.row_id)
    assert (await desk.after()).state == "live"


@pytest.mark.asyncio
async def test_faults_that_are_not_in_a_row_are_not_added_up(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=DELIVERED, look=[KeyError("x"), DELIVERED, KeyError("x")] * 3))
    for _ in range(9):
        assert (await desk.after(minutes=5)).state == "delivered"
    assert await desk.notices() == []


@pytest.mark.asyncio
async def test_a_fault_while_taking_down_is_told_once_and_the_post_is_not_called_unknown(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace())
    desk.place.now_remove(KeyError("x"))
    await desk.sender.take_down(desk.row_id)
    for _ in range(5):
        row = await desk.after(minutes=5)
        assert row.state == "removing"
    sentence = (
        "Something unexpected went wrong 3 times in a row while the video was being taken down from Paper. "
        "Please look there."
    )
    assert await desk.notices() == [("post_not_taken_down", sentence)]


@pytest.mark.asyncio
async def test_a_fault_of_a_worker_whose_loan_is_over_changes_nothing_for_the_next_one(tmp_path: Path) -> None:
    async def slept() -> Standing:
        desk.clock.forward(hours=1)
        taken.append(await desk.ledger.take(desk.row_id, 600, to="look"))
        raise KeyError("x")

    taken: list[Row | None] = []
    desk, _ = await sent(tmp_path, ScriptedPlace(send=DELIVERED, look=slept))
    assert await desk.after(seconds=5) == taken[0]


@pytest.mark.asyncio
async def test_a_zero_byte_in_what_a_place_says_does_no_harm(tmp_path: Path) -> None:
    desk, row = await sent(tmp_path, ScriptedPlace(send=refused("Bad\x00 byte.")))
    assert (row.state, row.reason) == ("refused", "Bad byte.")


@pytest.mark.asyncio
async def test_a_fault_with_one_post_does_not_hold_up_the_others(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace(send=[KeyError("x"), LIVE]))
    rows = [await desk.plan(place_id="paper")]
    desk.sender = Sender({"paper": desk.place, "other": desk.place}, desk.ledger, desk.clock, at_once=1)
    rows.append(await desk.plan(place_id="other"))
    assert await desk.sender.send_due() == 1
    assert sorted([(await desk.ledger.get(row.row_id)).state for row in rows]) == ["live", "sending"]


@pytest.mark.asyncio
@pytest.mark.parametrize("late", [False, True])
async def test_a_worker_with_an_old_list_does_not_deal_with_a_row_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, late: bool
) -> None:
    """Between listing what is due and lending a row, another worker may have finished with it."""
    desk = Desk(tmp_path, ScriptedPlace(send=refused("Paper is full.", "later")))
    await desk.plan(send_at=desk.clock() if late else None)
    if late:
        desk.clock.forward(hours=3)
    old_list = await desk.ledger.due("send", desk.clock())
    assert old_list == [desk.row_id] and await desk.sender.send_due() == 1
    before = await desk.row()

    async def due(purpose: str, now: datetime) -> list[str]:
        return old_list

    monkeypatch.setattr(desk.ledger, "due", due)
    assert await desk.sender.send_due() == 0
    assert replace(await desk.row(), loan=before.loan) == before
    assert desk.place.count("send") == (0 if late else 1)
    assert len(await desk.notices()) == (1 if late else 0)


# --- What is checked before sending


@pytest.mark.asyncio
async def test_another_account_than_the_yes_was_for_is_a_refusal(tmp_path: Path) -> None:
    desk, row = await sent(tmp_path, ScriptedPlace(), account="Wasp Channel")
    assert (row.state, desk.place.count("send")) == ("refused", 0)
    assert row.reason == "Paper is connected as Bee Channel now, but the yes was for Wasp Channel."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("price", "sentence"),
    [
        (1, "A post on Paper costs money, and posting has no budget, so it is not used."),
        (None, "What a post on Paper costs is not known, so it is not used."),
    ],
)
async def test_a_place_that_costs_money_or_may_is_not_used(tmp_path: Path, price: int | None, sentence: str) -> None:
    desk, row = await sent(tmp_path, ScriptedPlace(price_micros=price))
    assert (row.state, row.reason, desk.place.count("send")) == ("refused", sentence, 0)


TITLE_LIMIT = Limit(
    name="title_characters", value=5, source_url="https://paper.example/rules", checked_on=date(2026, 12, 23)
)


@pytest.mark.asyncio
async def test_a_post_that_breaks_the_places_rules_is_refused_with_all_reasons(tmp_path: Path) -> None:
    place = ScriptedPlace(limits=(TITLE_LIMIT,))
    place.says = ("Paper needs a picture.",)
    desk, row = await sent(tmp_path, place)
    assert (row.state, desk.place.count("send")) == ("refused", 0)
    assert row.reason == "The title is 14 characters long; Paper allows 5. Paper needs a picture."


@pytest.mark.asyncio
async def test_files_that_changed_after_the_yes_are_not_sent(tmp_path: Path) -> None:
    captions = tmp_path / "captions.vtt"
    captions.write_text("WEBVTT")
    for change, sentence in (
        (lambda post: post.video.write_bytes(b"other"), "The video file was changed after it was finished."),
        (lambda post: post.video.unlink(), "The video file is missing or cannot be read."),
        (lambda post: captions.write_text("WEBVTT\n\nx"), "The captions or the picture were changed after the yes."),
    ):
        desk = Desk(tmp_path, ScriptedPlace())
        post = make_post(tmp_path, captions=captions)
        await desk.plan(post)
        change(post)
        row = await desk.after()
        assert (row.state, row.reason, desk.place.count("send")) == ("refused", sentence, 0)


@pytest.mark.asyncio
async def test_a_place_that_is_down_is_waited_for_and_given_up_after_a_day(tmp_path: Path) -> None:
    place = ScriptedPlace()
    place.usable = Usable(problem="Paper is down.", cause="passing")
    desk, row = await sent(tmp_path, place)
    assert (row.state, row.reason, row.next_look_at) == (
        "planned", "Paper is down.", desk.clock() + timedelta(seconds=5)
    )
    place.usable = Usable(problem="Paper is down.", cause="passing", wait_seconds=1800)
    row = await desk.after(seconds=5)
    assert row.next_look_at == desk.clock() + timedelta(seconds=1800)
    place.usable = PlaceBroken("Paper did not answer.")
    for _ in range(23):
        assert (await desk.after(hours=1)).state == "planned"
    assert await desk.notices() == []
    row = await desk.after(hours=1)
    assert (row.state, row.reason) == ("refused", "Paper could not be used for a whole day. Paper did not answer.")
    assert desk.place.count("send") == 0


@pytest.mark.asyncio
async def test_a_short_trouble_after_days_without_the_system_is_waited_out(tmp_path: Path) -> None:
    place = ScriptedPlace()
    desk = Desk(tmp_path, place)
    await desk.plan()
    desk.clock.forward(days=3)
    place.usable = PlaceBroken("Paper could not be reached.")
    for _ in range(6):
        row = await desk.after(minutes=5)
        assert row.state == "planned"
    place.usable = Usable(account=ACCOUNT)
    assert (await desk.after(minutes=5)).state == "live"


@pytest.mark.asyncio
async def test_what_the_owner_has_to_do_is_told_before_what_only_takes_time(tmp_path: Path) -> None:
    a_day = TITLE_LIMIT.model_copy(update={"name": "posts_a_day", "value": 1})
    place = ScriptedPlace(limits=(a_day,))
    desk, _ = await sent(tmp_path, place)
    place.usable = Usable(problem="Paper needs you to sign in again.", cause="needs_setup")
    await desk.plan(cycle_id=await desk.new_cycle())
    assert (await desk.after(minutes=1)).reason == "Paper needs you to sign in again."


@pytest.mark.asyncio
async def test_a_place_that_needs_the_owner_tells_once_and_goes_on_when_it_is_put_right(tmp_path: Path) -> None:
    place = ScriptedPlace()
    place.usable = Usable(problem="Paper needs you to sign in again.", cause="needs_setup")
    desk, _ = await sent(tmp_path, place)
    for _ in range(4):
        row = await desk.after(minutes=5)
        assert row.state == "planned"
        needs = place.usable
        place.usable = PlaceBroken("Paper did not answer.")
        await desk.after(minutes=5)
        place.usable = needs
    assert await desk.notices() == [("post_waits", "Paper needs you to sign in again.")]
    place.usable = Usable(account=ACCOUNT)
    row = await desk.after(minutes=5)
    assert (row.state, row.reason) == ("live", None)


@pytest.mark.asyncio
async def test_a_place_that_is_not_set_up_here_is_waited_for(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace())
    await desk.plan(place_id="other")
    row = await desk.after()
    assert (row.state, row.reason) == ("planned", "This place is not set up here.")
    assert [kind for kind, _ in await desk.notices()] == ["post_waits"]


@pytest.mark.asyncio
async def test_a_place_that_took_its_posts_of_the_day_is_sent_the_next_when_there_is_room(tmp_path: Path) -> None:
    a_day = TITLE_LIMIT.model_copy(update={"name": "posts_a_day", "value": 2})
    desk = Desk(tmp_path, ScriptedPlace(limits=(a_day,)))
    rows: list[Row] = []
    for _ in range(3):
        changes: dict[str, Any] = {}
        if rows:
            changes["cycle_id"] = await desk.new_cycle()
        rows.append(await desk.plan(**changes))
        last = await desk.after(hours=1)
    assert (last.state, last.reason) == ("planned", "Paper was sent 2 posts in the last day; it allows 2 a day.")
    assert last.next_look_at == rows[0].planned_at + timedelta(hours=1 + 24)
    assert (await desk.after(hours=21, minutes=59)).state == "planned"
    assert (await desk.after(minutes=1)).state == "live"


@pytest.mark.asyncio
async def test_posts_sent_in_one_round_count_for_each_other(tmp_path: Path) -> None:
    class Net(ScriptedPlace):
        async def check(self) -> Usable:
            await asyncio.sleep(0.01)
            return await super().check()

    a_day = TITLE_LIMIT.model_copy(update={"name": "posts_a_day", "value": 2})
    desk = Desk(tmp_path, Net(limits=(a_day,)))
    await desk.plan()
    for _ in range(4):
        await desk.plan(cycle_id=await desk.new_cycle())
    await desk.sender.send_due()
    assert desk.place.count("send") == 2


@pytest.mark.asyncio
async def test_a_cut_off_or_refused_send_is_not_counted_against_itself(tmp_path: Path) -> None:
    a_day = TITLE_LIMIT.model_copy(update={"name": "posts_a_day", "value": 1})
    for answer, look in ((CUT_OFF, NOT_THERE), (refused("Later.", "later", wait_seconds=5), LIVE)):
        desk, _ = await sent(tmp_path, ScriptedPlace(send=[answer, LIVE], look=look, limits=(a_day,)))
        assert (await desk.after(seconds=5)).state == "live"


@pytest.mark.asyncio
async def test_a_video_that_another_cycle_put_there_is_not_sent_again(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace())
    post = make_post(tmp_path)
    await desk.plan(post)
    second = await desk.plan(post, cycle_id=await desk.new_cycle())
    await desk.sender.send_due()
    states = {row.state: row.reason for row in [*await desk.ledger.of_cycle(desk.cycle_id), await desk.row()]}
    assert desk.place.count("send") == 1 and second.row_id == desk.row_id
    assert set(states) == {"live", "refused"} and "already in this place" in str(states["refused"])


# --- Planned times


@pytest.mark.asyncio
async def test_a_planned_post_is_checked_an_hour_before_and_sent_at_its_time(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace())
    await desk.plan(send_at=desk.clock() + timedelta(hours=3))
    await desk.after(minutes=119)
    assert desk.place.calls == []
    row = await desk.after(minutes=1)
    assert (row.state, row.reason, desk.place.calls) == ("planned", None, ["check", "problems"])
    row = await desk.after(minutes=59)
    assert (row.state, desk.place.count("send")) == ("planned", 0)
    row = await desk.after(minutes=1)
    assert (row.state, row.live_at) == ("live", desk.clock())
    assert await desk.notices() == []


@pytest.mark.asyncio
async def test_a_problem_an_hour_before_is_told_then_while_it_can_be_put_right(tmp_path: Path) -> None:
    place = ScriptedPlace()
    place.usable = Usable(account="Wasp Channel")
    desk = Desk(tmp_path, place)
    await desk.plan(send_at=desk.clock() + timedelta(hours=1))
    row = await desk.after()
    sentence = "Paper is connected as Wasp Channel now, but the yes was for Bee Channel."
    assert (row.state, row.reason) == ("planned", sentence)
    assert await desk.notices() == [("post_problem", sentence)]
    place.usable = Usable(account=ACCOUNT)
    row = await desk.after(hours=1)
    assert (row.state, row.reason) == ("live", None)


@pytest.mark.asyncio
async def test_a_place_that_is_down_an_hour_before_is_checked_again_before_the_time(tmp_path: Path) -> None:
    place = ScriptedPlace()
    place.usable = PlaceBroken("Paper did not answer.")
    desk = Desk(tmp_path, place)
    await desk.plan(send_at=desk.clock() + timedelta(hours=1))
    await desk.after()
    place.usable = Usable(problem="Paper needs you to sign in again.", cause="needs_setup")
    row = await desk.after(minutes=5)
    assert row.next_look_at == desk.clock() + timedelta(minutes=55)
    assert await desk.notices() == [("post_problem", "Paper needs you to sign in again.")]


@pytest.mark.asyncio
async def test_up_to_two_hours_late_is_sent_and_later_is_held(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace())
    await desk.plan(send_at=desk.clock() + timedelta(hours=1))
    assert (await desk.after(hours=3)).state == "live"

    desk = Desk(tmp_path, ScriptedPlace())
    await desk.plan(send_at=desk.clock() + timedelta(hours=1))
    row = await desk.after(hours=3, seconds=1)
    sentence = (
        "The planned time for Paper passed more than 2 hours ago, so the video was not sent. "
        "Give it a new time to send it."
    )
    assert (row.held, row.reason) == (True, sentence)
    assert await desk.notices() == [("post_held", sentence)]
    row = await desk.after(days=1)
    assert row.held and desk.place.calls == [] and len(await desk.notices()) == 1


@pytest.mark.asyncio
async def test_a_post_without_a_planned_time_is_sent_however_long_the_system_was_off(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace())
    await desk.plan()
    assert (await desk.after(days=3)).state == "live"


@pytest.mark.asyncio
async def test_a_planned_post_whose_next_try_would_be_too_late_is_held_at_once(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace(send=refused("Paper is full.", "later")))
    await desk.plan(send_at=desk.clock() + timedelta(hours=1))
    await desk.after()
    assert (await desk.after(hours=1)).next_look_at == desk.clock() + timedelta(hours=1)
    row = await desk.after(hours=1)
    assert row.held and row.reason is not None and row.reason.startswith("Paper is full. The next try would come more")
    assert [kind for kind, _ in await desk.notices()] == ["post_held"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("look", "held"), [(NOT_THERE, True), (UNKNOWN, False), (NOT_SENT, False)])
async def test_a_cut_off_send_is_not_repeated_more_than_two_hours_late(tmp_path: Path, look: Any, held: bool) -> None:
    desk = Desk(tmp_path, ScriptedPlace(send=CUT_OFF, look=look, same_key_seconds=90_000))
    await desk.plan(send_at=desk.clock() + timedelta(hours=1))
    await desk.after()
    assert (await desk.after(hours=1)).state == "sending"
    row = await desk.after(hours=5)
    assert desk.place.count("send") == 1
    if held:
        assert row.held
    else:
        assert row.state == ("unknown" if look is UNKNOWN else "sending")


# --- Stops


@pytest.mark.asyncio
async def test_a_stop_before_or_during_the_checks_means_nothing_is_sent(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace())
    await desk.plan()
    await desk.store.stop_goal(desk.goal_id)
    assert (await desk.after()).state == "cancelled" and desk.place.calls == []

    class StoppedMeanwhile(ScriptedPlace):
        async def problems(self, post: Post) -> tuple[str, ...]:
            await desk.store.stop_goal(desk.goal_id)
            return ()

    desk = Desk(tmp_path, StoppedMeanwhile())
    await desk.plan()
    assert ((await desk.after()).state, desk.place.count("send")) == ("cancelled", 0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("look", "state"), [(NOT_THERE, "cancelled"), (LIVE, "live"), (UNKNOWN, "unknown"), (NOT_SENT, "sending")]
)
async def test_after_a_stop_a_cut_off_send_is_looked_after_but_never_repeated(
    tmp_path: Path, look: Any, state: str
) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=CUT_OFF, look=look, same_key_seconds=90_000))
    await desk.store.stop_goal(desk.goal_id)
    assert (await desk.after(seconds=5)).state == state
    await desk.after(minutes=10)
    assert desk.place.count("send") == 1


# --- Commands


@pytest.mark.asyncio
async def test_cancelling_works_until_the_post_is_sent_and_can_be_repeated(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace())
    await desk.plan()
    for _ in range(2):
        row = await desk.sender.cancel(desk.row_id)
        assert (row.state, row.reason) == ("cancelled", "This was cancelled before the video was sent.")
    await desk.after(days=1)
    assert desk.place.calls == []
    desk, _ = await sent(tmp_path, ScriptedPlace())
    assert (await desk.sender.cancel(desk.row_id)).state == "live"
    with pytest.raises(NotFound):
        await desk.sender.cancel("nothing")


@pytest.mark.asyncio
async def test_cancelling_while_the_checks_are_going_on_means_nothing_is_sent(tmp_path: Path) -> None:
    class CancelledMeanwhile(ScriptedPlace):
        async def problems(self, post: Post) -> tuple[str, ...]:
            await desk.sender.cancel(desk.row_id)
            return ()

    desk = Desk(tmp_path, CancelledMeanwhile())
    await desk.plan()
    assert ((await desk.after()).state, desk.place.count("send")) == ("cancelled", 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("gone", [Standing(state="removed"), NOT_THERE])
async def test_a_post_is_called_removed_only_after_looking(tmp_path: Path, gone: Standing) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace())
    desk.place.now_look([LIVE, LIVE, LIVE, gone])
    row = await desk.sender.take_down(desk.row_id)
    assert (row.state, desk.place.calls[-2:]) == ("removing", ["check", "look"])
    assert row.reason == "Paper was asked to take the video down, but it is still there. It is asked again."
    row = await desk.after(seconds=5)
    assert (row.state, row.reason, row.next_look_at) == ("removed", None, None)
    assert desk.place.count("remove") == 2
    assert (await desk.sender.take_down(desk.row_id)).state == "removed"
    assert desk.place.count("remove") == 2


@pytest.mark.asyncio
async def test_taking_down_goes_on_after_the_place_could_not_be_asked_and_after_a_stop(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(look=NOT_SENT))
    await desk.store.stop_goal(desk.goal_id)
    row = await desk.sender.take_down(desk.row_id)
    assert (row.state, row.reason, desk.place.count("remove")) == ("removing", "Paper could not be reached.", 0)
    desk.place.now_look([LIVE, NOT_THERE])
    row = await desk.after(seconds=5)
    assert (row.state, desk.place.count("remove")) == ("removed", 1)


@pytest.mark.asyncio
async def test_a_post_the_place_will_not_take_down_is_still_live(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace())
    desk.place.now_remove(refused("Paper keeps what was printed."))
    row = await desk.sender.take_down(desk.row_id)
    assert (row.state, row.reason) == ("live", "Paper keeps what was printed.")
    assert await desk.notices() == [("post_not_taken_down", "Paper keeps what was printed.")]
    desk.place.now_remove([refused("Paper is busy.", "later", wait_seconds=120), LIVE])
    row = await desk.sender.take_down(desk.row_id)
    assert (row.state, row.next_look_at) == ("removing", desk.clock() + timedelta(seconds=120))


@pytest.mark.asyncio
async def test_after_a_refused_removal_the_row_says_what_the_look_said(tmp_path: Path) -> None:
    no = refused("Paper does not let this account take it down.")
    rejected = refused("Paper rejected the video.")
    for look, state in ((rejected, "refused"), (UNKNOWN, "removing"), (DELIVERED, "delivered")):
        desk, _ = await sent(tmp_path, ScriptedPlace(look=[LIVE, look]))
        desk.place.now_remove(no)
        row = await desk.sender.take_down(desk.row_id)
        assert row.state == state
        assert await desk.notices() == [("post_not_taken_down", no.reason)]
        await desk.after(minutes=5)
        assert len(await desk.notices()) == 1


@pytest.mark.asyncio
async def test_a_post_that_stays_though_its_removal_was_agreed_to_is_told_of_once(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace())
    await desk.sender.take_down(desk.row_id)
    for _ in range(24 * 12):
        row = await desk.after(minutes=5)
    sentence = "Paper agreed to take the video down, but it is still there. Please take it down there."
    assert (row.state, row.reason, await desk.notices()) == ("removing", sentence, [("post_not_taken_down", sentence)])
    assert desk.place.count("remove") < 50  # From then on it is asked once an hour.


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("usable", "sentence"),
    [
        (
            Usable(problem="Paper no longer accepts the connection.", cause="needs_setup"),
            "Paper no longer accepts the connection. Connect Paper again, then the post can be taken down.",
        ),
        (
            Usable(account="Wasp Channel"),
            "Paper is connected as Wasp Channel now, but the video was sent as Bee Channel. "
            "Connect Paper as Bee Channel again, then the post can be taken down.",
        ),
        (None, "This place is not set up here. Set it up again, then the post can be taken down."),
    ],
)
async def test_a_removal_that_needs_the_owner_first_tells_once_what_to_do(
    tmp_path: Path, usable: Usable | None, sentence: str
) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace())
    good, desk.place.usable = desk.place.usable, usable or PlaceBroken("Paper could not be reached.")
    row = await desk.sender.take_down(desk.row_id)
    if usable is None:
        desk.sender = Sender({}, desk.ledger, desk.clock)
        row = await desk.after(minutes=5)
    for _ in range(3):
        assert (row.state, row.reason) == ("removing", sentence)
        row = await desk.after(hours=8)
    assert await desk.notices() == [("post_not_taken_down", sentence)]
    desk.sender = Sender({"paper": desk.place}, desk.ledger, desk.clock)
    desk.place.usable = good
    desk.place.now_look([LIVE, NOT_THERE])
    assert (await desk.after(minutes=5)).state == "removed"


@pytest.mark.asyncio
async def test_a_removal_that_a_place_out_of_reach_holds_up_for_an_hour_is_told_once(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(look=NOT_SENT))
    await desk.sender.take_down(desk.row_id)
    for _ in range(10):
        row = await desk.after(minutes=5)
    assert (row.state, row.reason, await desk.notices()) == ("removing", "Paper could not be reached.", [])
    for _ in range(100):
        row = await desk.after(minutes=5)
    sentence = (
        "Paper could not be reached. The post could not be taken down yet. It is tried again; if it cannot wait, "
        "please take it down there."
    )
    assert (row.state, row.reason, await desk.notices()) == ("removing", sentence, [("post_not_taken_down", sentence)])


@pytest.mark.asyncio
async def test_a_post_that_cannot_be_taken_down_from_here_says_so(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(can_take_down=False))
    row = await desk.sender.take_down(desk.row_id)
    assert (row.state, desk.place.count("remove")) == ("live", 0)
    assert row.reason == "Paper does not let posts be taken down from here. Please take it down there."


@pytest.mark.asyncio
async def test_only_a_post_that_is_there_is_taken_down(tmp_path: Path) -> None:
    desk, before = await sent(tmp_path, ScriptedPlace(send=CUT_OFF))
    assert await desk.sender.take_down(desk.row_id) == before


@pytest.mark.asyncio
async def test_taking_down_wins_over_a_look_that_is_going_on(tmp_path: Path) -> None:
    desk, _ = await sent(tmp_path, ScriptedPlace(send=DELIVERED))

    async def meanwhile() -> Standing:
        desk.place.now_look([LIVE, NOT_THERE])
        assert (await desk.sender.take_down(desk.row_id)).state == "removed"
        return LIVE

    desk.place.now_look(meanwhile)
    assert (await desk.after(seconds=5)).state == "removed"


@pytest.mark.asyncio
async def test_the_owner_can_say_where_an_unknown_post_is(tmp_path: Path) -> None:
    there = Standing(state="live", handle="7", who_can_see="everyone")
    desk = await unknown_desk(tmp_path, look=[UNKNOWN, there])
    for _ in range(2):
        row = await desk.sender.settle_unknown(desk.row_id, address="https://paper.example/7")
        assert (row.state, row.address, row.handle, row.reason) == ("live", "https://paper.example/7", "7", None)
        assert row.live_at == desk.clock()
    assert desk.place.handles[-1] == "7"
    assert (await desk.sender.settle_unknown(desk.row_id, address=None)).state == "live"
    await desk.after(days=1)
    assert desk.place.count("send") == 1
    desk.place.now_look([LIVE, NOT_THERE])
    assert (await desk.sender.take_down(desk.row_id)).state == "removed"


@pytest.mark.asyncio
@pytest.mark.parametrize("address", [None, "https://paper.example/7"])
async def test_an_answer_is_about_the_send_that_was_unknown_when_it_came(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, address: str | None
) -> None:
    """Two answers at once: while the first is worked on, the second leads to a new send, which is cut off too."""
    desk = await unknown_desk(tmp_path, send=CUT_OFF)
    change = desk.ledger.change

    async def meanwhile(*asked: Any, **more: Any) -> Row | None:
        monkeypatch.setattr(desk.ledger, "change", change)
        await desk.sender.settle_unknown(desk.row_id, address=None)
        await desk.after(seconds=1)
        assert (await desk.after(seconds=5)).state == "unknown"
        return await change(*asked, **more)

    monkeypatch.setattr(desk.ledger, "change", meanwhile)
    assert (await desk.sender.settle_unknown(desk.row_id, address=address)).state == "unknown"
    await desk.after(seconds=1)
    assert desk.place.count("send") == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [NOT_SENT, UNKNOWN])
async def test_the_owners_word_counts_when_the_place_cannot_say(tmp_path: Path, answer: Any) -> None:
    desk = await unknown_desk(tmp_path, look=[UNKNOWN, answer])
    row = await desk.sender.settle_unknown(desk.row_id, address="https://paper.example/7")
    assert (row.state, row.handle) == ("live", "7")


@pytest.mark.asyncio
async def test_an_address_the_place_does_not_know_is_refused_with_a_sentence(tmp_path: Path) -> None:
    desk = await unknown_desk(tmp_path, look=[UNKNOWN, NOT_THERE])
    with pytest.raises(ValueError, match="^This is not the address of a post on Paper.$"):
        await desk.sender.settle_unknown(desk.row_id, address="https://elsewhere.example/7")
    with pytest.raises(ValueError, match="^Paper has no post at this address.$"):
        await desk.sender.settle_unknown(desk.row_id, address="https://paper.example/7")
    assert (await desk.row()).state == "unknown"
    desk.sender = Sender({}, desk.ledger, desk.clock)
    with pytest.raises(ValueError, match="^This place is not set up here.$"):
        await desk.sender.settle_unknown(desk.row_id, address="https://paper.example/7")


@pytest.mark.asyncio
async def test_an_answer_about_an_earlier_send_changes_nothing(tmp_path: Path) -> None:
    desk = await unknown_desk(tmp_path, send=CUT_OFF)
    asked = (await desk.row()).sent_at
    await desk.sender.settle_unknown(desk.row_id, address=None, sent_at=asked)
    await desk.after(seconds=1)
    assert (await desk.after(seconds=5)).state == "unknown"
    assert (await desk.sender.settle_unknown(desk.row_id, address=None, sent_at=asked)).state == "unknown"
    assert desk.place.count("send") == 2
    row = await desk.row()
    assert (await desk.sender.settle_unknown(desk.row_id, address=None, sent_at=row.sent_at)).state == "planned"


@pytest.mark.asyncio
async def test_the_owner_can_say_that_an_unknown_post_is_not_there_which_allows_one_new_send(tmp_path: Path) -> None:
    desk = await unknown_desk(tmp_path)
    old_key = (await desk.row()).key
    for _ in range(2):
        row = await desk.sender.settle_unknown(desk.row_id, address=None)
    assert (row.state, row.reason, row.sent_at is not None, dict(row.notes)) == ("planned", None, True, {})
    assert row.key != old_key
    row = await desk.after()
    assert (row.state, desk.place.keys, desk.place.notes_seen[-1]) == ("live", [old_key, row.key], {})
    await desk.sender.settle_unknown(desk.row_id, address=None)
    await desk.after(days=1)
    assert desk.place.count("send") == 2


@pytest.mark.asyncio
async def test_a_new_send_the_owner_asked_for_is_not_too_late_but_a_stop_still_holds(tmp_path: Path) -> None:
    desk = Desk(tmp_path, ScriptedPlace(send=[CUT_OFF, LIVE], look=UNKNOWN))
    await desk.plan(send_at=desk.clock() + timedelta(hours=1))
    await desk.after(hours=1)
    await desk.after(days=2)
    row = await desk.sender.settle_unknown(desk.row_id, address=None)
    # The step that planned it runs again with the time it had, which is long over.
    assert await desk.plan(row.post, send_at=desk.clock() - timedelta(days=2)) == row
    assert (await desk.after()).state == "live"
    desk = await unknown_desk(tmp_path)
    await desk.store.stop_goal(desk.goal_id)
    await desk.sender.settle_unknown(desk.row_id, address=None)
    assert ((await desk.after()).state, desk.place.count("send")) == ("cancelled", 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("address", ["", "7", "javascript:alert(1)", "https://", "http:///x", "https://a b"])
async def test_what_is_no_address_is_not_taken_for_one(tmp_path: Path, address: str) -> None:
    desk = await unknown_desk(tmp_path)
    with pytest.raises(ValueError, match="starting with https://|not the address of a post"):
        await desk.sender.settle_unknown(desk.row_id, address=address)
    assert (await desk.row()).state == "unknown"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("look", "state", "reason"),
    [
        (LIVE, "live", None),
        (NOT_THERE, "removed", "The video is no longer on Paper."),
        (refused("Paper took it down for its music.", "later"), "refused", "Paper took it down for its music."),
        (Standing(state="removed"), "removed", "Paper says that the video was taken down."),
        (UNKNOWN, "live", None),
        (NOT_SENT, "live", None),
    ],
)
async def test_a_live_post_can_be_asked_about_and_is_not_called_live_when_it_is_gone(
    tmp_path: Path, look: Any, state: str, reason: str | None
) -> None:
    desk, before = await sent(tmp_path, ScriptedPlace(look=look))
    row = await desk.sender.look(desk.row_id)
    assert (row.state, row.reason, row.live_at) == (state, reason, before.live_at)
    await desk.after(days=1)
    assert desk.place.count("send") == 1


@pytest.mark.asyncio
async def test_a_refused_post_whose_cause_was_mended_can_be_tried_again(tmp_path: Path) -> None:
    desk, refused_row = await sent(tmp_path, ScriptedPlace(), account="Wasp Channel")
    assert (refused_row.state, refused_row.again) == ("refused", "later")
    desk.place.usable = Usable(account="Wasp Channel")
    for _ in range(2):
        row = await desk.sender.try_again(desk.row_id)
        assert (row.state, row.reason, row.again, row.tries) == ("planned", None, None, 0)
    assert row.key != refused_row.key
    # The step that planned it can run again without changing this.
    assert await desk.plan(row.post, account="Wasp Channel") == row
    assert ((await desk.after()).state, desk.place.count("send")) == ("live", 1)
    assert (await desk.sender.try_again(desk.row_id)).state == "live"
    await desk.after(days=1)
    assert desk.place.count("send") == 1


@pytest.mark.asyncio
async def test_trying_again_is_at_once_has_all_its_tries_and_heeds_a_stop(tmp_path: Path) -> None:
    full = refused("Paper is full.", "later", wait_seconds=60)
    desk = Desk(tmp_path, ScriptedPlace(send=full))
    await desk.plan(send_at=desk.clock() + timedelta(hours=1))
    await desk.after(hours=1)
    for _ in range(4):
        row = await desk.after(minutes=1)
    assert (row.state, row.again, desk.place.count("send")) == ("refused", "later", 4)
    desk.clock.forward(days=1)
    await desk.sender.try_again(desk.row_id)
    for _ in range(5):
        row = await desk.after(minutes=1)
    assert (row.state, desk.place.count("send")) == ("refused", 8)
    await desk.store.stop_goal(desk.goal_id)
    await desk.sender.try_again(desk.row_id)
    assert ((await desk.after()).state, desk.place.count("send")) == ("cancelled", 8)


@pytest.mark.asyncio
async def test_an_old_version_is_not_tried_again_beside_a_newer_one(tmp_path: Path) -> None:
    desk, old = await sent(tmp_path, ScriptedPlace(send=[refused(), LIVE]))
    assert old.again == "never"
    await desk.plan(old.post.model_copy(update={"title": "How bees dance"}))
    for _ in range(2):  # While the newer one is planned, and when it is there.
        with pytest.raises(InTheWay):
            await desk.sender.try_again(old.row_id)
        await desk.after()
    assert (await desk.ledger.get(old.row_id)).state == "refused"


@pytest.mark.asyncio
async def test_a_version_planned_while_an_old_one_is_tried_again_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk, old = await sent(tmp_path, ScriptedPlace(send=[refused(), LIVE]))
    change = desk.ledger.change

    async def meanwhile(*asked: Any, **more: Any) -> Row | None:
        await desk.plan(old.post.model_copy(update={"title": "How bees dance"}))
        return await change(*asked, **more)

    monkeypatch.setattr(desk.ledger, "change", meanwhile)
    with pytest.raises(InTheWay):
        await desk.sender.try_again(old.row_id)
    assert (await desk.ledger.get(old.row_id)).state == "refused"


# --- Checking ahead


@pytest.mark.asyncio
async def test_a_check_ahead_tells_every_problem_of_every_place_and_sends_nothing(tmp_path: Path) -> None:
    good, dear, down, faulty = ScriptedPlace(), ScriptedPlace(price_micros=5), ScriptedPlace(), ScriptedPlace()
    dear.says = ("Paper needs a picture.",)
    down.usable = PlaceBroken("Paper did not answer.")
    faulty.says = ZeroDivisionError("token-123")
    desk = Desk(tmp_path, good)
    places = {"good": good, "dear": dear, "down": down, "faulty": faulty}
    sender = Sender(places, desk.ledger, desk.clock)
    problems = await sender.preflight(make_post(tmp_path), [*places, "missing", "good"])
    assert problems == (
        Problem("dear", "A post on Paper costs money, and posting has no budget, so it is not used."),
        Problem("dear", "Paper needs a picture."),
        Problem("down", "Paper did not answer.", passing=True),
        Problem("faulty", "Paper could not be checked because of a fault in this system."),
        Problem("missing", "This place is not set up here."),
    )
    assert await sender.preflight(make_post(tmp_path), ["good"]) == ()
    good.usable = Usable(problem="Paper has no key.", cause="needs_setup")
    assert await sender.preflight(make_post(tmp_path), ["good"]) == (
        Problem("good", "Paper has no key.", needs_setup=True),
    )
    assert all(place.count("send") == place.count("look") == 0 for place in places.values())


@pytest.mark.asyncio
async def test_what_the_owner_reads_holds_no_key_or_id(tmp_path: Path) -> None:
    desk = await unknown_desk(tmp_path)
    row = await desk.row()
    assert row.reason is not None
    for secret in (row.key, row.row_id, row.goal_id, row.cycle_id, "paper"):
        assert secret not in row.reason
