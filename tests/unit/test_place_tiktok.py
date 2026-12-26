from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post
from salience.posting.places.outside import Trouble
from salience.posting.places.tiktok import TikTok
from tests.support.place_contract import Case, check_place
from tests.support.place_services import CutOff, KeptNotes, Reply, a_post
from tests.support.tiktok_service import TikTokStandIn, tiktok_error

SINCE = datetime.now(UTC) - timedelta(hours=1)
INIT = "/publish/video/init/"


class TikTokCase(Case):
    def __init__(self, folder: Path) -> None:
        self.post = a_post(folder, size=500)
        self.service = TikTokStandIn()
        self.service.__enter__()
        settings = self.service.settings
        self.secrets = (
            settings["TIKTOK_CLIENT_SECRET"],
            settings["TIKTOK_REFRESH_TOKEN"],
            "tiktok-access-hush",
            "upload-hush",
        )

    def make(self) -> TikTok:
        return TikTok(self.service.settings, test_url=self.service.url)

    def posts(self) -> int:
        return self.service.posts()

    def writes(self) -> int:
        return sum(each.method == "PUT" or each.path.endswith(INIT) for each in self.service.asked)

    async def finish(self) -> None:
        self.service.finish()

    def is_live(self) -> bool:
        return [each["status"] for each in self.service.publishes.values()][-1] == "PUBLISH_COMPLETE"

    async def lose_answer(self) -> None:
        self.service.upset("PUT", "/upload/", handled=True)

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        return f"https://www.tiktok.com/@skyfacts/video/{self.service.add_video(self.post.title)}"

    async def other_account(self) -> None:
        self.service.username = "somebody"

    async def forget_numbers(self) -> None:
        self.service.counts = False

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


@pytest.mark.asyncio
async def test_tiktok_keeps_the_rules_all_places_share(tmp_path: Path) -> None:
    made = 0

    def fresh() -> Any:
        nonlocal made
        made += 1
        return TikTokCase(tmp_path / str(made))

    left_out = await check_place(lambda each: each.make(), fresh)
    assert left_out == ("taking down", "taking down in vain")


@pytest.fixture
def service() -> Iterator[TikTokStandIn]:
    with TikTokStandIn() as stand_in:
        yield stand_in


def a_place(service: TikTokStandIn, **options: Any) -> TikTok:
    return TikTok(service.settings, test_url=service.url, **options)


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path)


def inits(service: TikTokStandIn) -> list[dict[str, Any]]:
    return [json.loads(each.body) for each in service.asked if each.path.endswith(INIT)]


def test_its_card_holds_dated_facts_from_official_pages() -> None:
    card = TikTok({}).card
    assert {limit.name: limit.value for limit in card.limits} == {
        "text_characters": 2_200,
        "tags": 5,
        "max_seconds": 600,
        "max_bytes": 4_000_000_000,
        "who_can_see": ("only_me", "everyone"),
    }
    for limit in card.limits:
        if limit.name != "tags":  # no page of TikTok's own names that number
            assert limit.source_url.startswith("https://developers.tiktok.com/")
            assert limit.checked_on == date(2026, 12, 25)
    assert card.secrets == ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET", "TIKTOK_REFRESH_TOKEN")
    assert (card.has_ai_label, card.can_take_down, card.same_key_seconds, card.judged_by) == (True, False, 0, "views")


@pytest.mark.asyncio
async def test_check_names_the_account_and_posts_nothing(service: TikTokStandIn) -> None:
    usable = await a_place(service).check()
    assert (usable.account, usable.problem) == ("@skyfacts", None)
    assert inits(service) == []


@pytest.mark.asyncio
async def test_a_missing_setting_needs_setup_and_asks_nothing(service: TikTokStandIn) -> None:
    for name in service.settings:
        usable = await TikTok({**service.settings, name: " "}, test_url=service.url).check()
        assert (usable.cause, usable.problem) == ("needs_setup", "TikTok is not connected yet. Set its three keys.")
    assert service.asked == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["TIKTOK_CLIENT_SECRET", "TIKTOK_REFRESH_TOKEN"])
async def test_a_refused_key_needs_setup(service: TikTokStandIn, name: str) -> None:
    usable = await TikTok({**service.settings, name: "wrong-hush"}, test_url=service.url).check()
    assert usable.cause == "needs_setup"
    assert "Connect it again" in str(usable.problem)


@pytest.mark.asyncio
async def test_a_right_that_was_not_given_needs_setup(service: TikTokStandIn) -> None:
    service.scope = "user.info.basic"
    usable = await a_place(service).check()
    assert usable.cause == "needs_setup"
    assert "video.publish" in str(usable.problem)


@pytest.mark.asyncio
async def test_a_changed_refresh_token_is_used_while_the_program_runs(service: TikTokStandIn) -> None:
    service.rotates = True
    place = a_place(service)
    assert (await place.check()).problem is None
    service.forget_tokens()
    assert (await place.check()).problem is None
    # After a restart only the old one is known, and TikTok has ended it.
    assert (await a_place(service).check()).cause == "needs_setup"


def test_the_caption_holds_everything_and_is_counted_as_tiktok_counts(service: TikTokStandIn, post: Post) -> None:
    shown = a_place(service).shown(post.model_copy(update={"title": "Sky \U0001f600"}))
    assert shown.title is None
    assert shown.text == (
        "Sky \U0001f600\n\nShort light waves scatter more than long ones.\n\n#science #BlueSky\n\n"
        "Footage: NASA, public domain."
    )
    assert shown.text_length == len(shown.text) + 1


@pytest.mark.asyncio
async def test_a_send_says_who_sees_it_that_ai_made_it_and_what_is_off(service: TikTokStandIn, post: Post) -> None:
    service.off["duet_disabled"] = True
    notes = KeptNotes()
    standing = await a_place(service).send(post, "one", notes)
    assert standing.state == "delivered"
    (told,) = inits(service)
    info = told["post_info"]
    assert (info["privacy_level"], info["is_aigc"]) == ("PUBLIC_TO_EVERYONE", True)
    assert (info["disable_duet"], info["disable_comment"], info["disable_stitch"]) == (True, False, False)
    assert (info["brand_content_toggle"], info["brand_organic_toggle"]) == (False, False)
    assert info["video_cover_timestamp_ms"] == 1_000
    assert told["source_info"]["total_chunk_count"] == 1
    assert told["source_info"]["chunk_size"] == told["source_info"]["video_size"] == 5000
    assert notes.written == ["publish", "finishing", "arrived"]
    assert notes.asked == 1
    service.finish()
    live = await a_place(service).look(post, "one", notes, standing.handle, SINCE)
    assert live.state == "live" and live.who_can_see == "everyone"
    assert str(live.address).startswith("https://www.tiktok.com/@skyfacts/video/73")


@pytest.mark.asyncio
async def test_a_large_video_goes_in_parts_and_is_asked_about_before_the_last(
    service: TikTokStandIn, post: Post
) -> None:
    service.chunk_least = 1
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow):
        await a_place(service, part_bytes=2_000).send(post, "one", notes)
    assert [each.headers["content-range"] for each in service.asked if each.method == "PUT"] == ["bytes 0-1999/5000"]
    assert service.posts() == 0
    notes.no = None
    standing = await a_place(service, part_bytes=2_000).send(post, "one", notes)
    assert standing.state == "delivered" and service.posts() == 1
    assert list(service.publishes.values())[-1]["content"] == post.video.read_bytes()


@pytest.mark.asyncio
async def test_a_worker_that_died_with_the_last_part_on_its_way_starts_nothing_new(
    service: TikTokStandIn, post: Post
) -> None:
    notes = KeptNotes(die_after="finishing")
    with pytest.raises(CutOff):
        await a_place(service).send(post, "one", notes)
    standing = await a_place(service).send(post, "one", notes)
    assert standing.state == "unknown"
    assert len(inits(service)) == 1


@pytest.mark.asyncio
async def test_a_lost_answer_to_the_last_part_may_have_sent(service: TikTokStandIn, post: Post) -> None:
    service.upset("PUT", "/upload/", handled=True)
    notes = KeptNotes()
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert broken.value.may_have_sent
    assert (await a_place(service).look(post, "one", notes, None, SINCE)).state == "delivered"


@pytest.mark.asyncio
async def test_a_refused_last_part_made_no_post(service: TikTokStandIn, post: Post) -> None:
    service.upset("PUT", "/upload/", Reply(403))
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", KeptNotes())
    assert not broken.value.may_have_sent


@pytest.mark.asyncio
async def test_an_unchecked_app_is_named_and_nobody_else_is_chosen(service: TikTokStandIn, post: Post) -> None:
    service.checked = False
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never")
    assert "has not checked" in str(standing.reason)
    assert inits(service)[0]["post_info"]["privacy_level"] == "PUBLIC_TO_EVERYONE"
    service.options = ["SELF_ONLY"]
    (said,) = await a_place(service).problems(post)
    assert "has not checked" in said
    assert await a_place(service).problems(post.model_copy(update={"who_can_see": "only_me"})) == ()


@pytest.mark.asyncio
async def test_problems_names_a_long_video_and_a_mention(service: TikTokStandIn, post: Post) -> None:
    service.longest = 30
    said = await a_place(service).problems(post.model_copy(update={"text": "Thanks @somebody"}))
    assert len(said) == 2
    assert "30 seconds" in said[0] and "@" in said[1]


@pytest.mark.asyncio
async def test_more_than_five_hashtags_are_a_problem_wherever_they_stand(service: TikTokStandIn, post: Post) -> None:
    place = a_place(service)
    # Two are in its tags already.
    assert await place.problems(post.model_copy(update={"text": "Look #a #b #c"})) == ()
    (said,) = await place.problems(post.model_copy(update={"text": "Look #a #b #c #d"}))
    assert said == "The text has 6 hashtags; TikTok allows 5."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "again"),
    [
        ("spam_risk_too_many_posts", "later"),
        ("reached_active_user_cap", "later"),
        ("privacy_level_option_mismatch", "never"),
        ("invalid_params", "never"),
        ("invalid_param", "never"),
    ],
)
async def test_what_tiktok_refuses_at_the_start(service: TikTokStandIn, post: Post, code: str, again: str) -> None:
    service.upset("POST", INIT, tiktok_error(403, code))
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", again)


@pytest.mark.asyncio
@pytest.mark.parametrize(("why", "again"), [("internal", "later"), ("duration_check_failed", "never")])
async def test_a_post_that_failed_is_refused(service: TikTokStandIn, post: Post, why: str, again: str) -> None:
    notes = KeptNotes()
    standing = await a_place(service).send(post, "one", notes)
    for publish in service.publishes.values():
        publish.update(status="FAILED", fail_reason=why)
    failed = await a_place(service).look(post, "one", notes, standing.handle, SINCE)
    assert (failed.state, failed.again) == ("refused", again)


@pytest.mark.asyncio
async def test_a_publish_tiktok_no_longer_knows_is_unknown(service: TikTokStandIn, post: Post) -> None:
    standing = await a_place(service).look(post, "one", KeptNotes(), "@skyfacts/gone", SINCE)
    assert standing.state == "unknown"


@pytest.mark.asyncio
async def test_the_owners_address_and_the_numbers(service: TikTokStandIn, post: Post) -> None:
    place = a_place(service)
    video = service.add_video(post.title)
    handle = place.handle_at(f"https://www.tiktok.com/@skyfacts/video/{video}?is_from=1")
    assert handle == f"@skyfacts//{video}"
    assert (await place.look(post, "one", KeptNotes(), handle, SINCE)).state == "live"
    assert (await place.numbers(handle)).views == 0
    # The list shows public videos only, so one that is not in it may be there all the same.
    assert (await place.look(post, "one", KeptNotes(), "@skyfacts//999", SINCE)).state == "unknown"
    service.scope = "video.publish"
    service.forget_tokens()
    assert (await place.numbers(handle)).views is None


# --- Into the owner's inbox

INBOX = "/publish/inbox/video/init/"
INBOX_RIGHTS = "user.info.basic,user.info.profile,video.upload,video.list"


class InboxCase(TikTokCase):
    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self.service.scope = INBOX_RIGHTS

    def make(self) -> TikTok:
        return an_inbox(self.service)

    def writes(self) -> int:
        return sum(each.method == "PUT" or each.path.endswith(INBOX) for each in self.service.asked)

    async def finish(self) -> None:
        self.service.finish()
        self.service.owner_publishes()


def an_inbox(service: TikTokStandIn, **options: Any) -> TikTok:
    return TikTok({**service.settings, "TIKTOK_WAY": "inbox"}, test_url=service.url, **options)


@pytest.fixture
def inbox(service: TikTokStandIn) -> TikTokStandIn:
    service.scope = INBOX_RIGHTS
    return service


@pytest.mark.asyncio
async def test_the_inbox_way_keeps_the_rules_all_places_share(tmp_path: Path) -> None:
    made = 0

    def fresh() -> Any:
        nonlocal made
        made += 1
        return InboxCase(tmp_path / str(made))

    left_out = await check_place(lambda each: each.make(), fresh)
    assert left_out == ("taking down", "taking down in vain")


@pytest.mark.asyncio
async def test_the_yes_is_for_the_inbox_and_the_text_to_copy(inbox: TikTokStandIn, post: Post) -> None:
    place = an_inbox(inbox)
    assert (await place.check()).account == "@skyfacts, inbox"
    # TikTok's label does not travel either, so the text says it.
    assert place.shown(post).text == (
        "Why the sky is blue\n\nShort light waves scatter more than long ones.\n\n#science #BlueSky\n\nMade with AI.\n\n"
        "Footage: NASA, public domain."
    )
    assert "Made with AI." not in place.shown(post.model_copy(update={"made_with_ai": False})).text
    assert place.card.has_ai_label is False
    assert await place.problems(post) == ()


@pytest.mark.asyncio
async def test_a_draft_waits_for_its_owner_and_is_public_only_when_tiktok_says_so(
    inbox: TikTokStandIn, post: Post
) -> None:
    notes = KeptNotes()
    sent = await an_inbox(inbox).send(post, "one", notes)
    assert sent.state == "delivered" and not sent.waits_for_owner and notes.asked == 1
    inbox.finish()
    waits = await an_inbox(inbox).look(post, "one", notes, sent.handle, SINCE)
    assert (waits.state, waits.waits_for_owner, waits.who_can_see, waits.address) == ("delivered", True, None, None)
    for said in ("inbox of @skyfacts", "not public", "publish it", "copy", "`content base post show`", "label for AI"):
        assert said in str(waits.reason)
    inbox.owner_publishes(reviewed=False)
    done = await an_inbox(inbox).look(post, "one", notes, sent.handle, SINCE)
    assert (done.state, done.who_can_see) == ("live", None) and "not said that everyone can see it" in str(done.reason)
    (publish,) = inbox.publishes.values()
    publish["post_id"] = inbox.add_video("as the owner wrote it")
    seen = await an_inbox(inbox).look(post, "one", notes, sent.handle, SINCE)
    assert (seen.state, seen.who_can_see, seen.reason) == ("live", "everyone", None) and seen.address
    assert not any("/publish/video/init/" in each.path or "creator_info" in each.path for each in inbox.asked)


@pytest.mark.asyncio
async def test_a_draft_not_made_with_ai_is_not_to_be_labelled(inbox: TikTokStandIn, post: Post) -> None:
    by_hand = post.model_copy(update={"made_with_ai": False})
    notes = KeptNotes()
    sent = await an_inbox(inbox).send(by_hand, "one", notes)
    inbox.finish()
    waits = await an_inbox(inbox).look(by_hand, "one", notes, sent.handle, SINCE)
    assert waits.waits_for_owner and " AI" not in str(waits.reason)


@pytest.mark.asyncio
async def test_a_sixth_draft_waits_until_there_is_room(inbox: TikTokStandIn, post: Post) -> None:
    for number in range(5):
        assert (await an_inbox(inbox).send(post, str(number), KeptNotes())).state == "delivered"
    standing = await an_inbox(inbox).send(post, "six", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "later")
    assert "Five videos" in str(standing.reason) and "24 hours" in str(standing.reason)
    assert inbox.posts() == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["video.upload", "user.info.profile"])
async def test_the_inbox_way_needs_its_own_rights(inbox: TikTokStandIn, missing: str) -> None:
    inbox.scope = inbox.scope.replace(missing, "")
    usable = await an_inbox(inbox).check()
    assert usable.cause == "needs_setup" and missing in str(usable.problem)


@pytest.mark.asyncio
async def test_a_way_that_does_not_exist_needs_setup(service: TikTokStandIn) -> None:
    for way, problem in (("", False), ("direct", False), ("drafts", True)):
        place = TikTok({**service.settings, "TIKTOK_WAY": way}, test_url=service.url)
        usable = await place.check()
        assert (usable.cause == "needs_setup") is problem
    assert usable.problem == "TIKTOK_WAY has to be direct or inbox."


@pytest.mark.asyncio
async def test_a_post_can_be_asked_after_when_the_way_was_changed(service: TikTokStandIn, post: Post) -> None:
    service.scope = f"{INBOX_RIGHTS},video.publish"
    notes = KeptNotes()
    sent = await an_inbox(service).send(post, "one", notes)
    service.finish()
    direct = a_place(service)
    assert not direct.is_also("@skyfacts, inbox")  # nothing was asked yet, so nobody is known
    assert (await direct.look(post, "one", notes, sent.handle, SINCE)).waits_for_owner
    assert direct.is_also("@skyfacts, inbox") and not direct.is_also("@somebody, inbox")


def test_an_upload_address_outside_tiktok_is_refused() -> None:
    web = TikTok({})._web
    assert web.is_own("https://open-upload-va.tiktokapis.com/upload/?upload_id=1")
    assert not web.is_own("https://tiktokapis.com.evil.example/upload/")
    assert not web.is_own("http://open-upload.tiktokapis.com/upload/")


@pytest.mark.asyncio
async def test_a_last_part_that_never_left_made_no_post(
    service: TikTokStandIn, post: Post, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = a_place(service)
    ask = place._web.ask

    async def unreachable(method: str, address: str, **options: Any) -> Any:
        if method == "PUT":
            raise Trouble("TikTok could not be reached.")
        return await ask(method, address, **options)

    monkeypatch.setattr(place._web, "ask", unreachable)
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", KeptNotes())
    assert not broken.value.may_have_sent
