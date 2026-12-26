from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import pytest

from salience.posting import rules
from salience.posting.contracts import Anything, NotAllowedNow, PlaceBroken, Post, Standing, Words
from salience.posting.places.bluesky import Bluesky
from tests.support.bluesky_service import BlueskyStandIn, bluesky_error
from tests.support.place_contract import Case, check_place, check_slides, check_words
from tests.support.place_services import CutOff, KeptNotes, a_post, answer
from tests.support.places import make_slides
from tests.support.talk_contract import check_talk

SINCE = datetime.now(UTC) - timedelta(hours=1)


def a_place(service: BlueskyStandIn, **changes: str) -> Bluesky:
    settings = {**service.settings, **changes}
    return Bluesky(settings, test_url=service.url, pause_seconds=0.001, clock=lambda: service.now)


def words(*parts: str, **changes: Any) -> Words:
    told: dict[str, Any] = {"language": "en", "made_with_ai": False, "who_can_see": "everyone", **changes}
    return Words(parts=parts or ("Bees dance.", "They tell the way.", "The others follow."), **told)


class BlueskyCase(Case):
    def __init__(self, folder: Path) -> None:
        self.post: Anything = a_post(folder, size=500)
        self.words = words(made_with_ai=True)
        self.slides = make_slides(folder)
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

    async def meets(self, call: int, what: Literal["lost", "refused"]) -> None:
        self.service.meets[self.service.creates + call] = what

    async def thread(self) -> list[str]:
        return thread(self.service)

    async def look_alike(self) -> str:
        text = self.post.parts[0] if isinstance(self.post, Words) else self.post.title
        return f"https://bsky.app/profile/{self.service.did}/post/{self.service.add_post(text)}"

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


def thread(service: BlueskyStandIn) -> list[str]:
    """The texts of the account's own posts, from the first on along the answers."""
    under = {made.get("reply", {}).get("parent", {}).get("uri"): rkey for rkey, made in service.records.items()}
    texts, at = [], under.get(None)
    while at is not None:
        texts.append(service.records[at]["text"])
        at = under.get(service.uri(at))
    return texts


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


@pytest.mark.asyncio
async def test_bluesky_keeps_the_rules_for_words(tmp_path: Path) -> None:
    made = 0

    def fresh() -> Any:
        nonlocal made
        made += 1
        return BlueskyCase(tmp_path / str(made))

    assert await check_words(lambda each: each.make(), fresh) == ()


@pytest.mark.asyncio
async def test_bluesky_keeps_the_rules_for_slides(tmp_path: Path) -> None:
    folders = iter(range(1000))
    assert await check_slides(lambda each: each.make(), lambda: BlueskyCase(tmp_path / str(next(folders)))) == ()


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
    assert card.takes_text and card.takes_threads and card.limit("post_characters") == 300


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


# --- Words


async def said(service: BlueskyStandIn, what: Words) -> tuple[Bluesky, str, list[str]]:
    """The place, the handle and the record keys, first part first, of words that were sent."""
    place = a_place(service)
    standing = await place.send_words(what, "one", KeptNotes())
    assert standing.state == "live" and standing.handle is not None
    return place, standing.handle, list(service.records)


def sent_keys(service: BlueskyStandIn) -> list[str]:
    """The record key of every call that makes a post, also of those that failed."""
    return [json.loads(asked.body)["rkey"] for asked in service.asked if asked.path.endswith("createRecord")]


@pytest.mark.asyncio
async def test_a_thread_on_the_wire(service: BlueskyStandIn) -> None:
    parts = ("Über bees.", "See https://example.org/a. #bees", "Ask @nasa.gov.")
    what = words(*parts, language="de_AT", made_with_ai=True)
    place, handle, (first, second, third) = await said(service, what)
    top, middle, last = service.records.values()
    assert top["text"] == "Über bees.\n\nMade with AI." and "reply" not in top and "facets" not in top
    assert middle["reply"] == {"root": service.ref(service.uri(first)), "parent": service.ref(service.uri(first))}
    assert last["reply"] == {"root": service.ref(service.uri(first)), "parent": service.ref(service.uri(second))}
    assert [facet["features"][0].get("uri") or facet["features"][0]["tag"] for facet in middle["facets"]] == [
        "https://example.org/a", "bees",
    ]
    assert "facets" not in last, "a name with @ tells nobody"
    assert all(made["langs"] == ["de-AT"] and "embed" not in made for made in service.records.values())
    assert tuple(made["text"] for made in service.records.values()) == place.shown_words(what).parts
    assert handle == f"{service.did}/{first}/{second}/{third}"
    standing = await place.look_words(what, "one", KeptNotes(), handle, SINCE)
    assert standing.address == f"https://bsky.app/profile/{service.did}/post/{first}"


@pytest.mark.asyncio
async def test_the_longest_thread_has_a_handle(service: BlueskyStandIn) -> None:
    place, handle, keys = await said(service, words(*(f"Part {number}" for number in range(25))))
    assert len(set(keys)) == 25 and len(handle) <= 2_000
    assert (await place.remove(handle)).state == "removed" and not service.records


@pytest.mark.asyncio
async def test_each_part_has_both_limits(service: BlueskyStandIn) -> None:
    place = a_place(service)
    long = words("Short.", "👍🏽" * 300, "x" * 301)
    assert place.shown_words(long).lengths == (6, 300, 301)
    (problem,) = rules.problems(place.card, long, sent_last_day=0, shown=place.shown_words(long))
    assert "Part 3" in problem
    assert await place.words_problems(long) == ()
    (problem,) = await place.words_problems(words("Short.", "👨‍👩‍👧‍👦" * 130))
    assert "Part 2" in problem and "3,250 bytes" in problem
    (problem,) = await place.words_problems(words("👨‍👩‍👧‍👦" * 130))
    assert problem.startswith("The post ")
    labelled = words("x" * 290, made_with_ai=True)
    assert rules.problems(place.card, labelled, sent_last_day=0, shown=place.shown_words(labelled))


@pytest.mark.asyncio
async def test_words_are_public_or_not_there(service: BlueskyStandIn) -> None:
    standing = await a_place(service).send_words(words(who_can_see="only_me"), "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never") and service.asked == []


@pytest.mark.asyncio
async def test_a_part_whose_answer_was_lost_is_found_by_its_key(service: BlueskyStandIn) -> None:
    notes = KeptNotes()
    service.meets[2] = "lost"
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send_words(words(), "one", notes)
    assert broken.value.may_have_sent
    standing = await a_place(service).look_words(words(), "one", notes, None, SINCE)
    assert standing.state == "unknown" and "first 2 posts of this thread of 3" in (standing.reason or "")
    assert (await a_place(service).send_words(words(), "one", notes)).state == "live"
    assert len(sent_keys(service)) == 3 and thread(service) == list(words().parts)


@pytest.mark.asyncio
async def test_a_try_that_did_not_arrive_uses_its_key_again(service: BlueskyStandIn) -> None:
    notes = KeptNotes()
    service.upset("POST", "createRecord")
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send_words(words("Bees dance."), "one", notes)
    assert broken.value.may_have_sent
    service.now += timedelta(minutes=5)
    assert (await a_place(service).send_words(words("Bees dance."), "one", notes)).state == "live"
    first, second = sent_keys(service)
    assert first == second


@pytest.mark.asyncio
async def test_a_no_after_a_lost_answer_takes_back_that_part_too(service: BlueskyStandIn) -> None:
    notes = KeptNotes()
    service.meets[2] = "lost"
    with pytest.raises(PlaceBroken):
        await a_place(service).send_words(words(), "one", notes)
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow) as no:
        await a_place(service).send_words(words(), "one", notes)
    assert not no.value.may_have_sent and not service.records


@pytest.mark.asyncio
async def test_the_key_of_a_part_that_was_taken_back_is_not_used_again(service: BlueskyStandIn) -> None:
    notes = KeptNotes()
    service.meets[3] = "refused"
    standing = await a_place(service).send_words(words(), "one", notes)
    assert standing.state == "refused" and not service.records
    assert (await a_place(service).send_words(words(), "one", notes)).state == "live"
    keys = sent_keys(service)
    assert len(keys) == len(set(keys)) == 6


@pytest.mark.asyncio
async def test_a_thread_that_was_half_taken_back_is_taken_back_whole_and_sent_with_new_keys(service: BlueskyStandIn) -> None:
    notes = KeptNotes()
    notes.die_after = "part 1"
    with pytest.raises(CutOff):
        await a_place(service).send_words(words(), "one", notes)
    (first,) = service.stays = set(service.records)
    service.now += timedelta(minutes=5)
    service.meets[3] = "refused"
    assert (await a_place(service).send_words(words(), "one", notes)).state == "unknown"
    assert list(service.records) == [first]
    assert (await a_place(service).send_words(words(), "one", notes)).state == "unknown"  # it still cannot be deleted
    service.stays = set()
    assert (await a_place(service).send_words(words(), "one", notes)).state == "live"
    assert thread(service) == list(words().parts) and first not in service.records
    keys = sent_keys(service)
    assert len(keys) == len(set(keys)) == 6


@pytest.mark.asyncio
async def test_a_take_back_whose_answer_was_lost_does_not_go_on_under_a_part_that_is_gone(
    service: BlueskyStandIn,
) -> None:
    notes = KeptNotes()
    service.meets[3] = "refused"
    service.upset("POST", "deleteRecord", handled=True)
    standing = await a_place(service).send_words(words(), "one", notes)
    assert standing.state == "unknown" and thread(service) == ["Bees dance."]
    standing = await a_place(service).send_words(words(), "one", notes)
    assert standing.state == "unknown" and "the first post of this thread of 3" in (standing.reason or "")
    assert thread(service) == ["Bees dance."]


@pytest.mark.asyncio
async def test_words_that_are_all_gone_are_sent_with_new_keys(service: BlueskyStandIn) -> None:
    """Such as after the only part was taken back and the answer to that was lost."""
    notes = KeptNotes(die_after="part 1")
    with pytest.raises(CutOff):
        await a_place(service).send_words(words(), "one", notes)
    (old,) = service.records
    service.records.clear()
    assert (await a_place(service).look_words(words(), "one", notes, None, SINCE)).state == "not_there"
    service.now += timedelta(minutes=5)
    assert (await a_place(service).send_words(words(), "one", notes)).state == "live"
    assert thread(service) == list(words().parts) and old not in service.records


@pytest.mark.asyncio
async def test_a_thread_with_a_hole_says_so(service: BlueskyStandIn) -> None:
    place, handle, (first, second, _) = await said(service, words())
    del service.records[first]
    standing = await place.look_words(words(), "one", KeptNotes(), handle, SINCE)
    assert (standing.state, standing.handle) == ("live", handle)
    assert standing.reason == "Only 2 of the 3 posts of this thread are on Bluesky."
    assert standing.address == f"https://bsky.app/profile/{service.did}/post/{second}"
    assert (await place.remove(handle)).state == "removed" and not service.records


@pytest.mark.asyncio
async def test_the_rest_of_a_thread_is_found_from_its_first_post(service: BlueskyStandIn) -> None:
    place, handle, (first, second, _) = await said(service, words())
    service.add_comment(first, "They tell the way.")  # somebody else says the same
    under_first = {"root": service.ref(service.uri(first)), "parent": service.ref(service.uri(first))}
    service.records[service.add_post("And wasps?")]["reply"] = under_first  # our own words, but no part

    async def found() -> Standing:
        return await place.look_words(words(), "one", KeptNotes(), f"skyfacts.bsky.social/{first}", SINCE)

    assert (await found()).handle == handle
    service.records[service.add_post("They tell the way.")]["reply"] = under_first
    only = await found()
    assert only.handle == f"{service.did}/{first}", "two could be the second part, so none is taken for it"
    assert only.reason == "Only 1 of the 3 posts of this thread is on Bluesky."


@pytest.mark.asyncio
async def test_numbers_of_a_thread_do_not_count_its_own_part_as_a_comment(service: BlueskyStandIn) -> None:
    place, handle, _ = await said(service, words())
    service.counts = {"likeCount": 3, "replyCount": 2, "repostCount": 1}
    numbers = await place.numbers(handle)
    assert (numbers.likes, numbers.comments, numbers.shares) == (3, 1, 1)
    service.counts["replyCount"] = 0
    assert (await place.numbers(handle)).comments == 0


@pytest.mark.asyncio
async def test_comments_under_every_part_of_a_thread(service: BlueskyStandIn) -> None:
    place, handle, (first, second, third) = await said(service, words())
    top = service.add_comment(first, "one")
    under_last = service.add_comment(first, "two", to=service.uri(third))
    below = service.add_comment(first, "three", to=under_last)
    told = await place.comments(handle)
    assert [(each.comment_id, each.answers) for each in told] == [(top, None), (under_last, None), (below, under_last)]
    answered = await place.reply(handle, under_last, "Because.")
    assert service.records[answered.rpartition("/")[2]]["reply"] == {
        "root": service.ref(service.uri(first)), "parent": service.ref(under_last),
    }
    # Without the second part, Bluesky no longer shows the third under the first.
    del service.records[second]
    assert {each.comment_id for each in await place.comments(handle)} == {top, under_last, below, answered}


@pytest.mark.asyncio
async def test_a_part_that_bluesky_does_not_show_yet_is_no_shorter_list(service: BlueskyStandIn) -> None:
    place, handle, (first, second, _) = await said(service, words())
    alone = {"thread": {"post": {"uri": service.uri(first)}, "replies": []}}
    service.upset("GET", "getPostThread", answer(alone))
    service.upset("GET", "getPostThread", bluesky_error(400, "NotFound"))
    with pytest.raises(PlaceBroken):
        await place.comments(handle)


@pytest.mark.asyncio
async def test_words_of_another_account_are_not_called_gone(service: BlueskyStandIn) -> None:
    notes = KeptNotes(die_after="part 1")
    with pytest.raises(CutOff):
        await a_place(service).send_words(words(), "one", notes)
    service.did = "did:plc:" + "b" * 24
    assert (await a_place(service).look_words(words(), "one", notes, None, SINCE)).state == "unknown"
    made = service.creates
    assert (await a_place(service).send_words(words(), "one", notes)).state == "unknown" and service.creates == made


# --- Slides


@pytest.mark.asyncio
async def test_slides_are_one_post_with_the_words_of_each_picture(service: BlueskyStandIn, tmp_path: Path) -> None:
    place, notes = a_place(service), KeptNotes()
    slides = make_slides(tmp_path, "Cover", "Bees dance.\nHive Notes", "Sources", text="Bees dance.\n\nSource: https://hives.example/a", language="de_DE")
    card = place.card
    assert card.takes_slides and (card.limit("slides"), card.limit("slides_characters"), card.limit("slide_bytes")) == (4, 300, 2_000_000)
    standing = await place.send_slides(slides, "key", notes)
    assert standing.state == "live"
    made = record(service)
    assert made["text"] == "Bees dance.\n\nSource: https://hives.example/a\n\nMade with AI." and made["langs"] == ["de-DE"]
    assert made["facets"][0]["features"][0]["uri"] == "https://hives.example/a"
    images = made["embed"]["images"]
    assert [image["alt"] for image in images] == ["Cover", "Bees dance.\nHive Notes", "Sources"]
    assert [service.blobs[image["image"]["ref"]["$link"]] for image in images] == [one.file.read_bytes() for one in slides.slides]
    assert images[0]["aspectRatio"] == {"width": 1080, "height": 1350}


@pytest.mark.asyncio
async def test_pictures_that_were_uploaded_are_not_uploaded_again(service: BlueskyStandIn, tmp_path: Path) -> None:
    place, notes, slides = a_place(service), KeptNotes(), make_slides(tmp_path)
    service.upset("POST", "createRecord", bluesky_error(503, "Busy"))
    with pytest.raises(PlaceBroken):
        await place.send_slides(slides, "key", notes)
    assert (await place.send_slides(slides, "key", notes)).state == "live"
    assert len(service.records) == 1 and sum(each.path.endswith("uploadBlob") for each in service.asked) == 3


@pytest.mark.asyncio
async def test_slides_for_few_are_never_sent_and_a_picture_that_is_gone_is_told(service: BlueskyStandIn, tmp_path: Path) -> None:
    place = a_place(service)
    refused = await place.send_slides(make_slides(tmp_path, who_can_see="only_me"), "key", KeptNotes())
    assert (refused.state, refused.again) == ("refused", "never")
    slides = make_slides(tmp_path)
    slides.slides[0].file.write_bytes(b"no picture")
    assert await place.slides_problems(slides) == ("The picture of slide 1 is not a JPEG file.",)
    slides.slides[0].file.unlink()
    with pytest.raises(PlaceBroken, match="picture file could not be read"):
        await place.send_slides(slides, "other", KeptNotes())
    assert service.records == {}
