from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest

from salience.posting import rules
from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post, Words
from salience.posting.places.telegram import Telegram
from tests.support.place_contract import Case, check_place, check_slides, check_words
from tests.support.place_services import CutOff, KeptNotes, Reply, a_post
from tests.support.places import make_slides
from tests.support.telegram_service import CHANNEL_ID, TOKEN, TelegramStandIn, telegram_error

SINCE = datetime.now(UTC) - timedelta(hours=1)


@pytest.fixture
def service() -> Iterator[TelegramStandIn]:
    with TelegramStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def place(service: TelegramStandIn) -> Telegram:
    return a_place(service)


def a_place(service: TelegramStandIn, **changes: str) -> Telegram:
    return Telegram({**service.settings, **changes}, test_url=service.url, clock=lambda: service.now)


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path)


def some_words(*parts: str, **changes: Any) -> Words:
    fields: dict[str, Any] = {"language": "en", "made_with_ai": False, "who_can_see": "everyone", **changes}
    return Words(parts=parts or ("Bees dance.", "They tell the way.", "The others follow."), **fields)


def writes(service: TelegramStandIn) -> list[str]:
    return [asked.path.rsplit("/", 1)[1] for asked in service.asked if asked.method != "GET"]


class TelegramCase(Case):
    def __init__(self, folder: Path) -> None:
        self.service = TelegramStandIn()
        self.service.__enter__()
        self.post = a_post(folder, size=500)
        self.words = some_words()
        self.slides = make_slides(folder)
        self.secrets = (TOKEN,)

    def make(self) -> Telegram:
        return a_place(self.service)

    def posts(self) -> int:
        # An album is one post, though each of its pictures is a message.
        return len({one.get("media_group_id", number) for number, one in self.service.messages.items()})

    def writes(self) -> int:
        return len(writes(self.service))

    def is_live(self) -> bool:
        return True

    async def pass_time(self, seconds: float) -> None:
        self.service.pass_time(seconds)

    async def lose_answer(self) -> None:
        method = {"post": "/sendMessage", "thread": "/sendMessage", "slide post": "/sendMediaGroup"}.get(self.post.called, "/sendVideo")
        self.service.upset("POST", method, handled=True)

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        text = self.post.text if isinstance(self.post, Words) else self.post.title
        return f"https://t.me/SkyFacts/{self.service.add_post(text)}"

    async def other_account(self) -> None:
        self.service.chat = {**self.service.chat, "id": -1009999999999}  # the name now leads to another channel

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


@pytest.mark.asyncio
async def test_telegram_passes_what_every_place_must(tmp_path: Path) -> None:
    folders = iter(range(10_000))
    left_out = await check_place(lambda case: case.make(), lambda: TelegramCase(tmp_path / str(next(folders))))
    assert left_out == ("taking down", "taking down in vain", "numbers")


def test_its_card(place: Telegram) -> None:
    card = place.card
    assert (card.place_id, card.name, card.hosts) == ("telegram", "Telegram", ("api.telegram.org",))
    assert card.secrets == ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHANNEL")
    told = (card.same_key_seconds, card.can_take_down, card.gives_numbers, card.takes_picture)
    assert told == (0, False, False, True)
    assert card.limit("text_characters") == 1024 and card.limit("max_bytes") == 50_000_000
    assert card.limit("who_can_see") == ("everyone",)
    assert all(limit.checked_on >= date(2026, 12, 25) for limit in card.limits)


@pytest.mark.asyncio
async def test_check_names_the_channel_and_changes_nothing(service: TelegramStandIn, place: Telegram) -> None:
    assert (await place.check()).account == f"@skyfacts ({CHANNEL_ID})"
    service.chat = {"id": CHANNEL_ID, "type": "channel", "title": "Sky facts"}
    private = a_place(service, TELEGRAM_CHANNEL=str(CHANNEL_ID))
    assert (await private.check()).account == str(CHANNEL_ID)
    assert writes(service) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [{"TELEGRAM_BOT_TOKEN": ""}, {"TELEGRAM_CHANNEL": ""}, {"TELEGRAM_BOT_TOKEN": "1:a/../x"},
     {"TELEGRAM_CHANNEL": "skyfacts"}, {"TELEGRAM_CHANNEL": "12345"}],
)
async def test_settings_that_cannot_be_right_need_setup(service: TelegramStandIn, changes: dict[str, str]) -> None:
    usable = await a_place(service, **changes).check()
    assert usable.cause == "needs_setup" and usable.problem
    assert service.asked == []


@pytest.mark.asyncio
async def test_a_refused_token_channel_or_right_needs_setup(service: TelegramStandIn, place: Telegram) -> None:
    for other in (
        a_place(service, TELEGRAM_BOT_TOKEN="1:wrong"), a_place(service, TELEGRAM_CHANNEL="@elsewhere")
    ):
        assert (await other.check()).cause == "needs_setup"
    for member in ({"status": "member"}, {"status": "administrator", "can_post_messages": False}):
        service.member = member
        assert (await place.check()).cause == "needs_setup"
    service.member = {"status": "administrator", "can_post_messages": True}
    service.chat["type"] = "supergroup"
    assert (await place.check()).cause == "needs_setup"


@pytest.mark.asyncio
async def test_the_video_is_posted_silently_as_plain_text(
    service: TelegramStandIn, place: Telegram, post: Post
) -> None:
    notes = KeptNotes()
    standing = await place.send(post, "one", notes)
    assert (standing.state, standing.handle, standing.who_can_see) == ("live", "@skyfacts/1", "everyone")
    assert standing.address == "https://t.me/skyfacts/1"
    (sent,) = service.messages.values()
    assert sent["caption"] == place.shown(post).text == (
        "Why the sky is blue\n\nShort light waves scatter more than long ones.\n\n#science #BlueSky\n\n"
        "Made with AI.\n\nFootage: NASA, public domain."
    )
    assert (sent["disable_notification"], sent["supports_streaming"], sent["duration"]) == ("true", "true", "42")
    assert sent["video"] == post.video.read_bytes()
    assert post.picture is not None and sent["cover"] == post.picture.read_bytes()
    assert writes(service) == ["sendVideo"] and notes.written == ["sent", "post"]


@pytest.mark.asyncio
async def test_a_private_channel_has_its_own_addresses(service: TelegramStandIn, post: Post) -> None:
    service.chat = {"id": CHANNEL_ID, "type": "channel", "title": "Sky facts"}
    private = a_place(service, TELEGRAM_CHANNEL=str(CHANNEL_ID))
    standing = await private.send(post, "one", KeptNotes())
    assert (standing.handle, standing.who_can_see) == (f"{CHANNEL_ID}/1", None)
    assert standing.address == "https://t.me/c/1234567890/1"
    assert private.handle_at(standing.address) == standing.handle
    assert private.handle_at("https://t.me/c/999/1") is None and private.handle_at("https://t.me/x/1") is None


def test_the_length_is_counted_as_telegram_does(place: Telegram, post: Post) -> None:
    long = post.model_copy(update={"title": "🐝" * 300, "text": "x" * 500, "tags": (), "credits": "y"})
    shown = place.shown(long)
    assert shown.text_length == len(shown.text) + 300
    broken = rules.problems(place.card, long, sent_last_day=0, shown=shown)
    assert any("Telegram allows 1,024" in said for said in broken)
    assert long.credits in shown.text


@pytest.mark.asyncio
async def test_a_name_that_could_be_told_of_the_post_is_a_problem(place: Telegram, post: Post) -> None:
    named = post.model_copy(update={"credits": "Music by @somebody"})
    assert await place.problems(named) == ("The text may name someone with @, and Telegram could tell them.",)
    assert await place.problems(post.model_copy(update={"credits": "mail me@sky.example"})) == ()


@pytest.mark.asyncio
async def test_what_is_not_a_picture_or_is_too_big_is_a_problem(place: Telegram, post: Post) -> None:
    assert post.picture is not None
    post.picture.write_bytes(b"\xff\xd8\xff" + b"0" * 10_000_000)
    assert await place.problems(post) == ("The picture has more than the 10 MB that Telegram allows.",)
    post.picture.write_bytes(b"GIF89a")
    assert await place.problems(post) == ("The picture is not a JPEG or PNG file.",)


@pytest.mark.asyncio
async def test_a_lost_answer_is_never_sent_again(service: TelegramStandIn, place: Telegram, post: Post) -> None:
    notes = KeptNotes()
    service.upset("POST", "/sendVideo", handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", notes)
    assert broken.value.may_have_sent
    for standing in (await place.send(post, "one", notes), await place.look(post, "one", notes, None, SINCE)):
        assert standing.state == "unknown" and standing.reason
    assert writes(service) == ["sendVideo"]


@pytest.mark.asyncio
async def test_a_program_that_died_after_the_answer_finds_the_post(
    service: TelegramStandIn, place: Telegram, post: Post
) -> None:
    notes = KeptNotes(die_after="post")
    with pytest.raises(CutOff):
        await place.send(post, "one", notes)
    assert (await a_place(service).send(post, "one", notes)).handle == "@skyfacts/1"
    assert writes(service) == ["sendVideo"]


@pytest.mark.asyncio
async def test_a_video_that_telegram_posts_later_has_no_number_yet(
    service: TelegramStandIn, place: Telegram, post: Post
) -> None:
    service.schedules = True
    notes = KeptNotes()
    standing = await place.send(post, "one", notes)
    assert (standing.state, standing.handle) == ("unknown", None)
    assert (await place.send(post, "one", notes)).state == "unknown"
    assert writes(service) == ["sendVideo"]


@pytest.mark.asyncio
async def test_a_pause_is_passed_on_and_the_video_can_go_later(
    service: TelegramStandIn, place: Telegram, post: Post
) -> None:
    notes = KeptNotes()
    service.upset("POST", "/sendVideo", telegram_error(429, "Too Many Requests", retry_after=35))
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", notes)
    assert (broken.value.wait_seconds, broken.value.may_have_sent) == (35, False)
    assert (await place.send(post, "one", notes)).state == "live"


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "again"), [(400, "later"), (413, "never")])
async def test_a_clear_no_is_a_refusal_and_nothing_is_there(
    service: TelegramStandIn, place: Telegram, post: Post, status: int, again: str
) -> None:
    notes = KeptNotes()
    service.upset("POST", "/sendVideo", telegram_error(status, "telegram-hush-token"))
    standing = await place.send(post, "one", notes)
    assert (standing.state, standing.again) == ("refused", again)
    assert "hush" not in str(standing)
    assert (await place.look(post, "one", notes, None, SINCE)).state == "not_there"


@pytest.mark.asyncio
async def test_an_error_page_after_the_video_went_out_may_have_posted(
    service: TelegramStandIn, place: Telegram, post: Post
) -> None:
    service.upset("POST", "/sendVideo", Reply(400, b"<html>nginx</html>"), handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await place.send(post, "one", KeptNotes())
    assert broken.value.may_have_sent


@pytest.mark.asyncio
async def test_told_no_nothing_is_uploaded(service: TelegramStandIn, place: Telegram, post: Post) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=True)
    with pytest.raises(NotAllowedNow):
        await place.send(post, "one", notes)
    assert writes(service) == [] and notes.written == []


@pytest.mark.asyncio
async def test_what_is_not_offered_is_said(service: TelegramStandIn, place: Telegram, post: Post) -> None:
    assert (await place.send(post.model_copy(update={"who_can_see": "only_me"}), "one", KeptNotes())).state == "refused"
    assert (await place.remove("@skyfacts/1")).state == "unknown"
    numbers = await place.numbers("@skyfacts/1")
    assert (numbers.views, numbers.likes, numbers.read_at) == (None, None, service.now)
    assert writes(service) == []


@pytest.mark.asyncio
async def test_the_token_is_never_said_or_logged(
    service: TelegramStandIn, place: Telegram, post: Post, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    notes = KeptNotes()
    said = [repr(place)]
    service.upset("POST", "/sendVideo")
    for _ in range(2):
        try:
            said.append(str(await place.send(post, "one", notes)))
        except PlaceBroken as broken:
            assert broken.__cause__ is None
            said.append(repr(broken))
    assert "hush" not in "".join(said) + str(notes.kept) + caplog.text


# --- Words


@pytest.mark.asyncio
async def test_telegram_passes_what_every_place_with_words_must(tmp_path: Path) -> None:
    folders = iter(range(10_000))
    left_out = await check_words(lambda case: case.make(), lambda: TelegramCase(tmp_path / str(next(folders))))
    assert left_out == ("taking down", "taking down in vain", "numbers")


def test_its_card_takes_words_without_threads(place: Telegram) -> None:
    assert (place.card.takes_text, place.card.takes_threads) == (True, False)
    (limit,) = (limit for limit in place.card.limits if limit.name == "post_characters")
    assert (limit.value, limit.source_url) == (4096, "https://core.telegram.org/bots/api#sendmessage")


@pytest.mark.asyncio
async def test_all_parts_go_out_as_one_silent_plain_message(service: TelegramStandIn, place: Telegram) -> None:
    notes = KeptNotes()
    words = some_words("Bees *dance* & <b>sing</b>.", "See https://bees.example/?a=1&b=2")
    standing = await place.send_words(words, "one", notes)
    assert (standing.state, standing.handle, standing.who_can_see) == ("live", "@skyfacts/1", "everyone")
    assert standing.address == "https://t.me/skyfacts/1"
    # Nothing about link previews: they are as Telegram makes them. And no parse_mode, so no letter is markup.
    assert parse_qs(service.asked[-1].body.decode()) == {
        "chat_id": ["@SkyFacts"],
        "text": ["Bees *dance* & <b>sing</b>.\n\nSee https://bees.example/?a=1&b=2"],
        "disable_notification": ["true"],
    }
    assert place.shown_words(words).parts == (service.messages[1]["text"],) == (words.text,)
    assert writes(service) == ["sendMessage"] and notes.written == ["sent", "post"]


def test_words_made_with_ai_say_so_at_the_end(place: Telegram) -> None:
    shown = place.shown_words(some_words("Bees dance.", "They tell the way.", made_with_ai=True))
    assert shown.parts == ("Bees dance.\n\nThey tell the way.\n\nMade with AI.",)
    assert shown.lengths == (len(shown.parts[0]),)


def test_words_have_a_limit_of_their_own_counted_as_telegram_does(place: Telegram) -> None:
    def broken(words: Words) -> tuple[str, ...]:
        return rules.problems(place.card, words, sent_last_day=0, shown=place.shown_words(words))

    assert broken(some_words("🐝" * 2048)) == ()
    assert broken(some_words("🐝" * 2048 + "x")) == ("The post is 4,097 characters long; Telegram allows 4,096.",)
    (said,) = broken(some_words("x" * 4090, made_with_ai=True))
    assert "4,105 characters" in said


@pytest.mark.asyncio
async def test_words_that_name_someone_are_a_problem(place: Telegram) -> None:
    named = some_words("Bees dance.", "Ask @somebody.")
    assert await place.words_problems(named) == ("The text may name someone with @, and Telegram could tell them.",)
    assert await place.words_problems(some_words("Mail me@sky.example")) == ()


@pytest.mark.asyncio
async def test_a_lost_answer_to_words_is_never_sent_again(service: TelegramStandIn, place: Telegram) -> None:
    notes, words = KeptNotes(), some_words()
    service.upset("POST", "/sendMessage", handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await place.send_words(words, "one", notes)
    assert broken.value.may_have_sent
    for standing in (
        await place.send_words(words, "one", notes), await place.look_words(words, "one", notes, None, SINCE)
    ):
        assert standing.state == "unknown" and standing.reason
    assert writes(service) == ["sendMessage"]


@pytest.mark.asyncio
async def test_a_no_to_words_does_not_speak_of_a_video(service: TelegramStandIn, place: Telegram) -> None:
    notes, words = KeptNotes(), some_words()
    service.upset("POST", "/sendMessage", telegram_error(400, "Bad Request: telegram-hush-token"))
    standing = await place.send_words(words, "one", notes)
    assert (standing.state, standing.reason) == ("refused", "Telegram did not accept the post.")
    assert (await place.look_words(words, "one", notes, None, SINCE)).state == "not_there"
    service.schedules = True
    later = await place.send_words(words, "one", notes)
    assert later.state == "unknown" and later.reason is not None and "video" not in later.reason


@pytest.mark.asyncio
async def test_words_that_are_not_for_everyone_are_refused(service: TelegramStandIn, place: Telegram) -> None:
    assert (await place.send_words(some_words(who_can_see="only_me"), "one", KeptNotes())).state == "refused"
    assert writes(service) == []


# --- Slides


@pytest.mark.asyncio
async def test_telegram_passes_what_every_place_with_slides_must(tmp_path: Path) -> None:
    folders = iter(range(10_000))
    left_out = await check_slides(lambda case: case.make(), lambda: TelegramCase(tmp_path / str(next(folders))))
    assert left_out == ("taking down", "taking down in vain", "numbers")


@pytest.mark.asyncio
async def test_slides_are_an_album_with_its_words_under_the_first(place: Telegram, service: TelegramStandIn, tmp_path: Path) -> None:
    slides = make_slides(tmp_path, *(f"Slide {number}" for number in range(10)), text="Bees <b>dance</b>.")
    card = place.card
    assert (card.takes_slides, card.limit("slides"), card.limit("slides_characters"), card.limit("slide_bytes")) == (True, 10, 1024, 10_000_000)
    standing = await place.send_slides(slides, "one", KeptNotes())
    assert (standing.state, standing.address) == ("live", "https://t.me/skyfacts/1")
    messages = list(service.messages.values())
    assert [one["photo"] for one in messages] == [one.file.read_bytes() for one in slides.slides]
    assert [one["caption"] for one in messages] == ["Bees <b>dance</b>.\n\nMade with AI.", *[None] * 9]


@pytest.mark.asyncio
async def test_a_lost_answer_to_an_album_is_unknown_and_never_sent_again(place: Telegram, service: TelegramStandIn, tmp_path: Path) -> None:
    slides, notes = make_slides(tmp_path), KeptNotes()
    service.upset("POST", "/sendMediaGroup", handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await place.send_slides(slides, "one", notes)
    assert broken.value.may_have_sent
    assert (await place.send_slides(slides, "one", notes)).state == "unknown"
    assert (await place.look_slides(slides, "one", notes, None, SINCE)).state == "unknown"
    assert writes(service) == ["sendMediaGroup"]


@pytest.mark.asyncio
async def test_a_refused_album_or_one_for_later_is_told(place: Telegram, service: TelegramStandIn, tmp_path: Path) -> None:
    service.upset("POST", "/sendMediaGroup", telegram_error(400, "Bad Request: something"))
    refused = await place.send_slides(make_slides(tmp_path), "one", KeptNotes())
    assert (refused.state, refused.reason) == ("refused", "Telegram did not accept the slides.")
    service.schedules = True
    later = await place.send_slides(make_slides(tmp_path), "two", KeptNotes())
    assert later.state == "unknown" and "will post the slides later" in (later.reason or "")


@pytest.mark.asyncio
async def test_what_an_album_cannot_have_is_told_before(place: Telegram, tmp_path: Path) -> None:
    slides = make_slides(tmp_path, text="Thanks @somebody_there")
    slides.slides[1].file.write_bytes(b"no picture")
    assert await place.slides_problems(slides) == (
        "The text may name someone with @, and Telegram could tell them.", "The picture of slide 2 is not a JPEG file.",
    )
