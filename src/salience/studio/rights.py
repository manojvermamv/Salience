"""Whose footage and music is in a video, and whether it may be."""

from __future__ import annotations

from collections.abc import Collection, Mapping

from salience.studio.contracts import Licence, Source
from salience.studio.jobs import part_name
from salience.studio.production import MUSIC, Production, Take, line_part, shot_part

_NAMES: dict[Licence, str] = {
    "public-domain": "public domain",
    "cc0": "CC0",
    "cc-by": "CC BY",
    "cc-by-sa": "CC BY-SA",
    "nasa-media": "NASA media guidelines",
}
_ASKS_FOR_CREDIT: frozenset[Licence] = frozenset({"cc-by", "cc-by-sa"})


def why_not_usable(source: Source, allowed: Collection[Licence]) -> str | None:
    """What stands against using a find, as the end of a sentence that begins with what it is, or None."""
    if source.licence not in allowed:
        return f"has a licence that is not allowed: {_NAMES[source.licence]}"
    if not source.author.strip():
        return "has no author to name"
    if source.licence in _ASKS_FOR_CREDIT and not source.licence_url:
        return "has a licence without an address"
    if source.warnings:
        # Nobody here can judge what a warning means for this video, so it is left to other finds.
        return f"comes with a warning: {source.warnings[0].rstrip('.')}"
    return None


def says_whose(source: Source) -> str:
    """Whose a find is and what it may be used for, in a sentence or two."""
    author = " ".join(source.author.split())
    named = " Name the author wherever it is shown." if source.licence in _ASKS_FOR_CREDIT else ""
    return f"{f'By {author}' if author else 'Its author is not known'}. Licence: {_NAMES[source.licence]}.{named}"


def credits_of(video: Production, used: Mapping[str, Take]) -> tuple[str, ...]:
    """One line for each recorded find, with all that its licence asks for and every shot that shows it, and one for
    each tool that made parts."""
    found: dict[str, list[str]] = {}
    made: dict[str, list[str]] = {}
    for part, take in used.items():
        where = _where(video, part)
        if take.source is None:
            made.setdefault(take.tool_name, []).append(where)
        else:
            found.setdefault(_credit(take.source), []).append(where)
    return (
        *(f"{_listed(parts)}: {credit}" for credit, parts in found.items()),
        *(f"{_listed(parts)}: made with {tool}." for tool, parts in made.items()),
    )


def _credit(source: Source) -> str:
    licence = _NAMES[source.licence] + (f", {source.licence_url}" if source.licence_url else "")
    title = " ".join(source.title.split()) or "Untitled"
    author = " ".join(source.author.split())
    return f"“{title}” by {author}. Licence: {licence}. Source: {source.page_url}. It was cut to fit this video."


def _where(video: Production, part: str) -> str:
    """Short names here, since a credit stands beside the video and not in a sentence."""
    if part == MUSIC:
        return "Music"
    if part.startswith("line:"):
        return "Speech"
    for number, shot in enumerate(video.shots, 1):
        if shot_part(shot.shot_id) == part:
            return f"Shot {number}"
    return part_name(video, part)


def _listed(parts: list[str]) -> str:
    return ", ".join(dict.fromkeys(parts))


def used_takes(video: Production, takes: Mapping[str, Take | None]) -> dict[str, Take]:
    """The takes that are in the video, in the order of its shots, then speech, then music."""
    order = [
        *(shot_part(shot.shot_id) for shot in video.shots),
        *(line_part(line.line_id) for line in video.lines),
        MUSIC,
    ]
    return {part: take for part in order if (take := takes.get(part)) is not None}
