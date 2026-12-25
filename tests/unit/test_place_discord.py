from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.posting import rules
from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post, Words
from salience.posting.places.discord import Discord, _as_written
from tests.support.discord_service import TOKEN, WEBHOOK_ID, DiscordStandIn, discord_error
from tests.support.place_contract import Case, check_place, check_words
from tests.support.places import make_words
from tests.support.place_services import CutOff, KeptNotes, Reply, a_post

SINCE = datetime.now(UTC) - timedelta(hours=1)


@pytest.fixture
def service() -> Iterator[DiscordStandIn]:
    with DiscordStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def place(service: DiscordStandIn) -> Discord:
    return a_place(service)


def a_place(service: DiscordStandIn, **changes: str) -> Discord:
    return Discord({**service.settings, **changes}, test_url=service.url, clock=lambda: service.now)


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path)


def some_words(*parts: str, **changes: Any) -> Words:
    fields: dict[str, Any] = {"language": "en", "made_with_ai": False, "who_can_see": "everyone", **changes}
    return Words(parts=parts or ("Bees dance.", "They tell the way.", "The others follow."), **fields)


def writes(service: DiscordStandIn) -> list[str]:
    return [asked.method for asked in service.asked if asked.method != "GET"]


def address(service: DiscordStandIn, message: str) -> str:
    return f"https://discord.com/channels/{service.guild_id}/{service.channel_id}/{message}"


class DiscordCase(Case):
    def __init__(self, folder: Path) -> None:
        self.service = DiscordStandIn()
        self.service.__enter__()
        self.post = a_post(folder, size=500)
        self.words = some_words()
        self.secrets = (TOKEN,)

    def make(self) -> Discord:
        return a_place(self.service)

    def posts(self) -> int:
        return len(self.service.messages)

    def writes(self) -> int:
        return len(writes(self.service))

    def is_live(self) -> bool:
        return True

    async def pass_time(self, seconds: float) -> None:
        self.service.pass_time(seconds)

    async def lose_answer(self) -> None:
        self.service.upset("POST", TOKEN, handled=True)

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        text = self.post.text if isinstance(self.post, Words) else self.post.title
        return address(self.service, self.service.add_post(text, own=False))

    async def other_account(self) -> None:
        self.service.channel_id = "300000000000000000"  # the webhook was moved to another channel

    async def keep_removed(self) -> None:
        self.service.keep_deleted = True

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


@pytest.mark.asyncio
async def test_discord_passes_what_every_place_must(tmp_path: Path) -> None:
    folders = iter(range(10_000))
    left_out = await check_place(lambda case: case.make(), lambda: DiscordCase(tmp_path / str(next(folders))))
    assert left_out == ("numbers",)


def test_its_card(place: Discord) -> None:
    card = place.card
    assert (card.place_id, card.name, card.hosts) == ("discord", "Discord", ("discord.com",))
    assert card.secrets == ("DISCORD_WEBHOOK",)
    told = (card.same_key_seconds, card.can_take_down, card.gives_numbers, card.takes_picture)
    assert told == (0, True, False, False)
    assert card.limit("text_characters") == 2000 and card.limit("max_bytes") == 20 * 1024 * 1024
    assert card.limit("who_can_see") == ("everyone",)
    assert all(limit.checked_on == date(2026, 12, 25) for limit in card.limits)


@pytest.mark.asyncio
async def test_check_names_the_channel_and_webhook(service: DiscordStandIn, place: Discord) -> None:
    usable = await place.check()
    assert usable.account == f"channel {service.channel_id}, webhook {WEBHOOK_ID}"
    assert writes(service) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "webhook",
    ["", "https://elsewhere.example/api/webhooks/1/a", "http://discord.com/api/webhooks/1/a",
     "https://discord.com.evil.example/api/webhooks/1/a", "https://discord.com/api/webhooks/1/..",
     "https://discord.com/api/webhooks/1/a?thread_id=1", "https://discord.com/channels/1/2"],
)
async def test_an_address_that_cannot_be_right_needs_setup(service: DiscordStandIn, webhook: str) -> None:
    usable = await a_place(service, DISCORD_WEBHOOK=webhook).check()
    assert usable.cause == "needs_setup" and usable.problem
    assert service.asked == []


@pytest.mark.asyncio
async def test_a_versioned_address_is_taken_too(service: DiscordStandIn) -> None:
    named = service.settings["DISCORD_WEBHOOK"].replace("/api/", "/api/v10/")
    assert (await a_place(service, DISCORD_WEBHOOK=named).check()).problem is None


@pytest.mark.asyncio
async def test_a_webhook_that_is_gone_needs_setup(service: DiscordStandIn, place: Discord) -> None:
    for reply in (discord_error(401, 50027, "Invalid Webhook Token"), discord_error(404, 10015, "Unknown Webhook")):
        service.upset("GET", TOKEN, reply)
        assert (await place.check()).cause == "needs_setup"


@pytest.mark.asyncio
async def test_the_video_is_posted_without_notifying_anyone(
    service: DiscordStandIn, place: Discord, post: Post
) -> None:
    notes = KeptNotes()
    standing = await place.send(post, "one", notes)
    (number, message), = service.messages.items()
    assert standing.state == "live"
    assert standing.handle == f"{service.guild_id}/{service.channel_id}/{number}"
    assert standing.address == address(service, number)
    assert standing.who_can_see is None
    assert message["content"] == place.shown(post).text == (
        "Why the sky is blue\n\nShort light waves scatter more than long ones.\n\nMade with AI.\n\n"
        "Footage: NASA, public domain."
    )
    assert message["video"] == post.video.read_bytes()
    assert writes(service) == ["POST"] and notes.written == ["sent", "post"]


def test_a_text_that_is_too_long_keeps_its_credits(place: Discord, post: Post) -> None:
    long = post.model_copy(update={"text": "x" * 1990})
    shown = place.shown(long)
    assert long.credits in shown.text
    broken = rules.problems(place.card, long, sent_last_day=0, shown=shown)
    assert any("Discord allows 2,000" in said for said in broken)


@pytest.mark.asyncio
async def test_a_lost_answer_is_never_sent_again(service: DiscordStandIn, place: Discord, post: Post) -> None:
    notes = KeptNotes()
    service.upset("POST", TOKEN, handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", notes)
    assert broken.value.may_have_sent
    for standing in (await place.send(post, "one", notes), await place.look(post, "one", notes, None, SINCE)):
        assert standing.state == "unknown" and standing.reason
    assert writes(service) == ["POST"]


@pytest.mark.asyncio
async def test_a_program_that_died_after_the_answer_finds_the_post(
    service: DiscordStandIn, place: Discord, post: Post
) -> None:
    notes = KeptNotes(die_after="post")
    with pytest.raises(CutOff):
        await place.send(post, "one", notes)
    assert (await a_place(service).send(post, "one", notes)).state == "live"
    assert writes(service) == ["POST"]


@pytest.mark.asyncio
async def test_not_there_only_when_discord_says_so_for_its_own_channel(
    service: DiscordStandIn, place: Discord, post: Post
) -> None:
    handle = (await place.send(post, "one", KeptNotes())).handle
    assert handle is not None
    for reply in (Reply(404, b"<html></html>"), discord_error(404, 0, "404: Not Found")):
        service.upset("GET", handle.rsplit("/", 1)[1], reply)
        with pytest.raises(PlaceBroken):
            await place.look(post, "one", KeptNotes(), handle, SINCE)
    was = service.channel_id
    service.channel_id = "300000000000000000"
    assert (await place.look(post, "one", KeptNotes(), handle, SINCE)).state == "unknown"
    service.channel_id = was
    service.messages.clear()
    assert (await place.look(post, "one", KeptNotes(), handle, SINCE)).state == "not_there"


@pytest.mark.asyncio
async def test_removal_is_said_only_when_it_is_gone(service: DiscordStandIn, place: Discord, post: Post) -> None:
    handle = (await place.send(post, "one", KeptNotes())).handle
    assert handle is not None
    service.keep_deleted = True
    still = await place.remove(handle)
    assert (still.state, still.reason) == ("live", "Discord still has the post.")
    service.keep_deleted = False
    assert (await place.remove(handle)).state == "removed"
    assert (await place.remove(handle)).state == "removed"
    assert service.messages == {}


def test_only_addresses_of_messages_are_posts(place: Discord) -> None:
    assert place.handle_at("https://discord.com/channels/1/2/3") == "1/2/3"
    for other in ("", "https://discord.com/channels/1/2", "https://discord.com/channels/@me/2/3",
                  "https://elsewhere.example/channels/1/2/3", "http://discord.com/channels/1/2/3"):
        assert place.handle_at(other) is None


@pytest.mark.asyncio
async def test_a_pause_is_passed_on(service: DiscordStandIn, place: Discord, post: Post) -> None:
    notes = KeptNotes()
    service.upset("POST", TOKEN, Reply(429, b'{"message": "You are being rate limited.", "retry_after": 64.57}'))
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", notes)
    assert (broken.value.wait_seconds, broken.value.may_have_sent) == (64.57, False)
    assert (await place.send(post, "one", notes)).state == "live"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reply", "again"),
    [(discord_error(413, 40005, "too large"), "never"), (discord_error(400, 220001, "forum"), "never"),
     (discord_error(400, 200000, "automod"), "never")],
)
async def test_a_clear_no_is_a_refusal_and_nothing_is_there(
    service: DiscordStandIn, place: Discord, post: Post, reply: Reply, again: str
) -> None:
    notes = KeptNotes()
    service.upset("POST", TOKEN, reply)
    standing = await place.send(post, "one", notes)
    assert (standing.state, standing.again) == ("refused", again)
    assert (await place.look(post, "one", notes, None, SINCE)).state == "not_there"


@pytest.mark.asyncio
async def test_told_no_nothing_is_uploaded(service: DiscordStandIn, place: Discord, post: Post) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow):
        await place.send(post, "one", notes)
    assert writes(service) == [] and notes.written == []


@pytest.mark.asyncio
async def test_the_address_of_the_webhook_is_never_said_or_logged(
    service: DiscordStandIn, place: Discord, post: Post, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    notes = KeptNotes()
    said = [repr(place), str(await place.check())]
    service.upset("POST", TOKEN)
    for _ in range(2):
        try:
            said.append(str(await place.send(post, "one", notes)))
        except PlaceBroken as broken:
            said.append(repr(broken) + str(broken.__cause__))
    assert "hush" not in "".join(said) + str(notes.kept) + caplog.text


# --- Words


@pytest.mark.asyncio
async def test_discord_passes_what_every_place_with_words_must(tmp_path: Path) -> None:
    folders = iter(range(10_000))
    left_out = await check_words(lambda case: case.make(), lambda: DiscordCase(tmp_path / str(next(folders))))
    assert left_out == ("numbers",)


def test_its_card_takes_words_without_threads(place: Discord) -> None:
    assert (place.card.takes_text, place.card.takes_threads) == (True, False)
    (limit,) = (limit for limit in place.card.limits if limit.name == "post_characters")
    assert limit.value == 2000
    assert limit.source_url == "https://docs.discord.com/developers/resources/webhook#execute-webhook"


@pytest.mark.asyncio
async def test_all_parts_go_out_as_one_message_that_pings_nobody(service: DiscordStandIn, place: Discord) -> None:
    notes = KeptNotes()
    words = some_words("Bees dance, @everyone.", "See https://bees.example/")
    standing = await place.send_words(words, "one", notes)
    (number, message), = service.messages.items()
    assert (standing.state, standing.handle) == ("live", f"{service.guild_id}/{service.channel_id}/{number}")
    assert standing.address == address(service, number)
    (sent,) = (asked for asked in service.asked if asked.method == "POST")
    assert sent.query == {"wait": "true"} and sent.headers["content-type"] == "application/json"
    assert json.loads(sent.body) == {
        "content": "Bees dance, @everyone.\n\nSee https://bees.example/",
        "allowed_mentions": {"parse": []},
        "flags": 1 << 12,  # no ping; the preview of a link stays, unlike under a video
    }
    assert place.shown_words(words).parts == (message["content"],) == (words.text,)
    assert notes.written == ["sent", "post"]
    assert await place.words_problems(words) == ()


def test_words_made_with_ai_say_so_at_the_end(place: Discord) -> None:
    shown = place.shown_words(some_words("Bees dance.", "They tell the way.", made_with_ai=True))
    assert shown.parts == ("Bees dance.\n\nThey tell the way.\n\nMade with AI.",)
    assert shown.lengths == (len(shown.parts[0]),)


def test_a_thread_that_is_too_long_for_one_message_is_a_problem(place: Discord) -> None:
    def broken(words: Words) -> tuple[str, ...]:
        return rules.problems(place.card, words, sent_last_day=0, shown=place.shown_words(words))

    assert broken(some_words("🐝" * 1000)) == ()
    assert broken(some_words("x" * 1000, "y" * 999)) == (
        "The post is 2,001 characters long; Discord allows 2,000, "
        "and it has no threads, so all parts are one post there.",
    )


@pytest.mark.asyncio
async def test_a_lost_answer_to_words_is_never_sent_again(service: DiscordStandIn, place: Discord) -> None:
    notes, words = KeptNotes(), some_words()
    service.upset("POST", TOKEN, handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await place.send_words(words, "one", notes)
    assert broken.value.may_have_sent
    for standing in (
        await place.send_words(words, "one", notes), await place.look_words(words, "one", notes, None, SINCE)
    ):
        assert standing.state == "unknown" and standing.reason
    assert writes(service) == ["POST"]


@pytest.mark.asyncio
async def test_words_that_automatic_moderation_blocks_are_refused(service: DiscordStandIn, place: Discord) -> None:
    notes, words = KeptNotes(), some_words()
    service.upset("POST", TOKEN, discord_error(400, 200000, "automod"))
    standing = await place.send_words(words, "one", notes)
    assert (standing.state, standing.again) == ("refused", "never")
    assert (await place.look_words(words, "one", notes, None, SINCE)).state == "not_there"


@pytest.mark.asyncio
async def test_words_that_are_not_for_everyone_are_refused(service: DiscordStandIn, place: Discord) -> None:
    assert (await place.send_words(some_words(who_can_see="only_me"), "one", KeptNotes())).state == "refused"
    assert writes(service) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("words", "sent"),
    [
        ("*bees* __dance__ `so` ||here|| ~~there~~", r"\*bees\* \_\_dance\_\_ \`so\` \|\|here\|\| \~\~there\~\~"),
        ("Read [our report](https://bees.example/a_b_c)", r"Read \[our report\](https://bees.example/a_b_c)"),
        ("# One\n- two\n3. three\n> four\n-# five", "\\# One\n\\- two\n3\\. three\n\\> four\n\\-# five"),
        ("Bees dance - a lot, at 3.5 metres. #bees", "Bees dance - a lot, at 3.5 metres. #bees"),
        ("<@123> back\\slash", "\\<@123> back\\\\slash"),
    ],
)
async def test_discord_makes_nothing_out_of_the_letters(words: str, sent: str) -> None:
    """The yes was for the letters as they are."""
    assert _as_written(words) == sent
    shown = Discord({}).shown_words(make_words(words))
    assert shown.parts == (words,) and shown.lengths == (len(sent),)
