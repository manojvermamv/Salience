"""Where the sources of a text stand, and what of its words nobody else would see."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from salience.base.payloads import ClaimRecord
from salience.base.texts import order_of, without_room, written_sentence
from salience.base.videos import about
from salience.posting.places.mastodon_text import may_name_someone
from salience.posting.places.meta import may_tag
from salience.studio.production import Line, Production, TextSettings, VideoSettings
from support.studio_productions import intent, production


def claim(claim_id: str, address: str, said_by: str = "Weld News") -> ClaimRecord:
    return ClaimRecord(
        claim_id=claim_id, text="It welds.", verification_status="verified", reviewed_by=None, supporting=1, contradicting=0,
        label="one_source", quote="It welds.", said_by=said_by, published="2026-12-21T08:00:00+00:00", address=address,
    )


ARM, PLANT = claim("c1", "https://weld.example/arm"), claim("c2", "https://plant.example/leeds", "Plant Post")
OF_ARM, OF_PLANT = "Source: Weld News, 2026-12-21, https://weld.example/arm", "Source: Plant Post, 2026-12-21, https://plant.example/leeds"


def text(*posts: list[tuple[str, tuple[str, ...]]], most: int = 200, count: int = 5) -> Production:
    lines = tuple(
        Line(line_id=f"line-{number}-{at}", shot_id=f"post-{number}", text=said, claim_ids=ids)
        for number, post in enumerate(posts, 1) for at, (said, ids) in enumerate(post)
    )
    fields: dict[str, Any] = {
        "lines": lines, "shots": (), "music": None, "settings": VideoSettings(), "intent": intent(required_actions=()),
        "text": TextSettings(posts=count, characters=most),
    }
    return production(**fields)


def test_each_post_that_tells_something_from_an_article_names_it() -> None:
    order = order_of(text([("One.", ("c1",))], [("Two.", ("c1", "c2"))], [("Three.", ())]), [ARM, PLANT])
    assert order["parts"] == [f"One.\n\n{OF_ARM}", f"Two.\n\n{OF_ARM}\n{OF_PLANT}", "Three."]
    assert order["made_with_ai"] and written_sentence(order) == "The text is written and checked: a thread of 3 posts."


def test_a_source_without_room_under_its_post_stands_at_the_end_once() -> None:
    long = "x" * 180
    video = text([(long, ("c1",))], [(f"{long}y", ("c1", "c2"))])
    order = order_of(video, [ARM, PLANT])
    assert order["parts"] == [long, f"{long}y", f"{OF_ARM}\n{OF_PLANT}"]
    assert without_room(video, [ARM, PLANT], order) is None


def test_what_has_room_nowhere_is_told_and_no_post_gets_too_long() -> None:
    video = text([("x" * 180, ("c1", "c2"))], count=1)
    order = order_of(video, [ARM, PLANT])
    assert order["parts"] == ["x" * 180]
    assert without_room(video, [ARM, PLANT], order) == "There was no room for the address of 2 sources. The request names them."


@pytest.mark.parametrize(
    ("said", "read"),
    [
        ("pay \u202e001\u2066", "pay 001"),
        ("Ask @everyone and (@bee), not a@b.example.", "Ask everyone and (bee), not a@b.example."),
        ("https://social.example/@bee stays", "https://social.example/@bee stays"),
        (".@bee and ＠bee, either/@bee", ".bee and bee, either/bee"),
        ("(https://a.example/?by=@nasa) @nasa", "(https://a.example/?by=@nasa) nasa"),
    ],
)
def test_nothing_is_hidden_and_nobody_is_called(said: str, read: str) -> None:
    assert order_of(text([(said, ())]), [])["parts"] == [read]


def test_the_bases_own_sentences_speak_of_a_text() -> None:
    a_text, a_video = SimpleNamespace(text=TextSettings()), SimpleNamespace(text=None)
    says = "The video was changed, so it is planned again."
    assert about(a_text, says) == "The text was changed, so it is checked again."  # type: ignore[arg-type]
    assert about(a_video, says) == says  # type: ignore[arg-type]


def test_what_is_left_names_nobody_by_any_places_rule() -> None:
    hidden = ".@bee ＠bee @@bee @[1:2] either/@bee =@bee x@@bee https://medium.example/@bee/arm"
    (read,) = order_of(text([(hidden, ())]), [])["parts"]
    assert not may_name_someone(read) and not may_tag(read) and "https://medium.example/@bee/arm" in read
