from __future__ import annotations

import base64
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken, Post
from salience.posting.places.pinterest import Pinterest
from tests.support.pinterest_service import PinterestStandIn, pinterest_error
from tests.support.place_contract import Case, check_place
from tests.support.place_services import JPEG, CutOff, KeptNotes, Reply, a_post

SINCE = datetime.now(UTC) - timedelta(hours=1)


def a_place(service: PinterestStandIn, **changes: str) -> Pinterest:
    settings = {**service.settings, **changes}
    return Pinterest(settings, test_url=service.url, pause_seconds=0.001, clock=lambda: service.now)


class PinterestCase(Case):
    def __init__(self, folder: Path) -> None:
        self.post: Post = a_post(folder, size=500)
        self.service = PinterestStandIn()
        self.service.__enter__()
        self.service.looks_until_ready = 1
        self.secrets = (self.service.settings["PINTEREST_TOKEN"],)

    def make(self) -> Pinterest:
        return a_place(self.service)

    def posts(self) -> int:
        return len(self.service.pins)

    def writes(self) -> int:
        return sum(each.method != "GET" for each in self.service.asked)

    def is_live(self) -> bool:
        return True  # The video is ready before the pin is made.

    async def pass_time(self, seconds: float) -> None:
        self.service.now += timedelta(seconds=seconds)

    async def lose_answer(self) -> None:
        self.service.upset("POST", "/v5/pins", handled=True)

    async def go_down(self) -> None:
        self.service.down = True

    async def look_alike(self) -> str:
        return f"https://www.pinterest.com/pin/{self.service.add_pin(self.post.title)}/"

    async def other_account(self) -> None:
        self.service.username = "somebody"

    async def keep_removed(self) -> None:
        self.service.keep_deleted = True

    async def forget_numbers(self) -> None:
        self.service.metrics = {}

    async def close(self) -> None:
        self.service.__exit__(None, None, None)


@pytest.mark.asyncio
async def test_pinterest_keeps_the_rules_all_places_share(tmp_path: Path) -> None:
    made = 0

    def fresh() -> Any:
        nonlocal made
        made += 1
        return PinterestCase(tmp_path / str(made))

    # It promises nothing for a second call, so the suite has no time of a key to hold it to and names nothing.
    assert await check_place(lambda each: each.make(), fresh) == ()


@pytest.fixture
def service() -> Iterator[PinterestStandIn]:
    with PinterestStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def post(tmp_path: Path) -> Post:
    return a_post(tmp_path)


def test_its_card(service: PinterestStandIn) -> None:
    card = a_place(service).card
    assert card.secrets == ("PINTEREST_TOKEN", "PINTEREST_BOARD")
    assert card.same_key_seconds == 0 and card.has_ai_label and card.takes_picture
    assert (card.limit("title_characters"), card.limit("text_characters")) == (100, 800)
    assert (card.limit("min_seconds"), card.limit("max_seconds")) == (4, 300)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"PINTEREST_TOKEN": ""},
        {"PINTEREST_BOARD": ""},
        {"PINTEREST_BOARD": "my board"},
        {"PINTEREST_BOARD": "111"},
        {"PINTEREST_TOKEN": "wrong"},
    ],
)
async def test_what_is_missing_or_refused_needs_setup(service: PinterestStandIn, changes: dict[str, str]) -> None:
    usable = await a_place(service, **changes).check()
    assert usable.cause == "needs_setup" and usable.problem


@pytest.mark.asyncio
async def test_the_account_names_the_board(service: PinterestStandIn) -> None:
    assert (await a_place(service).check()).account == "@skyfacts, board 549755885175"


@pytest.mark.asyncio
async def test_what_is_posted(service: PinterestStandIn, post: Post) -> None:
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert standing.state == "live"
    (pin,) = service.pins.values()
    assert standing.handle == f"skyfacts/{pin['id']}"
    assert standing.address == f"https://www.pinterest.com/pin/{pin['id']}/"
    assert pin["title"] == post.title
    assert pin["description"] == f"{post.text}\n\n#science #BlueSky\n\n{post.credits}"
    assert pin["ai_disclosures"] == {"values": ["AI_MODIFIED"]}
    source = pin["media_source"]
    assert base64.b64decode(source["cover_image_data"]) == JPEG
    assert source["cover_image_content_type"] == "image/jpeg"
    assert service.media[source["media_id"]]["content"] == post.video.read_bytes()


@pytest.mark.asyncio
async def test_the_storage_gets_every_field_as_given(service: PinterestStandIn, post: Post) -> None:
    await a_place(service).send(post, "one", KeptNotes())
    (upload,) = [asked for asked in service.asked if asked.path == "/upload"]
    assert b'name="Content-Type"\r\n\r\nmultipart/form-data\r\n' in upload.body
    assert "authorization" not in upload.headers


@pytest.mark.asyncio
async def test_without_a_picture_a_frame_is_the_cover(service: PinterestStandIn, post: Post) -> None:
    post = post.model_copy(update={"picture": None, "made_with_ai": False})
    await a_place(service).send(post, "one", KeptNotes())
    (pin,) = service.pins.values()
    assert pin["media_source"]["cover_image_key_frame_time"] == 1 and "ai_disclosures" not in pin


@pytest.mark.asyncio
async def test_a_name_with_at_is_refused_beforehand(service: PinterestStandIn, post: Post) -> None:
    said = await a_place(service).problems(post.model_copy(update={"text": "Thanks @nasa"}))
    assert any("@" in problem for problem in said)


@pytest.mark.asyncio
@pytest.mark.parametrize(("privacy", "who"), [("PUBLIC", "only_me"), ("SECRET", "everyone"), ("PROTECTED", "everyone")])
async def test_the_board_says_who_can_see(service: PinterestStandIn, post: Post, privacy: str, who: str) -> None:
    service.privacy = privacy
    post = post.model_copy(update={"who_can_see": who})
    assert await a_place(service).problems(post)
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert standing.state == "refused" and not service.media


@pytest.mark.asyncio
async def test_a_pin_is_called_public_only_when_the_owner_says_that_the_app_has_standard_access(
    service: PinterestStandIn, post: Post
) -> None:
    """A pin made with trial access is seen by its creator alone, and nothing in Pinterest's answers tells of it."""
    for access in ("", "trial"):
        notes = KeptNotes()
        place = a_place(service, PINTEREST_ACCESS=access)
        sent = await place.send(post, "one", notes)
        for standing in (sent, await place.look(post, "one", notes, sent.handle, SINCE)):
            assert (standing.state, standing.who_can_see) == ("live", None)
            assert "trial access" in str(standing.reason) and "PINTEREST_ACCESS" in str(standing.reason)
    sent = await a_place(service, PINTEREST_ACCESS="standard").send(post, "two", KeptNotes())
    assert (sent.state, sent.who_can_see, sent.reason) == ("live", "everyone", None)


@pytest.mark.asyncio
async def test_a_secret_board_is_only_me(service: PinterestStandIn, post: Post) -> None:
    service.privacy = "SECRET"
    post = post.model_copy(update={"who_can_see": "only_me"})
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert (standing.state, standing.who_can_see, standing.reason) == ("live", "only_me", None)


@pytest.mark.asyncio
async def test_a_lost_answer_is_never_sent_again(service: PinterestStandIn, post: Post) -> None:
    notes = KeptNotes()
    service.upset("POST", "/v5/pins", handled=True)
    with pytest.raises(PlaceBroken) as broken:
        await a_place(service).send(post, "one", notes)
    assert broken.value.may_have_sent
    for standing in (
        await a_place(service).look(post, "one", notes, None, SINCE),
        await a_place(service).send(post, "one", notes),
    ):
        assert standing.state == "unknown" and len(standing.could_be) == 1
    assert len(service.pins) == 1


@pytest.mark.asyncio
async def test_a_call_that_was_clearly_refused_can_be_made_again(service: PinterestStandIn, post: Post) -> None:
    for reply in (pinterest_error(429), pinterest_error(403)):
        notes = KeptNotes()
        service.upset("POST", "/v5/pins", reply)
        with pytest.raises(PlaceBroken) as broken:
            await a_place(service).send(post, "one", notes)
        assert not broken.value.may_have_sent and not notes.kept["sent"]
    service.upset("POST", "/v5/pins", pinterest_error(400))
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never")


@pytest.mark.asyncio
async def test_an_upload_that_was_cut_off_is_begun_anew(service: PinterestStandIn, post: Post) -> None:
    notes = KeptNotes(die_after="media")
    with pytest.raises(CutOff):
        await a_place(service).send(post, "one", notes)
    assert (await a_place(service).send(post, "one", notes)).state == "live" and len(service.media) == 2


@pytest.mark.asyncio
async def test_an_uploaded_video_is_not_uploaded_twice(service: PinterestStandIn, post: Post) -> None:
    service.looks_until_ready = 3
    place = Pinterest(service.settings, test_url=service.url, pause_seconds=0.001, patience_seconds=0.0)
    notes = KeptNotes()
    with pytest.raises(PlaceBroken):
        await place.send(post, "one", notes)
    assert (await a_place(service).send(post, "one", notes)).state == "live" and len(service.media) == 1


@pytest.mark.asyncio
async def test_a_video_the_service_cannot_use(service: PinterestStandIn, post: Post) -> None:
    service.media_fails = True
    standing = await a_place(service).send(post, "one", KeptNotes())
    assert (standing.state, standing.again) == ("refused", "never") and not service.pins


@pytest.mark.asyncio
async def test_a_no_right_before_the_pin_says_that_none_is_there(service: PinterestStandIn, post: Post) -> None:
    notes = KeptNotes()
    notes.no = NotAllowedNow(is_over=False)
    with pytest.raises(NotAllowedNow) as no:
        await a_place(service).send(post, "one", notes)
    assert not no.value.may_have_sent and not service.pins


@pytest.mark.asyncio
async def test_an_upload_address_from_elsewhere_gets_nothing(service: PinterestStandIn, post: Post) -> None:
    told = b'{"media_id": "1", "upload_url": "https://elsewhere.example/", "upload_parameters": {}}'
    service.upset("POST", "/v5/media", Reply(201, told))
    with pytest.raises(PlaceBroken):
        await a_place(service).send(post, "one", KeptNotes())


@pytest.mark.asyncio
async def test_an_address_the_owner_gives(service: PinterestStandIn, post: Post) -> None:
    place = a_place(service)
    pin = service.add_pin(post.title)
    for address in (f"https://www.pinterest.com/pin/{pin}/", f"https://de.pinterest.com/pin/{pin}"):
        assert place.handle_at(address) == pin
    assert (await place.look(post, "one", KeptNotes(), pin, SINCE)).handle == f"skyfacts/{pin}"
    assert (await place.look(post, "one", KeptNotes(), "999", SINCE)).state == "unknown"
    assert (await place.look(post, "one", KeptNotes(), "skyfacts/999", SINCE)).state == "not_there"


@pytest.mark.asyncio
async def test_numbers(service: PinterestStandIn, post: Post) -> None:
    place = a_place(service)
    standing = await place.send(post, "one", KeptNotes())
    assert standing.handle is not None
    service.metrics = {"reaction": 3, "comment": 2, "impression": 40}
    numbers = await place.numbers(standing.handle)
    assert (numbers.likes, numbers.comments, numbers.views, numbers.shares) == (3, 2, None, None)
