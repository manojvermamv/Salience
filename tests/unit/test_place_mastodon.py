from __future__ import annotations

import hashlib
import logging
import random
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post, Standing
from salience.posting.places import BUILT_IN
from salience.posting.places.mastodon import Mastodon
from salience.posting.places.mastodon_text import characters, may_name_someone
from tests.support.place_services import (
    JPEG,
    CutOff,
    KeptNotes,
    MastodonStandIn,
    Reply,
    a_post,
    mastodon_error,
)
from tests.support.talk_contract import check_talk
from tests.unit.test_built_in_places import MastodonCase

SINCE = datetime.now(UTC) - timedelta(hours=1)


@pytest.fixture
def service() -> Iterator[MastodonStandIn]:
    with MastodonStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def place(service: MastodonStandIn) -> Mastodon:
    return a_place(service)


def a_place(service: MastodonStandIn, **changes: str) -> Mastodon:
    settings = {**service.settings, **changes}
    return Mastodon(settings, test_url=service.url, pause_seconds=0.01, clock=lambda: service.now)


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path)


def writes(service: MastodonStandIn) -> list[str]:
    return [f"{asked.method} {asked.path}" for asked in service.asked if asked.method != "GET"]


async def sent(place: Mastodon, post: Post, notes: KeptNotes | None = None) -> str:
    standing = await place.send(post, "one", notes or KeptNotes())
    assert standing.state == "live" and standing.handle is not None
    return standing.handle


# --- What it is, and whether it can be used


def test_its_card() -> None:
    card = BUILT_IN["mastodon"](MastodonStandIn.settings).card
    assert card.hosts == ("sky.example",)
    assert card.secrets == ("MASTODON_SERVER", "MASTODON_TOKEN")
    assert card.same_key_seconds == 50 * 60
    assert (card.outside, card.price_micros, card.judged_by, card.has_ai_label) == (True, 0, "likes", False)
    limit, replies, words, *_ = card.limits
    assert (card.takes_replies, replies.name, replies.value) == (True, "reply_characters", 500)
    # There is no way there to show a post only to people who have its link.
    assert (limit.name, limit.value) == ("who_can_see", ("only_me", "everyone"))
    assert (limit.source_url, limit.checked_on) == ("https://docs.joinmastodon.org/user/posting/", date(2026, 12, 23))
    assert BUILT_IN["mastodon"]({}).card.hosts == ()
    assert (card.takes_text, card.takes_threads, words.name) == (True, True, "post_characters")
    assert (words.value, words.checked_on) == (10_000, date(2026, 12, 25))
    assert words.source_url == "https://docs.joinmastodon.org/methods/instance/#v2"


@pytest.mark.asyncio
async def test_check_names_the_account_and_changes_nothing(service: MastodonStandIn, place: Mastodon) -> None:
    assert (await place.check()).account == "@skyfacts@sky.example"
    assert writes(service) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["MASTODON_SERVER", "MASTODON_TOKEN"])
async def test_check_says_what_has_to_be_set_up(service: MastodonStandIn, name: str) -> None:
    usable = await a_place(service, **{name: ""}).check()
    assert (usable.problem, usable.cause) == ("Mastodon is not connected yet.", "needs_setup")
    assert service.asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "server",
    ["http://sky.example", "https://sky.example/path", "https://sky.example:8443", "https://me@sky.example", "sky",
     "https://", "https://sky.example?x", "not an address"],
)
async def test_a_server_address_that_cannot_be_right_needs_setup(service: MastodonStandIn, server: str) -> None:
    usable = await a_place(service, MASTODON_SERVER=server).check()
    assert usable.cause == "needs_setup"
    assert usable.problem == "The address of the Mastodon server has to look like https://example.social."
    assert service.asked == []


def test_a_server_can_be_named_in_two_ways(service: MastodonStandIn) -> None:
    for server in ("https://Sky.Example/", "sky.example"):
        assert a_place(service, MASTODON_SERVER=server).card.hosts == ("sky.example",)


@pytest.mark.asyncio
async def test_a_refused_token_needs_setup(service: MastodonStandIn, place: Mastodon) -> None:
    refused = await a_place(service, MASTODON_TOKEN="wrong-hush").check()
    assert refused.cause == "needs_setup"
    assert refused.problem == "The Mastodon server no longer accepts the connection to this account. Connect it again."
    service.upset("GET", "/verify_credentials", mastodon_error(403, "Your login is currently disabled"))
    disabled = await place.check()
    assert disabled.cause == "needs_setup"
    assert disabled.problem == "The Mastodon server does not let the connected account do this."


@pytest.mark.asyncio
async def test_a_missing_right_needs_setup(service: MastodonStandIn, place: Mastodon) -> None:
    for scopes in (["read", "write"], ["read:statuses", "read:accounts", "write:media", "write:statuses"]):
        service.scopes = scopes
        assert (await place.check()).problem is None
    for scopes in (["read"], ["read", "write:statuses"], ["write"]):
        service.scopes = scopes
        usable = await place.check()
        assert usable.cause == "needs_setup"
        assert usable.problem == (
            "The connection to Mastodon lacks a right it needs: to read posts, to upload media and to write posts."
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [Reply(403), Reply(404), Reply(200, b'{"name": "An app"}')])
async def test_an_older_server_need_not_say_the_rights(
    service: MastodonStandIn, place: Mastodon, reply: Reply
) -> None:
    service.upset("GET", "/api/v1/apps/verify_credentials", reply)
    assert (await place.check()).account == "@skyfacts@sky.example"


@pytest.mark.asyncio
async def test_an_outage_is_passing(service: MastodonStandIn, place: Mastodon) -> None:
    service.upset("GET", "/verify_credentials", Reply(503))
    assert (await place.check()).cause == "passing"
    until = (datetime.now(UTC) + timedelta(seconds=100)).isoformat()
    service.upset("GET", "/verify_credentials", Reply(429, headers={"X-RateLimit-Reset": until}))
    busy = await place.check()
    assert busy.cause == "passing" and busy.wait_seconds == pytest.approx(100, abs=5)
    service.upset("GET", "/verify_credentials")
    assert (await place.check()).cause == "passing"
    service.upset("GET", "/verify_credentials", Reply(200, b"<html>not what was asked for"))
    assert (await place.check()).cause == "passing"


# --- How it reads there


def test_all_words_become_one_text(place: Mastodon, post: Post) -> None:
    shown = place.shown(post)
    assert (shown.title, shown.title_length) == (None, 0)
    assert shown.text == (
        "Why the sky is blue\n\nShort light waves scatter more than long ones.\n\n#science #BlueSky\n\n"
        "Made with AI.\n\nFootage: NASA, public domain."
    )
    assert shown.text_length == len(shown.text)
    plain = place.shown(post.model_copy(update={"made_with_ai": False}))
    assert "Made with AI" not in plain.text and plain.text_length == shown.text_length - len("Made with AI.\n\n")
    bare = post.model_copy(update={"text": "", "tags": (), "credits": "", "made_with_ai": False})
    assert place.shown(bare).text == "Why the sky is blue"


@pytest.mark.parametrize(
    ("tags", "text"),
    [
        (("deep sea", "O'Brien", "C++"), "#DeepSea #OBrien #C"),
        (("2026", "area 51", "!!!"), "#Area51"),  # a number alone is no hashtag
        (("हिंदी", "naïve", "空 気"), "#हिंदी #naïve #空気"),
        (("#ready_made",), "#ready_made"),
    ],
)
def test_a_tag_becomes_one_the_server_understands(place: Mastodon, post: Post, tags: tuple[str, ...], text: str) -> None:
    shown = place.shown(post.model_copy(update={"title": "T", "tags": tags, "text": "", "credits": "", "made_with_ai": False}))
    assert shown.text == f"T\n\n{text}"


# What Ruby's `each_grapheme_cluster`, with which the server counts, gives for the same text.
@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("🌍" * 100, 100),
        ("👩‍👩‍👧‍👦 family", 8),
        ("👍🏽👍🏿", 2),
        ("🇮🇳🇩🇪🇫🇷", 3),
        ("🇮🇳🇩", 2),
        ("🏴\U000e0067\U000e0062\U000e0065\U000e006e\U000e0067\U000e007f x", 3),
        ("e\u0301a\u0308", 2),
        ("हिंदी में", 4),
        ("ภาษาไทยน้ำ", 8),
        ("한국어", 3),
        ("\u1112\u1161\u11ab", 1),
        ("a\r\nb\n\nc", 6),
        ("🙂\u200d↔\ufe0f", 1),
        ("❤\ufe0f\u200d🔥", 1),
        ("1\ufe0f\u20e32\ufe0f\u20e3", 2),
        ("\n\u0301", 2),
        ("\u1019\u103c\u1014\u103a\u1019\u102c", 4),
        ("a\u200bb", 3),
        ("♀\u200da", 2),
        ("தமிழ்", 3),
        ("🧑🏽\u200d🚀🚀", 2),
        ("", 0),
    ],
)
def test_characters_are_counted_as_the_server_counts_them(text: str, count: int) -> None:
    assert characters(text) == count


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("https://example.org/" + "a" * 200, 23),
        ("http://a.org", 23),  # shorter ones count as much
        ("See https://example.org/moon_(satellite), and (https://example.org/x).", 4 + 23 + 7 + 23 + 2),
        ("https://example.org/?q=moon&page=2#top", 23),
        ("https://localhost and http://", 29),  # no links there, so every sign counts
        ("@friend@far.away.example hello", 7 + 6),
        ("write to me@example.org", 23),  # an email address is no mention
        # Texts without spaces: the link ends with the name of the server, and the rest counts.
        ("出典：https://example.com。" + "あ" * 600, 3 + 23 + 1 + 600),
        ("詳しくはhttps://example.com/" + "a" * 100 + "、または本で", 4 + 23),  # a path goes on
        ("見て@friend@far.example", 2 + 19),  # after a letter it names nobody, so all of it counts
    ],
)
def test_links_and_mentions_count_as_the_server_says(text: str, count: int) -> None:
    assert characters(text) == count


def test_when_in_doubt_more_is_counted_than_by_the_servers_own_rule() -> None:
    parts = [
        "https://example.com", "https://example.com/watch?v=1", "http://example.org/a_(b)", "https://例え.jp/x", "。", "、",
        "「", "」", "(", ")", "[", "]", " ", "\n", "あいう", "word", ".", ",", ":", "/", "?", "#", "@", "=", "&", "@bob",
        "@bob@example.org", "é", "https://", "www.example.net/" + "p" * 30, "-", "_", "'", "*", "1", "HTTPS://EXAMPLE.COM/" + "Q" * 30,
    ]
    dice = random.Random(20261223)
    for _ in range(20_000):
        text = "".join(dice.choices(parts, k=dice.randint(1, 7)))
        assert characters(text) >= MastodonStandIn.length(text), text
        assert may_name_someone(text) or not MastodonStandIn.names(text), text


@pytest.mark.asyncio
async def test_the_servers_own_limits_are_asked_for(service: MastodonStandIn, place: Mastodon, post: Post) -> None:
    assert await place.problems(post) == ()
    long = post.model_copy(update={"text": "a" * 600})
    length = place.shown(long).text_length
    assert await place.problems(long) == (
        f"The whole text is {length} characters long as this Mastodon server counts it; it allows 500.",
    )
    service.limits["statuses"]["max_characters"] = 5_000
    assert await place.problems(long) == ()
    links = post.model_copy(update={"text": "https://example.org/" + "a" * 4_000 + " " + "b" * 4_850})
    assert await place.problems(links) == ()
    service.limits["statuses"]["characters_reserved_per_url"] = 100
    assert len(await place.problems(links)) == 1
    service.limits["media_attachments"].update(video_size_limit=4_000, supported_mime_types=["image/jpeg"])
    assert await place.problems(post) == (
        "The video file has 5,000 bytes; this Mastodon server allows 4,000.",
        "This Mastodon server does not take MP4 videos.",
    )
    assert writes(service) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "credits",
    [
        "Filmed by @maria@far.example.",
        "出典：https://example.com。@maria@far.example",
        "https://example.com/?u=x,@bob@far.example",
        "Thanks,@maria",
    ],
)
async def test_a_post_for_the_owner_alone_must_not_name_anyone(
    service: MastodonStandIn, place: Mastodon, post: Post, credits: str
) -> None:
    named = post.model_copy(update={"credits": credits, "who_can_see": "only_me"})
    said = ("The text may name someone with @, and Mastodon could send it to them.",)
    assert await place.problems(named) == said
    assert await place.problems(named.model_copy(update={"who_can_see": "with_link"})) == said
    assert await place.problems(named.model_copy(update={"who_can_see": "everyone"})) == ()
    # And that is what would happen: the server sends it to whoever is named.
    await place.send(named, "one", KeptNotes())
    (status,) = service.posts
    assert service.sent_to(status)


@pytest.mark.asyncio
@pytest.mark.parametrize("credits", ["＠maria", "@ñandú", "x.@maria", "(@maria)"])
async def test_an_at_sign_that_could_name_someone_stops_a_private_post(
    place: Mastodon, post: Post, credits: str
) -> None:
    doubtful = post.model_copy(update={"credits": credits, "who_can_see": "only_me"})
    assert len(await place.problems(doubtful)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "credits",
    [
        "Footage: https://www.youtube.com/@NASA",
        "Music: https://www.tiktok.com/@maker/video/1",
        "https://example.com/?by=@maker",
        "Contact: press@nasa.gov",
        "監督@maria",
        "हिंदी@maria",
        "Seen @ night, 5 @ 2.",
    ],
)
async def test_an_at_sign_that_names_nobody_is_no_problem(
    service: MastodonStandIn, place: Mastodon, post: Post, credits: str
) -> None:
    plain = post.model_copy(update={"credits": credits, "who_can_see": "only_me"})
    assert await place.problems(plain) == ()
    await place.send(plain, "one", KeptNotes())
    (status,) = service.posts
    assert service.sent_to(status) == []


@pytest.mark.asyncio
async def test_a_picture_the_server_could_not_use_is_a_problem(place: Mastodon, post: Post) -> None:
    assert post.picture is not None
    post.picture.write_bytes(b"GIF89a")
    assert await place.problems(post) == ("The picture is not a JPEG or PNG file.",)


@pytest.mark.asyncio
async def test_a_server_that_shows_nothing_without_signing_in(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    service.closed = True
    assert await place.problems(post) == ()


@pytest.mark.asyncio
async def test_a_server_that_does_not_say_its_limits(service: MastodonStandIn, place: Mastodon, post: Post) -> None:
    service.upset("GET", "/api/v2/instance", mastodon_error(404, "Not found"))
    with pytest.raises(PlaceBroken, match="The Mastodon server did not give a usable answer."):
        await place.problems(post)


# --- Sending


@pytest.mark.asyncio
async def test_a_post_arrives_whole(service: MastodonStandIn, place: Mastodon, post: Post) -> None:
    service.looks_until_ready = 3
    standing = await place.send(post, "one", KeptNotes())
    (status,) = service.posts.values()
    assert standing == Standing(
        state="live",
        handle=f"sky.example/@skyfacts/{status['id']}",
        address=f"https://sky.example/@skyfacts/{status['id']}",
        who_can_see="everyone",
    )
    (media,) = service.media.values()
    assert media["content"] == post.video.read_bytes()
    assert (media["thumbnail"], media["description"]) == (JPEG, post.title)
    (asked,) = [each for each in service.asked if (each.method, each.path) == ("POST", "/api/v1/statuses")]
    assert parse_qs(asked.body.decode()) == {
        "status": [place.shown(post).text],
        "media_ids[]": [media["id"]],
        "visibility": ["public"],
        "language": ["en"],
    }
    assert asked.headers["idempotency-key"] == hashlib.sha256(b"one").hexdigest()


@pytest.mark.asyncio
async def test_who_can_see_is_always_said(service: MastodonStandIn, place: Mastodon, post: Post) -> None:
    mine = post.model_copy(update={"who_can_see": "only_me", "language": "en-GB", "picture": None})
    standing = await place.send(mine, "one", KeptNotes())
    assert standing.who_can_see == "only_me"
    (status,) = service.posts.values()
    assert status["visibility"] == "direct"
    linked = await place.send(post.model_copy(update={"who_can_see": "with_link"}), "two", KeptNotes())
    assert (linked.state, linked.again) == ("refused", "never")
    assert linked.reason == "Mastodon has no posts that only people with the link can see."
    assert len(service.posts) == 1


@pytest.mark.asyncio
async def test_the_same_key_gives_the_same_post(service: MastodonStandIn, place: Mastodon, post: Post) -> None:
    notes = KeptNotes()
    handle = await sent(place, post, notes)
    assert await sent(place, post, notes) == handle
    del notes.kept["post"]  # as if the answer had been lost
    assert await sent(a_place(service), post, notes) == handle
    assert len(service.posts) == len(service.media) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("note", ["media", "sent", "post"])
@pytest.mark.parametrize("minutes", [0, 40, 70, 3 * 24 * 60])
async def test_a_send_cut_off_at_any_note_never_makes_two(
    service: MastodonStandIn, place: Mastodon, post: Post, note: str, minutes: int
) -> None:
    notes = KeptNotes(die_after=note)
    with pytest.raises(CutOff):
        await place.send(post, "one", notes)
    service.pass_time(minutes * 60)
    there = note == "post"
    looked = await a_place(service).look(post, "one", notes, None, SINCE)
    # After days the server has cleared away a video that no post used, and nobody can tell any more.
    lost = note == "sent" and minutes > 24 * 60
    assert looked.state == ("live" if there else "unknown" if lost else "not_there")
    again = await a_place(service).send(post, "one", notes)
    assert again.state == ("unknown" if lost else "live")
    assert len(service.posts) == (0 if lost else 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("minutes", [0, 40, 70, 3 * 24 * 60])
@pytest.mark.parametrize("reply", [None, Reply(502)])
async def test_a_lost_answer_is_found_by_the_video_it_carries(
    service: MastodonStandIn, place: Mastodon, post: Post, minutes: int, reply: Reply | None
) -> None:
    notes = KeptNotes()
    service.upset("POST", "/api/v1/statuses", reply, handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", notes)
    assert broken.value.may_have_sent
    service.pass_time(minutes * 60)
    before = writes(service)
    looked = await place.look(post, "one", notes, None, SINCE)
    (status,) = service.posts
    assert (looked.state, looked.handle) == ("live", f"sky.example/@skyfacts/{status}")
    assert writes(service) == before
    assert await sent(place, post, KeptNotesFrom(notes)) == looked.handle
    assert len(service.posts) == 1


class KeptNotesFrom(KeptNotes):
    """The notes as they were before `look` found the post."""

    def __init__(self, notes: KeptNotes) -> None:
        super().__init__()
        self.kept = {name: value for name, value in notes.kept.items() if name != "post"}


@pytest.mark.asyncio
async def test_a_post_that_only_looks_alike_is_shown_but_never_taken(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    now, service.now = service.now, SINCE - timedelta(days=1)
    service.add_post(post.title)  # older than the first send, so it cannot be this one
    service.now = now
    service.add_post("Something else")
    service.add_post(post.title, username="somebody")
    assert (await place.look(post, "one", KeptNotes(), None, SINCE)).state == "not_there"
    alike = service.add_post(f"{post.title}</p><p>and more")
    standing = await place.look(post, "one", KeptNotes(), None, SINCE)
    assert (standing.state, standing.handle) == ("unknown", None)
    assert standing.could_be == (f"https://sky.example/@skyfacts/{alike}",)
    assert writes(service) == []


@pytest.mark.asyncio
async def test_when_the_video_is_gone_and_no_post_has_it_nobody_can_tell(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    notes = KeptNotes()
    service.upset("POST", "/api/v1/statuses", handled=True)
    with pytest.raises(PlaceBroken):
        await place.send(post, "one", notes)
    service.posts.clear()  # it was there, and was taken down by hand
    alike = service.add_post(post.title)
    for minutes in (0, 70):
        service.pass_time(minutes * 60)
        standing = await place.look(post, "one", notes, None, SINCE)
        assert (standing.state, len(standing.could_be)) == ("unknown", 1)
    again = await place.send(post, "one", notes)
    assert again.state == "unknown" and list(service.posts) == [alike]


@pytest.mark.asyncio
async def test_a_video_that_takes_long_is_waited_for_and_then_left_for_later(
    service: MastodonStandIn, post: Post
) -> None:
    service.looks_until_ready = 6
    hasty = Mastodon(service.settings, test_url=service.url, pause_seconds=0.01, patience_seconds=0.03)
    notes = KeptNotes()
    with pytest.raises(PlaceBroken, match="The Mastodon server is still working on the video.") as broken:
        await hasty.send(post, "one", notes)
    assert not broken.value.may_have_sent
    assert (await hasty.look(post, "one", notes, None, SINCE)).state == "not_there"
    await sent(a_place(service), post, notes)
    assert len(service.media) == 1  # the video went there once


@pytest.mark.asyncio
async def test_a_video_the_server_forgot_is_sent_again(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    notes = KeptNotes(die_after="media")
    with pytest.raises(CutOff):
        await place.send(post, "one", notes)
    service.media.clear()
    await sent(place, post, notes)
    assert len(service.posts) == 1


@pytest.mark.asyncio
async def test_what_the_server_refuses_is_never_sent_again(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    service.unreadable_video = True
    unreadable = await place.send(post, "one", KeptNotes())
    assert (unreadable.state, unreadable.again) == ("refused", "never")
    assert unreadable.reason == "The Mastodon server could not read the video file."
    service.unreadable_video = False
    service.upset("POST", "/api/v2/media", mastodon_error(422, "Validation failed"))
    assert (await place.send(post, "two", KeptNotes())).reason == "The Mastodon server did not accept the video file."
    notes = KeptNotes()
    refused = await place.send(post.model_copy(update={"text": "a" * 600}), "three", notes)
    assert (refused.state, refused.again) == ("refused", "never")
    assert refused.reason == "The Mastodon server did not accept the post."
    # It said no before it made anything, so later looks do not have to wonder.
    assert (await place.look(post, "three", notes, None, SINCE)).state == "not_there"
    assert service.posts == {}


@pytest.mark.asyncio
async def test_a_key_the_server_forgot_early_does_not_hide_the_post(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    notes = KeptNotes()
    service.upset("POST", "/api/v1/statuses", handled=True)
    with pytest.raises(PlaceBroken):
        await place.send(post, "one", notes)
    service.forget_keys()  # it promises to keep them "up to" an hour
    (status,) = service.posts
    assert await sent(place, post, notes) == f"sky.example/@skyfacts/{status}"
    assert len(service.posts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply", [Reply(429, headers={"X-RateLimit-Reset": "2030-01-01T00:00:00Z"}), mastodon_error(401, "invalid"), Reply(403)]
)
async def test_a_no_before_the_post_was_read_sent_nothing(
    service: MastodonStandIn, place: Mastodon, post: Post, reply: Reply
) -> None:
    notes = KeptNotes()
    service.upset("POST", "/api/v1/statuses", reply)
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", notes)
    assert not broken.value.may_have_sent
    # But the same answer says nothing about an earlier try whose answer was lost.
    lost = KeptNotes()
    service.upset("POST", "/api/v1/statuses", handled=True)
    with pytest.raises(PlaceBroken):
        await place.send(post, "two", lost)
    service.upset("POST", "/api/v1/statuses", reply)
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "two", lost)
    assert broken.value.may_have_sent


@pytest.mark.asyncio
async def test_a_missing_file_is_said_before_anything_is_sent(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    assert post.picture is not None
    post.picture.unlink()
    with pytest.raises(PlaceBroken, match="The picture file could not be read."):
        await place.send(post, "one", KeptNotes())
    post.video.unlink()
    with pytest.raises(PlaceBroken, match="The video file could not be read."):
        await place.send(post, "one", KeptNotes())
    assert writes(service) == []


# --- Looking, taking down, counting


@pytest.mark.asyncio
async def test_a_post_stands_where_the_server_says(service: MastodonStandIn, place: Mastodon, post: Post) -> None:
    handle = await sent(place, post)
    status = service.posts[handle.rsplit("/", 1)[1]]
    for visibility, who in (("unlisted", "everyone"), ("private", None), ("direct", "only_me"), ("new", None)):
        status["visibility"] = visibility
        standing = await place.look(post, "one", KeptNotes(), handle, SINCE)
        assert (standing.state, standing.who_can_see) == ("live", who)
    service.posts.clear()
    assert (await place.look(post, "one", KeptNotes(), handle, SINCE)).state == "not_there"


@pytest.mark.asyncio
async def test_another_account_or_server_does_not_make_a_post_disappear(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    handle = await sent(place, post.model_copy(update={"who_can_see": "only_me"}))
    said = "The post is on another Mastodon account than the one connected now."
    moved = a_place(service, MASTODON_SERVER="https://other.example")
    service.username = "somebody"
    for other in (place, moved):
        for standing in (await other.look(post, "one", KeptNotes(), handle, SINCE), await other.remove(handle)):
            assert (standing.state, standing.reason) == ("unknown", said)
        assert (await other.numbers(handle)).likes is None
    assert len(service.posts) == 1 and not any("DELETE" in each for each in writes(service))
    # The same number on another server is somebody else's post.
    service.username = "skyfacts"
    foreign = handle.replace("sky.example", "other.example")
    assert (await place.look(post, "one", KeptNotes(), foreign, SINCE)).state == "unknown"
    assert (await place.numbers(foreign)).likes is None


@pytest.mark.asyncio
async def test_the_owner_can_point_at_a_post_by_its_address(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    own = service.add_post("Anything")
    for address in (
        f"https://sky.example/@skyfacts/{own}",
        f"https://Sky.Example/@SkyFacts/{own}/?x#y",
        f"https://sky.example/users/skyfacts/statuses/{own}",
    ):
        handle = place.handle_at(address)
        assert handle is not None, address
        assert (await place.look(post, "one", KeptNotes(), handle, SINCE)).state == "live"
    foreign = place.handle_at(f"https://sky.example/@somebody/{service.add_post('Anything', username='somebody')}")
    assert foreign is not None
    assert (await place.look(post, "one", KeptNotes(), foreign, SINCE)).state == "unknown"


@pytest.mark.parametrize(
    "address",
    ["", "nonsense", "https://sky.example/", "https://sky.example/@skyfacts", "https://other.example/@skyfacts/109001",
     "http://sky.example/@skyfacts/109001", "https://sky.example:8443/@skyfacts/109001",
     "https://sky.example/@friend@other.example/109001",  # another server's post, only shown by this one
     "https://sky.example/@skyfacts/109001/embed/x", "https://sky.example/@skyfacts/words", "https://[/@skyfacts/1"],
)
def test_other_addresses_are_not_posts_of_this_server(place: Mastodon, address: str) -> None:
    assert place.handle_at(address) is None


def test_without_a_server_no_address_is_a_post(service: MastodonStandIn) -> None:
    assert a_place(service, MASTODON_SERVER="").handle_at("https://sky.example/@skyfacts/109001") is None


@pytest.mark.asyncio
async def test_removal_is_said_only_when_it_is_gone(service: MastodonStandIn, place: Mastodon, post: Post) -> None:
    handle = await sent(place, post)
    service.keep_deleted = True
    still = await place.remove(handle)
    assert (still.state, still.reason) == ("live", "The Mastodon server still has the post.")
    service.keep_deleted = False
    assert (await place.remove(handle)).state == "removed"
    assert service.posts == {}
    assert (await place.remove(handle)).state == "removed"  # safe to repeat
    service.upset("DELETE", handle.rsplit("/", 1)[1])
    with pytest.raises(PlaceBroken):
        await place.remove(handle)


@pytest.mark.asyncio
async def test_numbers_are_what_the_server_says_and_nothing_else(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    handle = await sent(place, post)
    status = service.posts[handle.rsplit("/", 1)[1]]
    status.update(favourites_count=12, replies_count=0, reblogs_count=3)
    numbers = await place.numbers(handle)
    assert (numbers.views, numbers.likes, numbers.comments, numbers.shares) == (None, 12, 0, 3)
    assert (numbers.watched_share, numbers.read_at) == (None, service.now)
    del status["favourites_count"]
    assert (await place.numbers(handle)).likes is None
    service.posts.clear()
    assert (await place.numbers(handle)).comments is None


# --- A busy server


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 503])
async def test_how_long_the_server_wants_to_be_left_alone_is_passed_on(
    service: MastodonStandIn, place: Mastodon, post: Post, status: int
) -> None:
    until = (datetime.now(UTC) + timedelta(seconds=200)).isoformat()
    for headers, wait in (({"X-RateLimit-Reset": until}, 200), ({"Retry-After": "30"}, 30), ({}, None)):
        busy, notes = Reply(status, headers=headers), KeptNotes()

        def told(broken: PlaceBroken, wait: float | None = wait) -> bool:
            return broken.wait_seconds == (None if wait is None else pytest.approx(wait, abs=5))

        for path in ("/api/v2/media", "/api/v1/statuses"):
            service.upset("POST", path, busy)
            with pytest.raises(PlaceBroken) as broken:
                await place.send(post, f"{status} {wait}", notes)
            assert told(broken.value)
        service.upset("GET", "/statuses", busy)
        with pytest.raises(PlaceBroken) as broken:
            await place.look(post, f"{status} {wait}", notes, None, SINCE)
        assert told(broken.value)
        standing = await place.send(post, f"{status} {wait}", notes)
        assert standing.handle is not None
        number = standing.handle.rsplit("/", 1)[1]
        for method, call in (("GET", place.numbers), ("DELETE", place.remove)):
            service.upset(method, number, busy)
            with pytest.raises(PlaceBroken) as broken:
                await call(standing.handle)
            assert told(broken.value)


# --- Careful requests


@pytest.mark.asyncio
async def test_no_secret_is_said_written_or_logged(
    service: MastodonStandIn, place: Mastodon, post: Post, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    notes = KeptNotes()
    said = [repr(place)]
    for reply in (mastodon_error(500, "hush"), mastodon_error(401, "hush"), mastodon_error(422, "hush")):
        service.upset("POST", "/api/v1/statuses", reply)
        try:
            said.append(str(await place.send(post, "one", notes)))
        except PlaceBroken as broken:
            said.append(repr(broken) + str(broken.__cause__))
    said.append(str(await place.send(post, "one", notes)))
    assert "hush" not in "".join(said) + str(notes.kept) + caplog.text


@pytest.mark.asyncio
async def test_requests_say_nothing_about_who_runs_this(service: MastodonStandIn, place: Mastodon, post: Post) -> None:
    await place.problems(post)
    await place.send(post, "salience-goal-7", KeptNotes())
    for asked in service.asked:
        assert asked.headers["user-agent"] == "MediaPoster/1.0"
        assert "cookie" not in asked.headers
        assert b"salience" not in (str(asked.headers) + str(asked.query)).lower().encode() + asked.body.lower()


@pytest.mark.asyncio
async def test_told_no_before_the_post_it_makes_none_and_takes_the_video_back(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow) as no:
        await place.send(post, "one", notes)
    assert (no.value.may_have_sent, service.media, notes.asked) == (False, {}, 1)
    assert "POST /api/v1/statuses" not in writes(service)


# --- Comments


class Talk(MastodonCase):
    async def somebody_says(self, handle: str, text: str) -> str:
        return self.service.say(handle.rpartition("/")[2], text)

    async def lose_reply(self) -> None:
        self.service.upset("POST", "/api/v1/statuses", handled=True)

    async def go_down(self) -> None:
        self.service.down = True


@pytest.mark.asyncio
async def test_mastodon_passes_what_every_place_that_talks_must(tmp_path: Path) -> None:
    await check_talk(lambda case: case.make(), lambda: Talk(tmp_path))


def number(handle: str) -> str:
    return handle.rsplit("/", 1)[1]


@pytest.mark.asyncio
async def test_a_reply_names_only_the_person_answered(service: MastodonStandIn, place: Mastodon, post: Post) -> None:
    handle = await sent(place, post)
    asked = service.say(number(handle), "Why?\n\nAnd when?\nTell me.")
    (comment,) = await place.comments(handle)
    assert (comment.text, comment.author, comment.answers) == ("Why?\n\nAnd when?\nTell me.", "@curious", None)
    said = await place.reply(handle, asked, "Because.\n\nSoon.")
    assert service.sent_to(said) == ["@curious"]
    assert service.posts[said]["in_reply_to_id"] == asked
    (_, ours) = await place.comments(handle)
    assert (ours.text, ours.answers, ours.is_ours) == ("Because.\n\nSoon.", asked, True)
    again = await place.reply(handle, said, "Also this.")  # our own comment is answered without a name
    assert service.sent_to(again) == []
    with pytest.raises(PlaceBroken) as broken:
        await place.reply(handle, asked, "Ask @friend")
    assert str(broken.value) == "A reply may not name anybody with @, because Mastodon would tell them."
    assert not broken.value.may_have_sent
    keys = [each.headers["idempotency-key"] for each in service.asked if "idempotency-key" in each.headers]
    assert len(keys) == len(set(keys)) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("original", "answered", "used"),
    [("public", "public", "public"), ("public", "unlisted", "unlisted"), ("unlisted", "public", "unlisted"),
     ("public", "direct", "direct"), ("direct", "public", "direct")],
)
async def test_a_reply_is_never_wider_than_what_it_answers_or_the_post(
    service: MastodonStandIn, place: Mastodon, original: str, answered: str, used: str
) -> None:
    own = service.add_post("A video", visibility=original)
    asked = service.say(own, "@skyfacts why?", visibility=answered)
    said = await place.reply(f"sky.example/@skyfacts/{own}", asked, "So.")
    assert service.posts[said]["visibility"] == used


@pytest.mark.asyncio
async def test_comments_that_cannot_all_be_read_are_not_given(
    service: MastodonStandIn, place: Mastodon, post: Post
) -> None:
    handle = await sent(place, post)
    service.say(number(handle), "Why?")
    for reply in (Reply(200, b'{"descendants": ['), Reply(200, b"{}"), Reply(200, b'{"descendants": [{}]}'),
                  Reply(503), mastodon_error(404, "Record not found")):
        service.upset("GET", "/context", reply)
        with pytest.raises(PlaceBroken):
            await place.comments(handle)
    with pytest.raises(PlaceBroken):
        await place.comments(handle.replace("sky.example", "other.example"))


@pytest.mark.asyncio
async def test_the_newest_200_comments_are_given(service: MastodonStandIn, place: Mastodon, post: Post) -> None:
    handle = await sent(place, post)
    for each in range(205):
        service.say(number(handle), f"number {each}")
    said = await place.comments(handle)
    assert (len(said), said[0].text, said[-1].text) == (200, "number 5", "number 204")


@pytest.mark.asyncio
async def test_a_reply_that_is_not_taken_was_not_sent(service: MastodonStandIn, place: Mastodon, post: Post) -> None:
    handle = await sent(place, post)
    asked = service.say(number(handle), "Why?")
    for comment, text in (("999", "So."), (asked, "  "), (asked, "x" * 501), ("../accounts", "So.")):
        with pytest.raises(PlaceBroken) as broken:
            await place.reply(handle, comment, text)
        assert not broken.value.may_have_sent
    service.upset("POST", "/api/v1/statuses", mastodon_error(422, "Validation failed"))
    with pytest.raises(PlaceBroken) as broken:
        await place.reply(handle, asked, "So.")
    assert not broken.value.may_have_sent
