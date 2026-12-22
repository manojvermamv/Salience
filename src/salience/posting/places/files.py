"""What places have to know about the files of a post."""

from __future__ import annotations

from pathlib import Path

from salience.posting.contracts import PlaceBroken, Post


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


def captions_problem(post: Post) -> tuple[str, ...]:
    # A file may begin with a mark that says how it is encoded.
    if not post.captions or start_of(post.captions).removeprefix(b"\xef\xbb\xbf").startswith(b"WEBVTT"):
        return ()
    return ("The captions are not a WebVTT file.",)


def picture_problem(post: Post) -> tuple[str, ...]:
    if post.picture is None or picture_type(post.picture) is not None:
        return ()
    return ("The picture is not a JPEG or PNG file.",)


def unreadable(kind: str) -> PlaceBroken:
    return PlaceBroken(f"The {kind} file could not be read.")
