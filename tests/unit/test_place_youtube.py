from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post, Standing
from salience.posting.places import BUILT_IN
from salience.posting.places.outside import Web
from salience.posting.places.youtube import YouTube
from salience.posting.sender import Sender
from tests.support.place_services import (
    CAPTIONS,
    JPEG,
    CutOff,
    KeptNotes,
    Reply,
    YouTubeStandIn,
    a_post,
    youtube_error,
)
from tests.support.talk_contract import check_talk
from tests.unit.test_built_in_places import YouTubeCase

PART = 262_144
SIZE = 2 * PART + 1_000  # three parts, the last one short
SINCE = datetime.now(UTC) - timedelta(hours=1)


@pytest.fixture
def service() -> Iterator[YouTubeStandIn]:
    with YouTubeStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def place(service: YouTubeStandIn) -> YouTube:
    return YouTube(service.settings, test_url=service.url, part_bytes=PART)


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path, size=SIZE, who_can_see="only_me")


def posting_requests(service: YouTubeStandIn) -> list[str]:
    """What was asked that could add or change something: everything but reading, signing in and asking how far."""
    return [
        f"{asked.method} {asked.path}"
        for asked in service.asked
        if asked.method != "GET" and asked.path != "/token" and not (asked.method == "PUT" and not asked.body)
    ]


async def sent(place: YouTube, post: Post, notes: KeptNotes | None = None) -> str:
    standing = await place.send(post, "one", notes or KeptNotes())
    assert standing.state == "delivered" and standing.handle is not None
    return standing.handle


# --- What it is, and whether it can be used


def test_its_limits_are_dated_facts_from_official_pages() -> None:
    card = BUILT_IN["youtube"]({}).card
    assert {limit.name: limit.value for limit in card.limits} == {
        "title_characters": 100,
        "text_characters": 5_000,
        "max_seconds": 43_200,
        "max_bytes": 256 * 2**30,
        "posts_a_day": 100,
        "who_can_see": ("only_me", "with_link", "everyone"),
        "reply_characters": 10_000,
    }
    for limit in card.limits:
        assert limit.source_url.startswith(("https://developers.google.com/youtube/", "https://support.google.com/youtube/"))
        assert limit.checked_on == date(2026, 12, 25 if limit.name == "reply_characters" else 23)
    assert card.secrets == ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")
    assert (card.outside, card.price_micros, card.judged_by, card.has_ai_label) == (True, 0, "views", True)


@pytest.mark.asyncio
async def test_check_names_the_channel_and_changes_nothing(service: YouTubeStandIn, place: YouTube) -> None:
    usable = await place.check()
    assert (usable.account, usable.problem) == ("@skyfacts", None)
    assert posting_requests(service) == []


@pytest.mark.asyncio
async def test_check_says_what_has_to_be_set_up(service: YouTubeStandIn) -> None:
    for name in service.settings:
        settings = {**service.settings, name: " "}
        usable = await YouTube(settings, test_url=service.url).check()
        assert (usable.account, usable.cause) == (None, "needs_setup")
        assert usable.problem == "YouTube is not connected yet."
    assert service.asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN"])
async def test_a_refused_key_needs_setup(service: YouTubeStandIn, name: str) -> None:
    usable = await YouTube({**service.settings, name: "wrong-hush"}, test_url=service.url).check()
    assert usable.cause == "needs_setup"
    assert usable.problem == "YouTube no longer accepts the connection to this channel. Connect it again."


@pytest.mark.asyncio
async def test_a_right_that_was_not_given_needs_setup(service: YouTubeStandIn, place: YouTube) -> None:
    service.scope = "https://www.googleapis.com/auth/youtube.upload"
    usable = await place.check()
    assert usable.cause == "needs_setup"
    assert usable.problem == "The connection to YouTube lacks the right to manage videos. Connect it again and allow that."


@pytest.mark.asyncio
async def test_an_account_without_a_channel_needs_setup(service: YouTubeStandIn, place: YouTube) -> None:
    service.channel = None
    usable = await place.check()
    assert (usable.problem, usable.cause) == ("The connected Google account has no YouTube channel.", "needs_setup")


@pytest.mark.asyncio
async def test_an_outage_is_passing(service: YouTubeStandIn, place: YouTube) -> None:
    service.upset("POST", "/token", Reply(503))
    assert (await place.check()).cause == "passing"
    service.upset("GET", "/channels", Reply(503, headers={"Retry-After": "120"}))
    busy = await place.check()
    assert (busy.cause, busy.wait_seconds) == ("passing", 120)
    service.upset("GET", "/channels")
    assert (await place.check()).cause == "passing"
    service.upset("GET", "/channels", Reply(200, b"<html>not what was asked for"))
    assert (await place.check()).cause == "passing"
    nobody = await YouTube(service.settings, test_url="http://127.0.0.1:9").check()
    assert (nobody.cause, nobody.problem) == ("passing", "YouTube could not be reached.")


@pytest.mark.asyncio
async def test_a_used_up_day_passes_when_google_starts_a_new_one(service: YouTubeStandIn) -> None:
    def early() -> datetime:
        return datetime(2026, 12, 23, 6, 30, tzinfo=UTC)

    place = YouTube(service.settings, test_url=service.url, clock=early)
    service.upset("GET", "/channels", youtube_error(403, "quotaExceeded"))
    usable = await place.check()
    assert (usable.cause, usable.wait_seconds) == ("passing", 90 * 60)  # midnight Pacific time is 08:00 UTC


# --- How it reads there


def test_the_text_there_ends_with_the_credits(place: YouTube, post: Post) -> None:
    shown = place.shown(post)
    assert shown.title == post.title
    assert shown.text == "Short light waves scatter more than long ones.\n\nFootage: NASA, public domain."
    assert (shown.title_length, shown.text_length) == (len(post.title), len(shown.text))
    assert place.shown(post.model_copy(update={"text": ""})).text == "Footage: NASA, public domain."


def test_signs_outside_the_first_65536_count_twice(place: YouTube, post: Post) -> None:
    # The page does not say how an emoji is counted. This is the stricter way, so nothing is too long by surprise.
    assert place.shown(post.model_copy(update={"title": "🌍" * 100})).title_length == 200
    assert place.shown(post.model_copy(update={"title": "空" * 100})).title_length == 100


@pytest.mark.asyncio
async def test_what_youtube_would_refuse_is_said_before(service: YouTubeStandIn, place: YouTube, post: Post) -> None:
    async def told(**changes: object) -> tuple[str, ...]:
        return await place.problems(post.model_copy(update=changes))

    assert await told() == ()
    assert await told(title="Why x > y") == ("YouTube does not allow the signs < and > in a title.",)
    assert await told(text="<b>") == ("YouTube does not allow the signs < and > in a text or its credits.",)
    assert await told(credits="<b>") == ("YouTube does not allow the signs < and > in a text or its credits.",)
    assert await told(title=" ") == ("YouTube needs a title.",)
    assert await told(tags=tuple(f"tag number {n:02}" for n in range(35))) == (
        "The tags are 559 characters long together; YouTube allows 500.",
    )
    assert await told(tags=tuple(f"tag number {n:02}" for n in range(31))) == ()
    assert posting_requests(service) == []


@pytest.mark.asyncio
async def test_files_youtube_could_not_use_are_problems(place: YouTube, post: Post) -> None:
    assert post.captions is not None and post.picture is not None
    post.captions.write_text("1\n00:00:00,000 --> 00:00:02,000\nSubRip, not WebVTT\n")
    post.picture.write_bytes(b"GIF89a")
    assert await place.problems(post) == (
        "The captions are not a WebVTT file.", "The picture is not a JPEG or PNG file."
    )


@pytest.mark.asyncio
async def test_a_long_video_needs_a_channel_that_may_send_one(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    long = post.model_copy(update={"seconds": 901.0})
    assert await place.problems(long) == ()
    service.long_uploads = "eligible"
    assert await place.problems(long) == (
        "This channel cannot upload videos longer than 15 minutes until its owner confirms a phone number with YouTube.",
    )
    service.long_uploads = "disallowed"
    assert await place.problems(long) == ("YouTube does not let this channel upload videos longer than 15 minutes.",)
    assert await place.problems(post) == ()


# --- Sending


@pytest.mark.asyncio
async def test_a_post_arrives_whole_private_and_labelled(service: YouTubeStandIn, place: YouTube, post: Post) -> None:
    standing = await place.send(post, "one", KeptNotes())
    (video,) = service.videos.values()
    assert standing == Standing(
        state="delivered",
        handle=f"UCown/{video['id']}",
        address=f"https://www.youtube.com/watch?v={video['id']}",
        who_can_see="only_me",
    )
    assert service.files[video["id"]] == post.video.read_bytes()
    told = next(iter(service.sessions.values()))["told"]
    assert told == {
        "snippet": {
            "title": post.title,
            "description": "Short light waves scatter more than long ones.\n\nFootage: NASA, public domain.",
            "tags": ["science", "blue sky"],
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {"privacyStatus": "private", "containsSyntheticMedia": True},
    }
    assert service.captions[video["id"]] == [("en", CAPTIONS.encode())]
    assert service.pictures[video["id"]] == JPEG


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("who", "privacy"), [("only_me", "private"), ("with_link", "unlisted"), ("everyone", "public")]
)
async def test_who_can_see_and_the_label_are_always_said(
    service: YouTubeStandIn, place: YouTube, post: Post, who: str, privacy: str
) -> None:
    standing = await place.send(post.model_copy(update={"who_can_see": who, "made_with_ai": False}), "one", KeptNotes())
    assert standing.who_can_see == who
    told = next(iter(service.sessions.values()))["told"]
    assert told["status"] == {"privacyStatus": privacy, "containsSyntheticMedia": False}


@pytest.mark.asyncio
async def test_a_broken_upload_goes_on_where_it_stopped(service: YouTubeStandIn, place: YouTube, post: Post) -> None:
    notes = KeptNotes()
    service.upset("PUT", "/videos", handled=True)  # the first part arrives, its answer does not
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", notes)
    assert not broken.value.may_have_sent
    assert (await place.look(post, "one", notes, None, SINCE)).state == "not_there"
    service.asked.clear()
    await sent(place, post, notes)
    ranges = [asked.headers["content-range"] for asked in service.asked if asked.method == "PUT"]
    assert ranges == [f"bytes */{SIZE}", f"bytes {PART}-{2 * PART - 1}/{SIZE}", f"bytes {2 * PART}-{SIZE - 1}/{SIZE}"]
    assert [service.files[video] for video in service.videos] == [post.video.read_bytes()]


@pytest.mark.asyncio
async def test_a_part_that_arrived_in_pieces_is_sent_again_from_the_right_byte(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    notes = KeptNotes()
    service.upset("PUT", "/videos", first_bytes=1_000)
    with pytest.raises(PlaceBroken):
        await place.send(post, "one", notes)
    session = next(iter(service.sessions.values()))
    session["content"] = post.video.read_bytes()[:1_000]  # the service kept what came
    await sent(place, post, notes)
    assert [service.files[video] for video in service.videos] == [post.video.read_bytes()]


@pytest.mark.asyncio
@pytest.mark.parametrize("note", ["size", "session", "finishing", "video", "captions", "picture", "shown"])
async def test_a_send_cut_off_at_any_note_ends_in_one_whole_post(
    service: YouTubeStandIn, place: YouTube, post: Post, note: str
) -> None:
    notes = KeptNotes(die_after=note)
    with pytest.raises(CutOff):
        await place.send(post, "one", notes)
    fresh = YouTube(service.settings, test_url=service.url, part_bytes=PART)
    looked = await fresh.look(post, "one", notes, None, SINCE)
    assert looked.state == ("not_there" if note in ("size", "session", "finishing") else "delivered")
    await sent(fresh, post, notes)
    (video,) = service.videos
    assert service.files[video] == post.video.read_bytes()
    assert len(service.captions[video]) == 1 and service.pictures[video] == JPEG


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [None, Reply(502)])
async def test_a_lost_last_answer_is_found_again_by_the_upload_itself(
    service: YouTubeStandIn, place: YouTube, tmp_path: Path, reply: Reply | None
) -> None:
    small, notes = a_post(tmp_path / "small", size=1_000), KeptNotes()
    service.upset("PUT", "/videos", reply, handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await place.send(small, "one", notes)
    assert broken.value.may_have_sent
    service.upset("PUT", "/videos")  # and asking how far it got brings no answer either
    with pytest.raises(PlaceBroken) as broken:
        await place.send(small, "one", notes)
    assert broken.value.may_have_sent
    service.asked.clear()
    looked = await place.look(small, "one", notes, None, SINCE)
    (video,) = service.videos
    assert (looked.state, looked.handle) == ("delivered", f"UCown/{video}")
    # The video is there, so all that a look adds is what the broken send did not come to.
    assert [each.rpartition("/v3/")[2] for each in posting_requests(service)] == ["captions", "thumbnails/set"]
    assert await sent(place, small, notes) == f"UCown/{video}"
    assert len(service.videos) == 1


@pytest.mark.asyncio
async def test_a_file_that_is_gone_does_not_hide_a_post_that_may_be_there(
    service: YouTubeStandIn, place: YouTube, tmp_path: Path
) -> None:
    small, notes = a_post(tmp_path / "small", size=1_000), KeptNotes()
    service.upset("PUT", "/videos", handled=True)
    with pytest.raises(PlaceBroken):
        await place.send(small, "one", notes)
    small.video.unlink()
    service.upset("PUT", "/videos", Reply(503))
    with pytest.raises(PlaceBroken) as broken:
        await place.look(small, "one", notes, None, SINCE)
    assert broken.value.may_have_sent
    assert (await place.look(small, "one", KeptNotes(), None, SINCE)).state == "unknown"  # one that looks alike
    assert (await place.send(small, "one", notes)).state == "delivered"
    assert len(service.videos) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [Reply(503), Reply(200, b'{"items": []}')])
async def test_a_video_youtube_just_took_is_never_said_to_be_missing(
    service: YouTubeStandIn, place: YouTube, post: Post, reply: Reply
) -> None:
    service.upset("GET", "/youtube/v3/videos", reply)
    standing = await place.send(post, "one", KeptNotes())
    (video,) = service.videos
    assert (standing.state, standing.handle) == ("delivered", f"UCown/{video}")


@pytest.mark.asyncio
async def test_a_video_is_only_missing_after_youtube_has_shown_it(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    nothing, notes = Reply(200, b'{"items": []}'), KeptNotes()
    service.upset("GET", "/youtube/v3/videos", nothing)
    handle = await sent(place, post, notes)
    for found in (handle, None):
        service.upset("GET", "/youtube/v3/videos", nothing)
        late = await place.look(post, "one", notes, found, SINCE)
        assert (late.state, late.reason) == ("unknown", "YouTube took the video, but does not show it yet.")
    assert (await place.look(post, "one", notes, handle, SINCE)).state == "delivered"
    service.videos.clear()
    assert (await place.look(post, "one", notes, handle, SINCE)).state == "not_there"


@pytest.mark.asyncio
async def test_an_upload_that_ran_out_before_its_end_starts_again(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    notes = KeptNotes(die_after="session")
    with pytest.raises(CutOff):
        await place.send(post, "one", notes)
    service.expire_sessions()
    assert (await place.look(post, "one", notes, None, SINCE)).state == "not_there"
    await sent(place, post, notes)
    assert len(service.videos) == 1


@pytest.mark.asyncio
async def test_when_the_upload_ran_out_after_its_end_nothing_is_sent_again(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    notes = KeptNotes(die_after="video")
    with pytest.raises(CutOff):
        await place.send(post, "one", notes)
    del notes.kept["video"]  # as if the last answer had been lost
    service.expire_sessions()
    (video,) = service.videos
    service.asked.clear()
    for standing in (await place.send(post, "one", notes), await place.look(post, "one", notes, None, SINCE)):
        assert (standing.state, standing.handle) == ("unknown", None)
        assert standing.could_be == (f"https://www.youtube.com/watch?v={video}",)
    assert posting_requests(service) == [] and len(service.videos) == 1


@pytest.mark.asyncio
async def test_a_video_that_only_looks_alike_is_shown_but_never_taken(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    service.now = SINCE - timedelta(days=1)
    service.add_video(post.title)  # older than the first send, so it cannot be this one
    service.now = datetime.now(UTC)
    service.add_video("Something else")
    assert (await place.look(post, "one", KeptNotes(), None, SINCE)).state == "not_there"
    alike = service.add_video(post.title)
    standing = await place.look(post, "one", KeptNotes(), None, SINCE)
    assert (standing.state, standing.handle) == ("unknown", None)
    assert standing.could_be == (f"https://www.youtube.com/watch?v={alike}",)
    assert posting_requests(service) == []


@pytest.mark.asyncio
async def test_an_access_token_that_runs_out_is_renewed_on_the_way(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    await place.check()
    service.forget_tokens()
    await sent(place, post)
    assert sum(asked.path == "/token" for asked in service.asked) == 2


@pytest.mark.asyncio
async def test_a_connection_that_was_taken_away_stops_the_send(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    await place.check()
    service.forget_tokens()
    service.settings = {**service.settings, "YOUTUBE_REFRESH_TOKEN": "another"}
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", KeptNotes())
    assert str(broken.value) == "YouTube no longer accepts the connection to this channel. Connect it again."
    assert not broken.value.may_have_sent
    assert service.videos == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "reason", "again", "sentence"),
    [
        (400, "invalidTitle", "never", "YouTube did not accept the title."),
        (400, "invalidDescription", "never", "YouTube did not accept the text."),
        (400, "invalidTags", "never", "YouTube did not accept the tags."),
        (400, "somethingNew", "never", "YouTube did not accept the video."),
        (400, "uploadLimitExceeded", "later", "This channel has reached YouTube's number of uploads for one day."),
        (403, "quotaExceeded", "later", "YouTube takes no more uploads from this installation today."),
        (403, "forbidden", "later", "YouTube does not let this channel upload at the moment."),
        (403, "somethingNew", "later", "YouTube does not let this channel upload at the moment."),
        (403, "forbiddenPrivacySetting", "never", "YouTube did not accept who can see the video."),
        (403, "dailyLimitExceeded", "later", "YouTube takes no more uploads from this installation today."),
    ],
)
async def test_a_refusal_says_why_and_whether_later_could_work(
    service: YouTubeStandIn, place: YouTube, post: Post, status: int, reason: str, again: str, sentence: str
) -> None:
    service.upset("POST", "/upload/youtube/v3/videos", youtube_error(status, reason))
    standing = await place.send(post, "one", KeptNotes())
    assert (standing.state, standing.again, standing.reason) == ("refused", again, sentence)
    assert (standing.wait_seconds is not None) == (reason.endswith("Exceeded"))
    if reason == "uploadLimitExceeded":
        assert standing.wait_seconds == 86_400
    assert service.videos == {}


@pytest.mark.asyncio
async def test_a_right_that_was_taken_away_is_no_refusal(service: YouTubeStandIn, place: YouTube, post: Post) -> None:
    service.upset("POST", "/upload/youtube/v3/videos", youtube_error(403, "insufficientPermissions"))
    with pytest.raises(PlaceBroken, match="lacks the right to manage videos") as broken:
        await place.send(post, "one", KeptNotes())
    assert not broken.value.may_have_sent


@pytest.mark.asyncio
async def test_a_refusal_with_the_last_part_is_final_for_that_upload_only(
    service: YouTubeStandIn, place: YouTube, tmp_path: Path
) -> None:
    small, notes = a_post(tmp_path / "small", size=1_000), KeptNotes()
    service.refuses_videos = youtube_error(400, "badRequest")
    standing = await place.send(small, "one", notes)
    assert (standing.state, standing.again) == ("refused", "never")
    assert (await place.look(small, "one", notes, None, SINCE)).state == "not_there"
    service.refuses_videos = None
    await sent(place, small, notes)
    assert (len(service.sessions), len(service.videos)) == (2, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["quotaExceeded", "userRateLimitExceeded"])
async def test_a_quota_refusal_of_the_last_part_begins_anew_later(
    service: YouTubeStandIn, place: YouTube, tmp_path: Path, reason: str
) -> None:
    small, notes = a_post(tmp_path / "small", size=1_000), KeptNotes()
    service.refuses_videos = youtube_error(403, reason)
    if reason == "quotaExceeded":
        refused = await place.send(small, "one", notes)
        assert (refused.state, refused.again) == ("refused", "later") and refused.wait_seconds
    else:  # a pause of minutes is no refusal
        with pytest.raises(PlaceBroken) as broken:
            await place.send(small, "one", notes)
        assert (broken.value.wait_seconds, broken.value.may_have_sent) == (60, False)
    assert (await place.look(small, "one", notes, None, SINCE)).state == "not_there"
    service.refuses_videos = None
    await sent(place, small, notes)
    assert (len(service.sessions), len(service.videos)) == (2, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", [youtube_error(400, "badRequest"), Reply(404), Reply(410)])
async def test_a_refusal_of_a_last_part_that_was_sent_before_is_not_certain(
    service: YouTubeStandIn, place: YouTube, tmp_path: Path, refusal: Reply
) -> None:
    small, notes = a_post(tmp_path / "small", size=1_000), KeptNotes()
    service.upset("PUT", "/videos")  # the last part may still be on its way when its line breaks
    with pytest.raises(PlaceBroken):
        await place.send(small, "one", notes)
    original = service.reply
    service.reply = lambda asked: refusal if asked.body and asked.method == "PUT" else original(asked)  # type: ignore[method-assign]
    assert (await place.send(small, "one", notes)).state == "unknown"
    service.reply = original  # type: ignore[method-assign]
    await sent(place, small, notes)
    assert (len(service.sessions), len(service.videos)) == (1, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("alike", [False, True])
async def test_a_refusal_whose_first_answer_was_lost_needs_the_channels_list_as_well(
    service: YouTubeStandIn, place: YouTube, tmp_path: Path, alike: bool
) -> None:
    small, notes = a_post(tmp_path / "small", size=1_000), KeptNotes()
    service.refuses_videos = youtube_error(400, "invalidTitle")
    service.upset("PUT", "/videos", handled=True)
    with pytest.raises(PlaceBroken):
        await place.send(small, "one", notes)
    could_be = (f"https://www.youtube.com/watch?v={service.add_video(small.title)}",) if alike else ()
    for standing in (await place.look(small, "one", notes, None, SINCE), await place.send(small, "one", notes)):
        assert standing.could_be == could_be
        assert standing.state == ("unknown" if alike else "refused")
        if not alike:
            break
    if not alike:  # it is over, so the next look needs no upload to ask
        assert (await place.look(small, "one", notes, None, SINCE)).state == "not_there"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [404, 410])
async def test_an_upload_that_is_gone_before_its_last_part_is_begun_again(
    service: YouTubeStandIn, place: YouTube, post: Post, status: int
) -> None:
    notes = KeptNotes(die_after="session")
    with pytest.raises(CutOff):
        await place.send(post, "one", notes)
    for _ in range(2):
        service.upset("PUT", "/videos", Reply(status))
    assert (await place.look(post, "one", notes, None, SINCE)).state == "not_there"
    await sent(place, post, notes)
    assert (len(service.sessions), len(service.videos)) == (2, 1)
    # Told so in the middle of sending, the next try begins again as well.
    other = KeptNotes()
    service.upset("PUT", "/videos", Reply(status))
    with pytest.raises(PlaceBroken, match="closed the upload") as broken:
        await place.send(post, "two", other)
    assert not broken.value.may_have_sent
    await sent(place, post, other)
    assert len(service.videos) == 2


@pytest.mark.asyncio
async def test_an_upload_that_has_every_byte_gets_no_more(
    service: YouTubeStandIn, place: YouTube, tmp_path: Path
) -> None:
    small, notes = a_post(tmp_path / "small", size=1_000), KeptNotes()
    everything = Reply(308, headers={"Range": "bytes=0-999"})
    service.upset("PUT", "/videos", everything, handled=True)
    first = await place.send(small, "one", notes)
    service.upset("PUT", "/videos", everything)
    looked = await place.look(small, "one", notes, None, SINCE)
    service.upset("PUT", "/videos", everything)
    for standing in (first, looked, await place.send(small, "one", notes)):
        assert (standing.state, len(standing.could_be)) == ("unknown", 1)
        assert standing.reason == "YouTube has the whole file, but has not said yet what became of it."
    assert [asked.headers["content-range"] for asked in service.asked if asked.method == "PUT"] == [
        "bytes 0-999/1000", "bytes */1000", "bytes */1000"
    ]
    assert (await place.look(small, "one", notes, None, SINCE)).state == "delivered"


@pytest.mark.asyncio
async def test_an_unfinished_upload_does_not_hide_a_video_that_looks_alike(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    notes = KeptNotes()
    service.upset("PUT", "/videos", handled=True)
    with pytest.raises(PlaceBroken):
        await place.send(post, "one", notes)
    assert (await place.look(post, "one", notes, None, SINCE)).state == "not_there"
    service.add_video(post.title)
    assert (await place.look(post, "one", notes, None, SINCE)).state == "unknown"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [503, 302, 204])
async def test_an_odd_answer_before_the_upload_sent_nothing_and_is_no_refusal(
    service: YouTubeStandIn, place: YouTube, post: Post, status: int
) -> None:
    service.upset("POST", "/upload/youtube/v3/videos", Reply(status))
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", KeptNotes())
    assert not broken.value.may_have_sent


@pytest.mark.asyncio
async def test_a_missing_file_is_said_before_anything_is_sent(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    post.video.unlink()
    with pytest.raises(PlaceBroken, match="The video file could not be read.") as broken:
        await place.send(post, "one", KeptNotes())
    assert not broken.value.may_have_sent
    assert posting_requests(service) == []


@pytest.mark.asyncio
async def test_captions_and_a_picture_are_tried_again_for_a_day_and_the_owner_is_told(
    service: YouTubeStandIn, post: Post
) -> None:
    now = datetime.now(UTC)
    place = YouTube(service.settings, test_url=service.url, clock=lambda: now)
    notes, began = KeptNotes(), now

    def tries(path: str) -> int:
        return sum(asked.path.endswith(path) for asked in service.asked)

    original = service.reply
    service.reply = lambda asked: (  # type: ignore[method-assign]
        youtube_error(403, "forbidden") if asked.path.endswith("/captions") else original(asked)
    )
    service.upset("POST", "/thumbnails/set", Reply(503))
    standing = await place.send(post, "one", notes)
    assert (standing.state, standing.reason) == (
        "delivered", "The captions and the picture could not be added yet."
    )
    assert (await place.look(post, "one", notes, standing.handle, began)).reason == "The captions could not be added yet."
    assert len(service.pictures) == 1 and tries("/thumbnails/set") == 2
    for _ in range(23 * 12):  # every five minutes for 23 hours
        now += timedelta(minutes=5)
        assert (await place.look(post, "one", notes, standing.handle, began)).reason == "The captions could not be added yet."
    assert 5 <= tries("/captions") <= 8  # each try costs 400 of the 10,000 units of a day
    now += timedelta(hours=2)
    service.reply = original  # type: ignore[method-assign]
    assert (await place.look(post, "one", notes, standing.handle, began)).reason == "The captions could not be added."
    assert service.captions == {}
    bare = post.model_copy(update={"captions": None, "picture": None})
    assert (await place.send(bare, "two", KeptNotes())).reason is None


@pytest.mark.asyncio
async def test_captions_and_a_picture_that_get_no_answer_are_counted_and_do_not_hold_up_the_post(
    service: YouTubeStandIn, post: Post
) -> None:
    now = datetime.now(UTC)
    short = {"extra_seconds": 0.05, "extra_seconds_in_a_send": 0.05}
    place = YouTube(service.settings, test_url=service.url, clock=lambda: now, **short)
    notes, began = KeptNotes(), now
    service.hangs_at = ("/captions", "/thumbnails/set")
    handle = await sent(place, post, notes)
    for video in service.videos.values():
        video["status"]["uploadStatus"] = "processed"
    for _ in range(23 * 12):
        looked = await place.look(post, "one", notes, handle, began)
        assert (looked.state, looked.reason) == ("live", "The captions and the picture could not be added yet.")
        now += timedelta(minutes=5)
    for path in ("/captions", "/thumbnails/set"):
        assert 5 <= sum(asked.path.endswith(path) for asked in service.asked) <= 8


@pytest.mark.asyncio
async def test_a_try_is_counted_even_when_the_look_is_cut_off(service: YouTubeStandIn, post: Post) -> None:
    now = datetime.now(UTC)
    place = YouTube(service.settings, test_url=service.url, clock=lambda: now)
    notes = KeptNotes()
    service.hangs_at = ("/captions",)
    for _ in range(2):
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.5):
                await place.send(post, "one", notes)
    standing = await place.send(post, "one", notes)  # both were counted, so this one leaves YouTube alone
    assert (standing.state, standing.reason) == ("delivered", "The captions could not be added yet.")
    assert sum(asked.path.endswith("/captions") for asked in service.asked) == 2


def test_the_extras_leave_a_look_half_its_time() -> None:
    a_look = inspect.signature(Sender).parameters["call_seconds"].default
    each = inspect.signature(YouTube).parameters["extra_seconds"].default
    assert 2 * each <= a_look / 2


@pytest.mark.asyncio
async def test_captions_a_dead_worker_never_tried_are_added_by_a_look(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    notes = KeptNotes(die_after="video")
    with pytest.raises(CutOff):
        await place.send(post, "one", notes)
    looked = await place.look(post, "one", notes, None, SINCE)
    assert (looked.state, looked.reason) == ("delivered", None)
    assert len(service.captions) == len(service.pictures) == 1


def pictures_sent(service: YouTubeStandIn) -> int:
    return sum(asked.path.endswith("/thumbnails/set") for asked in service.asked)


@pytest.mark.asyncio
@pytest.mark.parametrize("aspect", ["9:16", "1:1", "4:5"])
async def test_a_short_gets_its_picture_once_youtube_has_worked_on_it(
    service: YouTubeStandIn, place: YouTube, post: Post, aspect: str
) -> None:
    service.makes_shorts = True
    short, notes = post.model_copy(update={"aspect": aspect}), KeptNotes()
    standing = await place.send(short, "one", notes)
    assert (standing.state, standing.reason) == ("delivered", None)
    assert (await place.look(short, "one", notes, standing.handle, SINCE)).reason is None
    assert pictures_sent(service) == 0  # too early: it might not be used
    (video,) = service.videos.values()
    video["status"]["uploadStatus"] = "processed"
    for _ in range(3):
        looked = await place.look(short, "one", notes, standing.handle, SINCE)
        assert (looked.state, looked.reason) == ("live", None)
    assert service.pictures == {video["id"]: JPEG}
    assert pictures_sent(service) == 1


@pytest.mark.asyncio
async def test_a_shorts_picture_that_cannot_be_added_is_said_and_the_post_stays_live(
    service: YouTubeStandIn, post: Post
) -> None:
    service.makes_shorts = True
    now = datetime.now(UTC)
    place = YouTube(service.settings, test_url=service.url, clock=lambda: now)
    short, notes, began = post.model_copy(update={"aspect": "9:16"}), KeptNotes(), now
    handle = await sent(place, short, notes)
    (video,) = service.videos.values()
    video["status"]["uploadStatus"] = "processed"
    video["processing"] = "processing"  # its picture has to wait for this one, says the page
    waiting = await place.look(short, "one", notes, handle, began)
    assert (waiting.state, waiting.reason) == ("live", "The picture could not be added yet.")
    assert pictures_sent(service) == 0
    del video["processing"]
    service.upset("POST", "/thumbnails/set", youtube_error(403, "forbidden"))
    refused = await place.look(short, "one", notes, handle, began)
    assert (refused.state, refused.reason) == ("live", "The picture could not be added yet.")
    now += timedelta(hours=25)
    late = await place.look(short, "one", notes, handle, began)
    assert (late.state, late.reason) == ("live", "The picture could not be added.")
    assert pictures_sent(service) == 1 and service.pictures == {}


# --- Looking, taking down, counting


@pytest.mark.asyncio
async def test_a_post_stands_where_youtube_says(service: YouTubeStandIn, place: YouTube, post: Post) -> None:
    handle = await sent(place, post)
    video = service.videos[handle.split("/")[1]]

    async def look() -> Standing:
        return await place.look(post, "one", KeptNotes(), handle, SINCE)

    video["status"]["uploadStatus"] = "processed"
    assert (await look()).state == "live"
    video["status"]["privacyStatus"] = "unlisted"  # changed by hand, or by YouTube
    assert (await look()).who_can_see == "with_link"
    video["status"].update(uploadStatus="rejected", rejectionReason="copyright")
    rejected = await look()
    assert (rejected.state, rejected.again) == ("refused", "never")
    assert rejected.reason == "YouTube rejected the video because of a copyright claim."
    video["status"] = {"uploadStatus": "failed", "failureReason": "codec", "privacyStatus": "private"}
    assert (await look()).reason == "YouTube could not read the video file."
    del service.videos[video["id"]]
    assert (await look()).state == "not_there"


@pytest.mark.asyncio
async def test_another_channel_does_not_make_a_post_disappear(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    handle = await sent(place, post)
    service.channel = {"id": "UCother", "title": "Other", "customUrl": "@other"}
    said = "The video is on another YouTube channel than the one connected now."
    looked = await place.look(post, "one", KeptNotes(), handle, SINCE)
    assert (looked.state, looked.reason) == ("unknown", said)
    removed = await place.remove(handle)
    assert (removed.state, removed.reason) == ("unknown", said)
    assert len(service.videos) == 1


@pytest.mark.asyncio
async def test_the_owner_can_point_at_a_video_by_its_address(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    own = service.add_video("Anything")
    for address in (
        f"https://www.youtube.com/watch?v={own}",
        f"https://m.youtube.com/watch?app=desktop&v={own}&t=10s",
        f"http://youtube.com/shorts/{own}?feature=share",
        f"https://youtu.be/{own}?si=abc",
        f"https://studio.youtube.com/video/{own}/edit",
    ):
        handle = place.handle_at(address)
        assert handle is not None, address
        standing = await place.look(post, "one", KeptNotes(), handle, SINCE)
        # Its channel is known from here on.
        assert (standing.state, standing.handle) == ("live", f"UCown/{own}")
    assert posting_requests(service) == []  # nothing is added to a video that this place did not send
    assert (await place.remove(handle)).state == "removed"
    assert (await place.look(post, "one", KeptNotes(), handle, SINCE)).state == "not_there"
    foreign = place.handle_at(f"https://youtu.be/{service.add_video('Anything', channel='UCother', privacy='public')}")
    assert foreign is not None
    for other in (await place.look(post, "one", KeptNotes(), foreign, SINCE), await place.remove(foreign)):
        assert (other.state, other.reason) == (
            "unknown", "The video is on another YouTube channel than the one connected now."
        )


@pytest.mark.parametrize(
    "address",
    ["", "nonsense", "abcdefghijk", "https://www.youtube.com/", "https://www.youtube.com/watch", "https://youtu.be/",
     "https://www.youtube.com/watch?v=a,b", "https://www.youtube.com/@skyfacts", "https://youtu.be/a/b",
     "https://studio.youtube.com/channel/UCown", "https://evil.example/watch?v=abcdefghijk", "ftp://youtu.be/abcdefghijk",
     "https://youtube.com.evil.example/watch?v=abcdefghijk", "https://[/watch?v=abcdefghijk"],
)
def test_other_addresses_are_not_videos(place: YouTube, address: str) -> None:
    assert place.handle_at(address) is None


@pytest.mark.asyncio
async def test_removal_is_said_only_when_it_is_gone(service: YouTubeStandIn, place: YouTube, post: Post) -> None:
    handle = await sent(place, post)
    service.slow_to_delete = True
    still = await place.remove(handle)
    assert (still.state, still.reason) == ("delivered", "YouTube still has the video.")
    service.slow_to_delete = False
    service.upset("DELETE", "/videos", youtube_error(403, "forbidden"))
    forbidden = await place.remove(handle)  # asking again would only use up the day's questions
    assert (forbidden.state, forbidden.again) == ("refused", "never")
    assert forbidden.reason == "YouTube does not let the connected channel take this video down."
    service.upset("DELETE", "/videos", youtube_error(403, "quotaExceeded"))
    with pytest.raises(PlaceBroken):
        await place.remove(handle)
    assert (await place.remove(handle)).state == "removed"
    assert service.videos == {}
    assert (await place.remove(handle)).state == "removed"  # safe to repeat
    service.upset("DELETE", "/videos")
    with pytest.raises(PlaceBroken):
        await place.remove(handle)


@pytest.mark.asyncio
async def test_numbers_are_what_youtube_says_and_nothing_else(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    handle = await sent(place, post)
    video = service.videos[handle.split("/")[1]]
    video["statistics"] = {"viewCount": "1203", "commentCount": "0", "favoriteCount": "0"}  # likes are hidden
    numbers = await place.numbers(handle)
    assert (numbers.views, numbers.likes, numbers.comments, numbers.shares) == (1203, None, 0, None)
    assert (numbers.watched_share, numbers.counted_until) == (None, None)
    service.videos.clear()
    assert (await place.numbers(handle)).views is None
    service.upset("GET", "/videos", Reply(500))
    with pytest.raises(PlaceBroken):
        await place.numbers(handle)


# --- A busy YouTube


BUSY = [
    (Reply(429, headers={"Retry-After": "120"}), 120),
    (Reply(503, headers={"Retry-After": "30"}), 30),
    (Reply(503), None),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("reply", "wait"), BUSY)
async def test_how_long_youtube_wants_to_be_left_alone_is_passed_on(
    service: YouTubeStandIn, place: YouTube, post: Post, reply: Reply, wait: float | None
) -> None:
    notes = KeptNotes()
    service.upset("PUT", "/videos", reply)
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", notes)
    assert broken.value.wait_seconds == wait
    service.upset("PUT", "/videos", reply)
    with pytest.raises(PlaceBroken) as broken:
        await place.look(post, "one", notes, None, SINCE)
    assert broken.value.wait_seconds == wait
    handle = await sent(place, post, notes)
    for method, call in (("GET", place.numbers), ("DELETE", place.remove)):
        service.upset(method, "/youtube/v3/videos", reply)
        with pytest.raises(PlaceBroken) as broken:
            await call(handle)
        assert broken.value.wait_seconds == wait


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["rateLimitExceeded", "userRateLimitExceeded"])
async def test_a_pause_of_minutes_is_no_refusal_and_ends_no_upload(
    service: YouTubeStandIn, place: YouTube, post: Post, reason: str
) -> None:
    notes = KeptNotes()
    for _ in range(6):  # more often than a post may be refused
        service.upset("POST", "/upload/youtube/v3/videos", youtube_error(403, reason))
        with pytest.raises(PlaceBroken) as broken:
            await place.send(post, "one", notes)
        assert (broken.value.wait_seconds, broken.value.may_have_sent) == (60, False)
    for _ in range(6):
        service.upset("PUT", "/videos", youtube_error(403, reason))
        with pytest.raises(PlaceBroken) as broken:
            await place.send(post, "one", notes)
        assert (broken.value.wait_seconds, broken.value.may_have_sent) == (60, False)
        assert "ended" not in notes.kept
    await sent(place, post, notes)
    assert [service.files[video] for video in service.videos] == [post.video.read_bytes()]
    begun = [asked for asked in service.asked if asked.method == "POST" and asked.path == "/upload/youtube/v3/videos"]
    assert len(begun) == 6 + 1


@pytest.mark.asyncio
async def test_a_send_has_time_for_a_slow_picture_that_a_look_has_not(
    service: YouTubeStandIn, post: Post
) -> None:
    place = YouTube(service.settings, test_url=service.url, extra_seconds=0.0)
    notes = KeptNotes()
    standing = await place.send(post, "one", notes)
    assert (standing.reason, notes.kept["captions"]) == (None, "added")


@pytest.mark.asyncio
async def test_an_unfinished_upload_goes_on_when_youtube_says(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    notes = KeptNotes()
    pause = Reply(308, headers={"Range": f"bytes=0-{PART - 1}", "Retry-After": "45"})
    service.upset("PUT", "/videos", pause, handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", notes)
    assert (broken.value.wait_seconds, broken.value.may_have_sent) == (45, False)
    service.upset("PUT", "/videos", pause)
    with pytest.raises(PlaceBroken) as broken:
        await place.look(post, "one", notes, None, SINCE)
    assert broken.value.wait_seconds == 45
    await sent(place, post, notes)
    assert [service.files[video] for video in service.videos] == [post.video.read_bytes()]


@pytest.mark.asyncio
async def test_a_wait_is_not_lost_when_the_video_is_already_there(
    service: YouTubeStandIn, post: Post
) -> None:
    now = datetime.now(UTC)
    place, notes = YouTube(service.settings, test_url=service.url, clock=lambda: now), KeptNotes()
    service.upset("GET", "/youtube/v3/videos", Reply(503, headers={"Retry-After": "90"}))
    service.upset("POST", "/captions", Reply(429, headers={"Retry-After": "600"}))
    standing = await place.send(post, "one", notes)
    assert (standing.state, standing.wait_seconds) == ("delivered", 90)
    for seconds, there in ((300, 0), (299, 0), (2, 1)):  # the captions are left alone for as long as it asked
        now += timedelta(seconds=seconds)
        await place.look(post, "one", notes, standing.handle, SINCE)
        assert len(service.captions) == there


# --- Careful requests


@pytest.mark.asyncio
async def test_no_secret_is_said_written_or_logged(
    service: YouTubeStandIn, place: YouTube, post: Post, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    notes = KeptNotes()
    said = [repr(place), str(vars(place).get("card"))]
    for reply in (Reply(500, b"hush"), youtube_error(400, "hush"), Reply(401)):
        service.upset("POST", "/upload/youtube/v3/videos", reply)
        try:
            said.append(str(await place.send(post, "one", notes)))
        except PlaceBroken as broken:
            said.append(repr(broken) + str(broken.__cause__) + str(broken.__context__))
    said.append(str(await place.send(post, "one", notes)))
    said.append(str(await place.check()))
    assert "hush" not in "".join(said) + str(notes.kept) + caplog.text
    assert "upload_id" not in caplog.text
    for asked in service.asked:
        assert "hush" not in str(asked.query) + asked.path


@pytest.mark.asyncio
async def test_requests_say_nothing_about_who_runs_this(service: YouTubeStandIn, place: YouTube, post: Post) -> None:
    await sent(place, post)
    for asked in service.asked:
        assert asked.headers["user-agent"] == "MediaPoster/1.0"
        assert "cookie" not in asked.headers
        assert b"salience" not in (str(asked.headers) + str(asked.query)).lower().encode() + asked.body.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("elsewhere", ["https://evil.example/upload", "http://www.googleapis.com/x", "not an address"])
async def test_a_file_only_goes_to_youtube_itself(
    service: YouTubeStandIn, place: YouTube, post: Post, elsewhere: str
) -> None:
    notes = KeptNotes()
    service.upset("POST", "/upload/youtube/v3/videos", Reply(200, headers={"Location": elsewhere}))
    with pytest.raises(PlaceBroken, match="YouTube pointed to an address that is not its own."):
        await place.send(post, "one", notes)
    assert "session" not in notes.kept
    service.upset("GET", "/channels", Reply(302, headers={"Location": elsewhere}))
    assert (await place.check()).cause == "passing"


def test_only_the_cards_own_hosts_are_ever_asked() -> None:
    web = Web("A service", ("api.example",))
    assert web.address("api.example", "/x") == "https://api.example/x"
    assert web.is_own("https://api.example/x?y=1")
    for other in (
        "http://api.example/x",
        "https://api.example:8443/x",
        "https://api.example.evil.example/x",
        "https://api.example@evil.example/x",
        "https://user@api.example/x",
        "//api.example/x",
        "file:///etc/passwd",
        "",
    ):
        assert not web.is_own(other), other


def test_a_test_address_must_be_on_this_machine() -> None:
    for address in ("https://youtube.example", "http://127.0.0.1.example", "http://10.0.0.1"):
        with pytest.raises(ValueError, match="on this machine"):
            YouTube({}, test_url=address)


@pytest.mark.asyncio
async def test_told_no_before_the_last_part_it_makes_no_video_and_gives_the_upload_up(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow) as no:
        await place.send(post, "one", notes)
    assert (no.value.may_have_sent, service.videos, service.sessions, notes.asked) == (False, {}, {}, 1)
    notes.no = None
    await sent(place, post, notes)
    assert len(service.videos) == 1


@pytest.mark.asyncio
async def test_an_upload_that_cannot_be_given_up_makes_no_video_either(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=True)
    service.upset("DELETE", "/upload", Reply(503))
    with pytest.raises(NotAllowedNow) as no:
        await place.send(post, "one", notes)
    assert not no.value.may_have_sent and service.videos == {}


# --- Comments


class Talk(YouTubeCase):
    async def somebody_says(self, handle: str, text: str) -> str:
        return self.service.say(handle.rpartition("/")[2], text)

    async def lose_reply(self) -> None:
        self.service.upset("POST", "/youtube/v3/comments", handled=True)

    async def go_down(self) -> None:
        self.service.down = True


@pytest.mark.asyncio
async def test_youtube_passes_what_every_place_that_talks_must(tmp_path: Path) -> None:
    await check_talk(lambda case: case.make(), lambda: Talk(tmp_path))


async def a_video(place: YouTube, post: Post) -> tuple[str, str]:
    handle = await sent(place, post)
    return handle, handle.rpartition("/")[2]


@pytest.mark.asyncio
async def test_all_pages_are_read_and_the_newest_200_given(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    handle, video = await a_video(place, post)
    service.page_size = 20
    first = service.say(video, "first")
    for number in range(150):
        service.say(video, f"answer {number}", parent=first)
    for number in range(60):
        service.say(video, f"top {number}")
    said = await place.comments(handle)
    assert len(said) == 200 and said[-1].text == "top 59"
    assert [one.written_at for one in said] == sorted(one.written_at for one in said if one.written_at)
    assert all(one.answers == first for one in said if one.text.startswith("answer"))


@pytest.mark.asyncio
async def test_a_part_of_the_comments_is_never_given_as_all(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    handle, video = await a_video(place, post)
    top = service.say(video, "one")
    for number in range(6):  # more than come with the thread, so they are asked for too
        service.say(video, f"answer {number}", parent=top)
    for reply in (Reply(200, b'{"items": ['), Reply(200, b"{}"), Reply(200, b'{"items": [{}]}'), Reply(503)):
        for path in ("/commentThreads", "/youtube/v3/comments"):
            service.upset("GET", path, reply)
            with pytest.raises(PlaceBroken):
                await place.comments(handle)


def readings(service: YouTubeStandIn) -> int:
    return sum(asked.method == "GET" and "comment" in asked.path for asked in service.asked)


@pytest.mark.asyncio
async def test_answers_that_come_with_their_thread_are_not_asked_for_again(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    handle, video = await a_video(place, post)
    for number in range(100):
        service.say(video, f"answer {number}", parent=service.say(video, f"top {number}"))
    said = await place.comments(handle)
    assert {one.text for one in said} == {f"{kind} {number}" for kind in ("top", "answer") for number in range(100)}
    assert len(said) == 200 and readings(service) <= 2


@pytest.mark.asyncio
async def test_one_reading_makes_20_calls_at_most(service: YouTubeStandIn, place: YouTube, post: Post) -> None:
    handle, video = await a_video(place, post)
    for _ in range(19):
        top = service.say(video, "top")
        for _ in range(6):
            service.say(video, "answer", parent=top)
    assert len(await place.comments(handle)) == 133 and readings(service) == 20
    top = service.say(video, "one more")
    for _ in range(6):
        service.say(video, "answer", parent=top)
    before = readings(service)
    with pytest.raises(PlaceBroken, match="more comments than can be read"):
        await place.comments(handle)
    assert readings(service) - before == 20


@pytest.mark.asyncio
async def test_held_comments_of_others_are_left_out(service: YouTubeStandIn, place: YouTube, post: Post) -> None:
    handle, video = await a_video(place, post)
    service.say(video, "waits", held=True)
    assert await place.comments(handle) == ()


@pytest.mark.asyncio
async def test_an_answer_to_an_answer_goes_to_the_thread(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    handle, video = await a_video(place, post)
    top = service.say(video, "one")
    deeper = service.say(video, "two", parent=top)
    said = await place.reply(handle, deeper, "three")
    assert service.comments[said]["snippet"]["parentId"] == top
    assert next(one for one in await place.comments(handle) if one.comment_id == said).answers == top


@pytest.mark.asyncio
async def test_comments_that_are_turned_off_are_not_an_outage(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    handle, video = await a_video(place, post)
    top = service.say(video, "one")
    service.comments_disabled = True
    assert await place.comments(handle) == ()
    with pytest.raises(PlaceBroken) as broken:
        await place.reply(handle, top, "two")
    assert (str(broken.value), broken.value.may_have_sent) == ("Comments are turned off for this video.", False)


@pytest.mark.asyncio
async def test_replies_that_are_not_taken_say_why_and_were_not_sent(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    handle, video = await a_video(place, post)
    top = service.say(video, "one")
    for comment, text in (("gone", "two"), (top, "x" * 10_001), (top, "  ")):
        with pytest.raises(PlaceBroken) as broken:
            await place.reply(handle, comment, text)
        assert not broken.value.may_have_sent
    for reason, wait in (("quotaExceeded", True), ("rateLimitExceeded", True), ("insufficientPermissions", False)):
        service.upset("POST", "/youtube/v3/comments", youtube_error(403, reason))
        with pytest.raises(PlaceBroken) as broken:
            await place.reply(handle, top, "two")
        assert (broken.value.wait_seconds is not None, broken.value.may_have_sent) == (wait, False)
    assert len(service.comments) == 1


@pytest.mark.asyncio
async def test_a_missing_right_is_said_when_comments_are_asked(
    service: YouTubeStandIn, place: YouTube, post: Post
) -> None:
    handle, _ = await a_video(place, post)
    service.upset("GET", "/commentThreads", youtube_error(403, "insufficientPermissions"))
    with pytest.raises(PlaceBroken, match="Connect it again and allow that"):
        await place.comments(handle)
