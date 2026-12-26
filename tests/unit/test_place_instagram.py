from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post
from salience.posting.places.instagram import Instagram
from tests.support.meta_service import InstagramStandIn, meta_error
from tests.support.place_contract import Case, check_place
from tests.support.place_services import CutOff, KeptNotes, Reply, a_post
from tests.support.talk_contract import check_talk

SINCE = datetime.now(UTC) - timedelta(hours=1)


def a_place(service: InstagramStandIn, **changes: str) -> Instagram:
    return Instagram(
        {**service.settings, **changes}, test_url=service.url, pause_seconds=0.01, patience_seconds=1.0,
        clock=lambda: service.now,
    )


class InstagramCase(Case):
    def __init__(self, folder: Path) -> None:
        self.post: Post = a_post(folder, size=500)
        self.service = InstagramStandIn()
        self.service.__enter__()
        self.service.looks_until_ready = 1
        self.service.permissions.append("instagram_manage_comments")
        self.secrets = (self.service.settings["INSTAGRAM_TOKEN"],)

    def make(self) -> Instagram:
        return a_place(self.service)

    def posts(self) -> int:
        return len(self.service.media)

    def writes(self) -> int:
        return sum(each.method != "GET" for each in self.service.asked)

    def is_live(self) -> bool:
        return True  # media_publish answers once the reel is there.

    async def pass_time(self, seconds: float) -> None:
        self.service.pass_time(seconds)

    async def lose_answer(self) -> None:
        self.service.upset("POST", "/media_publish", handled=True)

    async def somebody_says(self, handle: str, text: str) -> str:
        return self.service.add_comment(handle.partition("/")[2], text)

    async def lose_reply(self) -> None:
        self.service.lose_comment = True

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        number = self.service.add_media(self.post.title)
        return str(self.service.media[number]["permalink"])

    async def other_account(self) -> None:
        self.service.username = "somebody"

    async def keep_removed(self) -> None:
        self.service.keep_deleted = True

    async def forget_numbers(self) -> None:
        self.service.counts_left_out = True

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


@pytest.mark.asyncio
async def test_instagram_keeps_the_rules_all_places_share(tmp_path: Path) -> None:
    made = 0

    def fresh() -> Any:
        nonlocal made
        made += 1
        return InstagramCase(tmp_path / str(made))

    assert await check_place(lambda each: each.make(), fresh) == ()


@pytest.fixture
def service() -> Iterator[InstagramStandIn]:
    with InstagramStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path)


def published(service: InstagramStandIn) -> int:
    return sum(each.path.endswith("/media_publish") for each in service.asked)


def test_its_card() -> None:
    card = Instagram(InstagramStandIn.settings).card
    assert (card.has_ai_label, card.same_key_seconds, card.can_take_down) == (True, 0, True)
    assert card.secrets == ("INSTAGRAM_ACCOUNT", "INSTAGRAM_TOKEN")
    assert card.hosts == ("graph.facebook.com", "rupload.facebook.com")
    assert card.limit("text_characters") == 2200
    assert card.limit("tags") == 5
    assert (card.limit("min_seconds"), card.limit("max_seconds")) == (3, 900)
    assert card.limit("max_bytes") == 300_000_000
    assert card.limit("posts_a_day") == 50
    assert {limit.name: limit.checked_on for limit in card.limits}.pop("tags") == date(2026, 12, 26)
    assert all(limit.checked_on >= date(2026, 12, 25) and limit.source_url for limit in card.limits)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["INSTAGRAM_ACCOUNT", "INSTAGRAM_TOKEN"])
async def test_missing_settings_need_setup(service: InstagramStandIn, name: str) -> None:
    usable = await a_place(service, **{name: ""}).check()
    assert usable.cause == "needs_setup" and service.asked == []


@pytest.mark.asyncio
async def test_an_account_that_is_no_number_needs_setup(service: InstagramStandIn) -> None:
    assert (await a_place(service, INSTAGRAM_ACCOUNT="../me").check()).cause == "needs_setup"
    assert service.asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "cause"),
    [
        (meta_error(190, 401), "needs_setup"),
        (meta_error(10, 403), "needs_setup"),
        (meta_error(210, 403), "needs_setup"),
        (meta_error(4), "passing"),
        (meta_error(80002), "passing"),
        (meta_error(2, 500), "passing"),
        (meta_error(12345, transient=True), "passing"),
        (Reply(503), "passing"),
    ],
)
async def test_errors_are_told_apart_by_code(service: InstagramStandIn, reply: Reply, cause: str) -> None:
    service.upset("GET", "/17841400000000001", reply)
    usable = await a_place(service).check()
    assert usable.cause == cause and "A message about it" not in str(usable.problem)


@pytest.mark.asyncio
async def test_a_pause_lasts_as_long_as_the_header_says(service: InstagramStandIn) -> None:
    used = '{"1": [{"type": "instagram", "estimated_time_to_regain_access": 5}]}'
    reply = meta_error(80002)
    service.upset(
        "GET", "/17841400000000001",
        Reply(reply.status, reply.body, {**reply.headers, "X-Business-Use-Case-Usage": used}),
    )
    assert (await a_place(service).check()).wait_seconds == 300


@pytest.mark.asyncio
async def test_a_missing_right_needs_setup(service: InstagramStandIn) -> None:
    service.permissions = ["instagram_basic"]
    usable = await a_place(service).check()
    assert usable.cause == "needs_setup" and "instagram_content_publish" in str(usable.problem)


@pytest.mark.asyncio
async def test_the_reel_is_labelled_and_reads_as_shown(service: InstagramStandIn, post: Post) -> None:
    place = a_place(service)
    standing = await place.send(post, "one", KeptNotes())
    assert standing.state == "live" and standing.address and standing.who_can_see == "everyone"
    (container,) = service.containers.values()
    assert container["cover"] == "1000"
    assert container["label"] == "true" and container["content"] == post.video.read_bytes()
    assert container["caption"] == place.shown(post).text
    assert post.credits in container["caption"] and "#BlueSky" in container["caption"]


@pytest.mark.asyncio
async def test_a_reel_that_lacks_the_label_for_ai_is_told_of_until_it_has_it(
    service: InstagramStandIn, post: Post
) -> None:
    service.drops_label = True
    notes = KeptNotes()
    standing = await a_place(service).send(post, "one", notes)
    assert standing.state == "live" and "label for AI" in str(standing.reason)
    assert (await a_place(service).look(post, "one", notes, standing.handle, SINCE)).reason == standing.reason
    for item in service.media.values():
        item["is_ai_generated"] = True  # the owner set it in the app
    assert (await a_place(service).look(post, "one", notes, standing.handle, SINCE)).reason is None
    assert published(service) == 1


@pytest.mark.asyncio
async def test_a_label_that_instagram_refuses_does_not_lose_the_post(service: InstagramStandIn, post: Post) -> None:
    service.refuses_label = True
    notes = KeptNotes()
    standing = await a_place(service).send(post, "one", notes)
    assert standing.state == "live" and "label for AI" in str(standing.reason)
    assert published(service) == len(service.media) == 1
    # Then the text alone tells that it was made with AI, as the owner was shown.
    (container,) = service.containers.values()
    assert "Made with AI." in container["caption"] and container["caption"] == a_place(service).shown(post).text
    # Also when it does not say whether the reel has the label.
    for item in service.media.values():
        del item["is_ai_generated"]
    assert "label for AI" in str((await a_place(service).look(post, "one", notes, standing.handle, SINCE)).reason)


@pytest.mark.asyncio
async def test_a_reel_that_lacks_its_text_and_the_label_says_both(service: InstagramStandIn, post: Post) -> None:
    service.drops_caption = service.drops_label = True
    reason = str((await a_place(service).send(post, "one", KeptNotes())).reason)
    assert "credits" in reason and "label for AI" in reason


@pytest.mark.asyncio
async def test_what_was_not_made_with_ai_has_no_label_and_nothing_is_said(service: InstagramStandIn, post: Post) -> None:
    standing = await a_place(service).send(post.model_copy(update={"made_with_ai": False}), "one", KeptNotes())
    assert (standing.state, standing.reason) == ("live", None)
    assert all("Made with AI." not in container["caption"] for container in service.containers.values())
    assert [container["label"] for container in service.containers.values()] == [None]


@pytest.mark.asyncio
async def test_a_refused_text_is_still_refused_without_the_label(service: InstagramStandIn, post: Post) -> None:
    for _ in range(2):
        service.upset("POST", "/media", meta_error(100))
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never") and not service.containers


@pytest.mark.asyncio
async def test_a_text_that_would_tag_somebody_is_a_problem(service: InstagramStandIn, post: Post) -> None:
    place = a_place(service)
    assert await place.problems(post) == ()
    assert await place.problems(post.model_copy(update={"credits": "Mail a@b.org"})) == ()
    assert await place.problems(post.model_copy(update={"credits": "Footage by @nasa"}))
    # Two are in its tags already, so four more in the text are one too many.
    few, many = (" ".join(f"#t{n}" for n in range(count)) for count in (3, 4))
    assert await place.problems(post.model_copy(update={"text": few})) == ()
    (said,) = await place.problems(post.model_copy(update={"text": many}))
    assert said == "The text has 6 hashtags; Instagram allows 5."


@pytest.mark.asyncio
async def test_only_everyone_can_be_chosen(service: InstagramStandIn, post: Post) -> None:
    standing = await a_place(service).send(post.model_copy(update={"who_can_see": "only_me"}), "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never")
    assert service.asked == []


@pytest.mark.asyncio
async def test_a_day_that_is_used_up_waits(service: InstagramStandIn, post: Post) -> None:
    service.used_today = 50
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "later") and published(service) == 0


@pytest.mark.asyncio
async def test_a_video_it_cannot_process_is_refused(service: InstagramStandIn, post: Post) -> None:
    service.processing_fails = True
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never") and published(service) == 0


@pytest.mark.asyncio
async def test_a_slow_video_goes_on_with_the_same_container(service: InstagramStandIn, post: Post) -> None:
    service.looks_until_ready = 1000
    notes = KeptNotes()
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert not broken.value.may_have_sent
    for container in service.containers.values():
        container["looks"] = 0
    assert (await a_place(service).send(post, "one", notes)).state == "live"
    assert len(service.containers) == 1
    assert sum(each.path.startswith("/ig-api-upload") for each in service.asked) == 1


@pytest.mark.asyncio
async def test_a_published_reel_whose_answer_was_lost_is_never_published_again(
    service: InstagramStandIn, post: Post
) -> None:
    notes = KeptNotes()
    service.upset("POST", "/media_publish", handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert broken.value.may_have_sent
    for standing in (
        await a_place(service).send(post, "one", notes),
        await a_place(service).look(post, "one", notes, None, SINCE),
    ):
        assert standing.state == "unknown" and len(standing.could_be) == 1
    assert published(service) == 1 and len(service.media) == 1


@pytest.mark.asyncio
async def test_a_container_that_ran_out_after_publishing_was_tried_is_not_there(
    service: InstagramStandIn, post: Post
) -> None:
    notes = KeptNotes(die_after="sent")
    with pytest.raises(CutOff):
        await a_place(service).send(post, "one", notes)
    assert (await a_place(service).look(post, "one", notes, None, SINCE)).state == "unknown"
    service.pass_time(90_000)
    assert (await a_place(service).look(post, "one", notes, None, SINCE)).state == "not_there"
    assert (await a_place(service).send(post, "one", notes)).state == "live"


@pytest.mark.asyncio
async def test_a_refused_publish_call_can_be_tried_again(service: InstagramStandIn, post: Post) -> None:
    notes = KeptNotes()
    service.upset("POST", "/media_publish", meta_error(9007, subcode=2207027))
    standing = await a_place(service).send(post, "one", notes)
    assert (standing.state, standing.again) == ("refused", "later") and not notes.kept.get("sent")
    assert (await a_place(service).send(post, "one", notes)).state == "live"


@pytest.mark.asyncio
async def test_a_no_leaves_nothing(service: InstagramStandIn, post: Post) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow):
        await a_place(service).send(post, "one", notes)
    assert published(service) == 0 and not notes.kept.get("container")


@pytest.mark.asyncio
async def test_a_reel_posted_without_its_text_says_so(service: InstagramStandIn, post: Post) -> None:
    service.drops_caption = True
    notes = KeptNotes()
    standing = await a_place(service).send(post, "one", notes)
    assert standing.state == "live" and "credits" in str(standing.reason)
    again = await a_place(service).look(post, "one", notes, standing.handle, SINCE)
    assert again.reason == standing.reason
    for item in service.media.values():
        item["caption"] = "put right by hand"
    assert (await a_place(service).look(post, "one", notes, standing.handle, SINCE)).reason is None


@pytest.mark.asyncio
async def test_an_address_given_by_the_owner_is_found(service: InstagramStandIn, post: Post) -> None:
    number = service.add_media("by hand")
    place = a_place(service)
    handle = place.handle_at(service.media[number]["permalink"])
    assert handle is not None
    standing = await place.look(post, "one", KeptNotes(), handle, SINCE)
    assert standing.state == "live" and standing.handle == f"{service.account}/{number}"
    assert place.handle_at("https://www.instagram.com/skyfacts/") is None
    gone = place.handle_at("https://www.instagram.com/reel/Cnothing/")
    assert gone and (await place.look(post, "one", KeptNotes(), gone, SINCE)).state == "not_there"


@pytest.mark.asyncio
async def test_numbers(service: InstagramStandIn, post: Post) -> None:
    place = a_place(service)
    standing = await place.send(post, "one", KeptNotes())
    numbers = await place.numbers(str(standing.handle))
    assert (numbers.views, numbers.likes, numbers.comments, numbers.shares) == (40, 3, 1, 2)
    assert await place.there_since(str(standing.handle)) is not None


@pytest.mark.asyncio
async def test_taking_down_without_the_right_needs_setup(service: InstagramStandIn, post: Post) -> None:
    place = a_place(service)
    standing = await place.send(post, "one", KeptNotes())
    service.permissions.remove("instagram_manage_contents")
    with pytest.raises(PlaceBroken):
        await place.remove(str(standing.handle))
    assert len(service.media) == 1




@pytest.mark.asyncio
async def test_instagram_talks_as_all_places_do(tmp_path: Path) -> None:
    await check_talk(lambda case: case.make(), lambda: InstagramCase(tmp_path))


async def a_sent(service: InstagramStandIn, post: Post) -> str:
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert standing.handle
    await a_finished(service)
    return standing.handle


async def a_finished(service: InstagramStandIn) -> None:
    """A published reel needs nothing more."""


@pytest.mark.asyncio
async def test_threads_hidden_comments_and_missing_authors(service: InstagramStandIn, post: Post) -> None:
    service.permissions.append("instagram_manage_comments")
    handle = await a_sent(service, post)
    media = handle.partition("/")[2]
    top = service.add_comment(media, "top", username=None)
    service.add_comment(media, "not to be seen", hidden=True)
    answers = [service.add_comment(media, f"answer {n}", parent=top) for n in range(4)]
    place = a_place(service)
    comments = await place.comments(handle)
    assert [one.text for one in comments if one.answers is None] == ["top"]
    assert comments[0].author == "Somebody" and len(comments) == 5
    assert {one.answers for one in comments[1:]} == {top}
    # An answer to an answer goes to the top comment, and says so.
    said = await place.reply(handle, f"{top}/{answers[0]}", "yes")
    ours = next(one for one in await place.comments(handle) if one.is_ours)
    assert (ours.comment_id, ours.answers) == (said, top)


@pytest.mark.asyncio
async def test_no_more_than_200_and_never_a_part_as_the_whole(service: InstagramStandIn, post: Post) -> None:
    service.permissions.append("instagram_manage_comments")
    handle = await a_sent(service, post)
    for number in range(230):
        service.add_comment(handle.partition("/")[2], f"c{number}")
    comments = await a_place(service).comments(handle)
    assert len(comments) == 200 and comments[0].text == "c229"
    service.upset("GET", "/comments", Reply(200, b'{"data": [{"id": "1", "text": "a"}'))
    with pytest.raises(PlaceBroken):
        await a_place(service).comments(handle)


@pytest.mark.asyncio
async def test_a_missing_comment_right_is_said_only_when_comments_are_asked(
    service: InstagramStandIn, post: Post
) -> None:
    handle = await a_sent(service, post)
    place = a_place(service)
    assert (await place.check()).problem is None
    with pytest.raises(PlaceBroken, match="instagram_manage_comments"):
        await place.comments(handle)


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["thanks @nasa", "", "x" * 1001])
async def test_words_that_are_not_sent(service: InstagramStandIn, text: str) -> None:
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).reply("17841400000000001/5", "6", text)
    assert not broken.value.may_have_sent and service.asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [meta_error(100), meta_error(4), meta_error(10, 403)])
async def test_a_clear_no_to_a_reply_sent_nothing(service: InstagramStandIn, post: Post, reply: Reply) -> None:
    service.permissions.append("instagram_manage_comments")
    handle = await a_sent(service, post)
    top = service.add_comment(handle.partition("/")[2], "top")
    service.upset("POST", "/replies", reply)
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).reply(handle, top, "yes")
    assert not broken.value.may_have_sent
