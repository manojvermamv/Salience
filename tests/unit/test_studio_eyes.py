"""Asking the eye: about several pictures in one order, about each only once, and what counts as looked at."""

from __future__ import annotations

from pathlib import Path

import pytest

from salience.studio.bench import Step, Trouble
from salience.studio.eyes import MOST_FOR_A_SHOT, Look, Looks, NoMoreLooks, harm_check, look_at_all
from support.studio_bench import bench, step
from support.studio_productions import production
from support.studio_standins import A_PATTERN, Eye

pytestmark = pytest.mark.asyncio
WISH = "A robot arm welds"


class Asking:
    def __init__(self, folder: Path) -> None:
        self.eye, self.folder = Eye(), folder
        self.video = production()
        self.at: Step = step(bench(folder / "studio", [self.eye]), self.video)

    async def about(self, names: str, wanted: str = WISH, *, ends_at_doubt: bool = False) -> list[Look]:
        """What the eye says of pictures with these names, each of which is a file of its own."""
        shown = [self.folder / f"{name}.jpg" for name in names]
        for path in shown:
            path.write_bytes(path.name.encode())
        return await look_at_all(self.at, self.video, shown, wanted, self.folder, ends_at_doubt=ends_at_doubt)

    @property
    def orders(self) -> list[str]:
        return ["".join(picture.path.stem for picture in order.pictures) for order in self.eye.orders]


async def test_pictures_are_asked_about_together_and_each_only_once(tmp_path: Path) -> None:
    ask = Asking(tmp_path)
    ask.eye.sees = lambda _, picture: picture.stem != "b"
    assert [one.seen.matches for one in await ask.about("abc")] == [True, False, True]
    # The answers stay with their pictures, in whatever order these come back.
    assert [one.seen.matches for one in await ask.about("dbad")] == [True, False, True, True]
    assert ask.orders == ["abc", "d"]
    await ask.about("abcd")
    assert ask.orders == ["abc", "d"]
    await ask.about("ab", "Another wish")
    assert ask.orders[2:] == ["ab"]


async def test_without_a_wish_pictures_are_only_described(tmp_path: Path) -> None:
    ask = Asking(tmp_path)
    ask.eye.harm = lambda picture: "seen" if picture.stem == "b" else "none"
    looks = await ask.about("ab", "")
    assert [(one.seen.shows, one.seen.judged, one.seen.shows_it, one.seen.harm) for one in looks] == [
        (A_PATTERN, False, False, "none"),
        (A_PATTERN, False, False, "seen"),
    ]
    await ask.about("ab", "")
    assert ask.orders == ["ab"]


async def test_what_got_no_answer_is_asked_again(tmp_path: Path) -> None:
    ask = Asking(tmp_path)
    ask.eye.judges = lambda picture: picture.stem != "b"
    for wanted in (WISH, ""):
        await ask.about("abc", wanted)
        await ask.about("abc", wanted)
    assert ask.orders == ["abc", "b"] * 2


async def test_a_doubt_that_ended_the_questions_stays_a_doubt(tmp_path: Path) -> None:
    ask = Asking(tmp_path)
    ask.eye.harm = lambda picture: "unclear" if picture.stem == "a" else "none"
    for _ in range(3):
        looks = await ask.about("ab", ends_at_doubt=True)
        assert harm_check([one.seen for one in looks]).status == "not_checked" and not looks[0].seen.shows_it
    assert ask.orders == ["ab", "b"]  # nobody had judged the other one
    # Where a person decides it is asked to the end, and that is another question.
    assert (await ask.about("ab"))[0].seen.shows_it and ask.orders == ["ab", "b", "a"]  # all is known of the other one


async def test_a_picture_that_was_not_judged_for_the_doubt_about_another_is_asked_again(tmp_path: Path) -> None:
    ask = Asking(tmp_path)
    ask.eye.harm = lambda picture: "unclear" if picture.stem == "a" else "none"
    await ask.about("ab", ends_at_doubt=True)
    assert (await ask.about("b", ends_at_doubt=True))[0].seen.shows_it


async def test_an_answer_about_fewer_pictures_is_no_answer(tmp_path: Path) -> None:
    ask = Asking(tmp_path)
    make = ask.eye.make

    async def one_too_few(order: object, *more: object) -> object:
        job = await make(order, *more)  # type: ignore[arg-type]
        assert job.answer is not None
        return job.model_copy(update={"answer": job.answer | {"pictures": job.answer["pictures"][1:]}})

    ask.eye.make = one_too_few  # type: ignore[method-assign, assignment]
    with pytest.raises(Trouble, match="could not be understood"):
        await ask.about("ab")


async def test_the_pictures_of_films_are_counted_for_a_shot(tmp_path: Path) -> None:
    at = Asking(tmp_path).at
    at.looked["shot:a"] = MOST_FOR_A_SHOT - 6
    looks = Looks(at, "shot:a", is_film=True)
    assert [looks.more(4), looks.more(4)] == [4, 2]
    with pytest.raises(NoMoreLooks):
        looks.more()
    # Another shot has its own, and a clip that a tool made is looked at in any case.
    assert Looks(at, "shot:b", is_film=True).more(4) == 4
    assert Looks(at, "shot:a", is_film=False).more(4) == 4


async def test_an_offer_asks_about_no_more_new_pictures_than_it_may(tmp_path: Path) -> None:
    ask = Asking(tmp_path)
    await ask.about("ab")
    ask.at.may_ask_anew = 2
    await ask.about("abcd")  # two of them are known
    with pytest.raises(NoMoreLooks):
        await ask.about("e")
    assert ask.orders == ["ab", "cd"]


