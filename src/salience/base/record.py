"""Who or what decided, started, sent or stopped something: entries that each hold the hash of the one before.

So nobody can change, remove, add or move an entry without the chain no longer fitting. Somebody who can write to the
database could still write the whole rest anew. That shows against a hash that was noted outside, as in a log.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Protocol

from salience.base.payloads import Detail
from salience.base.store import utcnow
from salience.base.timetable import in_utc

FIRST_FOLLOWS = "0" * 64
_SECRET = ("token", "secret", "password", "key")


@dataclass(frozen=True)
class Entry:
    seq: int  # from 1, without gaps, for each workspace
    workspace_id: str
    at: datetime
    kind: str
    who: str
    says: str  # a sentence for a person
    detail: Detail = field(repr=False)
    before_sha256: str
    sha256: str


@dataclass(frozen=True)
class Head:
    """The newest entry of a chain: enough to write the next one, and to notice when the end was cut off."""

    seq: int
    sha256: str


START = Head(0, FIRST_FOLLOWS)


@dataclass(frozen=True)
class Broken:
    """The first entry that does not fit."""

    seq: int
    what: Literal["changed", "missing", "out_of_place"]
    sentence: str


def digest(entry: Entry) -> str:
    content = {
        "seq": entry.seq,
        "workspace_id": entry.workspace_id,
        "at": in_utc(entry.at).isoformat(timespec="microseconds"),
        "kind": entry.kind,
        "who": entry.who,
        "says": entry.says,
        "detail": entry.detail,
        "before_sha256": entry.before_sha256,
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def following(
    head: Head, workspace_id: str, at: datetime, kind: str, who: str, says: str, detail: Detail
) -> Entry:
    """The entry that comes after `head`, as it will read when it comes back from wherever it is kept."""
    _refuse_secrets(detail)
    entry = Entry(
        seq=head.seq + 1,
        workspace_id=workspace_id,
        at=in_utc(at),
        kind=_plain(kind),
        who=_plain(who),
        says=_plain(says),
        # Written and read once, so that a list is a list and nobody keeps a hand on it.
        detail=json.loads(json.dumps(detail, allow_nan=False)),
        before_sha256=head.sha256,
        sha256="",
    )
    return replace(entry, sha256=digest(entry))


def check(entries: Sequence[Entry], after: Head = START) -> Broken | None:
    """The first entry that does not fit, or None. `after` is the one before the first, for a part of a chain.

    Entries cut off at the end cannot be missed here. `check_all` does that.
    """
    last, seqs = after, {entry.seq for entry in entries}
    for entry in entries:
        expected = last.seq + 1
        if digest(entry) != entry.sha256 or (entry.seq == 1 and entry.before_sha256 != FIRST_FOLLOWS):
            return _changed(entry.seq)
        if entry.seq > expected and expected not in seqs:
            return _missing(expected)
        if entry.seq != expected or entry.workspace_id != entries[0].workspace_id:
            return Broken(entry.seq, "out_of_place", f"Entry {entry.seq} is not in its place.")
        if entry.before_sha256 != last.sha256:
            # Both have a hash that fits them, so nothing tells which of the two is the false one.
            sentence = f"Entry {entry.seq} does not follow entry {last.seq} as it is now. One of the two was replaced."
            return Broken(entry.seq, "out_of_place", sentence)
        last = Head(entry.seq, entry.sha256)
    return None


def _changed(seq: int) -> Broken:
    return Broken(seq, "changed", f"Entry {seq} was changed after it was written.")


def _missing(seq: int) -> Broken:
    return Broken(seq, "missing", f"Entry {seq} is missing.")


class Record(Protocol):
    async def append(self, workspace_id: str, kind: str, who: str, says: str, detail: Detail) -> Entry:
        """Write the next entry. Raises ValueError when `detail` has a key that looks like a secret's."""
        ...

    async def entries(self, workspace_id: str, after: int = 0, limit: int = 500) -> list[Entry]:
        """The entries later than number `after`, oldest first."""
        ...

    async def latest(self, workspace_id: str) -> Head | None:
        """The newest entry as it was noted when it was written, apart from the entries. None before the first."""
        ...


async def check_all(record: Record, workspace_id: str) -> Broken | None:
    """Walk a workspace's whole chain. Entries may be written meanwhile."""
    # Noted before anything is read, so an entry up to here that is not found was removed.
    noted, last = await record.latest(workspace_id) or START, START
    while part := await record.entries(workspace_id, after=last.seq):
        broken = check(part, last)
        if broken is not None:
            return broken
        if any(entry.seq == noted.seq and entry.sha256 != noted.sha256 for entry in part):
            return _changed(noted.seq)
        last = Head(part[-1].seq, part[-1].sha256)
    if last.seq < noted.seq:
        return _missing(last.seq + 1)
    # Noted after everything was read, so an entry that is later than this was not written by `append`.
    newest = await record.latest(workspace_id) or START
    if last.seq > newest.seq:
        added = newest.seq + 1
        return Broken(added, "out_of_place", f"Entry {added} was added behind the program's back.")
    return None


class InMemoryRecord:
    """`append` never gives way to another between reading the end of a chain and writing the next entry."""

    def __init__(self, clock: Callable[[], datetime] = utcnow) -> None:
        self._clock = clock
        self._chains: dict[str, list[Entry]] = {}

    async def append(self, workspace_id: str, kind: str, who: str, says: str, detail: Detail) -> Entry:
        head = self._head(workspace_id) or START
        entry = following(head, workspace_id, self._clock(), kind, who, says, detail)
        self._chains.setdefault(workspace_id, []).append(entry)
        return deepcopy(entry)

    async def entries(self, workspace_id: str, after: int = 0, limit: int = 500) -> list[Entry]:
        later = [entry for entry in self._chains.get(workspace_id, []) if entry.seq > after]
        return deepcopy(later[:limit])

    async def latest(self, workspace_id: str) -> Head | None:
        return self._head(workspace_id)

    def _head(self, workspace_id: str) -> Head | None:
        chain = self._chains.get(workspace_id)
        return Head(chain[-1].seq, chain[-1].sha256) if chain else None


def _refuse_secrets(value: object) -> None:
    inner: Iterable[object] = ()
    if isinstance(value, dict):
        for name in value:
            if any(word in str(name).casefold() for word in _SECRET):
                raise ValueError(f"The record keeps no secrets, so nothing in it can be called {str(name)!r}.")
        inner = value.values()
    elif isinstance(value, list | tuple):
        inner = value
    for item in inner:
        _refuse_secrets(item)


def _plain(text: str) -> str:
    """Without what a database cannot keep: the NUL character and halves of characters."""
    return text.replace("\0", "").encode("utf-8", "ignore").decode()
