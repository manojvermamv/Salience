"""The pictures this installation has fetched, and the owner's limits on them.

The limits hold over all runs and all processes. So a ledger lies beside the pictures, and whoever fetches one holds
its lock from counting until the picture is written down.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from salience.studio.contracts import Licence, ToolBroken
from salience.studio.tools.http import file_tag, kind_of, save

MOST_PICTURES = 200
MOST_BYTES = 10_000_000  # of one picture
MOST_BYTES_IN_ALL = 500_000_000
REMEMBERED_SECONDS = 30 * 24 * 3600.0  # how long the answer to a search is used again
_PATIENCE_SECONDS = 150.0  # while others fetch theirs
_SUFFIXES = {"image/jpeg": ".jpg", "image/png": ".png"}

Fetch = Callable[[Path, int], Awaitable[None]]  # puts the file there, of at most so many bytes
Look = Callable[[Path], Awaitable[tuple[int, int] | str]]  # its width and height, or why it is of no use


class ShelfFull(ToolBroken):
    """One of the owner's limits is reached. `str()` says which."""


class OfNoUse(ToolBroken):
    """What was fetched cannot be used, and that will not change."""


@dataclass(frozen=True)
class About:
    """What is known of a picture before it is fetched."""

    item: str
    source: str
    title: str
    words: str  # the title, description and labels, to find it again
    author: str
    licence: Licence
    licence_url: str | None
    credit: str  # the licence as the picture's credit names it
    page_url: str
    url: str


@dataclass(frozen=True)
class Kept:
    about: About
    path: Path
    width: int
    height: int


class Shelf:
    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def kept(self) -> dict[str, Kept]:
        """The pictures that can be used, by item."""
        found = {}
        for item, entry in self._entries().items():
            if entry["file"] and (self._folder / entry["file"]).is_file():
                about = About(item=item, **{name: entry[name] for name in _ABOUT})
                found[item] = Kept(about, self._folder / entry["file"], entry["width"], entry["height"])
        return found

    def room(self) -> int:
        """How many bytes the next picture may have."""
        return _room(self._entries())

    def full(self) -> str | None:
        """Which limit is reached, as a sentence, or None while there is room."""
        return _full(self._entries())

    async def bring(self, about: About, fetch: Fetch, look: Look) -> Path:
        """The picture's file, fetched now unless it is there already. One that was fetched and was of no use counts
        too, and is not fetched again. Raises OfNoUse for such a one, and ShelfFull when there may be no more."""
        async with self._alone():
            entries = self._entries()
            entry = entries.get(about.item)
            if entry is not None and entry["file"] is None:
                raise OfNoUse(entry["why_not"])
            if entry is not None and (self._folder / entry["file"]).is_file():
                return self._folder / str(entry["file"])
            entries.pop(about.item, None)  # it is counted once, however often its file was lost
            if (why_not := _full(entries)) is not None:
                raise ShelfFull(why_not)
            for left in self._folder.glob(".arriving-*"):
                left.unlink()  # by one that ended in the middle, since nobody else is fetching now
            part = self._folder / f".arriving-{uuid4().hex}"
            try:
                await fetch(part, _room(entries))
                size, suffix = part.stat().st_size, _SUFFIXES.get(kind_of(part) or "")
                seen = f"What {about.source} sent is not a JPEG or PNG picture." if suffix is None else await look(part)
                known = {name: value for name, value in asdict(about).items() if name in _ABOUT}
                entry = {**known, "bytes": size, "fetched_at": datetime.now(UTC).isoformat()}
                if isinstance(seen, str):
                    self._write({**entries, about.item: {**entry, "file": None, "why_not": seen}})
                    raise OfNoUse(seen)
                width, height = seen
                entry |= {"file": f"{file_tag(about.item)}{suffix}", "width": width, "height": height}
                # Counted before it has its name, so that a crash between the two leaves no picture uncounted.
                self._write({**entries, about.item: entry})
                os.replace(part, self._folder / entry["file"])
                return self._folder / str(entry["file"])
            finally:
                part.unlink(missing_ok=True)

    def remember(self, question: str, answer: object) -> None:
        """Keep what a source answered, since some may only be asked a few times a day."""
        self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        save(self._searched(question), json.dumps(answer).encode())

    def remembered(self, question: str) -> Any:
        """What was answered not long ago, or None."""
        try:
            if time.time() - self._searched(question).stat().st_mtime < REMEMBERED_SECONDS:
                return json.loads(self._searched(question).read_bytes())
        except (OSError, ValueError):
            pass
        return None

    def _searched(self, question: str) -> Path:
        return self._folder / f"search-{file_tag(question)}.json"

    @asynccontextmanager
    async def _alone(self) -> AsyncIterator[None]:
        self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        give_up = time.monotonic() + _PATIENCE_SECONDS
        with (self._folder / "ledger.lock").open("a") as lock:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > give_up:
                        raise ToolBroken("Other pictures are still being fetched.") from None
                    await asyncio.sleep(0.05)  # not waited for in the system, which would hold up all other work
            yield  # closing the file gives the lock back, and so does the end of the process

    def _entries(self) -> dict[str, dict[str, Any]]:
        try:
            entries = json.loads((self._folder / "ledger.json").read_bytes())["pictures"]
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, LookupError, TypeError):
            # Taken for an empty one, it would allow everything once more.
            raise ToolBroken("The list of the pictures that were fetched cannot be read.") from None
        return dict(entries)

    def _write(self, entries: dict[str, dict[str, Any]]) -> None:
        save(self._folder / "ledger.json", json.dumps({"pictures": entries}, ensure_ascii=False, indent=1).encode())


_ABOUT = tuple(name for name in About.__dataclass_fields__ if name != "item")


def _room(entries: dict[str, dict[str, Any]]) -> int:
    if len(entries) >= MOST_PICTURES:
        return 0
    return max(0, min(MOST_BYTES, MOST_BYTES_IN_ALL - sum(entry["bytes"] for entry in entries.values())))


def _full(entries: dict[str, dict[str, Any]]) -> str | None:
    if _room(entries) > 0:
        return None
    many = len(entries) >= MOST_PICTURES
    limit = f"{MOST_PICTURES} pictures" if many else f"{MOST_BYTES_IN_ALL / 1e6:g} MB of pictures"
    return f"The limit of {limit} is reached, so no other picture is fetched."
