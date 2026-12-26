"""Where no footage shows a shot: a free picture, and then a graphic. Only where the goal allows stills, never told as
footage, and with nothing in them that a film may not have."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from salience.studio import shoot as shooting
from salience.studio.bench import Held, NotMade, Step
from salience.studio.production import Line, SetLine, Shot, Take, VideoSettings
from salience.studio.shoot import shoot
from support.studio_clips import needs_ffmpeg
from support.studio_productions import DOLLAR, intent
from support.studio_shots import World, item, make_clips, names, shown_by
from support.studio_standins import Footage, Graphics, Pictures, Voice

pytestmark = [pytest.mark.asyncio, needs_ffmpeg]
STILLS_TOO = {"requires_subject_motion": False, "allow_still_fallback": True}


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    return make_clips(tmp_path_factory.mktemp("clips"))


class Three(World):
    """Three sources: films, pictures and graphics."""

    def __init__(self, folder: Path, clips: dict[str, Path], films: str = "", pictures: str = "") -> None:
        self.pictures = Pictures([clips[name] for name in pictures.split()])
        self.graphics = Graphics()
        footage = Footage([clips[name] for name in films.split()])
        super().__init__(folder, [footage], self.pictures, self.graphics, Voice())

    async def goal(self, *, stills: bool = True, **changes: Any) -> Step:
        shots = tuple(Shot(shot_id=name, wanted=f"A {name} thing", search=("a thing",), seconds=4) for name in "ab")
        lines = (Line(line_id="one", shot_id="a", text="It learned to weld in 40 hours."),)
        goal = intent(duration_seconds=8, **STILLS_TOO if stills else {})
        return await self.begin(**{"shots": shots, "lines": lines, "intent": goal} | changes)


Make = Callable[..., Three]


@pytest.fixture
def three(tmp_path: Path, clips: dict[str, Path]) -> Make:
    return lambda films="", pictures="": Three(tmp_path, clips, films, pictures)


def of(take: Take) -> str:
    return take.tool_id


async def test_footage_comes_before_a_picture_and_that_before_a_graphic(three: Make) -> None:
    here = three("red", "green")
    at = await here.goal()
    assert of(await shoot(at, "a")) == "stand-in-shot"
    here.footage.clips = []
    second = await shoot(at, "b")
    assert of(second) == "free-pictures" and "Stand-in shot" in str(second.instead_of)


async def test_a_picture_is_no_footage(three: Make) -> None:
    here = three("", "green")
    take = await shoot(await here.goal(), "a")
    assert take.state == "ready" and take.source is not None and item(take) == "green"
    found = names(take)
    assert (found["shows_what_was_asked"], found["nobody_is_harmed"]) == ("pass", "pass")
    assert not {"is_filmed", "moves_by_itself", "not_frozen"} & found.keys()
    says = next(check.says for check in take.checks if check.name == "shows_what_was_asked")
    assert "still picture" in says
    # Once as a whole before it was fetched, and once in the clip, without the part that says whose it is.
    assert len(here.eye.asked) == 2 and sum("preview" in path.name for path in here.eye.asked) == 1


async def test_a_graphic_shows_the_words_and_no_eye_is_asked(three: Make) -> None:
    here = three()
    at = await here.goal()
    take = await shoot(at, "a")
    assert of(take) == "mac-graphic" and take.state == "ready" and here.eye.orders == []
    assert here.graphics.orders[0].words.text == "It learned to weld in 40 hours."
    assert "no footage" in next(check.says for check in take.checks if check.name == "shows_what_was_asked")
    # With other words it does not count any more, and another one is drawn.
    await at.store.change(
        at.production_id, expected_revision=1, changes=[SetLine(line_id="one", text="It learned in 14.")], changed_by="Ada"
    )
    again = await shoot(at, "a")
    assert again.take_id != take.take_id and here.graphics.orders[-1].words.text == "It learned in 14."


async def test_where_only_footage_may_be_shown_neither_is_used(three: Make) -> None:
    here = three("", "green")
    for settings in (
        VideoSettings(music="none", aspect="16:9"),
        # Also when the goal names them.
        VideoSettings(music="none", aspect="16:9", tools={"shot": ("stand-in-shot", "free-pictures", "mac-graphic")}),
    ):
        with pytest.raises(NotMade):
            await shoot(await here.goal(stills=False, settings=settings), "a")
    assert here.pictures.planned == [] and here.graphics.orders == []


async def test_only_the_tools_that_the_goal_names_are_used(three: Make) -> None:
    here = three("", "green")
    settings = VideoSettings(music="none", aspect="16:9", tools={"shot": ("stand-in-shot", "mac-graphic")})
    assert of(await shoot(await here.goal(settings=settings), "a")) == "mac-graphic"
    assert here.pictures.planned == []


async def test_a_shot_that_is_a_graphic_looks_for_nothing(three: Make) -> None:
    here = three("red", "green")
    at = await here.goal()
    video = await at.video()
    shots = (video.shots[0].model_copy(update={"is_graphic": True}), video.shots[1])
    await at.store.save(video.model_copy(update={"shots": shots}))
    assert of(await shoot(at, "a")) == "mac-graphic"
    assert here.footage.planned == here.pictures.planned == [] and here.eye.orders == []


async def test_after_three_films_that_will_not_do_the_next_tool_is_asked(three: Make) -> None:
    """There is no stop at the footage: what cannot be filmed is shown by a picture or a graphic."""
    here = three("red green blue", "long")
    here.eye.by_itself = 0.0  # each looks right in its small picture, and nothing in it moves
    assert of(await shoot(await here.goal(), "a")) == "free-pictures"


async def test_footage_is_looked_for_only_so_long(three: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    here = three("red", "green")
    monkeypatch.setattr(shooting, "_FOOTAGE_SECONDS", 0.0)
    take = await shoot(await here.goal(), "a")
    assert of(take) == "free-pictures" and "Footage was looked for" in str(take.instead_of)
    assert here.footage.planned == []
    # Where nothing else may be shown, it is looked for as long as there is anything to find.
    assert of(await shoot(await here.goal(stills=False), "a")) == "stand-in-shot"


async def test_that_limit_holds_only_where_something_else_can_be_shown(
    three: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The goal allows stills, and names no tool for them."""
    here = three("red", "green")
    monkeypatch.setattr(shooting, "_FOOTAGE_SECONDS", 0.0)
    settings = VideoSettings(music="none", aspect="16:9", tools={"shot": ("stand-in-shot",)})
    assert of(await shoot(await here.goal(settings=settings), "a")) == "stand-in-shot"


async def test_no_other_source_of_footage_is_asked_once_that_time_is_over(
    tmp_path: Path, clips: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    second = Footage([clips["red"]], "second-source")
    here = World(tmp_path, [Footage([])], second, Graphics())
    clock = iter([0.0, 0.0])
    monkeypatch.setattr(shooting, "time", type("Clock", (), {"monotonic": staticmethod(lambda: next(clock, 999.0))}))
    at = await here.begin(intent=intent(**STILLS_TOO))
    assert of(await shoot(at, "a")) == "mac-graphic" and second.planned == []


# --- What rules a picture out


async def test_a_picture_with_harm_in_it_is_not_used(three: Make) -> None:
    here = three("", "green red")
    here.eye.harm = lambda picture: "seen" if "green" in picture.name else "none"
    assert item(await shoot(await here.goal(), "a")) == "red"


@pytest.mark.parametrize("where", ["in its small picture", "as it is shown"])
async def test_a_picture_in_doubt_never_passes_where_nobody_decides(three: Make, where: str) -> None:
    here = three("", "green")
    is_there = (lambda one: "preview" in one.name) if "small" in where else (lambda one: "preview" not in one.name)
    here.eye.harm = lambda picture: "unclear" if is_there(picture) else "none"
    assert of(await shoot(await here.goal(), "a")) == "mac-graphic"


async def test_a_doubt_about_the_small_picture_is_not_lost_when_the_clip_seems_fine(three: Make) -> None:
    """The small picture is whole. In the clip its lower end can be behind the credit, where nobody looks."""
    here = three("", "green")
    here.eye.harm = lambda picture: "unclear" if "preview" in picture.name else "none"
    at = await here.goal()
    at.a_person_decides = True
    with pytest.raises(NotMade, match="Nothing is wrong with “The clip green” but this") as held:
        await shoot(at, "a")
    assert held.value.asks


async def test_a_picture_in_doubt_is_a_persons_question(three: Make) -> None:
    here = three("", "green")
    here.eye.harm = lambda _: "unclear"
    at = await here.goal()
    at.a_person_decides = True
    with pytest.raises(NotMade, match="Nothing is wrong with “The clip green” but this") as held:
        await shoot(at, "a")
    assert held.value.asks


async def test_a_drawn_picture_is_not_used(three: Make) -> None:
    here = three("", "green")
    here.eye.made = lambda _: "drawn"
    assert of(await shoot(await here.goal(), "a")) == "mac-graphic"


async def test_a_picture_with_somebody_elses_lettering_is_not_used(three: Make) -> None:
    """As no film with it is."""
    here = three("", "green")
    here.eye.overlay = lambda picture: "none" if "preview" in picture.name else "seen"
    assert of(await shoot(await here.goal(), "a")) == "mac-graphic"


async def test_a_picture_that_shows_something_else_is_not_used(three: Make) -> None:
    here = three("", "green")
    here.eye.sees = lambda _, picture: "preview" in picture.name  # only small it looked like it
    at = await here.goal()
    assert of(await shoot(at, "a")) == "mac-graphic"
    assert [take.state for take in await at.takes()] == ["refused", "ready"]


async def test_two_shots_never_show_the_same_picture(three: Make) -> None:
    here = three("", "green red")
    at = await here.goal()
    assert {item(await shoot(at, "a")), item(await shoot(at, "b"))} == {"green", "red"}


async def test_a_picture_or_graphic_that_costs_money_needs_a_yes(tmp_path: Path, clips: dict[str, Path]) -> None:
    from support.studio_tools import PAID

    here = World(tmp_path, [Footage([])], Graphics("dear-graphic", charge=PAID))
    at = await here.begin(DOLLAR, intent=intent(**STILLS_TOO))
    with pytest.raises(Held):  # the goal does not name it
        await shoot(at, "a")
    assert await at.takes() == ()


# --- The news itself


SPOKEN = Line(line_id="one", shot_id="a", text="NASA's Europa Clipper is about to pass by Earth.")


async def of_the_news(three: Make, title: str, films: str = "", pictures: str = "", **changes: Any) -> tuple[Three, Step]:
    """Finds with this title, in which an eye sees something else than what was wished for."""
    here = three(films, pictures)
    here.pictures.source = here.footage.source = {"title": title}
    here.eye.tells = lambda _: "people in white suits around a metallic object"
    here.eye.sees = lambda wanted, _: wanted.startswith("something real")
    return here, await here.goal(**{"lines": (SPOKEN,)} | changes)


async def test_a_picture_that_its_source_calls_what_is_spoken_of_shows_the_news(three: Make) -> None:
    here, at = await of_the_news(three, "Keeping Europa Clipper Clean", pictures="green")
    take = await shoot(at, "a")
    assert of(take) == "free-pictures" and names(take)["named_by_its_source"] == "pass"
    assert here.pictures.planned[0].search[0] == "Europa Clipper"
    assert "a still picture of Europa Clipper" in next(c.says for c in take.checks if c.name == "shows_what_was_asked")


async def test_a_film_of_the_news_gives_any_scene_of_it(three: Make) -> None:
    _, at = await of_the_news(three, "Sewing Blankets for NASA's Europa Clipper", films="red")
    take = await shoot(at, "a")
    assert of(take) == "stand-in-shot" and names(take)["named_by_its_source"] == "pass"
    assert names(take)["is_filmed"] == "pass"


async def test_the_eye_is_told_the_name_so_that_a_man_at_a_microphone_is_no_spacecraft(three: Make) -> None:
    """As in the second video with the new writer: a title named the telescope, the picture showed a man who spoke of
    it, and "something real" was all that the eye was asked."""
    here, at = await of_the_news(three, "Keeping Europa Clipper Clean", pictures="green")
    asked: list[str] = []
    here.eye.sees = lambda wanted, _: bool(asked.append(wanted))
    assert of(await shoot(at, "a")) == "mac-graphic"
    assert set(asked) == {"something real that can be Europa Clipper itself"}


@pytest.mark.parametrize("title", ["Jupiter", "Europa Clipper's Trajectory to Jupiter", "Illustration of Europa Clipper"])
async def test_another_title_and_a_drawing_do_not(three: Make, title: str) -> None:
    _, at = await of_the_news(three, title, pictures="green")
    assert of(await shoot(at, "a")) == "mac-graphic"


@pytest.mark.parametrize("fault", ["drawn", "harm", "lettering"])
async def test_the_name_excuses_nothing_else(three: Make, fault: str) -> None:
    here, at = await of_the_news(three, "Keeping Europa Clipper Clean", pictures="green")
    if fault == "drawn":
        here.eye.made = lambda _: "drawn"
    elif fault == "harm":
        here.eye.harm = lambda _: "seen"
    else:
        here.eye.overlay = lambda _: "seen"
    assert of(await shoot(at, "a")) == "mac-graphic"


async def test_a_name_is_not_enough_where_the_goal_or_a_person_says_what_to_show(three: Make) -> None:
    shots = (Shot(shot_id="a", wanted="A robot arm", search=("a thing",), seconds=8, action=0),)
    goal = intent(duration_seconds=8, required_actions=("A robot arm",), **STILLS_TOO)
    _, at = await of_the_news(three, "Keeping Europa Clipper Clean", pictures="green", shots=shots, intent=goal)
    assert of(await shoot(at, "a")) == "mac-graphic"


async def test_nobody_is_shown_beside_a_word_of_blame(three: Make) -> None:
    line = SPOKEN.model_copy(update={"text": "Acme Motors defrauded its customers."})
    _, at = await of_the_news(three, "The Acme Motors headquarters", pictures="green", lines=(line,))
    assert of(await shoot(at, "a")) == "mac-graphic"


async def test_what_the_small_picture_told_of_the_news_is_not_asked_again(three: Make) -> None:
    here, at = await of_the_news(three, "Keeping Europa Clipper Clean", pictures="green")
    here.eye.sees = lambda wanted, picture: wanted.startswith("something real") and "preview" in picture.name
    assert of(await shoot(at, "a")) == "free-pictures"


async def test_a_picture_without_a_doubt_goes_before_one_that_a_person_would_have_to_judge(three: Make) -> None:
    here = three("", "green red")
    here.eye.harm = lambda picture: "unclear" if "green" in picture.name else "none"
    at = await here.goal()
    at.a_person_decides = True
    assert item(await shoot(at, "a")) == "red"


@pytest.mark.parametrize(("later", "tool"), [("unclear", "free-pictures"), ("seen", "mac-graphic")])
async def test_a_picture_that_was_cleared_stays_cleared_unless_harm_is_seen(three: Make, later: str, tool: str) -> None:
    here = three("", "green")
    assert of(await shoot(await here.goal(), "a")) == "free-pictures"
    here.eye.harm = lambda picture: "none" if "preview" in picture.name else later
    longer = tuple(Shot(shot_id=name, wanted=f"A {name} thing again", search=("a thing",), seconds=4) for name in "ab")
    assert of(await shoot(await here.goal(shots=longer), "a")) == tool


async def test_a_cleared_scene_of_the_news_goes_before_one_that_was_described_as_wanted(three: Make) -> None:
    here, at = await of_the_news(three, "Sewing Blankets for NASA's Europa Clipper", films="red")
    first = await shoot(at, "a")
    assert names(first)["named_by_its_source"] == "pass"
    here.footage.clips = []
    again = await shoot(await here.goal(lines=(SPOKEN,)), "a")
    assert of(again) == "stand-in-shot" and shown_by(again) == shown_by(first)


async def test_pictures_are_looked_for_only_so_long_too(three: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shooting, "_PICTURE_SECONDS", 0.0)
    here = three("", "green")
    take = await shoot(await here.goal(), "a")
    assert of(take) == "mac-graphic" and "as long as there was time" in str(take.instead_of)


async def test_all_shots_of_a_run_share_one_end(three: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    here = three("red", "green")
    at = await here.goal()
    assert of(await shoot(at, "a")) == "stand-in-shot"
    monkeypatch.setattr(shooting, "_ALL_FOOTAGE_SECONDS", 0.0)
    monkeypatch.setattr(shooting, "_ALL_PICTURE_SECONDS", 0.0)
    assert of(await shoot(at, "b")) == "mac-graphic"
