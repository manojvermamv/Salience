"""What makes two posts, or two files, the same."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from salience.posting.contracts import Anything, Slides, Words
from salience.told import Refused


def post_digest(post: Anything) -> str:
    """What makes two posts the same: every word and the content of every file, wherever the files are kept."""
    if isinstance(post, Words):
        return _digest(post.model_dump(mode="json"))
    if isinstance(post, Slides):
        # Each picture is named by the hash of its file, and `checks` looks whether the file is still that one.
        return _digest(post.model_dump(mode="json", exclude={"slides": {"__all__": {"file"}}}))
    content = post.model_dump(mode="json", exclude={"video", "captions", "picture"})
    if post.captions_in_picture is None:
        del content["captions_in_picture"]  # so that an older yes stays one to the very same post
    content["captions"] = file_digest(post.captions, "captions")
    content["picture"] = file_digest(post.picture, "picture")
    return _digest(content)


def _digest(content: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def file_digest(path: Path | None, what: str) -> str | None:
    if path is None:
        return None
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError:
        raise Refused(f"The {what} file is missing or cannot be read.") from None
