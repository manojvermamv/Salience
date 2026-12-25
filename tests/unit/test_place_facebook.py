from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post
from salience.posting.places.facebook import Facebook
from tests.support.meta_service import FacebookStandIn, meta_error
from tests.support.place_contract import Case, check_place
from tests.support.place_services import CutOff, KeptNotes, Reply, a_post
from tests.support.talk_contract import check_talk

SINCE = datetime.now(UTC) - timedelta(hours=1)


def a_place(service: FacebookStandIn, **changes: str) -> Facebook:
    return Facebook({**service.settings, **changes}, test_url=service.url, clock=lambda: service.now)


class FacebookCase(Case):
    def __init__(self, folder: Path) -> None:
        self.post: Post = a_post(folder, size=500)
        self.service = FacebookStandIn()
        self.service.__enter__()
        self.secrets = (self.service.settings["FACEBOOK_PAGE_TOKEN"],)

    def make(self) -> Facebook:
        return a_place(self.service)

    def posts(self) -> int:
        return len(self.service.videos)

    def writes(self) -> int:
        return sum(each.method != "GET" for each in self.service.asked)

    async def finish(self) -> None:
        for video in self.service.videos.values():
            video["status"] = "ready"

    def is_live(self) -> bool:
        return list(self.service.videos.values())[-1]["status"] == "ready"

    async def pass_time(self, seconds: float) -> None:
        self.service.now += timedelta(seconds=seconds)
        if seconds >= 86_400:
            self.service.sessions.clear()

    async def lose_answer(self) -> None:
        self.service.lose_finish = True

    async def somebody_says(self, handle: str, text: str) -> str:
        return self.service.add_comment(
            handle.partition("/")[2], text, author={"id": "9", "name": "A viewer"}
        )

    async def lose_reply(self) -> None:
        self.service.lose_comment = True

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        page = self.service.settings["FACEBOOK_PAGE"]
        return f"https://www.facebook.com/{page}/videos/{self.service.add_video(self.post.title)}/"

    async def other_account(self) -> None:
        self.service.me = {"id": "555", "name": "Other"}

    async def keep_removed(self) -> None:
        self.service.keep_deleted = True

    async def forget_numbers(self) -> None:
        self.service.counts_left_out = True

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


@pytest.mark.asyncio
async def test_facebook_keeps_the_rules_all_places_share(tmp_path: Path) -> None:
    made = 0

    def fresh() -> Any:
        nonlocal made
        made += 1
        return FacebookCase(tmp_path / str(made))

    assert await check_place(lambda each: each.make(), fresh) == ()


@pytest.fixture
def service() -> Iterator[FacebookStandIn]:
    with FacebookStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path)


def finishes(service: FacebookStandIn) -> int:
    return sum(b"upload_phase=finish" in each.body for each in service.asked)


def test_its_card() -> None:
    card = Facebook(FacebookStandIn.settings).card
    assert (card.has_ai_label, card.same_key_seconds, card.can_take_down) == (False, 0, True)
    assert card.secrets == ("FACEBOOK_PAGE", "FACEBOOK_PAGE_TOKEN")
    assert card.hosts == ("graph.facebook.com", "graph-video.facebook.com")
    assert card.limit("who_can_see") == ("everyone",) and card.limit("aspects") == ("16:9", "9:16")
    assert all(limit.checked_on == date(2026, 12, 25) and limit.source_url for limit in card.limits)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["FACEBOOK_PAGE", "FACEBOOK_PAGE_TOKEN"])
async def test_missing_settings_need_setup(service: FacebookStandIn, name: str) -> None:
    assert (await a_place(service, **{name: ""}).check()).cause == "needs_setup"
    assert service.asked == []


@pytest.mark.asyncio
async def test_a_token_that_is_not_the_pages_needs_setup(service: FacebookStandIn) -> None:
    service.me = {"id": "555", "name": "A person"}
    usable = await a_place(service).check()
    assert usable.cause == "needs_setup" and "Page" in str(usable.problem)


@pytest.mark.asyncio
async def test_an_expired_token_needs_setup(service: FacebookStandIn) -> None:
    service.expired = True
    assert (await a_place(service).check()).cause == "needs_setup"


@pytest.mark.asyncio
async def test_the_video_goes_in_parts_and_the_text_says_it_was_made_with_ai(
    service: FacebookStandIn, post: Post
) -> None:
    place = a_place(service)
    notes = KeptNotes()
    standing = await place.send(post, "one", notes)
    assert standing.state == "delivered" and standing.who_can_see == "everyone"
    (video,) = service.videos.values()
    assert video["content"] == post.video.read_bytes() and video["title"] == post.title
    assert video["description"] == place.shown(post).text
    assert "Made with AI." in video["description"] and post.credits in video["description"]
    assert str(standing.address).startswith("https://www.facebook.com/")
    video["status"] = "ready"
    assert (await a_place(service).look(post, "one", notes, standing.handle, SINCE)).state == "live"


@pytest.mark.asyncio
async def test_a_text_that_would_tag_somebody_is_a_problem(service: FacebookStandIn, post: Post) -> None:
    assert await a_place(service).problems(post) == ()
    assert await a_place(service).problems(post.model_copy(update={"text": "Hello @[123]"}))
    assert await a_place(service).problems(post.model_copy(update={"title": "@everyone look"}))


@pytest.mark.asyncio
async def test_a_lost_finish_is_looked_up_by_the_videos_number(service: FacebookStandIn, post: Post) -> None:
    notes = KeptNotes()
    service.lose_finish = True
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert broken.value.may_have_sent
    standing = await a_place(service).send(post, "one", notes)
    assert standing.state == "delivered" and finishes(service) == 1 and len(service.videos) == 1


@pytest.mark.asyncio
async def test_a_finish_that_may_not_have_arrived_is_not_made_again(service: FacebookStandIn, post: Post) -> None:
    notes = KeptNotes(die_after="sent")
    with pytest.raises(CutOff):
        await a_place(service).send(post, "one", notes)
    for standing in (
        await a_place(service).send(post, "one", notes),
        await a_place(service).look(post, "one", notes, None, SINCE),
    ):
        assert standing.state == "unknown"
    assert finishes(service) == 0 and not service.videos


@pytest.mark.asyncio
async def test_a_refused_finish_posted_nothing(service: FacebookStandIn, post: Post) -> None:
    service.refuse_finish = meta_error(100)
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never") and not service.videos


@pytest.mark.asyncio
async def test_a_pause_is_not_a_post(service: FacebookStandIn, post: Post) -> None:
    notes = KeptNotes()
    service.refuse_finish = meta_error(32)
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert not broken.value.may_have_sent
    assert (await a_place(service).send(post, "one", notes)).state == "delivered"


@pytest.mark.asyncio
async def test_a_no_gives_the_upload_up(service: FacebookStandIn, post: Post) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow):
        await a_place(service).send(post, "one", notes)
    assert not service.sessions and not service.videos and finishes(service) == 0


@pytest.mark.asyncio
async def test_only_everyone_can_be_chosen(service: FacebookStandIn, post: Post) -> None:
    standing = await a_place(service).send(post.model_copy(update={"who_can_see": "only_me"}), "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never") and service.asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "address",
    [
        "https://www.facebook.com/104000000000001/videos/77/",
        "https://www.facebook.com/SkyFacts/videos/a-title/77",
        "https://www.facebook.com/watch/?v=77",
        "https://facebook.com/reel/77",
    ],
)
async def test_addresses_of_videos(service: FacebookStandIn, address: str) -> None:
    assert a_place(service).handle_at(address) == "104000000000001/77"


def test_other_addresses_are_not_taken(tmp_path: Path) -> None:
    place = Facebook(FacebookStandIn.settings)
    for address in ("https://www.facebook.com/SkyFacts", "https://example.org/videos/77", "nowhere"):
        assert place.handle_at(address) is None


@pytest.mark.asyncio
async def test_numbers_and_another_pages_video(service: FacebookStandIn, post: Post) -> None:
    place = a_place(service)
    standing = await place.send(post, "one", KeptNotes())
    numbers = await place.numbers(str(standing.handle))
    assert (numbers.views, numbers.likes, numbers.comments, numbers.shares) == (40, 3, 1, None)
    theirs = service.add_video("theirs", owner="999")
    told = await place.look(post, "one", KeptNotes(), place.handle_at(f"https://facebook.com/reel/{theirs}"), SINCE)
    assert told.state == "unknown"
    service.upset("GET", "/video_insights", Reply(503))
    with pytest.raises(PlaceBroken):
        await place.numbers(str(standing.handle))


@pytest.mark.asyncio
async def test_facebook_talks_as_all_places_do(tmp_path: Path) -> None:
    await check_talk(lambda case: case.make(), lambda: FacebookCase(tmp_path))


async def a_sent(service: FacebookStandIn, post: Post) -> str:
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert standing.handle
    await a_finished(service)
    return standing.handle


async def a_finished(service: FacebookStandIn) -> None:
    for video in service.videos.values():
        video["status"] = "ready"


@pytest.mark.asyncio
async def test_hidden_comments_and_missing_authors(service: FacebookStandIn, post: Post) -> None:
    handle = await a_sent(service, post)
    video = handle.partition("/")[2]
    top = service.add_comment(video, "top")
    service.add_comment(video, "not to be seen", hidden=True)
    service.add_comment(video, "under it", parent=top, author={"id": "9", "name": "A viewer"})
    comments = await a_place(service).comments(handle)
    assert [(one.text, one.author, one.answers) for one in comments] == [
        ("under it", "A viewer", top), ("top", "Somebody", None),
    ]
    assert comments[0].address and comments[0].written_at


@pytest.mark.asyncio
async def test_no_more_than_200_and_never_a_part_as_the_whole(service: FacebookStandIn, post: Post) -> None:
    handle = await a_sent(service, post)
    for number in range(230):
        service.add_comment(handle.partition("/")[2], f"c{number}")
    comments = await a_place(service).comments(handle)
    assert len(comments) == 200 and comments[0].text == "c229"
    service.upset("GET", "/comments", Reply(200, b'{"data": [{"id": "1"'))
    with pytest.raises(PlaceBroken):
        await a_place(service).comments(handle)


@pytest.mark.asyncio
async def test_a_missing_comment_right_is_said_only_when_comments_are_asked(
    service: FacebookStandIn, post: Post
) -> None:
    handle = await a_sent(service, post)
    service.may_talk = False
    assert (await a_place(service).check()).problem is None
    with pytest.raises(PlaceBroken, match="pages_manage_engagement"):
        await a_place(service).comments(handle)


@pytest.mark.asyncio
async def test_words_and_numbers_that_are_not_sent(service: FacebookStandIn) -> None:
    for comment, text in (("5_6", "hello @[123]"), ("../me", "hello")):
        with pytest.raises(PlaceBroken) as broken:
            await a_place(service).reply("104000000000001/5", comment, text)
        assert not broken.value.may_have_sent
    assert all(each.method == "GET" for each in service.asked)


@pytest.mark.asyncio
async def test_a_video_that_cannot_be_read_is_not_gone_while_the_page_lists_it(
    service: FacebookStandIn, post: Post
) -> None:
    place = a_place(service)
    notes = KeptNotes()
    service.add_video("older")
    handle = await a_sent(service, post)
    service.unreadable.add(handle.partition("/")[2])
    service.listed_at_once = 1  # it is on the second page of the list
    assert (await place.look(post, "one", notes, handle, SINCE)).state == "unknown"
    service.keep_deleted = True
    assert (await place.remove(handle)).state == "unknown"


@pytest.mark.asyncio
async def test_a_video_is_gone_only_when_the_whole_list_lacks_it(service: FacebookStandIn, post: Post) -> None:
    place = a_place(service)
    handle = "104000000000001/77"
    assert (await place.look(post, "one", KeptNotes(), handle, SINCE)).state == "not_there"
    for number in range(30):
        service.add_video(f"v{number}")
    service.listed_at_once = 1  # longer than is read
    assert (await place.look(post, "one", KeptNotes(), handle, SINCE)).state == "unknown"
    service.upset("GET", "/videos", meta_error(100, subcode=33))
    with pytest.raises(PlaceBroken):
        await place.look(post, "one", KeptNotes(), handle, SINCE)
