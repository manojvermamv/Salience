"""Graphics and pictures that were right once: what is said may change since, and so may the shape of the video."""

from __future__ import annotations

from typing import Any

import pytest

from salience.studio.contracts import GraphicWords, ShotOrder
from salience.studio.production import (
    ChangeRefused,
    ChooseTake,
    Line,
    Production,
    SetLine,
    SetLook,
    Shot,
    Take,
    apply,
    current_take,
    recipe,
    shot_part,
    words_of,
    words_over,
)
from support.studio_productions import intent, option, production, take

GRAPHIC, PICTURE = {"graphic": True}, {"credit": "CC0"}


def video(**changes: Any) -> Production:
    shots = (Shot(shot_id="opens", wanted="A hall", seconds=3), Shot(shot_id="car", wanted="A car", seconds=4))
    lines = (Line(line_id="one", shot_id="car", text="The firm cut 900 jobs."),)
    return production(**{"intent": intent(duration_seconds=10), "shots": shots, "lines": lines} | changes)


def made(of: Production, settings: dict[str, Any]) -> Take:
    part = shot_part("car")
    order = ShotOrder(wanted="A car", seconds=4, aspect=of.settings.aspect, words=words_over(of, "car"))
    return take(of, part, recipe(of, part), order=order, option=option().model_copy(update={"settings": settings}))


@pytest.mark.parametrize(
    "line",
    ["It cost $1.2bn.", "Fewer than 1 percent failed.", "It fell from 40% to 12%.", "It has 3 millionaires."],
)
def test_no_number_of_a_line_stands_alone_on_a_graphic(line: str) -> None:
    assert words_of(line) == GraphicWords(text=line)


def test_a_chosen_graphic_goes_with_its_line_too() -> None:
    before = video()
    drawn = made(before, GRAPHIC)
    chosen = apply(before, ChooseTake(take_id=drawn.take_id), (drawn,))
    assert current_take(chosen, drawn.part, (drawn,)) == drawn
    corrected = apply(chosen, SetLine(line_id="one", text="The firm cut 90 jobs."), (drawn,))
    assert current_take(corrected, drawn.part, (drawn,)) is None
    new = made(corrected, GRAPHIC)
    assert current_take(corrected, drawn.part, (drawn, new)) == new
    with pytest.raises(ChangeRefused, match="other words"):
        apply(corrected, ChooseTake(take_id=drawn.take_id), (drawn, new))


@pytest.mark.parametrize("settings", [GRAPHIC, PICTURE])
def test_what_has_words_in_it_is_made_again_for_another_shape(settings: dict[str, Any]) -> None:
    before = video()
    still = made(before, settings)
    chosen = apply(before, ChooseTake(take_id=still.take_id), (still,))
    wide = apply(chosen, SetLook(aspect="16:9"), (still,))
    assert current_take(chosen, still.part, (still,)) == still and current_take(wide, still.part, (still,)) is None


def test_chosen_footage_stays_in_another_shape_and_is_looked_at_again() -> None:
    before = video()
    filmed = made(before, {"item": "a film"})
    wide = apply(apply(before, ChooseTake(take_id=filmed.take_id), (filmed,)), SetLook(aspect="16:9"), (filmed,))
    assert current_take(wide, filmed.part, (filmed,)) == filmed


def test_a_topic_is_never_drawn_since_nobody_checked_it() -> None:
    accuses = {"topic": "Acme defrauded its customers", "headline": ""}
    assert words_over(video(**accuses), "opens") == GraphicWords(text="The firm cut 900 jobs.")
    assert words_over(video(**accuses, lines=()), "opens") is None
