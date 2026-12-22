"""What tests of places need: a post, notes that can be cut off, and stand-ins for the outside services.

The stand-ins are small web servers on this machine, written from each service's official documentation. They check
requests as strictly as that says, and keep what they were given, so a test can count what was really posted.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from salience.posting.contracts import Post

MP4 = b"\0\0\0\x18ftypmp42\0\0\0\0mp42isom"
CAPTIONS = "WEBVTT\n\n00:00.000 --> 00:02.000\nThe sky scatters blue light.\n"
JPEG = b"\xff\xd8\xff\xe0\0\x10JFIF\0" + b"\1" * 40 + b"\xff\xd9"


def a_post(folder: Path, *, size: int = 5_000, **changes: Any) -> Post:
    """A post with real files in `folder`. Every argument of `Post` can be changed."""
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / "finished.mp4"
    content = (MP4 + bytes(range(256)) * (size // 256 + 1))[:size]
    video.write_bytes(content)
    captions = folder / "finished.vtt"
    captions.write_text(CAPTIONS)
    picture = folder / "finished.jpg"
    picture.write_bytes(JPEG)
    told: dict[str, Any] = {
        "video": video,
        "video_sha256": hashlib.sha256(content).hexdigest(),
        "seconds": 42.0,
        "aspect": "16:9",
        "captions": captions,
        "picture": picture,
        "title": "Why the sky is blue",
        "text": "Short light waves scatter more than long ones.",
        "tags": ("science", "blue sky"),
        "credits": "Footage: NASA, public domain.",
        "language": "en",
        "made_with_ai": True,
        "who_can_see": "everyone",
    }
    return Post(**{**told, **changes})


class CutOff(BaseException):
    """The worker died. Not an Exception, so that nothing in a place can catch it by accident."""


class KeptNotes:
    """Notes as posting keeps them. `die_after` ends the worker right after that note was kept."""

    def __init__(self, die_after: str | None = None) -> None:
        self.kept: dict[str, str] = {}
        self.written: list[str] = []
        self.die_after = die_after

    async def read(self) -> dict[str, str]:
        return dict(self.kept)

    async def write(self, name: str, value: str) -> None:
        self.kept[name] = value
        self.written.append(name)
        if name == self.die_after:
            self.die_after = None
            raise CutOff
