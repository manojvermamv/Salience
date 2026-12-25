"""Putting a thread there part by part, so that it ends whole or not at all.

Every place with threads makes them the same way: one post, and each further one as an answer to the one before. What
differs is how one part is made and taken back, which the place brings. The order of steps is here, once.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence

from salience.posting.contracts import NotAllowedNow, Notes, PlaceBroken, Standing

# Puts one part there and gives its id. Called with a key for this part, its text and the ids of the parts before it. It
# never makes a second one for the same key: it finds out first whether an earlier try is there, or raises with
# `may_have_sent`. A refusal of this part is a `refused` Standing, and then the part is certainly not there.
Make = Callable[[str, str, tuple[str, ...]], Awaitable[str | Standing]]
# Takes one part back by its id. True only when the place says that it is gone.
TakeBack = Callable[[str], Awaitable[bool]]


_TAKEN_BACK = "taken back"  # how often all parts were


def part_note(number: int) -> str:
    """The note that holds the id of a part that is there."""
    return f"part {number}"


async def there(notes: Notes, count: int) -> tuple[str, ...]:
    """The ids of the parts that are noted, in order, up to the first that is not."""
    kept, ids = await notes.read(), []
    for number in range(1, count + 1):
        noted = kept.get(part_note(number))
        if not noted:
            break
        ids.append(noted)
    return tuple(ids)


async def put_there(
    parts: Sequence[str], key: str, notes: Notes, name: str, *, make: Make, take_back: TakeBack
) -> tuple[str, ...] | Standing:
    """Make the parts that are not there yet, and give the ids of all. `name` is the place's, for sentences.

    A part has the same key in every try, until all were taken back: a service that remembers keys would otherwise give
    back a post that is gone. `may_post` is asked before each. When it says no, or a part is refused, those that are there are taken back. If one
    of them stays, the answer is `unknown`, or the error says `may_have_sent`, so nothing is sent anew by itself.
    """
    ids, taken_back = await there(notes, len(parts)), (await notes.read()).get(_TAKEN_BACK, "0")
    for number in range(len(ids) + 1, len(parts) + 1):
        try:
            await notes.may_post()
        except NotAllowedNow as no:
            no.may_have_sent = no.may_have_sent or not await _all_back(ids, notes, take_back)
            raise
        try:
            made = await make(f"{key} {taken_back} {number}", parts[number - 1], ids)
        except PlaceBroken as broken:
            broken.may_have_sent = broken.may_have_sent or bool(ids)
            raise
        if isinstance(made, Standing):
            if await _all_back(ids, notes, take_back):
                return made
            return partly(name, len(await there(notes, len(parts))), len(parts), why=made.reason or "")
        await notes.write(part_note(number), made)
        ids = (*ids, made)
    return ids


async def _all_back(ids: Sequence[str], notes: Notes, take_back: TakeBack) -> bool:
    """Take back the last part first, so that no part ever hangs under one that is gone."""
    for number in range(len(ids), 0, -1):
        try:
            if not await take_back(ids[number - 1]):
                return False
        except PlaceBroken:
            return False
        await notes.write(part_note(number), "")
    if ids:
        await notes.write(_TAKEN_BACK, str(int((await notes.read()).get(_TAKEN_BACK, "0")) + 1))
    return True


def partly(name: str, count: int, of: int, *, why: str = "", address: str | None = None) -> Standing:
    """A thread of which only the first parts are there, for a person who has to look."""
    first = "the first post" if count == 1 else f"the first {count} posts"
    says = f"Only {first} of this thread of {of} {'is' if count == 1 else 'are'} on {name}."
    to_do = "Delete them there first if you want it sent anew, and then say that it is not there."
    return Standing(
        state="unknown", reason=" ".join(filter(None, [why, says, to_do])), could_be=(address,) if address else ()
    )
