"""Slides as a post: what makes two the same, which place may be asked, and what a place's limits say of them."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from salience.posting import kinds, rules
from salience.posting.checks import _file_problem
from salience.posting.contracts import Limit, PlaceBroken, PlaceCard
from salience.posting.digests import post_digest
from support.places import TakesSlides, TakesWords, make_card, make_slides, make_words


def limit(name: Any, value: Any) -> Limit:
    return Limit(name=name, value=value, source_url="https://paper.example", checked_on=date(2026, 12, 26))


def test_a_post_of_slides_comes_back_from_the_ledger_as_it_was(tmp_path: Path) -> None:
    slides = make_slides(tmp_path)
    assert kinds.read(slides.model_dump(mode="json")) == slides
    assert kinds.read(make_words().model_dump(mode="json")).called == "post"
    assert (slides.called, kinds.parts_of(slides)) == ("slide post", 1)


def test_every_word_and_picture_counts_and_not_where_the_files_are(tmp_path: Path) -> None:
    slides = make_slides(tmp_path, "One", "Two", "Three", text="Same")
    first, *rest = slides.slides
    moved = tmp_path / "moved.jpg"
    moved.write_bytes(first.file.read_bytes())
    assert post_digest(slides.model_copy(update={"slides": (first.model_copy(update={"file": moved}), *rest)})) == post_digest(slides)
    for change in ({"text": "Other"}, {"slides": tuple(reversed(slides.slides))}, {"slides": (first.model_copy(update={"says": "Won"}), *rest)}):
        assert post_digest(slides.model_copy(update=change)) != post_digest(slides)
    # The same words drawn once more are not put in one place twice.
    assert make_slides(tmp_path, "One", "Two", "Three").content_sha256 == slides.content_sha256


def test_a_picture_that_was_changed_or_is_gone_is_found_before_it_is_sent(tmp_path: Path) -> None:
    slides = make_slides(tmp_path)
    assert _file_problem(slides, None) is None
    slides.slides[1].file.write_bytes(b"another picture")
    assert _file_problem(slides, None) == "The picture of slide 2 was changed after it was made."
    slides.slides[1].file.unlink()
    assert _file_problem(slides, None) == "The picture file is missing or cannot be read."


@pytest.mark.asyncio
async def test_a_place_without_slides_is_never_asked_to_post_their_words_alone(tmp_path: Path) -> None:
    place, slides = TakesWords(), make_slides(tmp_path)
    assert kinds.shown(place, slides) is None and await kinds.problems(place, slides) == ()
    assert rules.problems(place.card, slides, sent_last_day=0) == ("Paper takes no slides.",)
    with pytest.raises(PlaceBroken, match="Paper takes no slides"):
        await kinds.send(place, slides, "key", None)  # type: ignore[arg-type]
    assert place.posted == []


def test_each_limit_for_slides_is_a_sentence(tmp_path: Path) -> None:
    slides = make_slides(tmp_path, "Cover", "x" * 30, "Sources", text="y" * 20)
    place = TakesSlides(
        limits=(
            limit("post_characters", 5), limit("slides", 2), limit("slides_characters", 25), limit("slide_words", 20), limit("slide_bytes", 100),
            limit("who_can_see", ("only_me",)), limit("posts_a_day", 1),
        )
    )  # fmt: skip
    assert rules.problems(place.card, slides, sent_last_day=1, shown=kinds.shown(place, slides)) == (
        "There are 3 slides; Paper allows 2.",
        "The words beside the slides are 34 characters long; Paper allows 25.",
        "The words of slide 2 are 30 characters long; Paper allows 20.",
        "The picture of slide 1 is 0.1 MB; Paper allows 0.0 MB.",
        "The picture of slide 2 is 0.1 MB; Paper allows 0.0 MB.",
        "The picture of slide 3 is 0.1 MB; Paper allows 0.0 MB.",
        "The post is meant for everyone; Paper allows only you.",
        "Paper was sent 1 post in the last day; it allows 1 a day.",
    )


def test_a_place_with_slides_says_how_many_and_how_long_the_words_beside_them_are() -> None:
    with pytest.raises(ValueError, match="names how many slides"):
        PlaceCard(**make_card().model_dump() | {"takes_slides": True})
