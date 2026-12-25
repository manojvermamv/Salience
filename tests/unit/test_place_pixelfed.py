from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post
from salience.posting.places.pixelfed import Pixelfed
from tests.support.pixelfed_service import PixelfedStandIn, pixelfed_error
from tests.support.place_contract import Case, check_place
from tests.support.place_services import CutOff, KeptNotes, a_post

SINCE = datetime.now(UTC) - timedelta(hours=1)


def a_place(service: PixelfedStandIn, **changes: str) -> Pixelfed:
    settings = {**service.settings, **changes}
    return Pixelfed(settings, test_url=service.url, pause_seconds=0.01, clock=lambda: service.now)


@pytest.fixture
def service() -> Iterator[PixelfedStandIn]:
    with PixelfedStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path)


class PixelfedCase(Case):
    def __init__(self, folder: Path, *, old: bool = False) -> None:
        self.post: Post = a_post(folder, size=500)
        self.service = PixelfedStandIn()
        self.service.__enter__()
        self.service.old = old
        self.service.looks_until_ready = 1
        self.secrets = (self.service.settings["PIXELFED_TOKEN"],)

    def make(self) -> Pixelfed:
        return a_place(self.service)

    def posts(self) -> int:
        return len(self.service.posts)

    def writes(self) -> int:
        return sum(each.method != "GET" for each in self.service.asked)

    def is_live(self) -> bool:
        return True  # A post is public in the same step that makes it.

    async def pass_time(self, seconds: float) -> None:
        self.service.pass_time(seconds)

    async def lose_answer(self) -> None:
        self.service.upset("POST", "/api/v1/statuses", handled=True)

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        return f"https://pix.example/p/skyfacts/{self.service.add_post(self.post.title)}"

    async def other_account(self) -> None:
        self.service.username = "somebody"

    async def keep_removed(self) -> None:
        self.service.keep_deleted = True

    async def forget_numbers(self) -> None:
        for post in self.service.posts.values():
            for count in ("favourites_count", "replies_count", "reblogs_count"):
                del post[count]

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("old", [False, True])
async def test_pixelfed_keeps_the_rules_all_places_share(tmp_path: Path, old: bool) -> None:
    made = 0

    def fresh() -> PixelfedCase:
        nonlocal made
        made += 1
        return PixelfedCase(tmp_path / str(made), old=old)

    assert await check_place(lambda case: case.make(), fresh) == ()


def test_its_card(service: PixelfedStandIn) -> None:
    card = a_place(service).card
    assert (card.place_id, card.name, card.hosts) == ("pixelfed", "Pixelfed", ("pix.example",))
    assert card.secrets == ("PIXELFED_SERVER", "PIXELFED_TOKEN")
    assert (card.same_key_seconds, card.judged_by, card.takes_picture) == (0, "likes", False)
    # It shows only the oldest 20 answers to a post, so what it gives could not be taken for all of them.
    assert not card.takes_replies
    (limit,) = card.limits
    assert (limit.name, limit.value, limit.checked_on) == ("who_can_see", ("everyone",), date(2026, 12, 25))


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["PIXELFED_SERVER", "PIXELFED_TOKEN"])
async def test_check_says_what_has_to_be_set_up(service: PixelfedStandIn, name: str) -> None:
    usable = await a_place(service, **{name: ""}).check()
    assert (usable.problem, usable.cause) == ("Pixelfed is not connected yet.", "needs_setup")
    assert service.asked == []


@pytest.mark.asyncio
async def test_check_names_the_account_and_the_trouble(service: PixelfedStandIn) -> None:
    assert (await a_place(service).check()).account == "@skyfacts@pix.example"
    refused = await a_place(service, PIXELFED_TOKEN="wrong-hush").check()
    assert refused.cause == "needs_setup"
    assert refused.problem == "The Pixelfed server no longer accepts the connection to this account. Connect it again."
    service.locked = True
    locked = await a_place(service).check()
    assert locked.cause == "needs_setup" and "followers" in str(locked.problem)


@pytest.mark.asyncio
async def test_one_video_with_its_words(service: PixelfedStandIn, post: Post) -> None:
    place = a_place(service)
    standing = await place.send(post, "one", KeptNotes())
    (made,) = service.posts.values()
    assert standing.state == "live" and standing.address == made["url"]
    assert standing.handle == f"pix.example/@skyfacts/{made['id']}"
    assert place.handle_at(str(standing.address)) == standing.handle
    (media,) = service.media.values()
    assert media["content"] == post.video.read_bytes() and media["description"] == post.title
    assert "Made with AI." in place.shown(post).text and post.credits in place.shown(post).text
    # Pixelfed counts every character, also those of a link.
    linked = place.shown(post.model_copy(update={"text": "https://example.org/a-rather-long-way-to-a-page 👩‍👩‍👧"}))
    assert linked.text_length == len(linked.text)


@pytest.mark.asyncio
@pytest.mark.parametrize("seen", ["only_me", "with_link"])
async def test_only_posts_for_everyone(service: PixelfedStandIn, post: Post, seen: str) -> None:
    standing = await a_place(service).send(post.model_copy(update={"who_can_see": seen}), "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never")
    assert service.asked == []


@pytest.mark.asyncio
async def test_problems_come_from_the_server_itself(service: PixelfedStandIn, post: Post) -> None:
    place = a_place(service)
    assert await place.problems(post) == ()
    service.limits["media_attachments"]["supported_mime_types"] = ["image/jpeg"]
    assert await place.problems(post) == ("This Pixelfed server does not take MP4 videos.",)
    del service.limits["media_attachments"]["supported_mime_types"]
    assert await place.problems(post) == ("This Pixelfed server does not take MP4 videos.",)
    service.limits["media_attachments"] = {"supported_mime_types": ["video/mp4"], "video_size_limit": 100}
    service.limits["statuses"]["max_characters"] = 20
    said = " ".join(await place.problems(post.model_copy(update={"text": "Ask @bob <b>now</b>"})))
    for part in ("allows 20", "allows 100", "@", "<"):
        assert part in said, part


@pytest.mark.asyncio
@pytest.mark.parametrize("old", [False, True])
async def test_a_lost_answer_is_found_by_the_video(service: PixelfedStandIn, post: Post, old: bool) -> None:
    service.old = old
    notes = KeptNotes()
    service.upset("POST", "/api/v1/statuses", handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert broken.value.may_have_sent and str(broken.value) == "The answer from The Pixelfed server did not arrive."
    assert (await a_place(service).send(post, "one", notes)).state == "live"
    assert len(service.posts) == 1


@pytest.mark.asyncio
async def test_an_old_server_that_still_holds_the_key_of_a_try_is_asked_later(
    service: PixelfedStandIn, post: Post
) -> None:
    notes = KeptNotes("sent")
    with pytest.raises(CutOff):
        await a_place(service).send(post, "one", notes)
    service.upset("POST", "/api/v1/statuses", pixelfed_error(400, "Duplicate idempotency key."))
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert broken.value.may_have_sent and notes.kept["sent"] and service.posts == {}


@pytest.mark.asyncio
async def test_a_refused_post_is_told(service: PixelfedStandIn, post: Post) -> None:
    notes = KeptNotes()
    service.upset("POST", "/api/v1/statuses", pixelfed_error(422, "No"))
    standing = await a_place(service).send(post, "one", notes)
    assert (standing.state, standing.reason) == ("refused", "The Pixelfed server did not accept the post.")
    assert not notes.kept["sent"]


@pytest.mark.asyncio
async def test_a_no_makes_nothing(service: PixelfedStandIn, post: Post) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow):
        await a_place(service).send(post, "one", notes)
    assert service.posts == {}


@pytest.mark.asyncio
async def test_a_death_before_the_post_is_made(service: PixelfedStandIn, post: Post) -> None:
    notes = KeptNotes("sent")
    with pytest.raises(CutOff):
        await a_place(service).send(post, "one", notes)
    assert (await a_place(service).look(post, "one", notes, None, SINCE)).state == "not_there"
    assert (await a_place(service).send(post, "one", notes)).state == "live"
