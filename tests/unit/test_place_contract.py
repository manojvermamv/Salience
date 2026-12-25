"""The shared suite for places passes good places and catches each way a place can be wrong."""

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from salience.posting.contracts import NotAllowedNow, Notes, Numbers, PlaceBroken, Post, Standing, Usable
from support.place_contract import CannotStage, check_place, check_words
from support.places import (
    ACCOUNT,
    NOT_THERE,
    KeyedPaperPlace,
    PaperCase,
    PaperDown,
    PaperPlace,
    PaperService,
    WordPaperPlace,
    refused,
)

log = logging.getLogger("paper")


@pytest.mark.asyncio
@pytest.mark.parametrize("place", [PaperPlace, KeyedPaperPlace])
async def test_good_places_pass_with_nothing_left_out(tmp_path: Path, place: type[PaperPlace]) -> None:
    assert await check_place(lambda case: place(case.service), lambda: PaperCase(tmp_path)) == ()


@pytest.mark.asyncio
async def test_what_a_service_cannot_stage_is_named(tmp_path: Path) -> None:
    class Plain(PaperCase):
        async def look_alike(self) -> str:
            raise CannotStage

        async def other_account(self) -> None:
            raise CannotStage

        async def pass_time(self, seconds: float) -> None:
            raise CannotStage

        def is_live(self) -> bool:
            raise CannotStage

    left_out = await check_place(lambda case: KeyedPaperPlace(case.service), lambda: Plain(tmp_path))
    assert left_out == (
        "the time a key is safe", "live only when it is", "a post that only looks alike", "another account"
    )
    left_out = await check_place(
        lambda case: PaperPlace(case.service, can_take_down=False, gives_numbers=False), lambda: PaperCase(tmp_path)
    )
    assert left_out == ("taking down", "taking down in vain", "numbers")


@pytest.mark.asyncio
async def test_notes_that_were_not_cut_are_named(tmp_path: Path) -> None:
    class ManyParts(PaperPlace):
        async def send(self, post: Post, key: str, notes: Notes) -> Standing:
            for part in range(25):
                await notes.write(f"part-{part}", "there")
            return await super().send(post, key, notes)

    left_out = await check_place(lambda case: ManyParts(case.service), lambda: PaperCase(tmp_path))
    assert left_out == ("dying at a note after the 20th",)


class SendsWhenChecked(PaperPlace):
    async def check(self) -> Usable:
        self.service.draft(self.token)
        return await super().check()


class ReadsDifferentlyEachTime(PaperPlace):
    count = 0

    def shown(self, post: Post) -> Any:
        self.count += 1
        return super().shown(post).model_copy(update={"text": str(self.count)})


class ForgetsItsKey(KeyedPaperPlace):
    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        return await super().send(post, f"{key}-{datetime.now()}", notes)


class AdoptsLookAlikes(PaperPlace):
    async def _search(self, post: Post, key: str, notes: Notes) -> Standing:
        alike = self.service.titled(self.token, post.title)
        return self._standing(alike[0]) if alike else NOT_THERE


class GuessesThatItIsNotThere(KeyedPaperPlace):
    async def _search(self, post: Post, key: str, notes: Notes) -> Standing:
        return NOT_THERE


class SendsWhenLooking(PaperPlace):
    async def _search(self, post: Post, key: str, notes: Notes) -> Standing:
        return await self.send(post, key, notes)


class NotesTooLate(PaperPlace):
    """Right in every case but one: a program that dies between the post and the note."""

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        if "draft" in await notes.read():
            return await super().send(post, key, notes)
        try:
            draft = self.service.draft(self.token)
        except PaperDown:
            raise PlaceBroken("Paper cannot be reached.") from None
        try:
            await notes.may_post()
            return self._standing(self.service.publish(self.token, post.title, draft=draft))
        except PaperDown:
            raise PlaceBroken("Paper stopped answering.", may_have_sent=True) from None
        finally:
            await notes.write("draft", draft)


class KnowsOneAccount(PaperPlace):
    async def check(self) -> Usable:
        return (await super().check()).model_copy(update={"account": ACCOUNT})


class CallsAnOutageNotThere(PaperPlace):
    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        try:
            return await super().look(post, key, notes, handle, since)
        except PlaceBroken:
            return NOT_THERE


class HidesThatItMayHaveSent(PaperPlace):
    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        try:
            return await super().send(post, key, notes)
        except NotAllowedNow:
            raise
        except PlaceBroken as broken:
            raise PlaceBroken(str(broken)) from None


class NeverAsksAtTheEnd(PaperPlace):
    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        kept = notes

        class Deaf:
            read, write = kept.read, kept.write

            async def may_post(self) -> None:
                await kept.read()

        return await super().send(post, key, Deaf())


class LetsErrorsOut(PaperPlace):
    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        self.service.who(self.token)
        return await super().look(post, key, notes, handle, since)


class BelievesItRemoved(PaperPlace):
    gone: set[str] = set()

    async def remove(self, handle: str) -> Standing:
        self.gone.add(handle)
        return await super().remove(handle)

    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        return NOT_THERE if handle in self.gone else await super().look(post, key, notes, handle, since)


class CallsUnknownNumbersZero(PaperPlace):
    async def numbers(self, handle: str) -> Numbers:
        return (await super().numbers(handle)).model_copy(update={"views": 0})


class TellsInAnAnswer(PaperPlace):
    async def check(self) -> Usable:
        return Usable(account=f"{self.service.who(self.token)} {self.token}")


class TellsInANote(PaperPlace):
    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        await notes.write("how", f"with {self.token}")
        return await super().send(post, key, notes)


class TellsInAnError(PaperPlace):
    async def look(self, post: Post, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        try:
            self.service.who(self.token)
        except PaperDown as error:
            raise PlaceBroken("Paper cannot be reached.") from error
        return await super().look(post, key, notes, handle, since)


class TellsInALog(PaperPlace):
    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        log.debug("sending with %s", self.token)
        return await super().send(post, key, notes)


class NamesItsKeyTooLong(KeyedPaperPlace):
    """The service forgets a key after an hour; the card says a day."""

    def __init__(self, service: PaperService) -> None:
        super().__init__(service, same_key_seconds=86_400)


class AdoptsOnceItHasBegun(PaperPlace):
    """Takes any post with the same title for its own, but only after a send that was cut off."""

    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        alike = self.service.titled(self.token, post.title) if "begun" in await notes.read() else []
        await notes.may_post()
        await notes.write("begun", "yes")
        try:
            return self._standing(alike[0] if alike else self.service.publish(self.token, post.title))
        except PaperDown:
            raise PlaceBroken("Paper stopped answering.", may_have_sent=True) from None

    async def _search(self, post: Post, key: str, notes: Notes) -> Standing:
        alike = self.service.titled(self.token, post.title) if "begun" in await notes.read() else []
        return self._standing(alike[0]) if alike else NOT_THERE


class SaysLiveTooSoon(PaperPlace):
    def _standing(self, handle: str) -> Standing:
        standing = super()._standing(handle)
        return standing.model_copy(update={"state": "live"}) if standing.state == "delivered" else standing


class IgnoresItsEnd(PaperPlace):
    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        try:
            await asyncio.sleep(0)
        except asyncio.CancelledError:
            pass
        return await super().send(post, key, notes)


class LetsErrorsOutOfSend(PaperPlace):
    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        self.service.who(self.token)
        return await super().send(post, key, notes)


class CallsAnOutageARefusal(PaperPlace):
    async def send(self, post: Post, key: str, notes: Notes) -> Standing:
        return refused("Paper said no.") if self.service.down else await super().send(post, key, notes)


class CountsZeroInAnOutage(PaperPlace):
    async def numbers(self, handle: str) -> Numbers:
        if self.service.down:
            return Numbers(read_at=datetime.now(UTC), views=0, likes=0)
        return await super().numbers(handle)


class KnowsEveryAddress(PaperPlace):
    def handle_at(self, address: str) -> str | None:
        return address.rpartition("/")[2]


class KnowsNoAddress(PaperPlace):
    def handle_at(self, address: str) -> str | None:
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("place", "complaint"),
    [
        (SendsWhenChecked, "check changed something"),
        (ReadsDifferentlyEachTime, "reads differently"),
        (ForgetsItsKey, "second post"),
        (AdoptsLookAlikes, "looks alike"),
        (GuessesThatItIsNotThere, "not_there"),
        (SendsWhenLooking, "look changed something"),
        (NotesTooLate, "died just before note 1 was kept, going on made a second post"),
        (KnowsOneAccount, "another account"),
        (CallsAnOutageNotThere, "could not be asked"),
        (HidesThatItMayHaveSent, "may_have_sent"),
        (NeverAsksAtTheEnd, "a stop cannot reach it"),
        (LetsErrorsOut, "PaperDown"),
        (BelievesItRemoved, "still there"),
        (CallsUnknownNumbersZero, "views"),
        (NamesItsKeyTooLong, "second post within the time the card names"),
        (AdoptsOnceItHasBegun, "that was there before"),
        (SaysLiveTooSoon, "still working on it"),
        (IgnoresItsEnd, "told to end"),
        (LetsErrorsOutOfSend, "send raised PaperDown"),
        (CallsAnOutageARefusal, "refused for good"),
        (CountsZeroInAnOutage, "could not be asked"),
        (KnowsEveryAddress, "elsewhere"),
        (KnowsNoAddress, "its own address"),
        (TellsInAnAnswer, "secret"),
        (TellsInANote, "secret"),
        (TellsInAnError, "secret"),
        (TellsInALog, "secret"),
    ],
)
async def test_each_way_to_be_wrong_is_caught(tmp_path: Path, place: type[PaperPlace], complaint: str) -> None:
    services: list[PaperService] = []

    def make(case: PaperCase) -> PaperPlace:
        services.append(case.service)
        return place(case.service)

    with pytest.raises(AssertionError, match=complaint) as caught:
        await check_place(make, lambda: PaperCase(tmp_path))
    assert not any(service.token in str(caught.value) for service in services)


# --- Words


@pytest.mark.asyncio
async def test_a_good_place_for_words_and_threads_passes_with_nothing_left_out(tmp_path: Path) -> None:
    assert await check_words(lambda case: WordPaperPlace(case.service), lambda: PaperCase(tmp_path)) == ()
    assert await check_place(lambda case: WordPaperPlace(case.service), lambda: PaperCase(tmp_path)) == ()


class ForgetsWhatIsThere(WordPaperPlace):
    """Leaves the first parts of a thread behind after a no."""

    async def _take_back(self, post: str) -> bool:
        return True


class SaysAllIsBack(WordPaperPlace):
    async def _take_back(self, post: str) -> bool:
        await super()._take_back(post)
        return True


class HangsAllUnderTheFirst(WordPaperPlace):
    def _all_from(self, first: str) -> tuple[str, ...]:
        return (first,)


class CallsAPartTheWhole(WordPaperPlace):
    async def look_words(self, words: Any, key: str, notes: Notes, handle: str | None, since: datetime) -> Standing:
        standing = await super().look_words(words, key, notes, handle, since)
        return NOT_THERE if standing.state == "unknown" and "Only" in (standing.reason or "") else standing


class NewKeyForEachTry(WordPaperPlace):
    async def send_words(self, words: Any, key: str, notes: Notes) -> Standing:
        return await super().send_words(words, f"{key}-{datetime.now()}", notes)


class RemovesOnlyTheFirst(WordPaperPlace):
    async def remove(self, handle: str) -> Standing:
        return await super().remove(handle.split()[0])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("place", "says"),
    [
        (ForgetsWhatIsThere, "its first parts are still there"),
        (SaysAllIsBack, "Parts of the thread are still there, but the place does not say so"),
        (HangsAllUnderTheFirst, "found by its address is taken down"),
        (CallsAPartTheWhole, "of which only a part is there"),
        (NewKeyForEachTry, "made a second post"),
        (RemovesOnlyTheFirst, "A post that was taken down is still there"),
    ],
)
async def test_each_way_to_be_wrong_with_words_is_caught(tmp_path: Path, place: type[WordPaperPlace], says: str) -> None:
    with pytest.raises(AssertionError, match=says):
        await check_words(lambda case: place(case.service), lambda: PaperCase(tmp_path))
