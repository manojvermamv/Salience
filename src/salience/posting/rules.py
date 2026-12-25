"""Whether a post keeps within a place's limits, told in sentences.

The limits themselves are dated facts on the place's card. Here they are only compared, so the same check serves when
a video is planned, at the publish gate and just before sending.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import NamedTuple

from salience.posting.contracts import Limit, PlaceCard, Post, Shown

SEEN_BY = {"only_me": "only you", "with_link": "anyone with the link", "everyone": "everyone"}
_MEGABYTE = 1_000_000


class _Case(NamedTuple):
    place: str
    post: Post
    title_length: int
    text_length: int
    sent_last_day: int


def problems(card: PlaceCard, post: Post, *, sent_last_day: int, shown: Shown | None = None) -> tuple[str, ...]:
    """Every limit on the card that the post breaks, each as a sentence with both values.

    `shown` is the place's own reading of the post. Places count links, emoji and credits in their own ways, so its
    lengths are used where it is given; without it the post's own characters are counted.
    """
    case = _Case(
        place=card.name,
        post=post,
        title_length=shown.title_length if shown else len(post.title),
        text_length=shown.text_length if shown else len(post.text) + len(post.credits),
        sent_last_day=sent_last_day,
    )
    found = (CHECKS[limit.name](limit, case) for limit in card.limits)
    return tuple(sentence for sentence in found if sentence is not None)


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
    allowed = f"{math.floor(most / _MEGABYTE * 10) / 10:,.1f} MB"
    try:
        size = case.post.video.stat().st_size
    except OSError:
        return f"The size of the video file could not be read; {case.place} allows {allowed}."
    if size <= most:
        return None
    return f"The video file is {math.ceil(size / _MEGABYTE * 10) / 10:,.1f} MB; {case.place} allows {allowed}."


def _shape(limit: Limit, case: _Case) -> str | None:
    allowed = _allowed(limit)
    if case.post.aspect in allowed:
        return None
    return f"The video's shape is {case.post.aspect}; {case.place} allows {_either(allowed)}."


def _a_day(limit: Limit, case: _Case) -> str | None:
    most = _number(limit)
    if case.sent_last_day < most:
        return None
    return f"{case.place} was sent {_many(case.sent_last_day, 'post')} in the last day; it allows {most:,} a day."


def _seen_by(limit: Limit, case: _Case) -> str | None:
    allowed = _allowed(limit)
    if case.post.who_can_see in allowed:
        return None
    words = _either([SEEN_BY.get(value, value) for value in allowed])
    return f"The post is meant for {SEEN_BY[case.post.who_can_see]}; {case.place} allows {words}."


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
}


def _many(count: int, thing: str) -> str:
    return f"{count:,} {thing}" if count == 1 else f"{count:,} {thing}s"


def _seconds(count: float) -> str:
    return "1 second" if count == 1 else f"{count:.2f}".rstrip("0").rstrip(".") + " seconds"


def _either(values: Sequence[str]) -> str:
    if len(values) < 2:
        return "".join(values) or "none"
    return f"{', '.join(values[:-1])} or {values[-1]}"
