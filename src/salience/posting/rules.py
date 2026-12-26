"""Whether a post keeps within a place's limits, told in sentences.

The limits themselves are dated facts on the place's card. Here they are only compared, so the same check serves when
a video is planned, at the publish gate and just before sending.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NamedTuple

from salience.posting.contracts import Anything, Limit, PlaceCard, Post, Shown, ShownWords, Slides, WhoCanSee, Words
from salience.posting.kinds import no_slides, no_videos, no_words

SEEN_BY = {"only_me": "only you", "with_link": "anyone with the link", "everyone": "everyone"}
_MEGABYTE = 1_000_000


class _Case(NamedTuple):
    place: str
    post: Post
    title_length: int
    text_length: int
    sent_last_day: int


def problems(
    card: PlaceCard, post: Anything, *, sent_last_day: int, shown: Shown | ShownWords | None = None
) -> tuple[str, ...]:
    """Every limit on the card that the post breaks, each as a sentence with both values.

    `shown` is the place's own reading of the post. Places count links, emoji and credits in their own ways, so its
    lengths are used where it is given; without it the post's own characters are counted.
    """
    if isinstance(post, Words):
        return _of_words(card, post, sent_last_day, shown if isinstance(shown, ShownWords) else None)
    if isinstance(post, Slides):
        return _of_slides(card, post, sent_last_day, shown if isinstance(shown, ShownWords) else None)
    if not card.takes_video:
        return (no_videos(card),)
    counted = shown if isinstance(shown, Shown) else None
    case = _Case(
        place=card.name,
        post=post,
        title_length=counted.title_length if counted else len(post.title),
        text_length=counted.text_length if counted else len(post.text) + len(post.credits),
        sent_last_day=sent_last_day,
    )
    found = (CHECKS[limit.name](limit, case) for limit in card.limits)
    return tuple(sentence for sentence in found if sentence is not None)


def _of_words(card: PlaceCard, words: Words, sent_last_day: int, shown: ShownWords | None) -> tuple[str, ...]:
    if not card.takes_text:
        return (no_words(card),)
    found: list[str | None] = []
    lengths = shown.lengths if shown else tuple(len(part) for part in words.parts)
    for limit in card.limits:
        if limit.name == "post_characters":
            most = _number(limit)
            for at, length in enumerate(lengths, 1):
                found.append(_too_long(card, words, at, len(lengths), length, most) if length > most else None)
        elif limit.name == "posts_a_day":
            found.append(_full(card.name, sent_last_day, _number(limit)))
        elif limit.name == "who_can_see":
            found.append(_not_for(card.name, words.who_can_see, _allowed(limit)))
    return tuple(sentence for sentence in found if sentence is not None)


def _of_slides(card: PlaceCard, post: Slides, sent_last_day: int, shown: ShownWords | None) -> tuple[str, ...]:
    if not card.takes_slides:
        return (no_slides(card),)
    found: list[str | None] = []
    for limit in card.limits:
        if limit.name == "slides":
            most, count = _number(limit), len(post.slides)
            found.append(f"There are {count} slides; {card.name} allows {most:,}." if count > most else None)
        elif limit.name == "slides_characters":
            most, length = _number(limit), shown.lengths[0] if shown else len(post.text)
            says = f"The words beside the slides are {length:,} characters long; {card.name} allows {most:,}."
            found.append(says if length > most else None)
        elif limit.name == "slide_words":
            most = _number(limit)
            for number, slide in enumerate(post.slides, 1):
                says = f"The words of slide {number} are {len(slide.says):,} characters long; {card.name} allows {most:,}."
                found.append(says if len(slide.says) > most else None)
        elif limit.name == "slide_bytes":
            found += [_heavy(card, number, slide.file, _number(limit)) for number, slide in enumerate(post.slides, 1)]
        elif limit.name == "posts_a_day":
            found.append(_full(card.name, sent_last_day, _number(limit)))
        elif limit.name == "who_can_see":
            found.append(_not_for(card.name, post.who_can_see, _allowed(limit)))
    return tuple(sentence for sentence in found if sentence is not None)


def _heavy(card: PlaceCard, number: int, file: Path, most: int) -> str | None:
    try:
        size = file.stat().st_size
    except OSError:
        return f"The size of slide {number} could not be read."
    if size <= most:
        return None
    return f"The picture of slide {number} is {_megabytes_up(size)}; {card.name} allows {_megabytes_down(most)}."


def _megabytes_down(size: int) -> str:
    return f"{math.floor(size / _MEGABYTE * 10) / 10:,.1f} MB"


def _megabytes_up(size: int) -> str:
    return f"{math.ceil(size / _MEGABYTE * 10) / 10:,.1f} MB"


def _too_long(card: PlaceCard, words: Words, at: int, count: int, length: int, most: int) -> str:
    which = f"Part {at} of the thread" if count > 1 else "The post"
    joined = ", and it has no threads, so all parts are one post there" if count < len(words.parts) else ""
    return f"{which} is {length:,} characters long; {card.name} allows {most:,}{joined}."


def _number(limit: Limit) -> int:
    if not isinstance(limit.value, int):
        raise TypeError(f"the limit {limit.name} must be a number")
    return limit.value


def _allowed(limit: Limit) -> tuple[str, ...]:
    if isinstance(limit.value, int):
        raise TypeError(f"the limit {limit.name} must be a list of allowed values")
    return limit.value


def _title(limit: Limit, case: _Case) -> str | None:
    most = _number(limit)
    if case.title_length <= most:
        return None
    return f"The title is {case.title_length:,} characters long; {case.place} allows {most:,}."


def _text(limit: Limit, case: _Case) -> str | None:
    most = _number(limit)
    if case.text_length <= most:
        return None
    return f"The text is {case.text_length:,} characters long; {case.place} allows {most:,}."


def _tags(limit: Limit, case: _Case) -> str | None:
    most, count = _number(limit), len(case.post.tags)
    if count <= most:
        return None
    return f"The post has {_many(count, 'tag')}; {case.place} allows {most:,}."


def _shortest(limit: Limit, case: _Case) -> str | None:
    least = _number(limit)
    if case.post.seconds >= least:
        return None
    # Rounded away from the limit, so a video that is only just too short never reads as long enough.
    seconds = math.floor(case.post.seconds * 100) / 100
    return f"The video is {_seconds(seconds)} long; {case.place} needs at least {least}."


def _longest(limit: Limit, case: _Case) -> str | None:
    most = _number(limit)
    if case.post.seconds <= most:
        return None
    seconds = math.ceil(case.post.seconds * 100) / 100
    return f"The video is {_seconds(seconds)} long; {case.place} allows {most}."


def _size(limit: Limit, case: _Case) -> str | None:
    most = _number(limit)
    # Rounded down, and the file's size up, so that the two never read the same.
    allowed = _megabytes_down(most)
    try:
        size = case.post.video.stat().st_size
    except OSError:
        return f"The size of the video file could not be read; {case.place} allows {allowed}."
    if size <= most:
        return None
    return f"The video file is {_megabytes_up(size)}; {case.place} allows {allowed}."


def _shape(limit: Limit, case: _Case) -> str | None:
    allowed = _allowed(limit)
    if case.post.aspect in allowed:
        return None
    return f"The video's shape is {case.post.aspect}; {case.place} allows {_either(allowed)}."


def _a_day(limit: Limit, case: _Case) -> str | None:
    return _full(case.place, case.sent_last_day, _number(limit))


def _full(place: str, sent_last_day: int, most: int) -> str | None:
    if sent_last_day < most:
        return None
    return f"{place} was sent {_many(sent_last_day, 'post')} in the last day; it allows {most:,} a day."


def _seen_by(limit: Limit, case: _Case) -> str | None:
    return _not_for(case.place, case.post.who_can_see, _allowed(limit))


def _not_for(place: str, meant_for: WhoCanSee, allowed: Sequence[str]) -> str | None:
    if meant_for in allowed:
        return None
    words = _either([SEEN_BY.get(value, value) for value in allowed])
    return f"The post is meant for {SEEN_BY[meant_for]}; {place} allows {words}."


CHECKS: dict[str, Callable[[Limit, _Case], str | None]] = {
    "title_characters": _title,
    "text_characters": _text,
    "tags": _tags,
    "min_seconds": _shortest,
    "max_seconds": _longest,
    "max_bytes": _size,
    "aspects": _shape,
    "posts_a_day": _a_day,
    "who_can_see": _seen_by,
    "reply_characters": lambda limit, case: None,  # is about answers to comments, and not about the post
    "post_characters": lambda limit, case: None,  # is about words alone: see `_of_words`
    # The rest are about slides: see `_of_slides`.
    **dict.fromkeys(("slides", "slides_characters", "slide_words", "slide_bytes"), lambda limit, case: None),
}


def _many(count: int, thing: str) -> str:
    return f"{count:,} {thing}" if count == 1 else f"{count:,} {thing}s"


def _seconds(count: float) -> str:
    return "1 second" if count == 1 else f"{count:.2f}".rstrip("0").rstrip(".") + " seconds"


def _either(values: Sequence[str]) -> str:
    if len(values) < 2:
        return "".join(values) or "none"
    return f"{', '.join(values[:-1])} or {values[-1]}"
