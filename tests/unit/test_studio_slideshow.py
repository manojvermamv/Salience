"""The note that a plan would look like a slideshow, for whoever says yes before anything is paid."""

from __future__ import annotations

from pathlib import Path

import pytest

from salience.studio.contracts import Camera
from salience.studio.production import Shot, VideoSettings
from salience.studio.slideshow import Seen, slideshow_note
from support.studio_clips import needs_ffmpeg
from support.studio_productions import intent
from support.studio_standins import Graphics, Pictures
from support.studio_whole import make_all
from test_studio_maker import small

FILM, STILL, CARD = Seen("recorded"), Seen("picture"), Seen("graphic")


def close(move: str | None = None) -> Seen:
    return Seen("generated", Camera.model_validate({"framing": "close", "move": move}))


@pytest.mark.parametrize(
    ("shots", "counted"),
    [
        ([FILM, STILL, CARD, STILL], "3 of 4 shots"),
        ([STILL, STILL, CARD], "All 3 shots"),
        ([FILM, FILM, STILL, CARD, STILL], "3 of 5 shots"),
    ],
)
def test_more_than_half_of_still_pictures_and_graphics_are_told_with_how_many(shots: list[Seen], counted: str) -> None:
    note = slideshow_note(shots)
    assert note == (
        f"{counted} are still pictures or graphics, so this may look like a slideshow. Footage or a drawn scene in the "
        "place of some would bring it to life."
    )


@pytest.mark.parametrize(
    "shots",
    [
        [],
        [STILL, CARD],  # two are no show of slides
        [FILM, STILL, FILM, CARD],  # half of them is not most
        [FILM] * 9,  # footage of which nobody said how it is taken can be anything
        [close(), close(), close(), FILM, close()],
        [close("pan"), close("push_in"), close("orbit"), close("still")],
        [Seen("graphic", scene="bars"), Seen("graphic", scene="number"), Seen("graphic", scene="orbit")],  # these move
    ],
)
def test_a_plan_with_enough_that_is_different_has_no_note(shots: list[Seen]) -> None:
    assert slideshow_note(shots) is None


def test_the_same_kind_of_shot_many_times_in_a_row_is_told_with_where() -> None:
    says = slideshow_note([FILM, close("pan"), close("pan"), close("pan"), close("pan"), FILM])
    assert says == (
        "4 of 6 shots follow each other in the same way, from shot 2 to shot 5, so this may look like a slideshow. "
        "Another framing or movement in between would change that."
    )
    assert "from shot 1 to shot 4" in str(slideshow_note([Seen("graphic", scene="bars")] * 4 + [FILM]))


STILLS = {"requires_subject_motion": False, "allow_still_fallback": True, "required_actions": ()}


@needs_ffmpeg
@pytest.mark.asyncio
async def test_the_plan_has_it_as_one_plain_note_and_is_not_held_up(tmp_path: Path) -> None:
    settings = VideoSettings(aspect="1:1", music="none", tools={"shot": ("free-pictures", "mac-graphic")})
    _, maker, step = await small(
        tmp_path, tools=[Pictures([]), Graphics()], intent=intent(**STILLS), settings=settings, prices=False
    )
    video = await step.video()
    shots = tuple(Shot(shot_id=f"shot-{at}", wanted=f"Thing {at}", search=("a thing",), seconds=3) for at in (1, 2, 3))
    lines = tuple(line.model_copy(update={"shot_id": "shot-1"}) for line in video.lines)
    await step.save(video.model_copy(update={"shots": shots, "lines": lines}))
    plan = await maker.price(step)
    assert [note for note in plan["notes"] if "slideshow" in note] == [slideshow_note([STILL] * 3)]
    assert (await maker.price(step))["notes"] == plan["notes"]


@needs_ffmpeg
@pytest.mark.asyncio
async def test_footage_that_is_looked_for_first_has_no_such_note(tmp_path: Path) -> None:
    _, maker, step = await small(tmp_path, tools=[Pictures([]), Graphics()], intent=intent(**STILLS))
    assert not [note for note in (await maker.price(step))["notes"] if "slideshow" in note]


@needs_ffmpeg
@pytest.mark.asyncio
async def test_what_is_made_already_brings_no_new_note(tmp_path: Path) -> None:
    """A yes covers a plan again only when that has no note that was not there. What came out as a picture is seen."""
    pictures = Pictures([])
    studio, maker, step = await small(tmp_path, tools=[pictures], intent=intent(**STILLS))
    pictures.clips, studio.footage.clips = studio.footage.clips, []
    await make_all(maker, step.production_id)
    assert not [note for note in (await maker.price(step))["notes"] if "slideshow" in note]
