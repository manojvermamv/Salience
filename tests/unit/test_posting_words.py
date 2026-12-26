"""Words as a post of their own: what they are, how long they may be, and what makes two of them the same."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from salience.posting import kinds, rules
from salience.posting.contracts import Limit, PlaceBroken, PlaceCard, Post, ShownWords, Words
from salience.posting.digests import post_digest
from support.places import ScriptedPlace, TakesWords, make_card, make_post, make_words


def limit(name: Any, value: Any) -> Limit:
    return Limit(name=name, value=value, source_url="https://paper.example/rules", checked_on=date(2026, 12, 25))


def told(card: PlaceCard, words: Words, *lengths: int, sent: int = 0) -> tuple[str, ...]:
    shown = ShownWords(parts=("x",) * len(lengths), lengths=lengths) if lengths else None
    return rules.problems(card, words, sent_last_day=sent, shown=shown)


def test_words_are_spoken_of_by_how_they_begin() -> None:
    assert make_words("Bees dance.\nThey do.").title == "Bees dance. They do."
    long = make_words("A bee " * 40)
    assert len(long.title) <= 80 and long.title.endswith("bee…")
    assert make_words("ü" * 300).title == "ü" * 79 + "…"  # a text without any space is cut where it has to be
    assert (make_words("One").called, make_words("One", "Two").called) == ("post", "thread")


def test_words_have_to_say_something_and_not_too_much() -> None:
    for wrong in ((), ("",), ("One", "  "), ("x" * 10_001,), ("x",) * 26):
        with pytest.raises(ValidationError):
            Words(parts=wrong, language="en", made_with_ai=False, who_can_see="everyone")


def test_the_yes_covers_every_letter_the_order_and_the_label() -> None:
    first = make_words("One", "Two")
    others = [
        make_words("One", "Two."), make_words("Two", "One"), make_words("One\n\nTwo"), make_words("One"),
        make_words("One", "Two", made_with_ai=True), make_words("One", "Two", language="de"),
        make_words("One", "Two", who_can_see="only_me"),
    ]
    assert len({post_digest(one) for one in (first, *others)}) == 8
    assert post_digest(make_words("One", "Two")) == post_digest(first)


def test_the_same_words_are_the_same_whoever_sees_them() -> None:
    first = make_words("One", "Two")
    assert make_words(" One ", "Two", who_can_see="only_me", made_with_ai=True).content_sha256 == first.content_sha256
    assert make_words("One\n\nTwo").content_sha256 == first.content_sha256  # where there are no threads it reads the same
    assert make_words("One Two").content_sha256 != first.content_sha256


def test_a_place_that_takes_words_says_how_many() -> None:
    with pytest.raises(ValidationError, match="names the most characters"):
        make_card(takes_text=True)
    with pytest.raises(ValidationError, match="with threads takes words"):
        make_card(takes_threads=True)


def test_each_part_of_a_thread_has_to_fit() -> None:
    card = make_card(takes_text=True, takes_threads=True, limits=(limit("post_characters", 300),))
    assert told(card, make_words("One", "Two"), 300, 1) == ()
    assert told(card, make_words("One", "Two", "Three"), 5, 312, 301) == (
        "Part 2 of the thread is 312 characters long; Paper allows 300.",
        "Part 3 of the thread is 301 characters long; Paper allows 300.",
    )
    assert told(card, make_words("One"), 1300) == ("The post is 1,300 characters long; Paper allows 300.",)


def test_parts_that_are_one_post_say_why_it_is_too_long() -> None:
    card = make_card(takes_text=True, limits=(limit("post_characters", 300),))
    assert told(card, make_words("One", "Two"), 400) == (
        "The post is 400 characters long; Paper allows 300, and it has no threads, so all parts are one post there.",
    )


def test_what_is_about_videos_says_nothing_about_words() -> None:
    card = make_card(
        takes_text=True,
        limits=(
            limit("post_characters", 500), limit("title_characters", 1), limit("text_characters", 1), limit("min_seconds", 3),
            limit("max_bytes", 1), limit("aspects", ("9:16",)), limit("tags", 0), limit("posts_a_day", 5),
            limit("who_can_see", ("everyone",)), limit("reply_characters", 1),
        ),
    )
    assert told(card, make_words("One")) == ()
    assert told(card, make_words("One", who_can_see="only_me"), sent=5) == (
        "Paper was sent 5 posts in the last day; it allows 5 a day.",
        "The post is meant for only you; Paper allows everyone.",
    )


def test_a_place_for_videos_takes_no_words() -> None:
    assert told(make_card(), make_words("One")) == ("Paper takes videos only, so words alone cannot go there.",)


@pytest.mark.asyncio
async def test_a_place_for_videos_is_never_asked_to_send_words() -> None:
    place = ScriptedPlace()
    with pytest.raises(PlaceBroken, match="takes videos only") as broken:
        await kinds.send(place, make_words("One"), "key", None)  # type: ignore[arg-type]
    assert not broken.value.may_have_sent and place.calls == []
    assert kinds.shown(place, make_words("One")) is None and await kinds.problems(place, make_words("One")) == ()


def test_a_post_is_read_back_as_what_it_was(tmp_path: Path) -> None:
    video, words = make_post(tmp_path), make_words("One", "Two")
    for one in (video, words):
        assert kinds.read(one.model_dump(mode="json")) == one
    assert isinstance(kinds.read(video.model_dump(mode="json")), Post)
    assert kinds.reads_as(TakesWords(), words) == "One\n\nTwo"


def test_a_place_for_words_takes_no_videos_and_says_so_before_one_is_made(tmp_path: Path) -> None:
    card = make_card(takes_text=True, takes_video=False, limits=(limit("post_characters", 500),))
    video = rules.problems(card, make_post(tmp_path), sent_last_day=0)
    assert video == ("Paper takes words only, so a video cannot go there.",)
    assert told(card, make_words("One")) == ()
