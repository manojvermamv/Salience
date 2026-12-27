"""Words and threads on Mastodon."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs
from uuid import uuid4

import pytest

from salience.base.contracts import GoalSpec
from salience.base.store_memory import InMemoryBaseStore
from salience.posting import rules
from salience.posting.contracts import NotAllowedNow, PlaceBroken, Standing, Words
from salience.posting.ledger import InMemoryLedger
from salience.posting.places.mastodon import Mastodon
from salience.posting.sender import Sender
from tests.support.place_contract import check_words
from tests.support.place_services import CutOff, KeptNotes, MastodonStandIn, Reply, mastodon_error
from tests.unit.test_built_in_places import MastodonCase

SINCE = datetime.now(UTC) - timedelta(hours=1)
POST = ("POST", "/api/v1/statuses")
PARTS = ("Bees dance.", "They tell the way.\n\nIt is far.", "The others follow.")


@pytest.fixture
def service() -> Iterator[MastodonStandIn]:
    with MastodonStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def place(service: MastodonStandIn) -> Mastodon:
    return Mastodon(service.settings, test_url=service.url, clock=lambda: service.now)


def words(*parts: str, **changes: Any) -> Words:
    return Words(parts=parts, **{"language": "en-GB", "made_with_ai": False, "who_can_see": "everyone", **changes})


def forms(service: MastodonStandIn) -> list[dict[str, list[str]]]:
    return [parse_qs(each.body.decode()) for each in service.asked if (each.method, each.path) == POST]


def ids(standing: Standing) -> list[str]:
    assert standing.handle is not None
    return standing.handle.rpartition("/")[2].split()


async def lost(service: MastodonStandIn, place: Mastodon, post: Words, call: int = 1) -> KeptNotes:
    """Send, and lose the answer to the nth part, which is there all the same."""
    notes = KeptNotes()
    service.meets[service.calls_to_post + call] = "lost"
    with pytest.raises(PlaceBroken) as broken:
        await place.send_words(post, "one", notes)
    assert broken.value.may_have_sent
    return notes


@pytest.mark.asyncio
async def test_mastodon_passes_what_every_place_with_words_must(tmp_path: Path) -> None:
    assert await check_words(lambda case: case.make(), lambda: MastodonCase(tmp_path)) == ()


# --- How they read, and what is too long


def test_words_read_as_they_were_written(place: Mastodon) -> None:
    link = "See https://example.org/" + "a" * 100
    shown = place.shown_words(words("Bees dance. #bees", link))
    assert (shown.parts, shown.lengths) == (("Bees dance. #bees", link), (17, 4 + 23))
    labelled = place.shown_words(words(*PARTS, made_with_ai=True))
    assert labelled.parts == ("Bees dance.\n\nMade with AI.", *PARTS[1:])
    assert labelled.lengths[0] == len(labelled.parts[0])


@pytest.mark.asyncio
async def test_each_server_says_itself_how_long_a_post_may_be(service: MastodonStandIn, place: Mastodon) -> None:
    long = words("a" * 501, "b" * 500, "c" * 1_200)
    assert await place.words_problems(long) == (
        "Part 1 of the thread is 501 characters long as this Mastodon server counts it; it allows 500.",
        "Part 3 of the thread is 1,200 characters long as this Mastodon server counts it; it allows 500.",
    )
    assert await place.words_problems(words("a" * 501)) == (
        "The post is 501 characters long as this Mastodon server counts it; it allows 500.",
    )
    service.limits["statuses"]["max_characters"] = 5_000
    assert await place.words_problems(long) == ()
    # Nor does the card hold such a server to the usual 500.
    assert rules.problems(place.card, long, sent_last_day=0, shown=place.shown_words(long)) == ()
    service.limits["statuses"]["characters_reserved_per_url"] = 6_000
    assert len(await place.words_problems(words("https://example.org/a"))) == 1
    assert all(each.method == "GET" for each in service.asked)
    service.upset("GET", "/api/v2/instance", mastodon_error(404, "Not found"))
    with pytest.raises(PlaceBroken, match="The Mastodon server did not give a usable answer."):
        await place.words_problems(long)


@pytest.mark.asyncio
async def test_words_for_the_owner_alone_must_not_name_anyone(service: MastodonStandIn, place: Mastodon) -> None:
    named = words("Bees dance.", "So says @maria@far.example.", who_can_see="only_me")
    assert await place.words_problems(named) == (
        "The text may name someone with @, and Mastodon could send it to them.",
    )
    assert await place.words_problems(named.model_copy(update={"who_can_see": "everyone"})) == ()


# --- Sending


@pytest.mark.asyncio
async def test_a_thread_is_posts_that_answer_each_other(service: MastodonStandIn, place: Mastodon) -> None:
    standing = await place.send_words(words(*PARTS, made_with_ai=True), "one", KeptNotes())
    first, second, third = service.posts
    assert standing == Standing(
        state="live",
        handle=f"sky.example/@skyfacts/{first} {second} {third}",
        address=f"https://sky.example/@skyfacts/{first}",
        who_can_see="everyone",
    )
    same = {"visibility": ["public"], "language": ["en"]}
    assert forms(service) == [
        {"status": ["Bees dance.\n\nMade with AI."], **same},
        {"status": [PARTS[1]], "in_reply_to_id": [first], **same},
        {"status": [PARTS[2]], "in_reply_to_id": [second], **same},
    ]
    keys = [each.headers["idempotency-key"] for each in service.asked if (each.method, each.path) == POST]
    assert keys == [hashlib.sha256(f"one 0 {number}".encode()).hexdigest() for number in (1, 2, 3)]


@pytest.mark.asyncio
async def test_one_text_is_one_post(service: MastodonStandIn, place: Mastodon) -> None:
    standing = await place.send_words(words("Bees dance."), "one", KeptNotes())
    (status,) = service.posts
    assert standing.handle == f"sky.example/@skyfacts/{status}"
    assert forms(service) == [{"status": ["Bees dance."], "visibility": ["public"], "language": ["en"]}]


@pytest.mark.asyncio
async def test_every_part_is_seen_by_the_same_people(service: MastodonStandIn, place: Mastodon) -> None:
    standing = await place.send_words(words(*PARTS, who_can_see="only_me"), "one", KeptNotes())
    assert standing.who_can_see == "only_me"
    assert [post["visibility"] for post in service.posts.values()] == ["direct"] * 3
    linked = await place.send_words(words(*PARTS, who_can_see="with_link"), "two", KeptNotes())
    assert (linked.state, linked.again) == ("refused", "never")
    assert linked.reason == "Mastodon has no posts that only people with the link can see."
    assert len(service.posts) == 3


@pytest.mark.asyncio
async def test_words_that_are_refused_leave_nothing(service: MastodonStandIn, place: Mastodon) -> None:
    notes = KeptNotes()
    refused = await place.send_words(words("Bees dance.", "a" * 501), "one", notes)
    assert (refused.state, refused.again) == ("refused", "never")
    assert refused.reason == "The Mastodon server did not accept the post."
    assert service.posts == {}
    looked = await place.look_words(words("Bees dance.", "a" * 501), "one", notes, None, SINCE)
    assert looked.state == "not_there"


@pytest.mark.asyncio
async def test_a_part_whose_forerunner_was_taken_down_is_not_sent(service: MastodonStandIn, place: Mastodon) -> None:
    notes = KeptNotes(die_after="part 1")
    with pytest.raises(CutOff):
        await place.send_words(words(*PARTS), "one", notes)
    service.posts.clear()  # by hand
    standing = await place.send_words(words(*PARTS), "one", notes)
    assert (standing.state, standing.again) == ("refused", "later")
    assert standing.reason == "A part of the thread was taken down while the rest was on its way."
    assert (await place.send_words(words(*PARTS), "one", notes)).state == "live"
    assert len(service.posts) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [Reply(429), mastodon_error(401, "invalid"), Reply(403)])
async def test_a_no_before_the_words_were_read_sent_nothing(
    service: MastodonStandIn, place: Mastodon, reply: Reply
) -> None:
    service.upset(*POST, reply)
    with pytest.raises(PlaceBroken) as broken:
        await place.send_words(words("Bees dance."), "one", KeptNotes())
    assert not broken.value.may_have_sent
    # But the same answer says nothing about an earlier try whose answer was lost.
    notes = await lost(service, place, words("Bees dance."))
    service.upset(*POST, reply)
    with pytest.raises(PlaceBroken) as broken:
        await place.send_words(words("Bees dance."), "one", notes)
    assert broken.value.may_have_sent


# --- An answer that was lost


@pytest.mark.asyncio
async def test_within_the_hour_the_key_finds_the_first_post_again(service: MastodonStandIn, place: Mastodon) -> None:
    post = words(*PARTS)
    notes = await lost(service, place, post)
    looked = await place.look_words(post, "one", notes, None, SINCE)
    (only,) = service.posts
    # The same words are no proof for a first post: the owner may have written them by hand.
    assert (looked.state, looked.could_be) == ("unknown", (f"https://sky.example/@skyfacts/{only}",))
    service.pass_time(49 * 60)
    standing = await place.send_words(post, "one", notes)
    assert (standing.state, ids(standing)) == ("live", list(service.posts))
    assert len(service.posts) == 3


@pytest.mark.asyncio
async def test_after_the_hour_a_first_post_is_never_sent_blindly(service: MastodonStandIn, place: Mastodon) -> None:
    post = words(*PARTS)
    notes = await lost(service, place, post)
    service.pass_time(51 * 60)
    (only,) = service.posts
    for standing in (
        await place.send_words(post, "one", notes),
        await place.look_words(post, "one", notes, None, SINCE),
    ):
        assert (standing.state, standing.handle) == ("unknown", None)
        assert standing.could_be == (f"https://sky.example/@skyfacts/{only}",)
        assert standing.reason == (
            "The last answer from the Mastodon server was lost, and it can no longer be asked for."
        )
    assert len(service.posts) == 1


@pytest.mark.asyncio
async def test_a_first_post_that_never_arrived_is_sent_after_the_hour(
    service: MastodonStandIn, place: Mastodon
) -> None:
    notes = KeptNotes()
    service.upset(*POST)  # not handled: it got lost on the way there
    with pytest.raises(PlaceBroken):
        await place.send_words(words("Bees dance."), "one", notes)
    service.pass_time(3 * 3600)
    assert (await place.look_words(words("Bees dance."), "one", notes, None, SINCE)).state == "not_there"
    # From here on the new try counts, with an hour of its own.
    service.meets[service.calls_to_post + 1] = "lost"
    with pytest.raises(PlaceBroken):
        await place.send_words(words("Bees dance."), "one", notes)
    service.pass_time(49 * 60)
    assert (await place.send_words(words("Bees dance."), "one", notes)).state == "live"
    assert len(service.posts) == 1


@pytest.mark.asyncio
async def test_a_post_that_a_server_wrote_otherwise_is_not_sent_twice(service: MastodonStandIn, place: Mastodon) -> None:
    """Some servers read markup in the words, so what is there does not say what was sent."""
    notes = await lost(service, place, words("Bees *dance*."))
    (post,) = service.posts.values()
    post["content"] = "<p>Bees <em>dance</em>.</p>"
    service.pass_time(51 * 60)
    for ask in (place.look_words(words("Bees *dance*."), "one", notes, None, SINCE), place.send_words(words("Bees *dance*."), "one", notes)):
        standing = await ask
        assert (standing.state, standing.could_be) == ("unknown", (post["url"],))
    assert len(service.posts) == 1


@pytest.mark.asyncio
async def test_when_the_account_wrote_much_since_then_nobody_can_tell(
    service: MastodonStandIn, place: Mastodon
) -> None:
    notes = await lost(service, place, words("Bees dance."))
    service.pass_time(51 * 60)
    for number in range(40):  # as many as the server lists at once
        service.add_post(f"Something else {number}")
    standing = await place.look_words(words("Bees dance."), "one", notes, None, SINCE)
    assert standing.state == "unknown" and len(standing.could_be) == 5
    assert (await place.send_words(words("Bees dance."), "one", notes)).state == "unknown"
    assert len(service.posts) == 41


@pytest.mark.asyncio
@pytest.mark.parametrize("minutes", [0, 51, 3 * 24 * 60])
@pytest.mark.parametrize("call", [2, 3])
async def test_a_later_part_is_found_under_the_one_before(
    service: MastodonStandIn, place: Mastodon, minutes: int, call: int
) -> None:
    # Written out by the server these look different: a link is cut up, and a name loses its server.
    said = "Ask @maria@far.example. She & I say <so>:\nhttps://example.org/" + "a" * 60 + "?b=1&c=2"
    post = words("Bees dance.", said, said)
    notes = await lost(service, place, post, call)
    service.pass_time(minutes * 60)
    there = list(service.posts)
    looked = await place.look_words(post, "one", KeptNotesFrom(notes), None, SINCE)
    if call == 3:
        assert (looked.state, ids(looked)) == ("live", there)
    else:
        assert looked.state == "unknown" and looked.reason is not None
        assert looked.reason.startswith("Only the first 2 posts of this thread of 3 are on Mastodon.")
        assert looked.could_be == (f"https://sky.example/@skyfacts/{there[0]}",)
    calls = service.calls_to_post
    standing = await place.send_words(post, "one", notes)
    assert (standing.state, ids(standing)) == ("live", list(service.posts))
    assert (len(service.posts), service.calls_to_post) == (3, calls + 3 - call)


class KeptNotesFrom(KeptNotes):
    """The same notes, so that what `look_words` adds to them does not help the send after it."""

    def __init__(self, notes: KeptNotes) -> None:
        super().__init__()
        self.kept = dict(notes.kept)


@pytest.mark.asyncio
async def test_another_answer_under_the_part_before_is_never_taken_for_the_next(
    service: MastodonStandIn, place: Mastodon
) -> None:
    post, notes = words(*PARTS), KeptNotes()
    service.meets[2] = "lost"
    with pytest.raises(PlaceBroken):
        await place.send_words(post, "one", notes)
    one, two = service.posts
    del service.posts[two]
    service.say(one, PARTS[1], username="curious")  # the same words by somebody else
    service.pass_time(51 * 60)
    looked = await place.look_words(post, "one", notes, None, SINCE)
    assert looked.reason is not None and looked.reason.startswith("Only the first post of this thread of 3 is")
    own = service.say(one, "I forgot: wasps do not.", username="skyfacts")
    before = service.calls_to_post
    standing = await place.send_words(post, "one", notes)
    assert (standing.state, service.calls_to_post) == ("unknown", before)
    assert standing.could_be == (
        f"https://sky.example/@skyfacts/{one}", f"https://sky.example/@skyfacts/{own}"
    )


@pytest.mark.asyncio
async def test_a_stop_after_a_lost_answer_takes_that_part_down_too(service: MastodonStandIn, place: Mastodon) -> None:
    notes = await lost(service, place, words(*PARTS), 2)
    assert len(service.posts) == 2
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow) as no:
        await place.send_words(words(*PARTS), "one", notes)
    assert (no.value.may_have_sent, service.posts) == (False, {})
    assert (await place.look_words(words(*PARTS), "one", notes, None, SINCE)).state == "not_there"


@pytest.mark.asyncio
async def test_a_refusal_of_a_second_try_says_nothing_about_the_first(
    service: MastodonStandIn, place: Mastodon
) -> None:
    post = words("Bees dance.")
    notes = await lost(service, place, post)
    service.upset(*POST, mastodon_error(422, "Validation failed"))
    with pytest.raises(PlaceBroken) as broken:
        await place.send_words(post, "one", notes)
    assert broken.value.may_have_sent
    # When nothing is there that could be it, the refusal is the whole truth.
    service.posts.clear()
    service.upset(*POST, mastodon_error(422, "Validation failed"))
    assert (await place.send_words(post, "one", notes)).state == "refused"
    assert (await place.look_words(post, "one", notes, None, SINCE)).state == "not_there"


@pytest.mark.asyncio
async def test_a_key_the_server_forgot_early_makes_no_second_part(service: MastodonStandIn, place: Mastodon) -> None:
    notes = await lost(service, place, words(*PARTS), 2)
    service.forget_keys()  # it promises to keep them "up to" an hour
    standing = await place.send_words(words(*PARTS), "one", notes)
    assert (standing.state, ids(standing), len(service.posts)) == ("live", list(service.posts), 3)


@pytest.mark.asyncio
async def test_parts_that_the_owner_took_down_are_not_said_to_be_there(
    service: MastodonStandIn, place: Mastodon
) -> None:
    notes = KeptNotes(die_after="part 2")
    with pytest.raises(CutOff):
        await place.send_words(words(*PARTS), "one", notes)
    there = await place.look_words(words(*PARTS), "one", notes, None, SINCE)
    assert there.reason is not None and there.reason.startswith("Only the first 2 posts of this thread of 3 are on")
    service.posts.clear()
    assert (await place.look_words(words(*PARTS), "one", notes, None, SINCE)).state == "not_there"
    # With an answer that was lost, one more may be left, and there is nothing to look for it under.
    service.forget_keys()
    lost_one = await lost(service, place, words(*PARTS), 2)
    del service.posts[next(iter(service.posts))]
    standing = await place.look_words(words(*PARTS), "one", lost_one, None, SINCE)
    assert (standing.state, standing.reason) == (
        "unknown", "The last answer from the Mastodon server was lost, and it can no longer be asked for."
    )


@pytest.mark.asyncio
async def test_a_stop_after_a_try_that_never_arrived_leaves_nothing_in_doubt(
    service: MastodonStandIn, place: Mastodon
) -> None:
    for parts, before in ((PARTS[:1], 0), (PARTS, 1)):
        notes = KeptNotes()
        if before:
            service.meets[service.calls_to_post + 2] = "unheard"
        else:
            service.upset(*POST)  # not handled: it got lost on the way there
        with pytest.raises(PlaceBroken) as broken:
            await place.send_words(words(*parts), str(before), notes)
        assert (broken.value.may_have_sent, len(service.posts)) == (True, before)
        notes.no = NotAllowedNow(is_over=True)
        with pytest.raises(NotAllowedNow) as no:
            await place.send_words(words(*parts), str(before), notes)
        assert (no.value.may_have_sent, service.posts) == (False, {})


# --- Looking, taking down, counting, comments


@pytest.mark.asyncio
async def test_a_thread_is_there_when_all_of_it_is(service: MastodonStandIn, place: Mastodon) -> None:
    post = words(*PARTS)
    handle = (await place.send_words(post, "one", KeptNotes())).handle
    assert handle is not None
    del service.posts[list(service.posts)[1]]
    standing = await place.look_words(post, "one", KeptNotes(), handle, SINCE)
    assert (standing.state, standing.handle) == ("live", handle)
    assert standing.reason == "Only 2 of the 3 posts of this thread are on Mastodon."
    assert (await place.remove(handle)).state == "removed"
    assert service.posts == {}
    assert (await place.look_words(post, "one", KeptNotes(), handle, SINCE)).state == "not_there"


@pytest.mark.asyncio
async def test_the_first_address_leads_to_the_whole_thread_and_not_beyond(
    service: MastodonStandIn, place: Mastodon
) -> None:
    post = words(*PARTS)
    sent = await place.send_words(post, "one", KeptNotes())
    mine = service.say(ids(sent)[0], "And one more thing.", username="skyfacts")
    handle = place.handle_at(sent.address or "")
    assert handle is not None
    found = await place.look_words(post, "one", KeptNotes(), handle, SINCE)
    assert (found.state, found.handle) == ("live", sent.handle)
    await place.remove(found.handle or "")
    assert list(service.posts) == [mine]


@pytest.mark.asyncio
async def test_another_account_does_not_make_a_thread_disappear(service: MastodonStandIn, place: Mastodon) -> None:
    sent = await place.send_words(words(*PARTS), "one", KeptNotes())
    service.username = "somebody"
    looked = await place.look_words(words(*PARTS), "one", KeptNotes(), sent.handle, SINCE)
    assert looked.state == (await place.remove(sent.handle or "")).state == "unknown"
    assert len(service.posts) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(("who", "counted"), [("everyone", 1), ("only_me", 0)])
async def test_numbers_do_not_count_the_threads_own_parts(
    service: MastodonStandIn, place: Mastodon, who: str, counted: int
) -> None:
    sent = await place.send_words(words(*PARTS, who_can_see=who), "one", KeptNotes())
    first, second, third = (service.posts[number] for number in ids(sent))
    assert first["replies_count"] == second["replies_count"] == counted  # an answer that is a direct one is not
    first.update(favourites_count=7, reblogs_count=2)
    third["favourites_count"] = 5
    numbers = await place.numbers(sent.handle or "")
    assert (numbers.likes, numbers.shares, numbers.comments) == (7, 2, 0)
    service.say(second["id"], "Why?")
    service.say(third["id"], "And when?")
    assert (await place.numbers(sent.handle or "")).comments == 2
    del second["replies_count"]
    numbers = await place.numbers(sent.handle or "")
    assert (numbers.likes, numbers.comments) == (7, None)
    assert await place.there_since(sent.handle or "") == datetime.fromisoformat(first["created_at"])


@pytest.mark.asyncio
async def test_comments_under_any_part_are_read_and_answered(service: MastodonStandIn, place: Mastodon) -> None:
    sent = await place.send_words(words(*PARTS), "one", KeptNotes())
    handle, (first, second, third) = sent.handle or "", ids(sent)
    under_first, under_third = service.say(first, "Why?"), service.say(third, "And when?")
    said = await place.reply(handle, under_third, "Soon.")
    comments = await place.comments(handle)
    assert [(one.comment_id, one.answers, one.text, one.is_ours) for one in comments] == [
        (under_first, None, "Why?", False), (under_third, None, "And when?", False), (said, under_third, "Soon.", True),
    ]
    assert service.sent_to(said) == ["@curious"]


@pytest.mark.asyncio
async def test_what_is_asked_and_noted_says_nothing_about_who_runs_this(
    service: MastodonStandIn, place: Mastodon
) -> None:
    notes = KeptNotes()
    await place.words_problems(words(*PARTS))
    await place.send_words(words(*PARTS), "salience-goal-7", notes)
    for asked in service.asked:
        assert b"salience" not in (str(asked.headers) + str(asked.query)).lower().encode() + asked.body.lower()
    assert "hush" not in str(notes.kept)


@pytest.mark.asyncio
async def test_a_thread_goes_on_by_itself_after_an_outage_longer_than_the_key(
    service: MastodonStandIn, place: Mastodon
) -> None:
    """With the real sender: which parts are there is certain, so nobody has to be asked."""
    now = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    store = InMemoryBaseStore(lambda: now)
    ledger = InMemoryLedger(store, lambda: now)
    goal = await store.create_goal(GoalSpec(workspace_id=str(uuid4()), content_program_id=str(uuid4()), niche="Bees"))
    cycle = await store.create_cycle(goal.goal_id, [])
    await store.save_cycle(replace(cycle, stage="publication"), [])
    row = await ledger.plan(
        goal_id=goal.goal_id, cycle_id=cycle.cycle_id, place_id="mastodon",
        account=(await place.check()).account or "", post=words(*PARTS),
    )
    sender = Sender({"mastodon": place}, ledger, lambda: now)
    service.meets[service.calls_to_post + 2] = "lost"
    await sender.send_due()
    assert len(service.posts) == 2 and (await ledger.get(row.row_id)).state == "sending"
    now += timedelta(hours=4)
    service.pass_time(4 * 3600)
    for _ in range(3):
        await sender.send_due()
        now += timedelta(minutes=5)
    assert (await ledger.get(row.row_id)).state == "live" and len(service.posts) == 3
