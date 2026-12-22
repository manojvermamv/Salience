"""The shared suite for places passes good places and catches each way a place can be wrong."""

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from salience.posting.contracts import Notes, Numbers, PlaceBroken, Post, Standing, Usable
from support.place_contract import CannotStage, check_place
from support.places import (
    ACCOUNT,
    NOT_THERE,
    KeyedPaperPlace,
    PaperCase,
    PaperDown,
    PaperPlace,
    PaperService,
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

    left_out = await check_place(lambda case: PaperPlace(case.service), lambda: Plain(tmp_path))
    assert left_out == ("a post that only looks alike", "another account")
    left_out = await check_place(
        lambda case: PaperPlace(case.service, can_take_down=False, gives_numbers=False), lambda: PaperCase(tmp_path)
    )
    assert left_out == ("taking down", "taking down in vain", "numbers")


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
        draft = self.service.draft(self.token)
        try:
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
        except PlaceBroken as broken:
            raise PlaceBroken(str(broken)) from None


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
        (LetsErrorsOut, "PaperDown"),
        (BelievesItRemoved, "still there"),
        (CallsUnknownNumbersZero, "views"),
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
