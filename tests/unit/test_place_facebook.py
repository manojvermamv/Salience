from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post, Standing
from salience.posting.places.facebook import Facebook
from tests.support.meta_service import FacebookStandIn, meta_error
from tests.support.place_contract import Case, check_place, check_slides, check_words
from tests.support.place_services import CutOff, KeptNotes, Reply, a_post
from tests.support.places import make_slides, make_words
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
        # The label for AI makes no post. A look sets it, as it adds what a live post still lacks.
        return sum(each.method != "GET" and each.body != b"is_ai_generated=true" for each in self.service.asked)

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
    assert (card.has_ai_label, card.same_key_seconds, card.can_take_down) == (True, 0, True)
    assert card.secrets == ("FACEBOOK_PAGE", "FACEBOOK_PAGE_TOKEN")
    assert card.hosts == ("graph.facebook.com", "graph-video.facebook.com")
    assert card.limit("who_can_see") == ("everyone",) and card.limit("aspects") == ("16:9", "9:16")
    assert all(limit.checked_on >= date(2026, 12, 25) and limit.source_url for limit in card.limits)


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


# --- Meta's label for AI


def post_of(service: FacebookStandIn, handle: str) -> str:
    """The whole number of the Page's post that shows a video."""
    return f"{service.settings['FACEBOOK_PAGE']}_{service.videos[handle.partition('/')[2]]['post']}"


@pytest.mark.asyncio
@pytest.mark.parametrize("whole", [False, True])
async def test_a_video_made_with_ai_gets_metas_label_once_it_is_processed(
    service: FacebookStandIn, post: Post, whole: bool
) -> None:
    service.whole_post_ids = whole
    place, notes = a_place(service), KeptNotes()
    standing = await place.send(post, "one", notes)
    assert standing.state == "delivered" and service.labelled == []
    await a_finished(service)
    for _ in range(2):
        live = await a_place(service).look(post, "one", notes, standing.handle, SINCE)
        assert (live.state, live.reason) == ("live", None)
    assert service.labelled == [post_of(service, str(standing.handle))]


@pytest.mark.asyncio
async def test_what_was_not_made_with_ai_is_never_labelled(service: FacebookStandIn, post: Post) -> None:
    place, notes = a_place(service), KeptNotes()
    by_hand = post.model_copy(update={"made_with_ai": False})
    standing = await place.send(by_hand, "one", notes)
    await a_finished(service)
    assert (await place.look(by_hand, "one", notes, standing.handle, SINCE)).state == "live"
    assert (await place.send_words(make_words("Bees dance."), "two", KeptNotes())).state == "live"
    assert not any(b"is_ai_generated" in each.body for each in service.asked)


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [meta_error(100), meta_error(200, 403), meta_error(2, 500), Reply(200, b"{}"), None])
async def test_a_label_that_could_not_be_set_leaves_the_post_and_is_tried_again(
    service: FacebookStandIn, post: Post, reply: Reply | None
) -> None:
    place, notes = a_place(service), KeptNotes()
    standing = await place.send(post, "one", notes)
    await a_finished(service)
    number = post_of(service, str(standing.handle))
    service.upset("POST", f"/{number}", reply)
    live = await place.look(post, "one", notes, standing.handle, SINCE)
    assert (live.state, live.handle) == ("live", standing.handle)
    assert "label for AI" in str(live.reason) and "video" in str(live.reason)
    assert (await place.look(post, "one", notes, standing.handle, SINCE)).reason is None
    assert service.labelled == [number] and finishes(service) == 1


@pytest.mark.asyncio
async def test_words_made_with_ai_get_the_label_at_once(service: FacebookStandIn) -> None:
    words = make_words("Bees dance.", made_with_ai=True)
    place, notes = a_place(service), KeptNotes()
    standing = await place.send_words(words, "one", notes)
    (number,) = service.posts
    assert (standing.state, standing.reason, service.labelled) == ("live", None, [number])
    assert (await place.look_words(words, "one", notes, standing.handle, SINCE)).reason is None
    assert service.labelled == [number] and service.posts[number]["message"].endswith("Made with AI.")


@pytest.mark.asyncio
async def test_words_stay_there_without_their_label(service: FacebookStandIn, monkeypatch: pytest.MonkeyPatch) -> None:
    edit = service._edit
    monkeypatch.setattr(service, "_edit", lambda asked, number: meta_error(200, 403))
    words = make_words("Bees dance.", made_with_ai=True)
    notes = KeptNotes()
    standing = await a_place(service).send_words(words, "one", notes)
    assert standing.state == "live" and "label for AI" in str(standing.reason) and len(service.posts) == 1
    monkeypatch.setattr(service, "_edit", edit)
    assert (await a_place(service).look_words(words, "one", notes, standing.handle, SINCE)).reason is None


@pytest.mark.asyncio
async def test_a_post_that_only_the_owner_named_is_not_labelled_but_told_of(service: FacebookStandIn, post: Post) -> None:
    """Nothing here proves that it is the one that was made with AI, so the owner sets the label."""
    place = a_place(service)
    handle = str(place.handle_at(f"https://facebook.com/reel/{service.add_video(post.title)}"))
    standing = await place.look(post, "one", KeptNotes(), handle, SINCE)
    assert standing.state == "live" and "label for AI" in str(standing.reason)
    assert service.labelled == []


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


# --- Words

PAGE = FacebookStandIn.settings["FACEBOOK_PAGE"]


class FacebookWordsCase(FacebookCase):
    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self.words = make_words("Bees dance.", "They tell the way.", "The others follow.", made_with_ai=True)

    def posts(self) -> int:
        return len(self.service.posts) + len(self.service.videos)

    def is_live(self) -> bool:
        return bool(list(self.service.posts.values())[-1]["is_published"])

    async def lose_answer(self) -> None:
        self.service.upset("POST", "/feed", handled=True)

    async def look_alike(self) -> str:
        alike = self.service.add_post(self.words.parts[0])
        self.service.add_post("Wasps do not dance.")  # Facebook takes no two like posts one right after the other
        return f"https://www.facebook.com/{PAGE}/posts/{alike.partition('_')[2]}"


@pytest.mark.asyncio
async def test_facebook_keeps_the_rules_for_words(tmp_path: Path) -> None:
    made = 0

    def fresh() -> Any:
        nonlocal made
        made += 1
        return FacebookWordsCase(tmp_path / str(made))

    assert await check_words(lambda each: each.make(), fresh) == ()


@pytest.mark.asyncio
async def test_facebook_talks_under_words_as_all_places_do(tmp_path: Path) -> None:
    def with_words() -> Any:
        case = FacebookWordsCase(tmp_path)
        case.post = case.words  # type: ignore[assignment]
        return case

    await check_talk(lambda case: case.make(), with_words)


def written(service: FacebookStandIn) -> list[dict[str, list[str]]]:
    return [parse_qs(each.body.decode()) for each in service.asked if each.path.endswith("/feed")]


def test_its_card_takes_words_and_no_threads() -> None:
    card = Facebook(FacebookStandIn.settings).card
    assert (card.takes_text, card.takes_threads, card.limit("post_characters")) == (True, False, 10_000)


@pytest.mark.asyncio
async def test_all_parts_are_one_message(service: FacebookStandIn) -> None:
    words = make_words("Bees dance. #bees", "They tell the way & more.", "The others follow.", made_with_ai=True)
    place, notes = a_place(service), KeptNotes()
    standing = await place.send_words(words, "one", notes)
    text = "Bees dance. #bees\n\nThey tell the way & more.\n\nThe others follow.\n\nMade with AI."
    assert written(service) == [{"message": [text]}]
    assert (place.shown_words(words).parts, place.shown_words(words).lengths) == ((text,), (len(text),))
    (post,) = service.posts
    assert (standing.state, standing.handle, standing.who_can_see) == ("live", f"{PAGE}/{post}", "everyone")
    assert place.handle_at(str(standing.address)) == standing.handle
    assert notes.written == ["sent", "post", "label"] and notes.asked == 1


@pytest.mark.asyncio
async def test_words_that_would_tag_somebody_are_a_problem(service: FacebookStandIn) -> None:
    place = a_place(service)
    assert await place.words_problems(make_words("Write to bee@example.org")) == ()
    assert await place.words_problems(make_words("Bees dance.", "Hello @[123]"))


@pytest.mark.asyncio
async def test_words_only_go_out_for_everyone(service: FacebookStandIn) -> None:
    standing = await a_place(service).send_words(make_words(who_can_see="with_link"), "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never") and service.asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize("may_list", [True, False])
async def test_lost_words_are_never_sent_again_nor_taken_for_like_ones(
    service: FacebookStandIn, may_list: bool
) -> None:
    words = make_words("Bees dance.")
    service.may_list = may_list
    earlier = service.add_post("Bees dance.")
    service.posts[earlier]["created_time"] = "2026-01-01T00:00:00+0000"
    service.add_post("Bees sleep.")
    service.upset("POST", "/feed", handled=True)
    notes = KeptNotes()
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send_words(words, "one", notes)
    assert broken.value.may_have_sent
    ours = list(service.posts)[-1].partition("_")[2]
    for standing in (
        await a_place(service).send_words(words, "one", notes),
        await a_place(service).look_words(words, "one", notes, None, SINCE),
    ):
        assert standing.state == "unknown" and standing.reason
        assert standing.could_be == ((f"https://www.facebook.com/{PAGE}/posts/{ours}",) if may_list else ())
    assert len(written(service)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "word"), [(100, "accept"), (506, "already")])
async def test_refused_words_are_not_there(service: FacebookStandIn, code: int, word: str) -> None:
    service.upset("POST", "/feed", meta_error(code))
    notes = KeptNotes()
    standing = await a_place(service).send_words(make_words(), "one", notes)
    assert (standing.state, standing.again) == ("refused", "never") and word in str(standing.reason)
    assert not notes.kept["sent"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "may", "says"),
    [
        (meta_error(200, 403), False, "pages_manage_posts"),
        (meta_error(32), False, "pause"),
        (meta_error(2, 500), True, "problem"),
        (meta_error(9_999), True, "usable"),
        (Reply(200, b'{"id": "77"}'), True, "usable"),  # not the number of a post of this Page
    ],
)
async def test_what_an_error_on_the_call_means(
    service: FacebookStandIn, reply: Reply, may: bool, says: str
) -> None:
    service.upset("POST", "/feed", reply)
    with pytest.raises(PlaceBroken, match=says) as broken:
        await a_place(service).send_words(make_words(), "one", KeptNotes())
    assert broken.value.may_have_sent is may


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("address", "handle"),
    [
        (f"https://www.facebook.com/{PAGE}/posts/77", f"{PAGE}/{PAGE}_77"),
        ("https://www.facebook.com/SkyFacts/posts/a-title/77/", f"{PAGE}/{PAGE}_77"),
        (f"https://www.facebook.com/{PAGE}_77", f"{PAGE}/{PAGE}_77"),
        (f"https://www.facebook.com/permalink.php?story_fbid=77&id={PAGE}", f"{PAGE}/{PAGE}_77"),
        ("https://www.facebook.com/999/posts/77", "999/999_77"),
        ("https://www.facebook.com/permalink.php?story_fbid=77&id=999", "999/999_77"),
        ("https://www.facebook.com/permalink.php?story_fbid=77", None),
        ("https://www.facebook.com/SkyFacts/posts/pfbid02abc", None),  # hides the number
        ("https://example.org/SkyFacts/posts/77", None),
    ],
)
async def test_addresses_of_words(service: FacebookStandIn, address: str, handle: str | None) -> None:
    place = a_place(service)
    assert place.handle_at(address) == handle
    if handle is not None and handle.startswith("999"):
        assert (await place.look_words(make_words(), "one", KeptNotes(), handle, SINCE)).state == "unknown"
        assert (await place.remove(handle)).state == "unknown"
        assert all(each.method == "GET" for each in service.asked)


@pytest.mark.asyncio
async def test_a_video_is_never_taken_for_words_nor_words_for_a_video(service: FacebookStandIn, post: Post) -> None:
    """Taking down a feed post would leave a video there, so the owner has to give the video's own address."""
    place = a_place(service)
    words = make_words()
    video, wrote = await a_sent(service, post), str((await place.send_words(words, "two", KeptNotes())).handle)
    assert (await place.look(post, "one", KeptNotes(), video, SINCE)).state == "live"
    assert (await place.look_words(words, "two", KeptNotes(), wrote, SINCE)).state == "live"
    assert (await place.look(post, "one", KeptNotes(), wrote, SINCE)).state == "not_there"
    assert (await place.look_words(words, "two", KeptNotes(), video, SINCE)).state == "not_there"
    assert (await place.remove(wrote)).state == "removed"
    assert len(service.videos) == 1 and not service.posts


@pytest.mark.asyncio
async def test_numbers_of_words(service: FacebookStandIn) -> None:
    place = a_place(service)
    handle = str((await place.send_words(make_words(), "one", KeptNotes())).handle)
    numbers = await place.numbers(handle)
    assert (numbers.views, numbers.likes, numbers.comments, numbers.shares) == (60, 5, 2, 4)
    service.upset("GET", "/insights", meta_error(200, 403))
    assert (await place.numbers(handle)).views is None
    assert await place.there_since(handle) == service.now.replace(microsecond=0)


@pytest.mark.asyncio
async def test_words_that_cannot_be_read_are_gone_only_when_a_whole_list_lacks_them(service: FacebookStandIn) -> None:
    place, words = a_place(service), make_words()
    handle = str((await place.send_words(words, "one", KeptNotes())).handle)
    service.unreadable.add(handle.partition("/")[2])

    async def state(of: str) -> str:
        return (await place.look_words(words, "one", KeptNotes(), of, SINCE)).state

    assert await state(handle) == "unknown"
    other = f"{PAGE}/{PAGE}_77"
    assert await state(other) == "not_there"
    service.may_list = False
    assert await state(other) == "unknown"
    service.may_list = True
    for number in range(10):
        service.add_post(f"p{number}")
    service.listed_at_once = 1  # longer than is read
    assert await state(other) == "unknown"


@pytest.mark.asyncio
async def test_words_taken_down_are_gone_also_when_the_list_cannot_be_read(service: FacebookStandIn) -> None:
    place = a_place(service)
    handle = str((await place.send_words(make_words(), "one", KeptNotes())).handle)
    service.may_list = False
    assert (await place.remove(handle)).state == "removed" and not service.posts
    kept = str((await place.send_words(make_words(), "two", KeptNotes())).handle)
    service.keep_deleted = True
    standing = await place.remove(kept)
    assert standing.state == "live" and "still has the post" in str(standing.reason)


# --- Slides


class FacebookSlidesCase(FacebookWordsCase):
    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self.slides = make_slides(folder)

    async def look_alike(self) -> str:
        alike = self.service.add_post(self.slides.text)
        self.service.add_post("Wasps do not dance.")
        return f"https://www.facebook.com/{PAGE}/posts/{alike.partition('_')[2]}"


@pytest.mark.asyncio
async def test_facebook_keeps_the_rules_for_slides(tmp_path: Path) -> None:
    folders = iter(range(1000))
    assert await check_slides(lambda each: each.make(), lambda: FacebookSlidesCase(tmp_path / str(next(folders)))) == ()


@pytest.mark.asyncio
async def test_slides_are_one_post_with_every_photo_and_its_words(service: FacebookStandIn, tmp_path: Path) -> None:
    slides = make_slides(tmp_path, "Cover", "Bees dance.", "Sources", text="Bees dance.")
    card = a_place(service).card
    assert (card.takes_slides, card.limit("slides"), card.limit("slide_bytes")) == (True, 10, 10_000_000)
    standing = await a_place(service).send_slides(slides, "one", KeptNotes())
    assert (standing.state, standing.reason) == ("live", None)
    ((number, photos),) = service.shown.items()
    assert [photo["alt"] for photo in photos] == ["Cover", "Bees dance.", "Sources"]
    assert [photo["content"] for photo in photos] == [one.file.read_bytes() for one in slides.slides]
    assert service.posts[number]["message"] == "Bees dance.\n\nMade with AI." and service.labelled == [number]


@pytest.mark.asyncio
async def test_photos_that_are_a_day_old_are_uploaded_anew_and_younger_ones_are_used(service: FacebookStandIn, tmp_path: Path) -> None:
    slides, notes = make_slides(tmp_path), KeptNotes()
    last = slides.slides[2].file
    content = last.read_bytes()
    last.unlink()
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send_slides(slides, "one", notes)
    assert not broken.value.may_have_sent and len(service.photos) == 2
    last.write_bytes(content)
    uploads = sum(each.path.endswith("/photos") for each in service.asked)
    service.now += timedelta(hours=1)
    again = KeptNotes()
    again.kept.update(notes.kept)
    assert (await a_place(service).send_slides(slides, "one", again)).state == "live"
    assert sum(each.path.endswith("/photos") for each in service.asked) == uploads + 1
    service.add_post("Wasps do not dance.")
    service.now += timedelta(days=1)
    assert (await a_place(service).send_slides(slides, "one", notes)).state == "live"
    assert sum(each.path.endswith("/photos") for each in service.asked) == uploads + 4


@pytest.mark.asyncio
async def test_a_no_at_the_last_moment_leaves_neither_post_nor_photo(service: FacebookStandIn, tmp_path: Path) -> None:
    class Stopped(KeptNotes):
        async def may_post(self) -> None:
            raise NotAllowedNow(is_over=True)

    with pytest.raises(NotAllowedNow):
        await a_place(service).send_slides(make_slides(tmp_path), "one", Stopped())
    assert service.photos == {} and service.posts == {}


@pytest.mark.asyncio
async def test_slides_whose_answer_was_lost_are_only_named(service: FacebookStandIn, tmp_path: Path) -> None:
    slides, notes = make_slides(tmp_path), KeptNotes()
    service.upset("POST", "/feed", handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send_slides(slides, "one", notes)
    assert broken.value.may_have_sent
    again = await a_place(service).send_slides(slides, "one", notes)
    assert again.state == "unknown" and len(again.could_be) == 1 and len(service.posts) == 1
