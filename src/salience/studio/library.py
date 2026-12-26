"""What videos here are made of and what came out of them, as one list to look through, with whose each thing is.

Everything is read from the record of the takes and the finished files. What did not pass its checks is not in it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args

from salience.studio.contracts import Source
from salience.studio.production import MUSIC, Production, Render, Take

Kind = Literal["video", "clip", "picture", "graphic", "music"]
KINDS: tuple[Kind, ...] = get_args(Kind)
# Each of these brings a clip like any other tool of shots, and only it knows what the clip was made of.
_BY_TOOL: Mapping[str, Kind] = {
    "free-pictures": "picture", "mac-graphic": "graphic", "drawn-graphic": "graphic", "three-scene": "graphic",
}  # fmt: skip


@dataclass(frozen=True)
class Made:
    """A take that passed its checks, without what only the studio needs of it."""

    take_id: str
    production_id: str
    part: str
    tool_id: str
    tool_name: str
    wanted: str  # what it was to show, or the mood of music
    file_sha256: str
    source: Source | None
    seconds: float | None
    start_seconds: float
    made_at: datetime


@dataclass(frozen=True)
class Finished:
    """One finished file that passed its checks, and the takes that are in it."""

    production_id: str
    cycle_id: str | None
    title: str
    file_sha256: str
    seconds: float
    take_ids: frozenset[str]
    made_at: datetime


@dataclass(frozen=True)
class Shelf:
    """All that there is, as it is on record: `renders` has every finished file, also one that did not pass."""

    made: tuple[Made, ...]
    renders: tuple[tuple[Production, Render], ...]


@dataclass(frozen=True)
class Item:
    """One find from elsewhere, or one file that was made here, however often it was used."""

    kind: Kind
    title: str
    file_sha256: str
    production_id: str  # a video that may be asked for the file
    source: Source | None  # None for what was made here
    tool_name: str | None  # None for a finished video
    seconds: float | None
    start_seconds: float
    made_at: datetime
    used_in: tuple[Finished, ...]  # newest first; for a finished video itself


def made_of(take: Take) -> Made | None:
    """A take as the library has it, or None when it has no place there. Speech has none: it is a part of its line."""
    if take.state != "ready" or take.file_sha256 is None or not (take.part == MUSIC or take.part.startswith("shot:")):
        return None
    order = take.order
    wanted = order.wanted if order.ability == "shot" else order.mood if order.ability == "music" else ""
    return Made(
        take_id=take.take_id, production_id=take.production_id, part=take.part, tool_id=take.tool_id,
        tool_name=take.tool_name, wanted=wanted, file_sha256=take.file_sha256, source=take.source,
        seconds=take.seconds, start_seconds=take.start_seconds, made_at=take.made_at,
    )


def finished_of(video: Production, render: Render) -> Finished:
    return Finished(
        production_id=video.production_id, cycle_id=video.cycle_id, title=video.headline or video.topic,
        file_sha256=render.file_sha256, seconds=render.seconds, take_ids=frozenset(render.takes.values()),
        made_at=render.made_at,
    )


def items(made: Iterable[Made], finished: Iterable[Finished], *, kind: Kind | None = None, words: str = "") -> list[Item]:
    """`finished`: every file that passed, since an older one can still be posted. A video itself is listed once, with its
    newest. Given is what is of this kind and has all of these words in its title, its author, what it was to show or the title of a
    video that uses it. Newest first."""
    videos = sorted(finished, key=lambda video: video.made_at, reverse=True)
    every = [_video(video) for video in _once(videos)]
    known = [(item, _said(item, ())) for item in every]
    by_file: dict[tuple[str, Kind], list[Made]] = {}  # a picture has another file for each length that it is shown for
    for one in sorted(made, key=lambda one: one.made_at, reverse=True):
        what = one.source.item if one.source is not None else one.file_sha256
        by_file.setdefault((what, _kind(one)), []).append(one)
    for (_, its_kind), same in by_file.items():
        item = _item(its_kind, same, videos)
        known.append((item, _said(item, (one.wanted for one in same))))
    looked_for = words.casefold().split()
    found = [
        item for item, said in known
        if kind in (None, item.kind) and all(word in said for word in looked_for)
    ]
    return sorted(found, key=lambda item: item.made_at, reverse=True)


def _once(videos: Iterable[Finished]) -> tuple[Finished, ...]:
    """The first of each video."""
    first: dict[str, Finished] = {}
    for video in videos:
        first.setdefault(video.production_id, video)
    return tuple(first.values())


def _kind(made: Made) -> Kind:
    return "music" if made.part == MUSIC else _BY_TOOL.get(made.tool_id, "clip")


def _video(video: Finished) -> Item:
    return Item(
        kind="video", title=video.title, file_sha256=video.file_sha256, production_id=video.production_id, source=None,
        tool_name=None, seconds=video.seconds, start_seconds=0, made_at=video.made_at, used_in=(video,),
    )


def _item(kind: Kind, same: Sequence[Made], videos: Iterable[Finished]) -> Item:
    """`same`: every take of one find or file, newest first."""
    newest, take_ids = same[0], {made.take_id for made in same}
    title = newest.source.title if newest.source is not None else newest.wanted
    return Item(
        kind=kind, title=" ".join(title.split()) or "Untitled", file_sha256=newest.file_sha256,
        production_id=newest.production_id, source=newest.source, tool_name=newest.tool_name, seconds=newest.seconds,
        start_seconds=newest.start_seconds, made_at=newest.made_at,
        used_in=_once(video for video in videos if take_ids & video.take_ids),
    )


def _said(item: Item, wanted: Iterable[str]) -> str:
    author = item.source.author if item.source is not None else ""
    return " ".join([item.title, author, *wanted, *(video.title for video in item.used_in)]).casefold()
