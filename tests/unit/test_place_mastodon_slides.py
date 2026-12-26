"""Slides on Mastodon: one post with all pictures, each described by its words."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from salience.posting.contracts import NotAllowedNow, PlaceBroken
from salience.posting.places.mastodon import Mastodon
from tests.support.place_contract import check_slides
from tests.support.place_services import KeptNotes, MastodonStandIn
from tests.support.places import make_slides
from tests.unit.test_built_in_places import MastodonCase

pytestmark = pytest.mark.asyncio
SINCE = datetime.now(UTC) - timedelta(hours=1)


@pytest.fixture
def service() -> Iterator[MastodonStandIn]:
    with MastodonStandIn() as stand_in:
        yield stand_in


@pytest.fixture
def place(service: MastodonStandIn) -> Mastodon:
    return Mastodon(service.settings, test_url=service.url, pause_seconds=0.001, clock=lambda: service.now)


async def test_mastodon_passes_what_every_place_with_slides_must(tmp_path: Path) -> None:
    assert await check_slides(lambda case: case.make(), lambda: MastodonCase(tmp_path)) == ()


async def test_each_picture_is_described_by_its_words(place: Mastodon, service: MastodonStandIn, tmp_path: Path) -> None:
    service.looks_until_ready = 1
    slides = make_slides(tmp_path, "Cover", "Bees dance.\nHive Notes", "Sources", text="Bees dance.")
    card = place.card
    assert card.takes_slides and (card.limit("slides"), card.limit("slide_words")) == (4, 1500)
    assert await place.slides_problems(slides) == ()
    assert (await place.send_slides(slides, "one", KeptNotes())).state == "live"
    (post,) = service.posts.values()
    files = [service.media[file["id"]] for file in post["media_attachments"]]
    assert [file["description"] for file in files] == ["Cover", "Bees dance.\nHive Notes", "Sources"]
    assert [file["content"] for file in files] == [one.file.read_bytes() for one in slides.slides]
    assert service.texts[post["id"]] == "Bees dance.\n\nMade with AI."


async def test_an_upload_that_was_cut_off_goes_on_with_the_next_picture(place: Mastodon, service: MastodonStandIn, tmp_path: Path) -> None:
    slides, notes = make_slides(tmp_path), KeptNotes()
    last = slides.slides[2].file
    content = last.read_bytes()
    last.unlink()
    with pytest.raises(PlaceBroken) as broken:
        await place.send_slides(slides, "one", notes)
    last.write_bytes(content)
    assert not broken.value.may_have_sent and service.posts == {}
    assert (await place.send_slides(slides, "one", notes)).state == "live"
    assert len(service.media) == 3


async def test_pictures_that_the_server_has_cleared_away_are_uploaded_anew(place: Mastodon, service: MastodonStandIn, tmp_path: Path) -> None:
    slides, notes = make_slides(tmp_path), KeptNotes()
    last = slides.slides[2].file
    content = last.read_bytes()
    last.unlink()
    with pytest.raises(PlaceBroken):
        await place.send_slides(slides, "one", notes)
    last.write_bytes(content)
    assert len(service.media) == 2
    service.pass_time(2 * 86_400)
    assert service.media == {}
    assert (await place.send_slides(slides, "one", notes)).state == "live"
    assert len(service.posts) == 1


async def test_a_no_at_the_last_moment_takes_every_picture_back(place: Mastodon, service: MastodonStandIn, tmp_path: Path) -> None:
    class Stopped(KeptNotes):
        async def may_post(self) -> None:
            raise NotAllowedNow(is_over=True)

    with pytest.raises(NotAllowedNow):
        await place.send_slides(make_slides(tmp_path), "one", Stopped())
    assert service.media == {} and service.posts == {}


async def test_a_lost_answer_is_found_by_the_pictures_and_not_sent_twice(place: Mastodon, service: MastodonStandIn, tmp_path: Path) -> None:
    slides, notes = make_slides(tmp_path), KeptNotes()
    service.meets[1] = "lost"
    with pytest.raises(PlaceBroken) as broken:
        await place.send_slides(slides, "one", notes)
    assert broken.value.may_have_sent
    assert (await place.look_slides(slides, "one", notes, None, SINCE)).state == "live"
    service.pass_time(4000)  # the server has forgotten the key
    assert (await place.send_slides(slides, "one", notes)).state == "live" and len(service.posts) == 1


async def test_what_the_server_would_refuse_is_told_before(place: Mastodon, service: MastodonStandIn, tmp_path: Path) -> None:
    service.limits["statuses"]["max_media_attachments"] = 2
    service.limits["media_attachments"] |= {"supported_mime_types": ["video/mp4"], "image_size_limit": 100, "description_limit": 5}
    slides = make_slides(tmp_path, "Cover", "Bees dance.", "End", text="x" * 501, who_can_see="only_me")
    assert await place.slides_problems(slides) == (
        "The text beside the slides is 516 characters long as this Mastodon server counts it; it allows 500.",
        "There are 3 slides; this Mastodon server allows 2 pictures in one post.",
        "This Mastodon server does not take JPEG pictures.",
        "The picture of slide 1 has 349 bytes; this Mastodon server allows 100.",
        "The picture of slide 2 has 349 bytes; this Mastodon server allows 100.",
        "The words of slide 2 are 11 characters long; this Mastodon server allows 5.",
        "The picture of slide 3 has 349 bytes; this Mastodon server allows 100.",
    )
    refused = await place.send_slides(slides.model_copy(update={"who_can_see": "with_link"}), "one", KeptNotes())
    assert (refused.state, refused.again) == ("refused", "never")


async def test_a_post_for_the_owner_alone_goes_out_as_one(place: Mastodon, service: MastodonStandIn, tmp_path: Path) -> None:
    await place.send_slides(make_slides(tmp_path, who_can_see="only_me"), "one", KeptNotes())
    (form,) = [parse_qs(each.body.decode()) for each in service.asked if each.path == "/api/v1/statuses" and each.method == "POST"]
    assert form["visibility"] == ["direct"] and len(form["media_ids[]"]) == 3
