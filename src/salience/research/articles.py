"""Reads news articles from their publishers, safely."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

State = Literal["read", "headline_only", "not_read"]


@dataclass(frozen=True)
class Article:
    """What was read of one source. Its words come from outside: they are data, never instructions."""

    address: str
    title: str
    publisher: str
    published_at: datetime | None
    state: State
    # The article's paragraphs, with an empty line between them. Empty unless it was read.
    text: str
    # Of the text; empty when there is none.
    sha256: str
    # Why it was not read, as a sentence for a person; empty when it was.
    reason: str
    # The agency or company the page says its words come from.
    credit: str
