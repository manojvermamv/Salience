"""Meta's Threads as a place: posts of words, threads of several, the label for AI, and who may see them."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest

from salience.posting import kinds, rules
from salience.posting.contracts import NotAllowedNow, PlaceBroken, Standing, Words
from salience.posting.places import BUILT_IN
from salience.posting.places.meta_threads import MetaThreads
from tests.support.meta_service import meta_error
from tests.support.meta_threads_service import RIGHTS, ThreadsStandIn
from tests.support.place_contract import Case, check_words
from tests.support.place_services import CutOff, KeptNotes, Reply, a_post
from tests.support.places import make_words

SINCE = datetime.now(UTC) - timedelta(hours=1)
PARTS = ("Bees dance.", "They tell the way.\n\nIt is far.", "The others follow. #bees")


class ThreadsCase(Case):
    def __init__(self) -> None:
        self.words = make_words(*PARTS)
        self.post = self.words
        self.service = ThreadsStandIn()
        self.service.__enter__()
        self.service.looks_until_ready = 1
        self.secrets = (self.service.settings["THREADS_TOKEN"],)

    def make(self) -> MetaThreads:
        return a_place(self.service)

    def posts(self) -> int:
        return len(self.service.posts)

    def writes(self) -> int:
        return sum(each.method != "GET" for each in self.service.asked)

    def is_live(self) -> bool:
        return True  # A post is there in the same step that publishes it.

    async def pass_time(self, seconds: float) -> None:
        self.service.pass_time(seconds)

    async def lose_answer(self) -> None:
        await self.meets(1, "lost")

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        assert isinstance(self.post, Words)
        return str(self.service.posts[self.service.add_post(self.post.parts[0])]["permalink"])

    async def other_account(self) -> None:
        self.service.username = "somebody"

    async def keep_removed(self) -> None:
        self.service.keep_deleted = True

    async def meets(self, call: int, what: Any) -> None:
        self.service.meets[self.service.calls_to_publish + call] = what

    async def thread(self) -> list[str]:
        return reads(self.service)

    async def forget_numbers(self) -> None:
        self.service.counts_left_out = True

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


@pytest.fixture
def service() -> Iterator[ThreadsStandIn]:
    with ThreadsStandIn() as stand_in:
        yield stand_in


def a_place(service: ThreadsStandIn, **changes: str) -> MetaThreads:
    settings = {**service.settings, **changes}
    return MetaThreads(
        settings, test_url=service.url, clock=lambda: service.now, pause_seconds=0.001, patience_seconds=0.2
    )


def words(*parts: str, **changes: Any) -> Words:
    return Words(parts=parts, **{"language": "en", "made_with_ai": False, "who_can_see": "everyone", **changes})


def reads(service: ThreadsStandIn) -> list[str]:
    """The thread that is there, from its first post on along the answers."""
    by_parent = {post["under"]: number for number, post in service.posts.items()}
    texts, at = [], by_parent.get(None)
    while at is not None:
        texts.append(service.posts[at]["text"])
        at = by_parent.get(at)
    return texts


def forms(service: ThreadsStandIn, path: str) -> list[dict[str, str]]:
    return [
        {name: values[0] for name, values in parse_qs(each.body.decode()).items()}
        for each in service.asked
        if each.method == "POST" and each.path.endswith(path)
    ]


# --- The card, the connection and its rights


def test_its_card_holds_dated_facts_from_metas_pages() -> None:
    card = BUILT_IN["threads"]({}).card
    assert (card.place_id, card.name, card.hosts, card.secrets) == (
        "threads", "Threads", ("graph.threads.com",), ("THREADS_TOKEN",),
    )
    assert {limit.name: limit.value for limit in card.limits} == {
        "post_characters": 500, "posts_a_day": 250, "who_can_see": ("everyone",),
    }
    for limit in card.limits:
        assert limit.source_url.startswith("https://developers.facebook.com/documentation/threads/")
        assert limit.checked_on == date(2026, 12, 26)
    assert card.has_ai_label and card.takes_text and card.takes_threads and card.can_take_down and card.gives_numbers
    assert not card.takes_replies and card.price_micros == 0
    assert 0 < card.same_key_seconds < 86_400  # an unpublished container is known for a day


@pytest.mark.asyncio
async def test_check_names_the_account_and_costs_nothing(service: ThreadsStandIn) -> None:
    usable = await a_place(service).check()
    assert (usable.account, usable.problem) == ("@skyfacts", None)
    assert all(each.method == "GET" for each in service.asked)


@pytest.mark.asyncio
@pytest.mark.parametrize("right", RIGHTS)
async def test_a_missing_right_is_named(service: ThreadsStandIn, right: str) -> None:
    service.permissions.discard(right)
    usable = await a_place(service).check()
    assert usable.cause == "needs_setup" and right in str(usable.problem)
    others = set(RIGHTS) - {right}
    assert right == "threads_basic" or not any(name in str(usable.problem) for name in others)


@pytest.mark.asyncio
async def test_a_missing_or_old_token_is_said(service: ThreadsStandIn) -> None:
    usable = await a_place(service, THREADS_TOKEN=" ").check()
    assert usable.cause == "needs_setup" and "THREADS_TOKEN" in str(usable.problem) and service.asked == []
    service.expired = True
    usable = await a_place(service).check()
    assert usable.cause == "needs_setup" and "60 days" in str(usable.problem)


@pytest.mark.asyncio
async def test_videos_are_refused_with_the_reason(service: ThreadsStandIn, tmp_path: Path) -> None:
    place, video = a_place(service), a_post(tmp_path)
    (said,) = await place.problems(video)
    assert "public address" in said
    standing = await place.send(video, "one", KeptNotes())
    assert (standing.state, standing.again, standing.reason) == ("refused", "never", said)
    assert (await place.look(video, "one", KeptNotes(), None, SINCE)).state == "not_there"
    assert all(each.method == "GET" for each in service.asked)


# --- How words read, and what would not be taken


def test_words_read_as_they_were_written_and_emojis_count_by_bytes(service: ThreadsStandIn) -> None:
    place = a_place(service)
    shown = place.shown_words(words("Bees dance. 🐝", "मधुमक्खी नाचती है।"))
    assert shown.parts == ("Bees dance. 🐝", "मधुमक्खी नाचती है।")
    assert shown.lengths == (12 + 4, len("मधुमक्खी नाचती है।"))
    # A family is four pictures with three joiners between them, and a heart has a mark that makes it one.
    assert place.shown_words(words("👨‍👩‍👧‍👦", "❤️")).lengths == (4 * 4 + 3 * 3, 6)
    labelled = place.shown_words(words(*PARTS, made_with_ai=True))
    assert labelled.parts == ("Bees dance.\n\nMade with AI.", *PARTS[1:])


@pytest.mark.asyncio
async def test_what_threads_would_not_take_is_said_before(service: ThreadsStandIn) -> None:
    place = a_place(service)
    long = words("a" * 501)
    (said,) = rules.problems(place.card, long, sent_last_day=0, shown=place.shown_words(long))
    assert "501" in said and "500" in said
    five = " ".join(f"https://example.org/{number}" for number in range(5))
    assert await place.words_problems(words(f"{five} https://example.org/1.")) == ()  # the same one counts once
    (links,) = await place.words_problems(words("Fine.", f"{five} www.example.com"))
    assert links == "Part 2 of the thread has 6 links; Threads allows 5."
    (tags,) = await place.words_problems(words("So says @maria."))
    assert "@" in tags


# --- Sending


@pytest.mark.asyncio
async def test_a_post_is_made_ready_and_then_published(service: ThreadsStandIn) -> None:
    service.looks_until_ready = 2
    place, notes = a_place(service, THREADS_SEEN_BY="everyone"), KeptNotes()
    standing = await place.send_words(words("Bees dance."), "one", notes)
    ((number, post),) = service.posts.items()
    assert standing == Standing(
        state="live", handle=f"{service.user}/{number}", address=post["permalink"], who_can_see="everyone"
    )
    assert forms(service, "/threads") == [{"media_type": "TEXT", "text": "Bees dance."}]
    assert len(forms(service, "/threads_publish")) == 1 and notes.asked == 1


@pytest.mark.asyncio
async def test_what_ai_made_gets_metas_label_on_every_part_and_our_sentence_once(service: ThreadsStandIn) -> None:
    await a_place(service).send_words(words(*PARTS, made_with_ai=True), "one", KeptNotes())
    assert [post["label"] for post in service.posts.values()] == [True, True, True]
    assert reads(service) == ["Bees dance.\n\nMade with AI.", *PARTS[1:]]


@pytest.mark.asyncio
async def test_a_thread_is_posts_that_answer_each_other(service: ThreadsStandIn) -> None:
    standing = await a_place(service).send_words(words(*PARTS), "one", KeptNotes())
    first, second, third = service.posts
    assert standing.handle == f"{service.user}/{first} {second} {third}"
    assert standing.address == service.posts[first]["permalink"]
    assert [form.get("reply_to_id") for form in forms(service, "/threads")] == [None, first, second]
    assert not any("is_made_with_ai" in form for form in forms(service, "/threads"))


@pytest.mark.asyncio
async def test_nobody_is_told_that_a_post_is_public_unless_the_owner_has_seen_that_it_is(
    service: ThreadsStandIn,
) -> None:
    for number, given in enumerate(("", "me", "only testers")):
        place = a_place(service, THREADS_SEEN_BY=given)
        sent = await place.send_words(words(f"Bees dance {number}."), "one", KeptNotes())
        for standing in (sent, await place.look_words(words(f"Bees dance {number}."), "one", KeptNotes(), sent.handle, SINCE)):
            assert (standing.state, standing.who_can_see) == ("live", None)
            assert "testers" in str(standing.reason) and "THREADS_SEEN_BY" in str(standing.reason)


@pytest.mark.asyncio
async def test_words_for_fewer_people_are_not_sent(service: ThreadsStandIn) -> None:
    standing = await a_place(service).send_words(words("Bees.", who_can_see="only_me"), "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never") and service.asked == []


@pytest.mark.asyncio
async def test_a_full_day_is_found_out_before_the_first_part(service: ThreadsStandIn) -> None:
    service.replies_today = 999
    place = a_place(service)
    standing = await place.send_words(words(*PARTS), "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "later") and service.containers == {}
    assert (await place.send_words(words("Bees dance."), "two", KeptNotes())).state == "live"
    service.posts_today = 250
    assert (await place.send_words(words("Bees sleep."), "three", KeptNotes())).again == "later"


@pytest.mark.asyncio
async def test_words_that_are_refused_make_no_post(service: ThreadsStandIn) -> None:
    service.upset("POST", "/threads", meta_error(100))
    standing = await a_place(service).send_words(words("Bees dance."), "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never")
    service.fails = True
    standing = await a_place(service).send_words(words("Bees dance."), "two", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never")
    assert forms(service, "/threads_publish") == [] and service.posts == {}


@pytest.mark.asyncio
async def test_a_post_that_is_not_ready_in_time_is_published_from_the_same_container(service: ThreadsStandIn) -> None:
    service.looks_until_ready = 10**6
    place, notes = a_place(service), KeptNotes()
    with pytest.raises(PlaceBroken) as broken:
        await place.send_words(words("Bees dance."), "one", notes)
    assert not broken.value.may_have_sent
    (container,) = service.containers.values()
    container["looks"] = 0
    assert (await place.send_words(words("Bees dance."), "one", notes)).state == "live"
    assert len(service.containers) == 1


# --- Answers that are lost, or not true


@pytest.mark.asyncio
@pytest.mark.parametrize("part", [1, 2, 3])
async def test_an_error_about_a_post_that_was_made_all_the_same_makes_no_second_one(
    service: ThreadsStandIn, part: int
) -> None:
    service.meets[part] = "refused and made"
    standing = await a_place(service).send_words(words(*PARTS), "one", KeptNotes())
    assert standing.state == "live" and reads(service) == list(PARTS) and len(service.posts) == 3


@pytest.mark.asyncio
async def test_an_error_whose_truth_cannot_be_asked_is_not_believed(service: ThreadsStandIn) -> None:
    service.meets[1] = "refused and made"
    place, notes = a_place(service), KeptNotes()
    # The first look at the container finds it ready. The second is the one after the error, and gets no answer.
    asked, looks = service._container, 0

    def fails_later(call: Any, container: dict[str, Any]) -> Reply:
        nonlocal looks
        looks += 1
        return Reply(503) if looks == 2 else asked(call, container)

    service._container = fails_later  # type: ignore[method-assign]
    with pytest.raises(PlaceBroken) as broken:
        await place.send_words(words("Bees dance."), "one", notes)
    assert broken.value.may_have_sent
    assert (await place.send_words(words("Bees dance."), "one", notes)).state == "live" and len(service.posts) == 1


@pytest.mark.asyncio
async def test_a_lost_answer_is_settled_by_the_container(service: ThreadsStandIn) -> None:
    service.meets[1] = "lost"
    place, notes = a_place(service), KeptNotes()
    with pytest.raises(PlaceBroken) as broken:
        await place.send_words(words("Bees dance."), "one", notes)
    assert broken.value.may_have_sent
    calls = len(forms(service, "/threads_publish"))
    looked = await place.look_words(words("Bees dance."), "one", notes, None, SINCE)
    assert (looked.state, looked.can_go_on) == ("unknown", True)
    assert looked.could_be == tuple(post["permalink"] for post in service.posts.values())
    assert len(forms(service, "/threads_publish")) == calls  # looking sends nothing
    assert (await place.send_words(words("Bees dance."), "one", notes)).state == "live"
    assert len(service.posts) == 1 and len(service.containers) == 1


@pytest.mark.asyncio
async def test_a_container_that_does_not_say_published_yet_is_given_time(service: ThreadsStandIn) -> None:
    service.meets[1], service.slow_to_publish = "lost", True
    place, notes = a_place(service), KeptNotes()
    with pytest.raises(PlaceBroken):
        await place.send_words(words("Bees dance."), "one", notes)
    calls = len(forms(service, "/threads_publish"))
    for ask in (
        lambda: place.send_words(words("Bees dance."), "one", notes),
        lambda: place.look_words(words("Bees dance."), "one", notes, None, SINCE),
    ):
        with pytest.raises(PlaceBroken) as broken:
            await ask()
        assert broken.value.may_have_sent
    assert len(forms(service, "/threads_publish")) == calls
    service.pass_time(301)
    # Even then only the same container is published, which cannot become a second post.
    assert (await place.send_words(words("Bees dance."), "one", notes)).state == "live"
    assert len(service.posts) == 1 and len(service.containers) == 1


@pytest.mark.asyncio
async def test_a_call_that_never_arrived_is_known_to_have_made_nothing_after_a_while(service: ThreadsStandIn) -> None:
    service.upset("POST", "/threads_publish")
    place, notes = a_place(service), KeptNotes()
    with pytest.raises(PlaceBroken):
        await place.send_words(words("Bees dance."), "one", notes)
    service.pass_time(301)
    assert (await place.look_words(words("Bees dance."), "one", notes, None, SINCE)).state == "not_there"
    service.pass_time(86_400)
    assert (await place.send_words(words("Bees dance."), "one", notes)).state == "live"
    assert len(service.posts) == 1 and len(service.containers) == 2  # the first one had run out


@pytest.mark.asyncio
async def test_when_the_container_is_forgotten_nothing_is_sent_and_the_owner_is_shown_what_it_could_be(
    service: ThreadsStandIn,
) -> None:
    service.meets[1] = "lost"
    place, notes = a_place(service), KeptNotes()
    with pytest.raises(PlaceBroken):
        await place.send_words(words("Bees dance."), "one", notes)
    service.containers.clear()
    for standing in (
        await place.look_words(words("Bees dance."), "one", notes, None, SINCE),
        await place.send_words(words("Bees dance."), "one", notes),
    ):
        assert (standing.state, standing.can_go_on) == ("unknown", False)
        assert standing.could_be == tuple(post["permalink"] for post in service.posts.values())
    assert service.containers == {} and len(service.posts) == 1


@pytest.mark.asyncio
async def test_a_pause_before_publishing_leaves_no_doubt(service: ThreadsStandIn) -> None:
    service.upset("POST", "/threads_publish", meta_error(4, 403))
    place, notes = a_place(service), KeptNotes()
    with pytest.raises(PlaceBroken, match="pause") as broken:
        await place.send_words(words("Bees dance."), "one", notes)
    assert not broken.value.may_have_sent
    assert (await place.send_words(words("Bees dance."), "one", notes)).state == "live" and len(service.posts) == 1


@pytest.mark.asyncio
async def test_a_program_that_dies_right_after_publishing_goes_on(service: ThreadsStandIn) -> None:
    place, notes = a_place(service), KeptNotes(die_after="part 1")
    with pytest.raises(CutOff):
        await place.send_words(words(*PARTS), "one", notes)
    assert (await place.send_words(words(*PARTS), "one", notes)).state == "live"
    assert reads(service) == list(PARTS) and len(service.posts) == 3


@pytest.mark.asyncio
async def test_a_stop_in_doubt_tears_nothing(service: ThreadsStandIn) -> None:
    """The second part is there, and nobody could be asked before the no came. It is found, and all is taken back."""
    service.meets[2] = "lost"
    place, notes = a_place(service), KeptNotes()
    with pytest.raises(PlaceBroken):
        await place.send_words(words(*PARTS), "one", notes)
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow) as no:
        await place.send_words(words(*PARTS), "one", notes)
    assert not no.value.may_have_sent and service.posts == {}


@pytest.mark.asyncio
async def test_notes_of_another_account_are_not_judged_by_this_one(service: ThreadsStandIn) -> None:
    place, notes, thread = a_place(service), KeptNotes(), words(*PARTS)
    sent = await place.send_words(thread, "one", notes)
    service.user, service.username = "123", "somebody"
    service.unreadable = set(service.posts)
    for standing in (
        await place.look_words(thread, "one", notes, None, SINCE),
        await place.look_words(thread, "one", notes, sent.handle, SINCE),
        await place.send_words(thread, "one", notes),
        await place.take_back_words(thread, "one", notes),
        await place.remove(sent.handle or ""),
    ):
        assert standing.state == "unknown" and "another Threads account" in str(standing.reason)
    assert len(service.posts) == 3


# --- Looking, taking down and numbers


@pytest.mark.asyncio
async def test_threads_passes_what_every_place_with_words_must() -> None:
    assert await check_words(lambda case: case.make(), ThreadsCase) == ()


@pytest.mark.asyncio
async def test_a_post_that_does_not_open_is_gone_only_when_the_whole_list_says_so(service: ThreadsStandIn) -> None:
    place, post = a_place(service), words("Bees dance.")
    sent = await place.send_words(post, "one", KeptNotes())
    service.unreadable = set(service.posts)
    assert (await place.look_words(post, "one", KeptNotes(), sent.handle, SINCE)).state == "unknown"
    service.posts.clear()
    for number in range(9):
        service.add_post(f"Another {number}")
    assert (await place.look_words(post, "one", KeptNotes(), sent.handle, SINCE)).state == "not_there"
    service.page_size = 1  # more pages than are looked through
    assert (await place.look_words(post, "one", KeptNotes(), sent.handle, SINCE)).state == "unknown"


@pytest.mark.asyncio
async def test_a_thread_of_which_a_part_was_taken_down_says_so(service: ThreadsStandIn) -> None:
    place = a_place(service, THREADS_SEEN_BY="everyone")
    sent = await place.send_words(words(*PARTS), "one", KeptNotes())
    del service.posts[list(service.posts)[1]]
    standing = await place.look_words(words(*PARTS), "one", KeptNotes(), sent.handle, SINCE)
    assert (standing.state, standing.reason) == ("live", "Only 2 of the 3 posts of this thread are on Threads.")
    assert (await place.remove(standing.handle or "")).state == "removed" and service.posts == {}


@pytest.mark.asyncio
async def test_all_that_is_to_be_said_of_the_longest_thread_fits_into_one_reason(service: ThreadsStandIn) -> None:
    """A reason has 400 characters at most, and one that is longer would be an error of ours."""
    place, long = a_place(service), words(*(f"Bee {number}." for number in range(25)))
    sent = await place.send_words(long, "one", KeptNotes())
    del service.posts[list(service.posts)[1]]
    standing = await place.look_words(long, "one", KeptNotes(), sent.handle, SINCE)
    assert "Only 24 of the 25 posts" in str(standing.reason) and "THREADS_SEEN_BY" in str(standing.reason)


@pytest.mark.asyncio
async def test_a_removal_that_threads_only_says_it_made_is_told(service: ThreadsStandIn) -> None:
    place = a_place(service)
    sent = await place.send_words(words("Bees dance."), "one", KeptNotes())
    service.keep_deleted = True
    standing = await place.remove(sent.handle or "")
    assert (standing.state, standing.reason) == ("live", "Threads still has the post.")


def test_only_addresses_of_threads_posts_are_taken(service: ThreadsStandIn) -> None:
    place = a_place(service)
    for host in ("www.threads.com", "threads.com", "www.threads.net"):
        assert place.handle_at(f"https://{host}/@Sky.Facts/post/DAbc_-1?x=1") == "@sky.facts/link:DAbc_-1"
    for wrong in ("https://www.threads.com/@skyfacts", "https://threads.example/@a/post/D1", "http://threads.com/@a/post/D1"):
        assert place.handle_at(wrong) is None


@pytest.mark.asyncio
async def test_an_address_of_somebody_else_is_not_ours(service: ThreadsStandIn) -> None:
    handle = a_place(service).handle_at("https://www.threads.com/@maria/post/D1") or ""
    standing = await a_place(service).look_words(words("Bees dance."), "one", KeptNotes(), handle, SINCE)
    assert standing.state == "unknown" and "another Threads account" in str(standing.reason)


@pytest.mark.asyncio
async def test_a_threads_numbers_are_those_of_its_first_post_without_its_own_parts(service: ThreadsStandIn) -> None:
    place = a_place(service)
    sent = await place.send_words(words(*PARTS), "one", KeptNotes())
    numbers = await place.numbers(sent.handle or "")
    assert (numbers.views, numbers.likes, numbers.comments, numbers.shares) == (90, 7, 5 - 2, 2)
    assert await place.there_since(sent.handle or "") == service.now.replace(microsecond=0)
    service.permissions.discard("threads_manage_insights")
    numbers = await place.numbers(sent.handle or "")
    assert (numbers.views, numbers.likes, numbers.comments, numbers.shares) == (None, None, None, None)


@pytest.mark.asyncio
async def test_a_place_that_takes_words_only_is_found_by_the_shared_calls(service: ThreadsStandIn) -> None:
    place = a_place(service)
    assert kinds.reads_as(place, words("One.", "Two.")) == "One.\n\nTwo."
