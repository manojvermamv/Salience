"""One list of what videos are made of: what is in it, where it was used, and how it is found."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from salience.studio.contracts import Source
from salience.studio.library import Finished, Item, Made, items
from support.studio_productions import START


def source(**changes: Any) -> Source:
    told = {
        "item": "bee", "page_url": "https://pictures.example/bee", "title": "A bee on a flower", "author": "Ada Example",
        "licence": "cc-by", "licence_url": "https://licences.example/by", "read_at": START,
    }  # fmt: skip
    return Source.model_validate(told | changes)


def made(number: int, **changes: Any) -> Made:
    told: dict[str, Any] = {
        "take_id": f"take-{number}", "production_id": f"video-{number}", "part": "shot:one", "tool_id": "nasa-footage",
        "tool_name": "Footage from NASA", "wanted": "An insect at work", "file_sha256": f"{number:064x}",
        "source": source(), "seconds": 4.0, "start_seconds": 1.5, "made_at": START + timedelta(minutes=number),
    }  # fmt: skip
    return Made(**told | changes)


def finished(number: int, *take_ids: str, **changes: Any) -> Finished:
    told: dict[str, Any] = {
        "production_id": f"video-{number}", "cycle_id": f"cycle-{number}", "title": f"Video {number}",
        "file_sha256": f"{number + 100:064x}", "seconds": 30.0, "take_ids": frozenset(take_ids),
        "made_at": START + timedelta(hours=number),
    }  # fmt: skip
    return Finished(**told | changes)


def shelf_of(made: tuple[Made, ...], videos: tuple[Finished, ...]) -> tuple[tuple[Made, ...], tuple[Finished, ...]]:
    return made, videos


def of(shelf: tuple[tuple[Made, ...], tuple[Finished, ...]], **asked: Any) -> list[Item]:
    return items(*shelf, **asked)


def test_what_an_older_file_that_is_still_posted_uses_is_told() -> None:
    old, new = finished(1, "take-1"), finished(1, "take-2", file_sha256="e" * 64, made_at=START + timedelta(hours=9))
    shelf = shelf_of(made=(made(1), made(2, source=source(item="another"))), videos=(old, new))
    clips = of(shelf, kind="clip")
    assert [[video.title for video in clip.used_in] for clip in clips] == [["Video 1"], ["Video 1"]]
    [video] = of(shelf, kind="video")
    assert video.file_sha256 == "e" * 64  # a video itself is there once, with its newest file


def test_a_file_that_was_used_twice_is_one_item_that_names_both_videos() -> None:
    shelf = shelf_of(
        made=(made(1, file_sha256="f" * 64), made(2, file_sha256="f" * 64, start_seconds=9.0)),
        videos=(finished(1, "take-1"), finished(2, "take-2"), finished(3)),
    )
    [clip] = of(shelf, kind="clip")
    assert [video.title for video in clip.used_in] == ["Video 2", "Video 1"]
    assert (clip.production_id, clip.start_seconds) == ("video-2", 9.0)  # the newest use says where to begin


def test_a_picture_that_was_cut_to_two_lengths_is_one_item() -> None:
    shelf = shelf_of(made=(made(1, tool_id="free-pictures"), made(2, tool_id="free-pictures")), videos=(finished(1, "take-1"),))
    [picture] = of(shelf, kind="picture")
    assert (picture.file_sha256, len(picture.used_in)) == (f"{2:064x}", 1)
    other = made(3, tool_id="free-pictures", source=source(item="another bee"))
    assert len(of(shelf_of(made=(*shelf[0], other), videos=()))) == 2


def test_what_no_finished_video_uses_is_there_too() -> None:
    [clip] = of(shelf_of(made=(made(1),), videos=(finished(1),)), kind="clip")
    assert clip.used_in == ()


@pytest.mark.parametrize(
    ("changes", "kind"),
    [
        ({}, "clip"),
        ({"tool_id": "free-pictures"}, "picture"),
        ({"tool_id": "mac-graphic", "source": None}, "graphic"),
        ({"tool_id": "drawn-graphic", "source": None}, "graphic"),
        ({"tool_id": "higgsfield-video", "source": None}, "clip"),
        ({"part": "music", "tool_id": "mac-music", "source": None}, "music"),
    ],
)
def test_each_thing_is_of_one_kind(changes: dict[str, Any], kind: str) -> None:
    assert [item.kind for item in of(shelf_of(made=(made(1, **changes),), videos=()))] == [kind]


def test_everything_comes_newest_first() -> None:
    second = made(2, source=source(item="another"))
    shelf = shelf_of(made=(made(1), second), videos=(finished(0, made_at=START + timedelta(minutes=1, seconds=30)),))
    assert [item.kind for item in of(shelf)] == ["clip", "video", "clip"]


@pytest.mark.parametrize(
    "words", ["bee", "BEE flower", "ada", "insect", "video 1", "  flower   ada "]
)
def test_it_is_found_by_its_title_its_author_what_it_shows_and_its_video(words: str) -> None:
    shelf = shelf_of(made=(made(1),), videos=(finished(1, "take-1"),))
    assert [item.kind for item in of(shelf, kind="clip", words=words)] == ["clip"]


def test_every_word_must_be_there() -> None:
    assert of(shelf_of(made=(made(1),), videos=()), words="bee tractor") == []


def test_what_was_made_here_is_called_by_what_it_was_to_show() -> None:
    graphic = made(1, tool_id="mac-graphic", source=None, wanted="Three  numbers\nin a row")
    [item] = of(shelf_of(made=(graphic,), videos=()))
    assert (item.title, item.source) == ("Three numbers in a row", None)
