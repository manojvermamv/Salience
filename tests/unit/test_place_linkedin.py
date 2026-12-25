from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post
from salience.posting.places.linkedin import LinkedIn
from tests.support.linkedin_service import LinkedInStandIn, linkedin_error, plain
from tests.support.place_contract import Case, check_place
from tests.support.place_services import JPEG, CutOff, KeptNotes, Reply, a_post

SINCE = datetime.now(UTC) - timedelta(hours=1)
ORGANIZATION = "urn:li:organization:5515715"


class LinkedInCase(Case):
    def __init__(self, folder: Path) -> None:
        self.post = a_post(folder, size=80_000)
        self.service = LinkedInStandIn()
        self.service.__enter__()
        self.secrets = (self.service.settings["LINKEDIN_TOKEN"], "upload-hush")

    def make(self) -> LinkedIn:
        return LinkedIn(self.service.settings, test_url=self.service.url, pause_seconds=0.01)

    def posts(self) -> int:
        return len(self.service.posts)

    def writes(self) -> int:
        return sum(each.method != "GET" for each in self.service.asked)

    async def finish(self) -> None:
        """A post is published by the call that makes it."""

    def is_live(self) -> bool:
        return True

    async def lose_answer(self) -> None:
        self.service.upset("POST", "/rest/posts", handled=True)

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        return self.service.address(self.service.add_post(self.post.title))

    async def other_account(self) -> None:
        self.service.member = "somebody"

    async def keep_removed(self) -> None:
        self.service.keep_deleted = True

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


@pytest.mark.asyncio
async def test_linkedin_keeps_the_rules_all_places_share(tmp_path: Path) -> None:
    made = 0

    def fresh() -> Any:
        nonlocal made
        made += 1
        return LinkedInCase(tmp_path / str(made))

    left_out = await check_place(lambda each: each.make(), fresh)
    assert left_out == ("numbers",)


@pytest.fixture
def service() -> Iterator[LinkedInStandIn]:
    with LinkedInStandIn() as stand_in:
        yield stand_in


def a_place(service: LinkedInStandIn, **changes: str) -> LinkedIn:
    settings = {**service.settings, **changes}
    return LinkedIn(settings, test_url=service.url, pause_seconds=0.01, patience_seconds=0.2)


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path, size=80_000)


def created(service: LinkedInStandIn) -> list[dict[str, Any]]:
    return [json.loads(each.body) for each in service.asked if (each.method, each.path) == ("POST", "/rest/posts")]


def test_its_card_holds_dated_facts_from_official_pages() -> None:
    card = LinkedIn({}).card
    assert {limit.name: limit.value for limit in card.limits} == {
        "text_characters": 3_000,
        "min_seconds": 3,
        "max_seconds": 1_800,
        "max_bytes": 500_000_000,
        "who_can_see": ("everyone",),
    }
    for limit in card.limits:
        assert limit.source_url.startswith("https://learn.microsoft.com/en-us/linkedin/")
        assert limit.checked_on == date(2026, 12, 25)
    assert card.secrets == ("LINKEDIN_TOKEN", "LINKEDIN_AUTHOR")
    assert (card.has_ai_label, card.can_take_down, card.same_key_seconds, card.gives_numbers) == (False, True, 0, False)


@pytest.mark.asyncio
async def test_check_names_a_member_or_a_page(service: LinkedInStandIn) -> None:
    usable = await a_place(service).check()
    assert (usable.account, usable.problem) == ("urn:li:person:abc123", None)
    page = await a_place(service, LINKEDIN_AUTHOR=ORGANIZATION).check()
    assert (page.account, page.problem) == (ORGANIZATION, None)
    assert all(each.method == "GET" for each in service.asked)


@pytest.mark.asyncio
async def test_what_has_to_be_set_up_is_said(service: LinkedInStandIn) -> None:
    for name in service.settings:
        usable = await a_place(service, **{name: " "}).check()
        assert usable.cause == "needs_setup" and "LINKEDIN_" in str(usable.problem)
    assert (await a_place(service, LINKEDIN_AUTHOR="abc123").check()).cause == "needs_setup"
    assert service.asked == []
    for author in ("urn:li:person:other", "urn:li:organization:1"):
        assert (await a_place(service, LINKEDIN_AUTHOR=author).check()).cause == "needs_setup"
    service.expired = True
    usable = await a_place(service).check()
    assert usable.cause == "needs_setup" and "60 days" in str(usable.problem)


def test_nothing_in_the_text_is_read_as_a_mention_or_markup(service: LinkedInStandIn, post: Post) -> None:
    text = "Ask @[Sky](urn:li:person:1) about {x} <b> #1 *now* a_b ~ c|d \\ e"
    shown = a_place(service).shown(post.model_copy(update={"text": text}))
    assert shown.title is None
    assert shown.text == (
        f"Why the sky is blue\n\n{text}\n\n#science #BlueSky\n\nMade with AI.\n\nFootage: NASA, public domain."
    )
    assert shown.text_length > len(shown.text)


@pytest.mark.asyncio
async def test_a_send_uploads_in_parts_with_captions_and_picture(service: LinkedInStandIn, post: Post) -> None:
    service.part_bytes = 30_000
    service.looks_until_ready = 2
    text = "A (note) by @nobody_at_all"
    post = post.model_copy(update={"text": text})
    place, notes = a_place(service), KeptNotes()
    standing = await place.send(post, "one", notes)
    assert (standing.state, standing.who_can_see) == ("live", "everyone")
    (video,) = service.videos.values()
    assert b"".join(video["received"][index] for index in range(3)) == post.video.read_bytes()
    assert video["thumbnail"] == JPEG
    about, track = video["captions"]
    assert (about["format"], about["locale"]["language"]) == ("SRT", "EN")
    assert track == "1\n00:00:00,000 --> 00:00:02,000\nThe sky scatters blue light.\n"
    (told,) = created(service)
    assert told["author"] == "urn:li:person:abc123"
    assert told["content"]["media"]["title"] == post.title
    assert plain(told["commentary"]) == place.shown(post).text
    assert "{hashtag|\\#|science}" in told["commentary"]
    assert notes.written == ["video", "sent", "post"] and notes.asked == 1
    assert standing.address == f"https://www.linkedin.com/feed/update/{standing.handle}/"
    assert place.handle_at(standing.address) == standing.handle


@pytest.mark.asyncio
async def test_problems_names_what_linkedin_would_not_take(
    service: LinkedInStandIn, post: Post, tmp_path: Path
) -> None:
    place = a_place(service)
    assert await place.problems(post) == ()
    german = post.model_copy(update={"language": "de"})
    (said,) = await place.problems(german)
    assert "English" in said
    assert await place.problems(german.model_copy(update={"captions_in_picture": True})) == ()
    (small,) = await place.problems(a_post(tmp_path / "small", size=500))
    assert "75" in small


@pytest.mark.asyncio
async def test_a_video_still_processing_is_waited_for_and_not_uploaded_twice(
    service: LinkedInStandIn, post: Post
) -> None:
    service.looks_until_ready = 1_000
    notes = KeptNotes()
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert not broken.value.may_have_sent and created(service) == []
    next(iter(service.videos.values()))["looks_left"] = 0
    assert (await a_place(service).send(post, "one", notes)).state == "live"
    assert len(service.videos) == 1


@pytest.mark.asyncio
async def test_a_video_linkedin_cannot_process_is_refused(service: LinkedInStandIn, post: Post) -> None:
    service.broken_video = True
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never")


@pytest.mark.asyncio
async def test_a_no_at_the_last_moment_makes_no_post(service: LinkedInStandIn, post: Post) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=False)
    with pytest.raises(NotAllowedNow):
        await a_place(service).send(post, "one", notes)
    assert created(service) == [] and "sent" not in notes.kept


@pytest.mark.asyncio
@pytest.mark.parametrize("readable", [True, False])
async def test_a_lost_answer_never_posts_twice(service: LinkedInStandIn, post: Post, readable: bool) -> None:
    service.readable = readable
    service.upset("POST", "/rest/posts", handled=True)
    notes = KeptNotes()
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert broken.value.may_have_sent
    again = await a_place(service).send(post, "one", notes)
    assert again.state == ("live" if readable else "unknown")
    assert len(created(service)) == 1


@pytest.mark.asyncio
async def test_a_post_not_in_the_list_is_unknown_not_missing(service: LinkedInStandIn, post: Post) -> None:
    notes = KeptNotes(die_after="sent")
    with pytest.raises(CutOff):
        await a_place(service).send(post, "one", notes)
    alike = service.add_post(post.title)
    standing = await a_place(service).look(post, "one", notes, None, SINCE)
    assert (standing.state, standing.could_be) == ("unknown", (service.address(alike),))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "may"),
    [(linkedin_error(429, "BUSY"), False), (Reply(500), True), (linkedin_error(403, "ACCESS_DENIED"), False)],
)
async def test_what_an_error_on_the_last_call_means(
    service: LinkedInStandIn, post: Post, reply: Reply, may: bool
) -> None:
    service.upset("POST", "/rest/posts", reply)
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", KeptNotes())
    assert broken.value.may_have_sent is may


@pytest.mark.asyncio
async def test_a_post_linkedin_will_not_take_is_refused(service: LinkedInStandIn, post: Post) -> None:
    service.upset("POST", "/rest/posts", linkedin_error(422, "UNPROCESSABLE_ENTITY", "Content is a duplicate of x"))
    notes = KeptNotes()
    standing = await a_place(service).send(post, "one", notes)
    assert (standing.state, standing.again) == ("refused", "never")
    assert "already" in str(standing.reason)


@pytest.mark.asyncio
async def test_a_post_that_readers_cannot_see_yet_is_not_missing(service: LinkedInStandIn, post: Post) -> None:
    urn = service.add_post(post.title)
    service.posts[urn]["lifecycleState"] = "PUBLISH_REQUESTED"
    standing = await a_place(service).look(post, "one", KeptNotes(), urn, SINCE)
    assert standing.state == "delivered"


@pytest.mark.asyncio
async def test_without_the_right_to_read_a_post_is_still_taken_down(service: LinkedInStandIn, post: Post) -> None:
    service.readable = False
    place, notes = a_place(service), KeptNotes()
    handle = str((await place.send(post, "one", notes)).handle)
    assert (await place.look(post, "one", notes, handle, SINCE)).state == "live"
    assert (await place.look(post, "one", KeptNotes(), handle, SINCE)).state == "unknown"
    assert (await place.remove(handle)).state == "removed"
    assert (await place.look(post, "one", notes, handle, SINCE)).state == "not_there"
    assert service.posts == {}


def test_only_addresses_of_its_own_posts_are_taken() -> None:
    place = LinkedIn({})
    assert place.handle_at("https://www.linkedin.com/feed/update/urn:li:ugcPost:12/") == "urn:li:ugcPost:12"
    assert place.handle_at("https://www.linkedin.com/feed/") is None
    assert place.handle_at("https://linkedin.com.evil.example/feed/update/urn:li:share:1/") is None
    assert place._web.is_own("https://www.linkedin.com/dms-uploads/x")
    assert not place._web.is_own("https://linkedin.com.evil.example/dms-uploads/x")
