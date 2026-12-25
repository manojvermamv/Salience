"""The base's sentences for whoever has buttons and no terminal before them."""

from __future__ import annotations

import re

_SENTENCE_ENDS = re.compile(r"(?<=[.!?])\s+")
# As the base writes a command, in quotes or after a colon. The bare words can stand in a claim.
_COMMAND = re.compile(r"(?:[“`\"]|: )content base [a-z]")
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def without_commands(text: str) -> str:
    """A text without the sentences that name a command or hold an id. The others stay word for word."""
    kept = [one for one in _SENTENCE_ENDS.split(text) if _COMMAND.search(one) is None and _ID.search(one) is None]
    return " ".join(kept).strip()


def objection_to(doing: str, number: int) -> str | None:
    """All that is said against the words of a line, when a video is held for a person to answer for them. A video is
    held once for all of its lines."""
    found = re.search(rf"Line {number} cannot be said .*? confirm-words VIDEO {number}”\.", doing, re.DOTALL)
    return found[0] if found is not None else None
