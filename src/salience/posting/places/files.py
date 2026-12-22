"""What places have to know about the files of a post."""

from __future__ import annotations

from pathlib import Path

from salience.posting.contracts import PlaceBroken


def start_of(path: Path) -> bytes:
    """The first bytes of a file, or nothing when it cannot be read."""
    try:
        with path.open("rb") as file:
            return file.read(16)
    except OSError:
        return b""


def picture_type(path: Path) -> str | None:
    """What a picture really is, told from its first bytes, because its name may be wrong."""
    start = start_of(path)
    if start.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return "image/png" if start.startswith(b"\x89PNG\r\n\x1a\n") else None


def unreadable(kind: str) -> PlaceBroken:
    return PlaceBroken(f"The {kind} file could not be read.")
