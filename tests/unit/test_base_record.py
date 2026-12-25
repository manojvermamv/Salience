"""Who or what decided, kept so that a change to it shows."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta
from itertools import combinations
from time import perf_counter
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from support.places import Clock

from salience.shared.record import (
    FIRST_FOLLOWS,
    START,
    Broken,
    Entry,
    Head,
    InMemoryRecord,
    check,
    check_all,
    digest,
    following,
)

HIVE = "00000000-0000-0000-0000-000000000001"
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def chain(count: int = 6) -> list[Entry]:
    made: list[Entry] = []
    head = START
    for n in range(count):
        entry = following(
            head, HIVE, NOW + timedelta(minutes=n), "decision", "checks", f"Decision {n}.", {"price_micros": n}
        )
        made.append(entry)
        head = Head(entry.seq, entry.sha256)
    return made


def rehashed(entry: Entry, **changes: Any) -> Entry:
    """A changed entry with a hash that fits it, as somebody would write it who knows how the record works."""
    changed = replace(entry, **changes)
    return replace(changed, sha256=digest(changed))


# --- An entry and its hash


def test_an_entry_holds_the_hash_of_the_one_before_and_the_first_follows_zeros() -> None:
    first, second = chain(2)
    assert FIRST_FOLLOWS == "0" * 64
    assert (first.seq, first.before_sha256) == (1, FIRST_FOLLOWS)
    assert (second.seq, second.before_sha256) == (2, first.sha256)
    assert first.sha256 == digest(first)


def test_the_hash_is_over_sorted_json_of_everything_but_itself() -> None:
    entry = chain(1)[0]
    content = {
        "seq": 1,
        "workspace_id": HIVE,
        "at": "2026-12-23T12:00:00.000000+00:00",
        "kind": "decision",
        "who": "checks",
        "says": "Decision 0.",
        "detail": {"price_micros": 0},
        "before_sha256": FIRST_FOLLOWS,
    }
    assert set(content) == {field.name for field in fields(Entry)} - {"sha256"}
    text = json.dumps(content, sort_keys=True, separators=(",", ":"))
    assert entry.sha256 == hashlib.sha256(text.encode()).hexdigest()


def test_the_same_moment_in_another_zone_and_another_order_of_keys_have_the_same_hash() -> None:
    entry = following(START, HIVE, NOW, "stop", "owner", "Stopped.", {"a": 1, "b": {"c": 2, "d": 3}})
    same = replace(entry, at=NOW.astimezone(ZoneInfo("Asia/Kolkata")), detail={"b": {"d": 3, "c": 2}, "a": 1})
    assert digest(same) == entry.sha256


def test_what_is_kept_is_what_comes_back_from_a_database() -> None:
    entry = following(
        START, HIVE, NOW, "stop\0", "owner", "Stopped\0 \ud800everything.", {"places": ("a", "b"), 5: None}
    )
    assert (entry.kind, entry.says) == ("stop", "Stopped everything.")
    assert entry.detail == {"places": ["a", "b"], "5": None}


@pytest.mark.parametrize("detail", [{"at": NOW}, {"price": float("nan")}])
def test_what_json_cannot_hold_is_refused(detail: dict[str, Any]) -> None:
    with pytest.raises((TypeError, ValueError)):
        following(START, HIVE, NOW, "stop", "owner", "Stopped.", detail)


def kept(detail: dict[str, Any], says: str = "Started.") -> Entry:
    return following(START, HIVE, NOW, "start", "checks", says, detail)


@pytest.mark.parametrize(
    "name",
    [
        "token", "access_token", "accessToken", "clientSecret", "PASSWORD", "passwd", "api-key", "api_key", "APIKey",
        "APIkey", "apitoken", "sshkey", "auth", "signature", "jwt",
        "apikey", "key", "key2", "keys", "credential", "credentials", "authorization", "Authorization", "cookie",
        "Set-Cookie", "private.key", "refresh_tokens",
    ],
)  # fmt: skip
def test_a_value_named_like_a_secret_is_left_out_and_nothing_fails(
    name: str, caplog: pytest.LogCaptureFixture
) -> None:
    entry = kept({"tool": {"settings": [{name: "hunter2"}, ({name: ["hunter2"]},)]}, "n": 1})
    assert entry.detail == {"tool": {"settings": [{name: "[left out]"}, [{name: "[left out]"}]]}, "n": 1}
    assert digest(entry) == entry.sha256
    assert name in caplog.text
    assert "hunter2" not in caplog.text


def test_ordinary_names_keep_their_values(caplog: pytest.LogCaptureFixture) -> None:
    detail = {
        "keywords": ["bees"], "keyframes": 3, "input_tokens": 5, "monkey": "Bo", "secretary": "Al", "author": "Zoë",
        "tokenizer": "t", "outputTokens": 7, "goal_sha256": "ab",
    }  # fmt: skip
    assert kept(detail).detail == detail
    assert caplog.text == ""


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("https://x.org/a?access_token=abc", "https://x.org/a"),
        ("https://x.org/a#access_token=abc", "https://x.org/a"),
        ("postgresql://bee:pw@db:5432/hive", "postgresql://db:5432/hive"),
        ("See https://bee@x.org/a?b=c now, or HTTPS://y.org/?q", "See https://x.org/a now, or HTTPS://y.org/"),
        ("https://social.example/@bee/12", "https://social.example/@bee/12"),
        ("Is it there? Yes, bee@x.org.", "Is it there? Yes, bee@x.org."),
    ],
)
def test_addresses_lose_what_may_be_a_secret(text: str, left: str) -> None:
    entry = kept({"in": [text], text: 1}, says=text)
    assert entry.detail == {"in": [left], left: 1}
    assert entry.says == left


def test_a_long_text_without_an_address_is_no_trouble() -> None:
    began = perf_counter()
    assert kept({"text": "a" * 200_000}).detail == {"text": "a" * 200_000}
    assert perf_counter() - began < 2


# --- Whether it was changed


def test_an_untouched_chain_fits() -> None:
    assert check([]) is None
    assert check(chain(1)) is None
    assert check(chain()) is None


def test_a_part_of_a_chain_fits_after_the_entry_before_it() -> None:
    entries = chain()
    assert check(entries[3:], Head(3, entries[2].sha256)) is None
    assert check(entries[3:], Head(3, "f" * 64)) == Broken(
        4, "out_of_place", "Entry 4 does not follow entry 3 as it is now. One of the two was replaced."
    )


CHANGES: dict[str, Callable[[Entry], Any]] = {
    "seq": lambda entry: entry.seq + 100,
    "workspace_id": lambda entry: "00000000-0000-0000-0000-000000000009",
    "at": lambda entry: entry.at + timedelta(microseconds=1),
    "kind": lambda entry: "stop",
    "who": lambda entry: "owner",
    "says": lambda entry: entry.says + " ",
    "detail": lambda entry: {**entry.detail, "more": None},
    "before_sha256": lambda entry: "f" * 64,
    "sha256": lambda entry: "f" * 64,
}


@pytest.mark.parametrize("name", [field.name for field in fields(Entry)])
@pytest.mark.parametrize("n", range(6))
def test_a_change_of_anything_in_any_entry_is_found_and_named(n: int, name: str) -> None:
    entries = chain()
    entries[n] = replace(entries[n], **{name: CHANGES[name](entries[n])})
    assert check(entries) == Broken(
        entries[n].seq, "changed", f"Entry {entries[n].seq} was changed after it was written."
    )


@pytest.mark.parametrize("name", ["at", "kind", "who", "says", "detail"])
@pytest.mark.parametrize("n", range(5))
def test_a_change_with_a_new_hash_is_found_at_the_next_entry(n: int, name: str) -> None:
    entries = chain()
    entries[n] = rehashed(entries[n], **{name: CHANGES[name](entries[n])})
    broken = check(entries)
    assert broken is not None
    assert (broken.seq, broken.what) == (n + 2, "out_of_place")


@pytest.mark.parametrize("n", range(5))
def test_a_removed_entry_is_named(n: int) -> None:
    entries = chain()
    del entries[n]
    assert check(entries) == Broken(n + 1, "missing", f"Entry {n + 1} is missing.")


@pytest.mark.parametrize(("a", "b"), list(combinations(range(6), 2)))
def test_two_swapped_entries_are_found(a: int, b: int) -> None:
    entries = chain()
    entries[a], entries[b] = entries[b], entries[a]
    assert check(entries) == Broken(b + 1, "out_of_place", f"Entry {b + 1} is not in its place.")


@pytest.mark.parametrize(("a", "b"), list(combinations(range(6), 2)))
def test_two_entries_that_swapped_their_numbers_are_found(a: int, b: int) -> None:
    entries = chain()
    entries[a], entries[b] = replace(entries[b], seq=a + 1), replace(entries[a], seq=b + 1)
    broken = check(entries)
    assert broken is not None
    assert (broken.seq, broken.what) == (a + 1, "changed")


@pytest.mark.parametrize("n", range(7))
def test_an_added_copy_is_found(n: int) -> None:
    entries = chain()
    entries.insert(n, chain()[2])
    broken = check(entries)
    if n in (2, 3):  # beside the one it is a copy of, so it is the second of the two that is too many
        assert broken == Broken(3, "out_of_place", "Entry 3 is not in its place.")
    else:
        assert broken is not None
        assert (broken.seq, broken.what) == (3, "out_of_place")


@pytest.mark.parametrize("n", range(1, 6))
def test_an_added_entry_that_fits_the_one_before_it_is_found(n: int) -> None:
    """The ones after it are renumbered, or it has the number of the one that it pushes away."""
    entries = chain()
    before = entries[n - 1]
    added = following(Head(before.seq, before.sha256), HIVE, NOW, "decision", "owner", "Yes to all.", {})
    pushed = [*entries[:n], added, *(replace(entry, seq=entry.seq + 1) for entry in entries[n:])]
    beside = [*entries[:n], added, *entries[n:]]
    assert check(pushed) == Broken(n + 2, "changed", f"Entry {n + 2} was changed after it was written.")
    assert check(beside) == Broken(n + 1, "out_of_place", f"Entry {n + 1} is not in its place.")


def test_a_first_entry_that_follows_something_was_changed() -> None:
    first = rehashed(chain(1)[0], before_sha256="f" * 64)
    assert check([first]) == Broken(1, "changed", "Entry 1 was changed after it was written.")


def test_an_entry_of_another_workspace_is_out_of_place() -> None:
    entries = chain(2)
    other = rehashed(entries[1], workspace_id="00000000-0000-0000-0000-000000000009")
    assert check([entries[0], other]) == Broken(2, "out_of_place", "Entry 2 is not in its place.")


# --- Keeping it


@pytest.fixture
def clock() -> Clock:
    return Clock(NOW)


@pytest.fixture
def record(clock: Clock) -> InMemoryRecord:
    return InMemoryRecord(clock)


async def fill(record: InMemoryRecord, count: int, workspace_id: str = HIVE) -> list[Entry]:
    return [
        await record.append(workspace_id, "decision", "checks", f"Decision {n}.", {"n": n}) for n in range(count)
    ]


@pytest.mark.asyncio
async def test_each_workspace_has_a_chain_of_its_own(record: InMemoryRecord, clock: Clock) -> None:
    assert await record.latest(HIVE) is None
    assert await record.entries(HIVE) == []
    first = await record.append(HIVE, "decision", "owner", "Yes.", {"gate": "create"})
    clock.forward(hours=1)
    other = await record.append("another", "stop", "owner", "Stopped.", {})
    second = await record.append(HIVE, "stop", "owner", "Stopped.", {})
    assert first == following(START, HIVE, NOW, "decision", "owner", "Yes.", {"gate": "create"})
    assert (second.seq, second.before_sha256, second.at) == (2, first.sha256, NOW + timedelta(hours=1))
    assert (other.seq, other.before_sha256) == (1, FIRST_FOLLOWS)
    assert await record.entries(HIVE) == [first, second]
    assert await record.latest(HIVE) == Head(2, second.sha256)


@pytest.mark.asyncio
async def test_entries_come_in_parts(record: InMemoryRecord) -> None:
    entries = await fill(record, 7)
    assert await record.entries(HIVE, after=2, limit=3) == entries[2:5]
    assert await record.entries(HIVE, after=5, limit=3) == entries[5:]
    assert await record.entries(HIVE, after=7) == []


@pytest.mark.asyncio
async def test_nobody_changes_the_record_by_changing_what_they_were_given(record: InMemoryRecord) -> None:
    detail = {"places": ["own-page"]}
    given = await record.append(HIVE, "decision", "owner", "Yes.", detail)
    detail["places"].append("youtube")
    given.detail["places"].append("youtube")
    (await record.entries(HIVE))[0].detail["places"].append("youtube")
    assert (await record.entries(HIVE))[0].detail == {"places": ["own-page"]}


@pytest.mark.asyncio
async def test_a_refused_entry_leaves_the_chain_as_it_was(record: InMemoryRecord) -> None:
    await fill(record, 2)
    with pytest.raises(TypeError):
        await record.append(HIVE, "start", "checks", "Started.", {"at": NOW})
    await fill(record, 1)
    assert await check_all(record, HIVE) is None


class Tampered(InMemoryRecord):
    """A record that somebody changed behind the program's back."""

    def __init__(self, entries: list[Entry], head: Head | None) -> None:
        super().__init__()
        self.stored = entries
        self.head = head

    async def entries(self, workspace_id: str, after: int = 0, limit: int = 500) -> list[Entry]:
        return [entry for entry in self.stored if entry.seq > after][: min(limit, 2)]  # in short parts

    async def latest(self, workspace_id: str) -> Head | None:
        return self.head


def head_of(entries: list[Entry]) -> Head:
    return Head(entries[-1].seq, entries[-1].sha256)


@pytest.mark.asyncio
async def test_a_whole_record_is_checked_in_parts() -> None:
    entries = chain()
    assert await check_all(Tampered([], None), HIVE) is None
    assert await check_all(Tampered(entries, head_of(entries)), HIVE) is None
    for n in range(6):
        changed = [*entries]
        changed[n] = replace(entries[n], who="owner")
        broken = await check_all(Tampered(changed, head_of(entries)), HIVE)
        assert broken is not None
        assert (broken.seq, broken.what) == (n + 1, "changed")


@pytest.mark.parametrize("left", range(6))
@pytest.mark.asyncio
async def test_entries_removed_from_the_end_are_found(left: int) -> None:
    entries = chain()
    broken = await check_all(Tampered(entries[:left], head_of(entries)), HIVE)
    assert broken == Broken(left + 1, "missing", f"Entry {left + 1} is missing.")


@pytest.mark.asyncio
async def test_an_entry_added_at_the_end_is_found() -> None:
    entries = chain()
    added = following(head_of(entries), HIVE, NOW, "decision", "owner", "Yes to all.", {})
    broken = await check_all(Tampered([*entries, added], head_of(entries)), HIVE)
    assert broken == Broken(7, "out_of_place", "Entry 7 was added behind the program's back.")


@pytest.mark.asyncio
async def test_a_removed_note_of_the_newest_entry_is_named_as_that() -> None:
    assert await check_all(Tampered(chain(), None), HIVE) == Broken(
        6, "missing", "The note of which entry is the newest is missing. Entry 6 is the last one found."
    )


@pytest.mark.asyncio
async def test_a_last_entry_with_a_new_hash_is_found() -> None:
    entries = chain()
    changed = [*entries[:-1], rehashed(entries[-1], who="owner")]
    broken = await check_all(Tampered(changed, head_of(entries)), HIVE)
    assert broken == Broken(6, "changed", "Entry 6 is not the one that was noted when it was written.")


@pytest.mark.parametrize("left", [0, 4])
@pytest.mark.asyncio
async def test_an_end_cut_off_together_with_its_note_shows_only_against_a_hash_from_outside(left: int) -> None:
    entries = chain()
    cut = Tampered(entries[:left], head_of(entries[:left]) if left else None)
    assert await check_all(cut, HIVE) is None
    assert await check_all(cut, HIVE, head_of(entries)) == Broken(
        left + 1, "missing", f"Entry {left + 1} is missing."
    )


@pytest.mark.asyncio
async def test_a_chain_written_anew_shows_against_a_hash_from_outside() -> None:
    entries, anew = chain(), list[Entry]()
    for entry in entries:
        head = head_of(anew) if anew else START
        anew.append(rehashed(entry, before_sha256=head.sha256, who="owner"))
    assert await check_all(Tampered(anew, head_of(anew)), HIVE) is None
    assert await check_all(Tampered(anew, head_of(anew)), HIVE, head_of(entries[:3])) == Broken(
        3, "changed", "Entry 3 is not the one that was noted when it was written."
    )
    assert await check_all(Tampered(entries, head_of(entries)), HIVE, head_of(entries[:3])) is None


@pytest.mark.asyncio
async def test_a_record_that_grows_while_it_is_checked_is_not_called_broken() -> None:
    class Growing(InMemoryRecord):
        """Gets a new entry before and after each question, as from another process, up to 40."""

        async def grow(self) -> None:
            if len(await super().entries(HIVE)) < 40:
                await self.append(HIVE, "decision", "checks", "Yes.", {})

        async def entries(self, workspace_id: str, after: int = 0, limit: int = 500) -> list[Entry]:
            await self.grow()
            found = await super().entries(workspace_id, after, 2)
            await self.grow()
            return found

        async def latest(self, workspace_id: str) -> Head | None:
            await self.grow()
            found = await super().latest(workspace_id)
            await self.grow()
            return found

    assert await check_all(Growing(), HIVE) is None


@pytest.mark.asyncio
async def test_a_number_of_tokens_is_kept_and_a_token_is_not() -> None:
    entry = await InMemoryRecord().append("w", "decision", "owner", "Yes.", {"token_count": 5, "token": 5})
    assert entry.detail == {"token_count": 5, "token": "[left out]"}
