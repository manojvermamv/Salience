from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.posting import rules
from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post
from salience.posting.places.bluesky import Bluesky
from tests.support.bluesky_service import BlueskyStandIn, bluesky_error
from tests.support.place_contract import Case, check_place
from tests.support.place_services import CutOff, KeptNotes, a_post, answer
from tests.support.talk_contract import check_talk

SINCE = datetime.now(UTC) - timedelta(hours=1)


def a_place(service: BlueskyStandIn, **changes: str) -> Bluesky:
    settings = {**service.settings, **changes}
    return Bluesky(settings, test_url=service.url, pause_seconds=0.001, clock=lambda: service.now)


class BlueskyCase(Case):
    def __init__(self, folder: Path) -> None:
        self.post: Post = a_post(folder, size=500)
        self.service = BlueskyStandIn()
        self.service.__enter__()
        self.service.looks_until_ready = 1
        self.secrets = (self.service.settings["BLUESKY_APP_PASSWORD"], "access-token-hush", "service-token-hush")

    def make(self) -> Bluesky:
        return a_place(self.service)

    def posts(self) -> int:
        return len(self.service.records)

    def writes(self) -> int:
        return sum(each.method != "GET" and not each.path.endswith("createSession") for each in self.service.asked)

    def is_live(self) -> bool:
        return True  # The video is ready before the post is made, so it is public in that step.

    async def pass_time(self, seconds: float) -> None:
        self.service.now += timedelta(seconds=seconds)
        self.service.forget_tokens()

    async def lose_answer(self) -> None:
        self.service.upset("POST", "createRecord", handled=True)

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        return f"https://bsky.app/profile/{self.service.did}/post/{self.service.add_post(self.post.title)}"

    async def other_account(self) -> None:
        self.service.handle = "somebody.bsky.social"

    async def keep_removed(self) -> None:
        self.service.keep_deleted = True

    async def forget_numbers(self) -> None:
        self.service.counts = {}

    async def somebody_says(self, handle: str, text: str) -> str:
        return self.service.add_comment(handle.rpartition("/")[2], text)

    async def lose_reply(self) -> None:
        self.service.upset("POST", "createRecord", handled=True)

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


@pytest.mark.asyncio
async def test_bluesky_can_talk(tmp_path: Path) -> None:
    await check_talk(lambda each: each.make(), lambda: BlueskyCase(tmp_path))


@pytest.mark.asyncio
async def test_bluesky_keeps_the_rules_all_places_share(tmp_path: Path) -> None:
    made = 0

    def fresh() -> Any:
        nonlocal made
        made += 1
        return BlueskyCase(tmp_path / str(made))

    assert await check_place(lambda each: each.make(), fresh) == ()


@pytest.fixture
def service() -> Iterator[BlueskyStandIn]:
    with BlueskyStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path)


def record(service: BlueskyStandIn) -> dict[str, Any]:
    (only,) = service.records.values()
    return only


def test_its_card(service: BlueskyStandIn) -> None:
    card = a_place(service).card
    assert card.secrets == ("BLUESKY_HANDLE", "BLUESKY_APP_PASSWORD")
    assert card.limit("text_characters") == 300 and card.limit("max_seconds") == 600
    assert card.limit("who_can_see") == ("everyone",)
    assert not card.has_ai_label and not card.takes_picture


@pytest.mark.parametrize(
    "changes",
    [
        {"BLUESKY_HANDLE": ""},
        {"BLUESKY_APP_PASSWORD": ""},
        {"BLUESKY_HANDLE": "not a handle"},
        {"BLUESKY_HANDLE": "nobody.bsky.social"},
        {"BLUESKY_APP_PASSWORD": "wrong"},
    ],
)
@pytest.mark.asyncio
async def test_what_is_missing_or_refused_needs_setup(service: BlueskyStandIn, changes: dict[str, str]) -> None:
    usable = await a_place(service, **changes).check()
    assert usable.cause == "needs_setup" and usable.problem


@pytest.mark.parametrize(
    "pds",
    [
        "https://pds.example.com",
        "https://a.host.bsky.network:8443",
        "https://u@a.host.bsky.network",
        "http://bsky.social",
    ],
)
@pytest.mark.asyncio
async def test_the_password_goes_to_no_one_for_an_account_hosted_elsewhere(service: BlueskyStandIn, pds: str) -> None:
    service.pds = pds
    usable = await a_place(service).check()
    assert usable.cause == "needs_setup"
    assert not any(asked.path.endswith("createSession") for asked in service.asked)


@pytest.mark.asyncio
async def test_an_email_that_is_not_confirmed_stops_video(service: BlueskyStandIn) -> None:
    service.email_confirmed = False
    assert (await a_place(service).check()).cause == "needs_setup"


@pytest.mark.asyncio
async def test_a_handle_may_be_given_with_its_sign(service: BlueskyStandIn) -> None:
    usable = await a_place(service, BLUESKY_HANDLE="@SkyFacts.bsky.social").check()
    assert usable.account == "@skyfacts.bsky.social"


@pytest.mark.asyncio
async def test_what_is_posted(service: BlueskyStandIn, post: Post) -> None:
    post = post.model_copy(
        update={"text": "Über @nasa.gov: see https://example.com/a_(b). 👨‍👩‍👧", "tags": ("science", "blue sky")}
    )
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert standing.state == "live" and standing.who_can_see == "everyone"
    assert standing.address == f"https://bsky.app/profile/{service.did}/post/{next(iter(service.records))}"
    made = record(service)
    text = made["text"]
    assert text == a_place(service).shown(post).text
    assert "Made with AI." in text and post.credits in text and post.title in text
    marked = {
        text.encode()[facet["index"]["byteStart"] : facet["index"]["byteEnd"]].decode(): facet["features"][0]
        for facet in made["facets"]
    }
    assert marked == {
        "https://example.com/a_(b)": {"$type": "app.bsky.richtext.facet#link", "uri": "https://example.com/a_(b)"},
        "#science": {"$type": "app.bsky.richtext.facet#tag", "tag": "science"},
        "#BlueSky": {"$type": "app.bsky.richtext.facet#tag", "tag": "BlueSky"},
    }
    assert made["langs"] == ["en"]
    embed = made["embed"]
    assert embed["$type"] == "app.bsky.embed.video" and embed["alt"] == post.title
    assert embed["aspectRatio"] == {"width": 16, "height": 9}
    assert service.blobs[embed["video"]["ref"]["$link"]] == post.video.read_bytes()
    assert post.captions is not None
    (caption,) = embed["captions"]
    assert caption["lang"] == "en" and service.blobs[caption["file"]["ref"]["$link"]] == post.captions.read_bytes()


def test_the_length_is_counted_in_graphemes(service: BlueskyStandIn, post: Post) -> None:
    post = post.model_copy(update={"title": "👨‍👩‍👧🇩🇪👍🏽é", "text": "", "tags": (), "credits": "", "made_with_ai": False})
    assert a_place(service).shown(post).text_length == 4


@pytest.mark.asyncio
async def test_a_text_too_long_is_a_limit_and_is_not_cut(service: BlueskyStandIn, post: Post) -> None:
    place = a_place(service)
    long = post.model_copy(update={"credits": "Footage: " + "x" * 300})
    said = rules.problems(place.card, long, sent_last_day=0, shown=place.shown(long))
    assert said and long.credits in place.shown(long).text
    wide = post.model_copy(update={"credits": "👨‍👩‍👧‍👦" * 130})
    assert any("bytes" in problem for problem in await place.problems(wide))


@pytest.mark.asyncio
async def test_what_else_is_refused_beforehand(service: BlueskyStandIn, post: Post, tmp_path: Path) -> None:
    captions = tmp_path / "long.vtt"
    captions.write_text("WEBVTT\n\n" + "a" * 20_000)
    said = await a_place(service).problems(post.model_copy(update={"captions": captions, "tags": ("a" * 65,)}))
    assert any("captions" in problem for problem in said) and any("tag" in problem for problem in said)


@pytest.mark.parametrize("who", ["only_me", "with_link"])
@pytest.mark.asyncio
async def test_every_post_is_public(service: BlueskyStandIn, post: Post, who: str) -> None:
    standing = await a_place(service).send(post.model_copy(update={"who_can_see": who}), "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never") and service.asked == []


@pytest.mark.asyncio
async def test_the_record_key_is_noted_before_the_post_is_made(service: BlueskyStandIn, post: Post) -> None:
    notes = KeptNotes(die_after="rkey")
    with pytest.raises(CutOff):
        await a_place(service).send(post, "one", notes)
    assert not service.records
    standing = await a_place(service).send(post, "one", notes)
    assert standing.state == "live" and list(service.records) == [notes.kept["rkey"]]


@pytest.mark.asyncio
async def test_a_lost_answer_is_looked_up_and_not_sent_again(service: BlueskyStandIn, post: Post) -> None:
    notes = KeptNotes()
    service.upset("POST", "createRecord", handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert broken.value.may_have_sent
    standing = await a_place(service).look(post, "one", notes, None, SINCE)
    assert standing.state == "live" and len(service.records) == 1
    assert (await a_place(service).send(post, "one", notes)).handle == standing.handle
    assert sum(asked.path.endswith("createRecord") for asked in service.asked) == 1


@pytest.mark.asyncio
async def test_a_no_right_before_the_post_says_that_none_is_there(service: BlueskyStandIn, post: Post) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=False)
    with pytest.raises(NotAllowedNow) as no:
        await a_place(service).send(post, "one", notes)
    assert not no.value.may_have_sent and not service.records


@pytest.mark.asyncio
async def test_asking_again_does_not_sign_in_again(service: BlueskyStandIn) -> None:
    place = a_place(service)
    for _ in range(3):
        assert (await place.check()).account == "@skyfacts.bsky.social"
    assert sum(asked.path.endswith("createSession") for asked in service.asked) == 1


@pytest.mark.asyncio
async def test_a_session_that_ran_out_is_made_again(service: BlueskyStandIn, post: Post) -> None:
    place = a_place(service)
    await place.check()
    service.forget_tokens()
    assert (await place.send(post, "one", KeptNotes())).state == "live"


@pytest.mark.parametrize(("failure", "again"), [("validation_failure", "never"), ("encoding_failure", "later")])
@pytest.mark.asyncio
async def test_a_video_the_service_cannot_use(
    service: BlueskyStandIn, post: Post, failure: str, again: str
) -> None:
    service.job_fails = failure
    notes = KeptNotes()
    standing = await a_place(service).send(post, "one", notes)
    assert (standing.state, standing.again) == ("refused", again) and not service.records
    assert not notes.kept.get("job")


@pytest.mark.asyncio
async def test_a_video_the_service_is_slow_with_is_not_uploaded_twice(service: BlueskyStandIn, post: Post) -> None:
    service.looks_until_ready = 3
    place = Bluesky(service.settings, test_url=service.url, pause_seconds=0.001, patience_seconds=0.0)
    notes = KeptNotes()
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", notes)
    assert not broken.value.may_have_sent
    assert (await a_place(service).send(post, "one", notes)).state == "live" and len(service.jobs) == 1


@pytest.mark.asyncio
async def test_a_video_already_processed_is_used(service: BlueskyStandIn, post: Post) -> None:
    blob = service._blob(post.video.read_bytes(), "video/mp4")
    known = {"jobId": "old", "did": service.did, "error": "already_exists", "blob": blob}
    service.upset("POST", "uploadVideo", answer(known, 409))
    assert (await a_place(service).send(post, "one", KeptNotes())).state == "live"


@pytest.mark.asyncio
async def test_a_refused_record_drops_the_noted_uploads(service: BlueskyStandIn, post: Post) -> None:
    notes = KeptNotes()
    service.upset("POST", "createRecord", bluesky_error(400, "BlobNotFound"))
    standing = await a_place(service).send(post, "one", notes)
    assert (standing.state, standing.again) == ("refused", "later")
    assert not notes.kept["sent"] and not notes.kept["video"] and not notes.kept["job"]


def test_the_addresses_it_knows(service: BlueskyStandIn) -> None:
    place = a_place(service)
    rkey = "3jzfcijpj2z2a"
    assert place.handle_at(f"https://bsky.app/profile/{service.did}/post/{rkey}") == f"{service.did}/{rkey}"
    assert place.handle_at(f"https://bsky.app/profile/skyfacts.bsky.social/post/{rkey}") is not None
    assert place.handle_at(f"https://bsky.app/profile/other.bsky.social/post/{rkey}") is None
    assert place.handle_at(f"https://elsewhere.example/profile/{service.did}/post/{rkey}") is None


@pytest.mark.asyncio
async def test_another_accounts_post_is_not_called_gone(service: BlueskyStandIn) -> None:
    standing = await a_place(service).remove("did:plc:" + "b" * 24 + "/3jzfcijpj2z2a")
    assert standing.state == "unknown"


@pytest.mark.asyncio
async def test_numbers(service: BlueskyStandIn, post: Post) -> None:
    place = a_place(service)
    standing = await place.send(post, "one", KeptNotes())
    assert standing.handle is not None
    service.counts = {"likeCount": 3, "replyCount": 2, "repostCount": 1}
    numbers = await place.numbers(standing.handle)
    assert (numbers.likes, numbers.comments, numbers.shares, numbers.views) == (3, 2, 1, None)


async def posted(service: BlueskyStandIn, post: Post) -> tuple[Bluesky, str, str]:
    place = a_place(service)
    handle = (await place.send(post, "one", KeptNotes())).handle
    assert handle is not None
    return place, handle, handle.rpartition("/")[2]


@pytest.mark.asyncio
async def test_comments_under_comments_and_those_that_are_hidden(service: BlueskyStandIn, post: Post) -> None:
    place, handle, rkey = await posted(service, post)
    first = service.add_comment(rkey, "one")
    second = service.add_comment(rkey, "two", to=first)
    service.gone[service.add_comment(rkey, "blocked")] = "blocked"
    service.gone[service.add_comment(rkey, "deleted")] = "notFound"
    told = await place.comments(handle)
    assert [(each.comment_id, each.answers) for each in told] == [(first, None), (second, first)]
    assert told[0].author == "@curious.bsky.social"


@pytest.mark.asyncio
async def test_only_the_newest_comments(service: BlueskyStandIn, post: Post) -> None:
    place, handle, rkey = await posted(service, post)
    for number in range(203):
        service.add_comment(rkey, str(number))
    told = await place.comments(handle)
    assert [told[0].text, told[-1].text, len(told)] == ["3", "202", 200]


@pytest.mark.asyncio
async def test_an_unreadable_thread_is_no_shorter_list(service: BlueskyStandIn, post: Post) -> None:
    place, handle, _ = await posted(service, post)
    uri = service.uri(handle.rpartition("/")[2])
    service.upset("GET", "getPostThread", answer({"thread": {"post": {"uri": uri}, "replies": [{"post": {}}]}}))
    with pytest.raises(PlaceBroken):
        await place.comments(handle)


@pytest.mark.asyncio
async def test_a_reply_to_a_reply(service: BlueskyStandIn, post: Post) -> None:
    place, handle, rkey = await posted(service, post)
    first = service.add_comment(rkey, "one")
    second = service.add_comment(rkey, "two", to=first)
    said = await place.reply(handle, second, "See https://example.org.")
    made = service.records[said.rpartition("/")[2]]
    assert made["reply"]["root"] == {"uri": service.uri(rkey), "cid": "cid-" + rkey}
    assert made["reply"]["parent"] == {"uri": second, "cid": service.comments[second]["cid"]}
    assert made["facets"][0]["features"][0]["uri"] == "https://example.org"


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["Ask @nasa.gov", "x" * 301, "  "])
async def test_a_reply_that_may_not_be_made(service: BlueskyStandIn, post: Post, text: str) -> None:
    place, handle, rkey = await posted(service, post)
    asked = service.add_comment(rkey, "why")
    with pytest.raises(PlaceBroken) as broken:
        await place.reply(handle, asked, text)
    assert not broken.value.may_have_sent and len(service.records) == 1


@pytest.mark.asyncio
async def test_a_reply_that_was_turned_down_or_had_nothing_to_answer(service: BlueskyStandIn, post: Post) -> None:
    place, handle, rkey = await posted(service, post)
    asked = service.add_comment(rkey, "why")
    service.upset("POST", "createRecord", bluesky_error(400, "InvalidRequest"))
    for comment in (asked, service.uri("3jzfcijpj2z2a")):
        with pytest.raises(PlaceBroken) as broken:
            await place.reply(handle, comment, "Because.")
        assert not broken.value.may_have_sent
