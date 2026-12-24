"""What makes two posts, or two files, the same."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from salience.posting.contracts import Post


def post_digest(post: Post) -> str:
    """What makes two posts the same: every word and the content of every file, wherever the files are kept."""
    content = post.model_dump(mode="json", exclude={"video", "captions", "picture"})
    if not post.captions_in_picture:
        del content["captions_in_picture"]  # so that a yes to a post without them stays one to the same post
    content["captions"] = file_digest(post.captions, "captions")
    content["picture"] = file_digest(post.picture, "picture")
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def file_digest(path: Path | None, what: str) -> str | None:
    if path is None:
        return None
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError:
        raise ValueError(f"The {what} file is missing or cannot be read.") from None
