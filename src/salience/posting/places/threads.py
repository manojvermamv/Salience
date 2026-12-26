"""Putting a thread there part by part, so that it ends whole or not at all.

Every place with threads makes them the same way: one post, and each further one as an answer to the one before. What
differs is how one part is made and taken back, which the place brings. The order of steps is here, once.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence

from salience.posting.contracts import NotAllowedNow, Notes, PlaceBroken, Standing
from salience.posting.kinds import part_note

# Puts one part there and gives its id. Called with a key for this part, its text and the ids of the parts before it. It
# never makes a second one for the same key: it finds out first whether an earlier try is there, or raises with
# `may_have_sent`. A refusal of this part is a `refused` Standing, and then the part is certainly not there.
Make = Callable[[str, str, tuple[str, ...]], Awaitable[str | Standing]]
# Takes one part back by its id. True only when the place says that it is gone.
TakeBack = Callable[[str], Awaitable[bool]]
# Gets one part ready at the place, as far as that makes no post, from its text and the ids of the parts before it. For a
# place where that takes long: nothing slow may lie between the question whether a post may be made and the making.
Ready = Callable[[str, tuple[str, ...]], Awaitable[Standing | None]]


_TAKEN_BACK = "taken back"  # how often parts were, so that the next ones have other keys
_LEAVING = "taking back"  # there while it was begun and is not known to be done
_TRYING = "trying part"  # the number of the part whose try is not known to have failed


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
    parts: Sequence[str], key: str, notes: Notes, name: str, *, make: Make, take_back: TakeBack, ready: Ready | None = None
) -> tuple[str, ...] | Standing:
    """Make the parts that are not there yet, and give the ids of all. `name` is the place's, for sentences.

    A part has the same key in every try, until parts were taken back: a service that remembers keys would otherwise give
    back a post that is gone. `may_post` is asked before each. When it says no, or a part is refused, those that are there
    are taken back. If one of them stays, the answer is `unknown`, or the error says `may_have_sent`, so nothing is sent
    anew by itself.
    """
    if (await notes.read()).get(_LEAVING) and not await _all_back(await there(notes, len(parts)), notes, take_back):
        return partly(name, len(await there(notes, len(parts))), len(parts))
    ids, kept = await there(notes, len(parts)), await notes.read()
    taken_back, trying = kept.get(_TAKEN_BACK, "0"), kept.get(_TRYING)
    for number in range(len(ids) + 1, len(parts) + 1):
        may_be_there = trying == str(number)  # from an earlier try, and only the place can find out
        if ready is not None:
            try:
                never = await ready(parts[number - 1], ids)
            except PlaceBroken as broken:
                broken.may_have_sent = may_be_there or bool(ids)
                raise
            if never is not None:
                if await _all_back(ids, notes, take_back):
                    return never
                return partly(name, len(await there(notes, len(parts))), len(parts), why=never.reason or "")
        try:
            await notes.may_post()
        except NotAllowedNow as no:
            # Nothing is torn while a part may hang there that nobody knows of.
            no.may_have_sent = may_be_there or not await _all_back(ids, notes, take_back)
            raise
        await notes.write(_TRYING, str(number))
        try:
            made = await make(f"{key} {taken_back} {number}", parts[number - 1], ids)
        except PlaceBroken as broken:
            if not (broken.may_have_sent or may_be_there):
                await not_there(notes)
            broken.may_have_sent = broken.may_have_sent or may_be_there or bool(ids)
            raise
        if isinstance(made, Standing):
            await not_there(notes)
            if await _all_back(ids, notes, take_back):
                return made
            return partly(name, len(await there(notes, len(parts))), len(parts), why=made.reason or "")
        await notes.write(part_note(number), made)
        ids = (*ids, made)
    return ids


async def take_all_back(count: int, notes: Notes, name: str, *, take_back: TakeBack) -> Standing:
    """Take back every part that is noted, of a thread that is not to be gone on with."""
    if await _all_back(await there(notes, count), notes, take_back):
        return Standing(state="not_there")
    return partly(name, len(await there(notes, count)), count)


async def not_there(notes: Notes) -> None:
    """Note that the last try made no post. For a place that found that out by itself, before it goes on."""
    await notes.write(_TRYING, "")


async def _all_back(ids: Sequence[str], notes: Notes, take_back: TakeBack) -> bool:
    """Take back the last part first, so that no part ever hangs under one that is gone."""
    if not ids:
        await notes.write(_LEAVING, "")
        return True
    # Both before the first is gone: whoever goes on after a cut finishes this, and uses no key of a post that is gone.
    await notes.write(_LEAVING, "yes")
    await notes.write(_TAKEN_BACK, str(int((await notes.read()).get(_TAKEN_BACK, "0")) + 1))
    await not_there(notes)
    for number in range(len(ids), 0, -1):
        try:
            if not await take_back(ids[number - 1]):
                return False
        except PlaceBroken:
            return False
        await notes.write(part_note(number), "")
    await notes.write(_LEAVING, "")
    return True


def partly(name: str, count: int, of: int, *, why: str = "", address: str | None = None) -> Standing:
    """A thread of which only the first parts are there, for a person who has to look."""
    first = "the first post" if count == 1 else f"the first {count} posts"
    says = f"Only {first} of this thread of {of} {'is' if count == 1 else 'are'} on {name}."
    to_do = "Say that it is there to leave it so. Say that it is not, and it is taken down before all is sent anew."
    return Standing(
        state="unknown", reason=" ".join(filter(None, [why, says, to_do])), could_be=(address,) if address else ()
    )


def missing(name: str, left: int, of: int) -> str:
    """What to say beside a thread that is there, but not whole."""
    return f"Only {left} of the {of} posts of this thread {'is' if left == 1 else 'are'} on {name}."
