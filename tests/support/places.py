"""Stand-in places and posts for tests of posting. Nothing here talks to anything outside this process."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from salience.posting.contracts import Post


class Clock:
    """A clock that stands still until a test moves it."""

    def __init__(self, now: datetime = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def forward(self, **time: float) -> None:
        self.now += timedelta(**time)


def make_post(folder: Path, **changes: Any) -> Post:
    """A post with a real, unique video file, so that posts of different tests are never the same video."""
    if "video" not in changes:
        content = uuid4().bytes
        video = folder / f"{uuid4().hex}.mp4"
        video.write_bytes(content)
        changes = {"video": video, "video_sha256": hashlib.sha256(content).hexdigest(), **changes}
    fields: dict[str, Any] = {
        "seconds": 30.0,
        "aspect": "9:16",
        "title": "Why bees dance",
        "text": "They tell each other the way.",
        "language": "en",
        "made_with_ai": True,
        "who_can_see": "everyone",
    }
    return Post(**{**fields, **changes})
