"""Who or what decided, started, sent or stopped something: entries that each hold the hash of the one before.

A changed, removed, added or moved entry no longer fits. The newest entry is also noted apart from the chain, which
shows when only the end was removed. Whoever can write to both can cut off the end, write it anew, or remove everything,
and nothing in the database shows it. Only a number and hash noted outside do, as in a log.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from salience.base.payloads import Detail
from salience.base.timetable import in_utc

FIRST_FOLLOWS = "0" * 64
LEFT_OUT = "[left out]"
# Words in a name that say its value may open something.
_SECRET = frozenset(
    "token secret secrets password passwords passwd pwd passphrase key keys credential credentials authorization "
    "bearer cookie cookies apikey accesskey privatekey secretkey accesstoken authtoken refreshtoken "
    "clientsecret apitoken sshkey auth signature jwt".split()
)
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
# An address: up to its host, a user name before that, the path, and a query or fragment.
_ADDRESS = re.compile(r"([a-z][a-z0-9+.-]{0,20}://)(?:[^\s/?#@]*@)*([^\s?#]*)(?:[?#]\S*)?", re.IGNORECASE)

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Note:
    """Something to be written into the record, in the step that saves what it tells about."""

    kind: str
    who: str
    says: str
    detail: Detail = field(default_factory=dict[str, Any])


_GATES = {"evidence": "evidence check", "create": "go-ahead to create", "publish": "go-ahead to publish"}


def of_decision(
    *, approval_id: str, cycle_id: str, gate: str, status: str, by: str, reason: str, subject_sha256: str
) -> Note:
    """What is written when a request gets its answer, from whomever or whatever, or loses its turn."""
    return Note(
        "decision",
        by,
        f"The {_GATES.get(gate, gate)} was {status}.",
        {
            "approval_id": approval_id, "cycle_id": cycle_id, "gate": gate, "status": status, "reason": reason,
            "subject_sha256": subject_sha256,
        },
    )


def of_invitation(name: str, *, may_spend: bool, may_publish: bool) -> Note:
    rights = {(True, True): "what costs money and what goes outside this computer", (True, False): "what costs money",
              (False, True): "what goes outside this computer"}.get((may_spend, may_publish))
    may = f" They may also allow {rights}." if rights else ""
    return Note(
        "reviewer", "owner", f"{name} was invited as a reviewer.{may}",
        {"name": name, "may_spend": may_spend, "may_publish": may_publish},
    )


def of_removal(name: str) -> Note:
    return Note("reviewer", "owner", f"{name} is no longer a reviewer.", {"name": name})


def of_goal_stop(goal_id: str, who: str) -> Note:
    return Note("stop", who, "The goal was stopped.", {"goal_id": goal_id})


def of_goal_start(goal_id: str, who: str) -> Note:
    return Note("start", who, "The goal was started again.", {"goal_id": goal_id})


def of_order(goal_id: str, who: str, niche: str, timetable: str) -> Note:
    return Note("start", who, f"“{niche}” was ordered. {timetable}".rstrip(), {"goal_id": goal_id})


def of_timetable(goal_id: str, who: str, says: str) -> Note:
    return Note("timetable", who, says, {"goal_id": goal_id})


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
    """The entry that comes after `head`, as it will read when it comes back from wherever it is kept.

    A value whose name looks like a secret's is left out, and addresses lose their user name and query. Only names are
    looked at: a secret in a sentence, or under an ordinary name, is kept. So give chosen fields, never the whole
    detail of an event or the text of an error.
    """
    entry = Entry(
        seq=head.seq + 1,
        workspace_id=workspace_id,
        at=in_utc(at),
        kind=_plain(kind),
        who=_plain(who),
        says=_ADDRESS.sub(r"\1\2", _plain(says)),
        # Written and read once, so that a list is a list and nobody keeps a hand on it.
        detail=_without_secrets(json.loads(json.dumps(detail, allow_nan=False))),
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
        """Write the next entry, without what looks like a secret: see `following`."""
        ...

    async def entries(self, workspace_id: str, after: int = 0, limit: int = 500) -> list[Entry]:
        """The entries later than number `after`, oldest first."""
        ...

    async def latest(self, workspace_id: str) -> Head | None:
        """The newest entry as it was noted when it was written, apart from the entries. None before the first."""
        ...


async def check_all(record: Record, workspace_id: str, outside: Head | None = None) -> Broken | None:
    """Walk a workspace's whole chain. Entries may be written meanwhile.

    `outside` is an entry's number and hash as they were noted somewhere else. Without it, an end that was removed
    together with the note of the newest entry is not found.
    """
    # Noted before anything is read, so an entry up to here that is not found was removed.
    noted = [head for head in (await record.latest(workspace_id), outside) if head is not None]
    last = START
    while part := await record.entries(workspace_id, after=last.seq):
        broken = check(part, last)
        if broken is not None:
            return broken
        hashes = {entry.seq: entry.sha256 for entry in part}
        for head in noted:
            if hashes.get(head.seq, head.sha256) != head.sha256:
                sentence = f"Entry {head.seq} is not the one that was noted when it was written."
                return Broken(head.seq, "changed", sentence)
        last = Head(part[-1].seq, part[-1].sha256)
    if any(last.seq < head.seq for head in noted):
        return _missing(last.seq + 1)
    # Noted after everything was read, so an entry that is later than this was not written by `append`.
    newest = await record.latest(workspace_id)
    if newest is None and last.seq:
        lost = f"The note of which entry is the newest is missing. Entry {last.seq} is the last one found."
        return Broken(last.seq, "missing", lost)
    if newest is not None and last.seq > newest.seq:
        added = newest.seq + 1
        return Broken(added, "out_of_place", f"Entry {added} was added behind the program's back.")
    return None


class InMemoryRecord:
    """`append` never gives way to another between reading the end of a chain and writing the next entry."""

    def __init__(self, clock: Callable[[], datetime] = _now) -> None:
        self._clock = clock
        self._chains: dict[str, list[Entry]] = {}

    async def append(self, workspace_id: str, kind: str, who: str, says: str, detail: Detail) -> Entry:
        return self.add(workspace_id, Note(kind, who, says, detail))

    def add(self, workspace_id: str, note: Note) -> Entry:
        kind, who, says, detail = note.kind, note.who, note.says, note.detail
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


def _without_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        kept = {}
        for name, inner in value.items():
            name = _ADDRESS.sub(r"\1\2", name)
            if _names_a_secret(name, inner):
                logger.warning("The record left out the value of %r, which may be a secret.", name)
                inner = LEFT_OUT
            kept[name] = _without_secrets(inner)
        return kept
    if isinstance(value, list):
        return [_without_secrets(inner) for inner in value]
    return _ADDRESS.sub(r"\1\2", value) if isinstance(value, str) else value


def _names_a_secret(name: str, value: object) -> bool:
    words = {word.lower() for word in _WORD.findall(name)} | {name.lower()}  # the whole for one like `APIkey`
    # `input_tokens` and `token_count` are counts as long as they are numbers.
    if isinstance(value, int | float) and words & {"tokens", "count"}:
        words -= {"token", "tokens"}
    return not _SECRET.isdisjoint(words) or "tokens" in words


def _plain(text: str) -> str:
    """Without what a database cannot keep: the NUL character and halves of characters."""
    return text.replace("\0", "").encode("utf-8", "ignore").decode()
