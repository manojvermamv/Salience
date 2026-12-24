import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any, get_args

import pytest

from salience.posting import rules
from salience.posting.contracts import Limit, PlaceCard, Post, Shown
from salience.posting.digests import post_digest
from support.places import make_post


def card(*limits: tuple[str, Any]) -> PlaceCard:
    return PlaceCard(
        place_id="youtube",
        version="1",
        name="YouTube",
        limits=tuple(
            Limit(name=name, value=value, source_url="https://example.org/rules", checked_on=date(2026, 12, 23))
            for name, value in limits
        ),
        same_key_seconds=0,
        can_take_down=True,
        gives_numbers=True,
        has_ai_label=True,
        price_micros=0,
    )


def post(**changes: Any) -> Post:
    fields: dict[str, Any] = {
        "video": Path("/nowhere/video.mp4"),
        "video_sha256": "a" * 64,
        "seconds": 30.0,
        "aspect": "9:16",
        "title": "Why bees dance",
        "text": "They tell each other the way.",
        "language": "en",
        "made_with_ai": True,
        "who_can_see": "everyone",
    }
    return Post(**{**fields, **changes})


def test_a_post_within_every_limit_has_no_problems(tmp_path: Path) -> None:
    video = tmp_path / "video.mp4"
    video.write_bytes(b"x" * 1000)
    full = card(
        ("title_characters", 100),
        ("text_characters", 5000),
        ("tags", 3),
        ("min_seconds", 3),
        ("max_seconds", 30),
        ("max_bytes", 1000),
        ("aspects", ("9:16", "1:1")),
        ("posts_a_day", 6),
        ("who_can_see", ("only_me", "everyone")),
    )
    fits = post(video=video, title="t" * 100, tags=("a", "b", "c"))
    assert rules.problems(full, fits, sent_last_day=5) == ()


def test_a_place_without_limits_refuses_nothing() -> None:
    assert rules.problems(card(), post(title="t" * 300, seconds=9000), sent_last_day=99) == ()


@pytest.mark.parametrize(
    ("limit", "changes", "sentence"),
    [
        (("title_characters", 100), {"title": "t" * 112}, "The title is 112 characters long; YouTube allows 100."),
        (("text_characters", 5000), {"text": "t" * 5200}, "The text is 5,200 characters long; YouTube allows 5,000."),
        (("tags", 2), {"tags": ("a", "b", "c")}, "The post has 3 tags; YouTube allows 2."),
        (("min_seconds", 3), {"seconds": 2.0}, "The video is 2 seconds long; YouTube needs at least 3."),
        (("max_seconds", 60), {"seconds": 61.5}, "The video is 61.5 seconds long; YouTube allows 60."),
        (("aspects", ("9:16", "1:1")), {"aspect": "16:9"}, "The video's shape is 16:9; YouTube allows 9:16 or 1:1."),
        (
            ("who_can_see", ("only_me", "with_link")),
            {},
            "The post is meant for everyone; YouTube allows only you or anyone with the link.",
        ),
    ],
)
def test_each_limit_is_told_as_a_sentence_with_both_values(limit: Any, changes: Any, sentence: str) -> None:
    assert rules.problems(card(limit), post(**changes), sent_last_day=0) == (sentence,)


@pytest.mark.parametrize(
    ("limit", "seconds", "sentence"),
    [
        ("max_seconds", 60.0004, "The video is 60.01 seconds long; YouTube allows 60."),
        ("min_seconds", 59.9996, "The video is 59.99 seconds long; YouTube needs at least 60."),
    ],
)
def test_a_length_just_outside_a_limit_never_reads_like_the_limit(limit: str, seconds: float, sentence: str) -> None:
    assert rules.problems(card((limit, 60)), post(seconds=seconds), sent_last_day=0) == (sentence,)


def test_the_size_of_the_file_is_told_in_megabytes(tmp_path: Path) -> None:
    video = tmp_path / "video.mp4"
    video.write_bytes(b"x" * 1_000_001)
    assert rules.problems(card(("max_bytes", 1_000_000)), post(video=video), sent_last_day=0) == (
        "The video file is 1.1 MB; YouTube allows 1.0 MB.",
    )


def test_a_file_whose_size_cannot_be_read_is_a_problem_and_not_an_error() -> None:
    assert rules.problems(card(("max_bytes", 1_000_000)), post(), sent_last_day=0) == (
        "The size of the video file could not be read; YouTube allows 1.0 MB.",
    )


def test_one_more_post_than_a_day_allows_is_a_problem() -> None:
    six = card(("posts_a_day", 6))
    assert rules.problems(six, post(), sent_last_day=5) == ()
    assert rules.problems(six, post(), sent_last_day=6) == (
        "YouTube was sent 6 posts in the last day; it allows 6 a day.",
    )


def test_one_of_a_thing_reads_right() -> None:
    assert rules.problems(card(("tags", 0), ("posts_a_day", 1)), post(tags=("a",)), sent_last_day=1) == (
        "The post has 1 tag; YouTube allows 0.",
        "YouTube was sent 1 post in the last day; it allows 1 a day.",
    )


def test_lengths_and_lists_read_like_plain_english() -> None:
    limits = card(("min_seconds", 3), ("aspects", ("9:16", "1:1", "4:5")))
    assert rules.problems(limits, post(seconds=1, aspect="16:9"), sent_last_day=0) == (
        "The video is 1 second long; YouTube needs at least 3.",
        "The video's shape is 16:9; YouTube allows 9:16, 1:1 or 4:5.",
    )


def test_every_problem_is_told_at_once() -> None:
    strict = card(("title_characters", 5), ("max_seconds", 10))
    assert len(rules.problems(strict, post(), sent_last_day=0)) == 2


def test_the_places_own_count_is_used_where_it_is_known() -> None:
    """A place may count an emoji as two, a link as 23, and sees the credits too."""
    limits = card(("title_characters", 100), ("text_characters", 500))
    emoji = post(title="\N{HONEYBEE}" * 100)
    assert rules.problems(limits, emoji, sent_last_day=0) == ()
    counted = Shown(title=emoji.title, text="…", title_length=200, text_length=523)
    assert rules.problems(limits, emoji, sent_last_day=0, shown=counted) == (
        "The title is 200 characters long; YouTube allows 100.",
        "The text is 523 characters long; YouTube allows 500.",
    )
    short = Shown(title=None, text="…", title_length=0, text_length=23)
    long_link = post(text="https://example.org/" + "a" * 600)
    assert rules.problems(limits, long_link, sent_last_day=0, shown=short) == ()


def test_the_credits_count_as_text_when_the_places_own_count_is_not_known() -> None:
    limits = card(("text_characters", 20))
    assert rules.problems(limits, post(text="t" * 10, credits="c" * 11), sent_last_day=0) == (
        "The text is 21 characters long; YouTube allows 20.",
    )


def test_no_kind_of_limit_is_ever_passed_over() -> None:
    assert set(rules.CHECKS) == set(get_args(Limit.model_fields["name"].annotation))


def test_a_limit_of_the_wrong_kind_is_an_error_and_not_passed_over() -> None:
    with pytest.raises(TypeError):
        rules.problems(card(("title_characters", ("100",))), post(), sent_last_day=0)
    with pytest.raises(TypeError):
        rules.problems(card(("aspects", 9)), post(), sent_last_day=0)


def test_where_the_captions_are_belongs_to_the_yes_and_older_posts_keep_theirs(tmp_path: Path) -> None:
    post = make_post(tmp_path)
    told = [post.model_copy(update={"captions_in_picture": one}) for one in (None, False, True)]
    assert post.captions_in_picture is None and len({post_digest(one) for one in told}) == 3
    # As a post was named before this was told of it.
    before = post.model_dump(mode="json", exclude={"video", "captions", "picture", "captions_in_picture"})
    before |= {"captions": None, "picture": None}
    named = hashlib.sha256(json.dumps(before, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert post_digest(post) == named
