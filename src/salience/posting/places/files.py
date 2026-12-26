"""What places have to know about the files of a post."""

from __future__ import annotations

from pathlib import Path

from salience.posting.contracts import PlaceBroken, Post, Slides
from salience.studio.slides import HEIGHT, WIDTH


# The moment of a video that stands for it, in places that take a moment and no picture; else they show the first frame.
# The studio looks for a clear moment for the picture that it keeps with a video (studio/edit/still.py), but the post does
# not carry that moment. So this is one at which the headline has come in, which takes it 0.6 seconds.
COVER_MILLISECONDS = 1_000


# How wide and high every slide is, for places that want to know it before they have the file.
SLIDE_SHAPE = {"width": WIDTH, "height": HEIGHT}


def cover_milliseconds(post: Post) -> int:
    """Never past the middle, so that it lies inside a very short video too."""
    return min(COVER_MILLISECONDS, int(post.seconds * 500))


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


def slides_problem(slides: Slides) -> tuple[str, ...]:
    return tuple(
        f"The picture of slide {number} is not a JPEG file."
        for number, slide in enumerate(slides.slides, 1)
        if picture_type(slide.file) != "image/jpeg"
    )


def unreadable(kind: str) -> PlaceBroken:
    return PlaceBroken(f"The {kind} file could not be read.")
