from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post
from salience.posting.places.peertube import PeerTube
from tests.support.peertube_service import PeerTubeStandIn, peertube_error
from tests.support.place_contract import Case, check_place
from tests.support.place_services import CutOff, KeptNotes, Reply, a_post
from tests.support.talk_contract import check_talk

SINCE = datetime.now(UTC) - timedelta(hours=1)


def a_place(service: PeerTubeStandIn, part_bytes: int = 8 * 1024 * 1024, **changes: str) -> PeerTube:
    settings = {**service.settings, **changes}
    return PeerTube(settings, test_url=service.url, clock=lambda: service.now, part_bytes=part_bytes)


@pytest.fixture
def service() -> Iterator[PeerTubeStandIn]:
    with PeerTubeStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path)


class PeerTubeCase(Case):
    def __init__(self, folder: Path) -> None:
        self.post: Post = a_post(folder, size=500)
        self.service = PeerTubeStandIn()
        self.service.__enter__()
        settings = self.service.settings
        self.secrets = (settings["PEERTUBE_PASSWORD"], "access-token-hush", "client-secret-hush", "refresh-hush")

    def make(self) -> PeerTube:
        return a_place(self.service)

    def posts(self) -> int:
        return len(self.service.videos)

    def writes(self) -> int:
        def changes(method: str, path: str, body: bytes) -> bool:
            # An empty part of an upload only asks how much has arrived.
            return method != "GET" and not path.endswith("/users/token") and not (method == "PUT" and not body)

        return sum(changes(each.method, each.path, each.body) for each in self.service.asked)

    async def finish(self) -> None:
        self.service.finish()

    def is_live(self) -> bool:
        return list(self.service.videos.values())[-1]["state"]["id"] == 1

    async def pass_time(self, seconds: float) -> None:
        self.service.pass_time(seconds)

    async def lose_answer(self) -> None:
        self.service.upset("PUT", "/upload-resumable", handled=True)

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        return f"https://tube.example/w/{self.service.add_video(self.post.title)}"

    async def other_account(self) -> None:
        self.service.channels = [{"id": 9, "name": "other_channel", "host": "tube.example"}]

    async def keep_removed(self) -> None:
        self.service.keep_deleted = True

    async def forget_numbers(self) -> None:
        for video in self.service.videos.values():
            for count in ("views", "likes", "comments"):
                del video[count]

    async def somebody_says(self, handle: str, text: str) -> str:
        return str(self.service.add_comment(handle.rpartition("/")[2], text))

    async def lose_reply(self) -> None:
        self.service.upset("POST", "", handled=True)

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


@pytest.mark.asyncio
async def test_peertube_keeps_the_rules_all_places_share(tmp_path: Path) -> None:
    made = 0

    def fresh() -> PeerTubeCase:
        nonlocal made
        made += 1
        return PeerTubeCase(tmp_path / str(made))

    assert await check_place(lambda case: case.make(), fresh) == ()


def test_its_card(service: PeerTubeStandIn) -> None:
    card = a_place(service).card
    assert (card.place_id, card.hosts) == ("peertube", ("tube.example",))
    assert card.secrets == ("PEERTUBE_SERVER", "PEERTUBE_USERNAME", "PEERTUBE_PASSWORD", "PEERTUBE_CHANNEL")
    assert (card.same_key_seconds, card.judged_by, card.takes_picture) == (0, "views", True)
    assert (card.limit("title_characters"), card.limit("text_characters"), card.limit("tags")) == (120, 10_000, 5)
    assert card.limit("who_can_see") == ("only_me", "with_link", "everyone")
    assert all(limit.checked_on == date(2026, 12, 25) for limit in card.limits)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", list(PeerTubeStandIn.settings))
async def test_a_missing_setting_needs_setup(service: PeerTubeStandIn, name: str) -> None:
    usable = await a_place(service, **{name: ""}).check()
    assert usable.cause == "needs_setup" and usable.problem is not None and "PEERTUBE_" in usable.problem
    assert service.asked == []


@pytest.mark.asyncio
async def test_check_says_why_it_cannot_sign_in(service: PeerTubeStandIn) -> None:
    refused = await a_place(service, PEERTUBE_PASSWORD="wrong-hush").check()
    assert refused.cause == "needs_setup" and "PEERTUBE_PASSWORD" in str(refused.problem)
    assert "hush" not in str(refused.problem)
    service.two_factor = True
    second = await a_place(service).check()
    assert second.cause == "needs_setup" and "two-factor" in str(second.problem)
    service.two_factor = False
    other = await a_place(service, PEERTUBE_CHANNEL="not_mine").check()
    assert other.cause == "needs_setup" and "not_mine" in str(other.problem)
    assert (await a_place(service).check()).account == "sky_channel@tube.example"


@pytest.mark.asyncio
async def test_everything_of_a_post_arrives(service: PeerTubeStandIn, post: Post) -> None:
    place = a_place(service, part_bytes=2_000)
    notes = KeptNotes()
    standing = await place.send(post, "one", notes)
    assert standing.state == "delivered" and standing.who_can_see == "everyone"
    (video,) = service.videos.values()
    assert standing.handle == f"sky_channel@tube.example/{video['uuid']}"
    assert standing.address == f"https://tube.example/w/{video['shortUUID']}"
    assert video["content"] == post.video.read_bytes()
    assert video["name"] == post.title and video["tags"] == ["science", "blue sky"]
    assert video["description"] == (
        "Short light waves scatter more than long ones.\n\nMade with AI.\n\nFootage: NASA, public domain."
    )
    assert video["description"] == place.shown(post).text
    assert (video["language"]["id"], video["aiUsage"]["id"]) == ("en", 3)
    assert post.captions is not None and post.picture is not None
    assert service.captions[video["uuid"]] == {"en": post.captions.read_bytes()}
    assert service.pictures[video["uuid"]] == post.picture.read_bytes()
    assert len([each for each in service.asked if each.method == "PUT" and "upload" in each.path]) == 3
    service.finish()
    assert (await place.look(post, "one", notes, standing.handle, SINCE)).state == "live"


@pytest.mark.asyncio
@pytest.mark.parametrize(("seen", "privacy"), [("only_me", 3), ("with_link", 2), ("everyone", 1)])
async def test_who_can_see_it(service: PeerTubeStandIn, post: Post, seen: str, privacy: int) -> None:
    standing = await a_place(service).send(post.model_copy(update={"who_can_see": seen}), "one", KeptNotes())
    assert standing.who_can_see == seen
    assert [video["privacy"]["id"] for video in service.videos.values()] == [privacy]


@pytest.mark.asyncio
async def test_a_cut_off_upload_goes_on_where_it_stood(service: PeerTubeStandIn, post: Post) -> None:
    notes = KeptNotes()
    service.upset("PUT", "/upload-resumable", first_bytes=100)
    service.upset("PUT", "/upload-resumable", handled=True)  # the second part arrives, its answer does not
    for _ in range(2):
        with pytest.raises(PlaceBroken) as broken:
            await a_place(service, part_bytes=2_000).send(post, "one", notes)
        assert not broken.value.may_have_sent
    await a_place(service, part_bytes=2_000).send(post, "one", notes)
    (video,) = service.videos.values()
    assert video["content"] == post.video.read_bytes()
    assert len([each for each in service.asked if each.method == "POST" and "upload" in each.path]) == 1


@pytest.mark.asyncio
async def test_a_last_part_that_never_arrived_is_known_to_have_made_nothing(
    service: PeerTubeStandIn, post: Post
) -> None:
    notes = KeptNotes("sent")
    with pytest.raises(CutOff):
        await a_place(service).send(post, "one", notes)
    assert (await a_place(service).look(post, "one", notes, None, SINCE)).state == "not_there"
    assert (await a_place(service).send(post, "one", notes)).state == "delivered"
    assert len(service.videos) == 1


@pytest.mark.asyncio
async def test_a_look_after_a_no_never_makes_the_video(service: PeerTubeStandIn, post: Post) -> None:
    notes = KeptNotes("sent")
    with pytest.raises(CutOff):
        await a_place(service).send(post, "one", notes)
    (upload,) = service.uploads.values()
    upload["content"] = post.video.read_bytes()  # every byte is there, so a question about it would make the video
    notes.no = NotAllowedNow(is_over=True)
    standing = await a_place(service).look(post, "one", notes, None, SINCE)
    assert service.videos == {} and standing.state == "unknown"


@pytest.mark.asyncio
async def test_a_lost_video_is_found_by_the_name_of_its_file_and_never_by_its_title(
    service: PeerTubeStandIn, post: Post
) -> None:
    notes = KeptNotes()
    service.upset("PUT", "/upload-resumable", handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert broken.value.may_have_sent
    other = service.add_video(post.title)
    found = await a_place(service).look(post, "one", notes, None, SINCE)
    assert found.state == "delivered" and found.address is not None and other not in found.address
    assert service.captions and service.pictures  # what was still missing is added


@pytest.mark.asyncio
async def test_a_video_that_cannot_be_found_is_not_sent_again(service: PeerTubeStandIn, post: Post) -> None:
    notes = KeptNotes()
    service.upset("PUT", "/upload-resumable", handled=True)
    with pytest.raises(PlaceBroken):
        await a_place(service).send(post, "one", notes)
    service.videos.clear()  # the owner took it down by hand
    service.add_video(post.title)
    for standing in (
        await a_place(service).look(post, "one", notes, None, SINCE),
        await a_place(service).send(post, "one", notes),
    ):
        assert standing.state == "unknown" and len(standing.could_be) == 1
    assert len(service.videos) == 1


@pytest.mark.asyncio
async def test_a_no_gives_up_the_upload(service: PeerTubeStandIn, post: Post) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow):
        await a_place(service).send(post, "one", notes)
    assert service.uploads == {} and service.videos == {}


@pytest.mark.asyncio
async def test_captions_that_were_not_taken_are_told(service: PeerTubeStandIn, post: Post) -> None:
    service.refuses_captions = True
    notes = KeptNotes()
    standing = await a_place(service).send(post, "one", notes)
    assert standing.reason == "PeerTube did not take the captions."
    again = await a_place(service).look(post, "one", notes, standing.handle, SINCE)
    assert again.reason == standing.reason


@pytest.mark.asyncio
async def test_captions_that_could_not_be_added_yet_are_added_by_a_look(service: PeerTubeStandIn, post: Post) -> None:
    service.upset("PUT", "/captions/en", Reply(503))
    notes = KeptNotes()
    standing = await a_place(service).send(post, "one", notes)
    assert standing.reason == "The captions are not on PeerTube yet."
    again = await a_place(service).look(post, "one", notes, standing.handle, SINCE)
    assert again.reason is None and service.captions


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "again"), [(peertube_error(422, "unreadable"), "never"), (peertube_error(403, "filtered"), "never")]
)
async def test_a_video_the_server_does_not_take(
    service: PeerTubeStandIn, post: Post, reply: Reply, again: str
) -> None:
    service.refuses_videos = reply
    notes = KeptNotes()
    standing = await a_place(service).send(post, "one", notes)
    assert (standing.state, standing.again) == ("refused", again)
    assert not notes.kept.get("sent")


@pytest.mark.asyncio
async def test_an_old_sign_in_is_renewed(service: PeerTubeStandIn, post: Post) -> None:
    place = a_place(service)
    await place.check()
    service.forget_tokens()
    assert (await place.send(post, "one", KeptNotes())).state == "delivered"


@pytest.mark.asyncio
async def test_problems_name_what_the_server_would_refuse(service: PeerTubeStandIn, post: Post) -> None:
    place = a_place(service)
    assert await place.problems(post) == ()
    service.quota, service.quota_used = 10_000, 8_000
    bad = post.model_copy(update={"title": "ab", "text": "a", "credits": "", "made_with_ai": False, "tags": ("x",)})
    said = " ".join(await place.problems(bad))
    for part in ("3 characters", "description", "2 to 30", "2,000 left"):
        assert part in said, part


def test_it_knows_its_own_addresses(service: PeerTubeStandIn) -> None:
    place = a_place(service)
    for address in ("https://tube.example/w/abc123", "https://tube.example/videos/watch/abc123?start=3"):
        assert place.handle_at(address) == "sky_channel@tube.example/abc123"
    assert place.handle_at("https://other.example/w/abc123") is None


# --- Comments


@pytest.mark.asyncio
async def test_peertube_talks_as_every_place_that_talks_does(tmp_path: Path) -> None:
    await check_talk(lambda case: case.make(), lambda: PeerTubeCase(tmp_path))


async def a_video(service: PeerTubeStandIn, post: Post) -> tuple[PeerTube, str, str]:
    place = a_place(service)
    handle = (await place.send(post, "one", KeptNotes())).handle
    assert handle is not None
    return place, handle, handle.rpartition("/")[2]


def test_how_long_a_reply_can_be(service: PeerTubeStandIn) -> None:
    card = a_place(service).card
    assert card.takes_replies and card.limit("reply_characters") == 10_000


@pytest.mark.asyncio
async def test_every_answer_is_read_and_gone_and_held_ones_are_left_out(service: PeerTubeStandIn, post: Post) -> None:
    place, handle, video = await a_video(service, post)
    root = service.add_comment(video, "", isDeleted=True)
    for number in range(12):  # more than the server shows of one comment at once
        service.add_comment(video, f"answer {number}", to=root)
    deep = root
    for number in range(7):  # and deeper than it shows of one thread
        deep = service.add_comment(video, f"deep {number}", to=deep)
    service.add_comment(video, "not yet let through", heldForReview=True)
    comments = await place.comments(handle)
    assert [each.text for each in comments] == [f"answer {n}" for n in range(12)] + [f"deep {n}" for n in range(7)]
    assert comments[0].answers == str(root) and comments[-1].comment_id == str(deep)


@pytest.mark.asyncio
async def test_only_the_newest_200_of_all_are_given(service: PeerTubeStandIn, post: Post) -> None:
    place, handle, video = await a_video(service, post)
    for number in range(230):
        service.add_comment(video, f"comment {number}")
    comments = await place.comments(handle)
    assert (len(comments), comments[0].text, comments[-1].text) == (200, "comment 30", "comment 229")


@pytest.mark.asyncio
async def test_a_part_of_the_comments_is_never_given_as_all(service: PeerTubeStandIn, post: Post) -> None:
    place, handle, video = await a_video(service, post)
    root = service.add_comment(video, "first")
    service.add_comment(video, "second", to=root)
    service.upset("GET", f"/comment-threads/{root}", Reply(503))
    with pytest.raises(PlaceBroken):
        await place.comments(handle)


@pytest.mark.asyncio
async def test_words_from_other_servers_become_plain_text(service: PeerTubeStandIn, post: Post) -> None:
    place, handle, video = await a_video(service, post)
    html = '<p><span><a href="https://a.example/@sky">@<span>sky</span></a></span> Why &amp; how?<br>Tell.</p>'
    service.add_comment(video, html, name="bo", host="social.example")
    (comment,) = await place.comments(handle)
    assert comment.text == "@sky Why & how?\nTell."
    assert comment.author == "Bo (@bo@social.example)" and not comment.is_ours


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text", ["Thanks @bob", "@bob@other.example yes", "", "x" * 10_001], ids=["name", "name-first", "empty", "long"]
)
async def test_a_reply_that_may_not_be_made_is_not_sent(service: PeerTubeStandIn, post: Post, text: str) -> None:
    place, handle, video = await a_video(service, post)
    asked = str(service.add_comment(video, "Why?"))
    with pytest.raises(PlaceBroken) as broken:
        await place.reply(handle, asked, text)
    assert not broken.value.may_have_sent
    assert len(service.comments[video]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "may_have_sent"),
    [(Reply(404), False), (Reply(403), False), (Reply(429), False), (Reply(401), False), (Reply(502), True)],
)
async def test_a_reply_is_tried_once(
    service: PeerTubeStandIn, post: Post, reply: Reply, may_have_sent: bool
) -> None:
    place, handle, video = await a_video(service, post)
    asked = str(service.add_comment(video, "Why?"))
    service.upset("POST", f"/comments/{asked}", reply)
    with pytest.raises(PlaceBroken) as broken:
        await place.reply(handle, asked, "Because.")
    assert broken.value.may_have_sent is may_have_sent
    assert len([each for each in service.asked if each.path.endswith(f"/comments/{asked}")]) == 1
