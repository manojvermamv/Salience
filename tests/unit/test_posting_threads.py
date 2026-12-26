"""A thread is made part by part, and what is cut off or taken back in the middle leaves nothing behind unsaid."""

from __future__ import annotations

from typing import Any

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken, Standing
from salience.posting.places.threads import put_there, there
from support.places import refused

PARTS = ("One.", "Two.", "Three.")


class Service:
    """Remembers every key for good, as some do, also that of a post that was deleted."""

    def __init__(self) -> None:
        self.posts: dict[str, tuple[str, str | None]] = {}  # id -> text, and the post that it answers
        self.keys: dict[str, str] = {}
        self.made = 0
        self.meets: dict[int, str] = {}  # which call to make meets what
        self.stays: set[str] = set()
        self.loses_removal_of = ""

    async def make(self, key: str, text: str, before: tuple[str, ...]) -> str | Standing:
        self.made += 1
        meets = self.meets.pop(self.made, "")
        if meets == "refused":
            return refused()
        if meets == "down":
            raise PlaceBroken("Down.")
        if key not in self.keys:
            self.keys[key] = f"p{len(self.keys) + 1}"
            self.posts[self.keys[key]] = (text, before[-1] if before else None)
        if meets == "lost":
            raise PlaceBroken("Lost.", may_have_sent=True)
        return self.keys[key]

    async def take_back(self, post: str) -> bool:
        if post in self.stays:
            return False
        self.posts.pop(post, None)
        if post == self.loses_removal_of:
            self.loses_removal_of = ""
            raise PlaceBroken("Lost.")
        return True

    def reads(self) -> list[str]:
        """The thread from its first post on, along the answers."""
        texts, at = [], None
        while under := [(post, text) for post, (text, answers) in self.posts.items() if answers == at]:
            ((at, text),) = under
            texts.append(text)
        return texts


class Notes:
    def __init__(self) -> None:
        self.kept: dict[str, str] = {}
        self.asked = 0
        self.no_at: int | None = None

    async def read(self) -> dict[str, str]:
        return dict(self.kept)

    async def write(self, name: str, value: str) -> None:
        self.kept[name] = value

    async def may_post(self) -> None:
        self.asked += 1
        if self.no_at is not None and self.asked >= self.no_at:
            raise NotAllowedNow(is_over=True)


async def put(service: Service, notes: Notes) -> Any:
    return await put_there(PARTS, "key", notes, "Paper", make=service.make, take_back=service.take_back)


@pytest.mark.asyncio
async def test_a_part_whose_answer_was_lost_is_not_forgotten_by_a_no() -> None:
    service, notes = Service(), Notes()
    service.meets[3] = "lost"
    with pytest.raises(PlaceBroken):
        await put(service, notes)
    notes.no_at = notes.asked + 1
    with pytest.raises(NotAllowedNow) as no:
        await put(service, notes)
    assert no.value.may_have_sent and service.reads() == list(PARTS)  # nobody knows of the third, so nothing is torn


@pytest.mark.asyncio
async def test_a_try_that_did_not_arrive_says_nothing_about_the_one_before() -> None:
    service, notes = Service(), Notes()
    service.meets = {1: "lost", 2: "down"}
    for _ in range(2):
        with pytest.raises(PlaceBroken) as broken:
            await put(service, notes)
        assert broken.value.may_have_sent
    notes.no_at = notes.asked + 1
    with pytest.raises(NotAllowedNow) as no:
        await put(service, notes)
    assert no.value.may_have_sent
    notes.no_at = None
    await put(service, notes)
    assert service.reads() == list(PARTS) and len(service.posts) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("meets", ["down", "refused"])
async def test_a_part_that_is_certainly_not_there_does_not_hinder_a_no(meets: str) -> None:
    service, notes = Service(), Notes()
    service.meets[3] = meets
    if meets == "down":
        with pytest.raises(PlaceBroken):
            await put(service, notes)
    else:
        service.stays = {"p1"}
        assert (await put(service, notes)).state == "unknown"
        service.stays = set()
    notes.no_at = notes.asked + 1
    with pytest.raises(NotAllowedNow) as no:
        await put(service, notes)
    assert not no.value.may_have_sent and service.posts == {}


@pytest.mark.asyncio
async def test_a_part_that_was_taken_back_gets_another_key() -> None:
    """The second was taken back and the first stayed. A service that knows the old key would give the gone post back."""
    service, notes = Service(), Notes()
    service.meets[3], service.stays = "refused", {"p1"}
    said = await put(service, notes)
    assert said.state == "unknown" and "Only the first post of this thread of 3 is on Paper." in said.reason
    service.stays = set()
    ids = await put(service, notes)
    assert service.reads() == list(PARTS) and len(service.posts) == 3 and set(ids) == set(service.posts)


@pytest.mark.asyncio
async def test_a_taking_back_that_was_cut_off_is_finished_first() -> None:
    service, notes = Service(), Notes()
    service.meets[3], service.loses_removal_of = "refused", "p2"
    assert (await put(service, notes)).state == "unknown"
    assert await there(notes, 3) == ("p1", "p2") and list(service.posts) == ["p1"]
    ids = await put(service, notes)
    assert service.reads() == list(PARTS) and set(ids) == set(service.posts)


@pytest.mark.asyncio
async def test_when_it_cannot_be_finished_nothing_more_is_sent() -> None:
    service, notes = Service(), Notes()
    service.meets[3], service.stays = "refused", {"p1"}
    await put(service, notes)
    made = service.made
    assert (await put(service, notes)).state == "unknown"
    assert service.made == made


@pytest.mark.asyncio
async def test_what_takes_long_is_done_before_it_is_asked_whether_the_part_may_be_sent() -> None:
    service, notes, seen = Service(), Notes(), []

    async def ready(text: str, before: tuple[str, ...]) -> Standing | None:
        seen.append((text, before, notes.asked, service.made))
        return None

    made = await put_there(PARTS, "key", notes, "Paper", make=service.make, take_back=service.take_back, ready=ready)
    assert made == ("p1", "p2", "p3")
    assert seen == [("One.", (), 0, 0), ("Two.", ("p1",), 1, 1), ("Three.", ("p1", "p2"), 2, 2)]


@pytest.mark.asyncio
async def test_a_part_that_cannot_be_made_ready_takes_the_others_with_it() -> None:
    service, notes = Service(), Notes()

    async def ready(text: str, before: tuple[str, ...]) -> Standing | None:
        return refused() if text == "Three." else None

    made = await put_there(PARTS, "key", notes, "Paper", make=service.make, take_back=service.take_back, ready=ready)
    assert isinstance(made, Standing) and made.state == "refused"
    assert (service.posts, service.made, notes.asked) == ({}, 2, 2)


@pytest.mark.asyncio
async def test_a_part_that_is_not_ready_yet_says_what_is_there_already() -> None:
    service, notes = Service(), Notes()

    async def ready(text: str, before: tuple[str, ...]) -> Standing | None:
        if text == "Two.":
            raise PlaceBroken("Not yet.")
        return None

    with pytest.raises(PlaceBroken) as broken:
        await put_there(PARTS, "key", notes, "Paper", make=service.make, take_back=service.take_back, ready=ready)
    assert broken.value.may_have_sent and service.reads() == ["One."]
