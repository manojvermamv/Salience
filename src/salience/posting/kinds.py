"""One way to ask a place about a post, whether it is a video or words.

A video goes to what every place has, and words go to what only a place that takes them has (`Writes`). Nobody else
has to know which of the two a post is.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, cast

from salience.posting.contracts import (
    Anything,
    Notes,
    Place,
    PlaceBroken,
    PlaceCard,
    Post,
    Shown,
    ShownWords,
    Standing,
    Threads,
    Words,
    Writes,
)


def no_words(card: PlaceCard) -> str:
    return f"{card.name} takes videos only, so words alone cannot go there."


def no_videos(card: PlaceCard) -> str:
    return f"{card.name} takes words only, so a video cannot go there."


def writer(place: Place) -> Writes:
    """The place as one that takes words. Raises PlaceBroken when it does not; nothing was sent then."""
    if not place.card.takes_text:
        raise PlaceBroken(no_words(place.card))
    return cast(Writes, place)


def shown(place: Place, post: Anything) -> Shown | ShownWords | None:
    """How it will read there; None for words in a place that takes none."""
    if isinstance(post, Post):
        return place.shown(post)
    return writer(place).shown_words(post) if place.card.takes_text else None


def reads_as(place: Place, post: Anything) -> str:
    """All that will be read there, as one text."""
    how = shown(place, post)
    if how is None:
        return post.text
    return how.text if isinstance(how, Shown) else "\n\n".join(how.parts)


async def problems(place: Place, post: Anything) -> tuple[str, ...]:
    if isinstance(post, Post):
        return await place.problems(post)
    return await writer(place).words_problems(post) if place.card.takes_text else ()


async def send(place: Place, post: Anything, key: str, notes: Notes) -> Standing:
    if isinstance(post, Post):
        return await place.send(post, key, notes)
    return await writer(place).send_words(post, key, notes)


async def look(
    place: Place, post: Anything, key: str, notes: Notes, handle: str | None, since: datetime
) -> Standing:
    if isinstance(post, Post):
        return await place.look(post, key, notes, handle, since)
    return await writer(place).look_words(post, key, notes, handle, since)


def part_note(number: int) -> str:
    """The note that holds the id of a part of a thread that is there."""
    return f"part {number}"


def parts_of(post: Anything) -> int:
    return len(post.parts) if isinstance(post, Words) else 1


def parts_there(post: Anything, notes: Mapping[str, str]) -> int:
    """How many parts of a thread are known to be there while it is not known to be whole."""
    if parts_of(post) == 1:
        return 0
    return sum(bool(notes.get(part_note(number))) for number in range(1, parts_of(post) + 1))


async def take_back(place: Place, words: Anything, key: str, notes: Notes) -> Standing:
    """Take down what is there of a thread that was cut off. Only for one of which `parts_there` counts some."""
    if isinstance(words, Post) or not place.card.takes_threads:
        raise PlaceBroken(f"{place.card.name} has no threads.")
    return await cast(Threads, place).take_back_words(words, key, notes)


def read(stored: Mapping[str, Any]) -> Anything:
    """A post as it was written down."""
    return Words.model_validate(stored) if "parts" in stored else Post.model_validate(stored)
