"""Finding the pieces of a film that make up a long shot. FFmpeg and the eye are stand-ins here: a film is its scenes,
and what each of them shows."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from salience.studio import clips, eyes, film, proving
from salience.studio.contracts import Check, ShotOrder
from salience.studio.eyes import Look, Seen
from salience.studio.takes import Verdict
from support.studio_bench import bench, step
from support.studio_productions import intent, production
from support.studio_standins import Eye, Footage

pytestmark = pytest.mark.asyncio
GOOD = {"shows": "a robot", "matches": True, "harm": "none", "focus": (0.5, 0.5), "overlay": "none", "made": "filmed"}
NO = {"matches": False, "shows": "a map"}


@dataclass
class Film:
    """Its scenes, each with how long it lasts and what the eye says of it."""

    scenes: list[tuple[float, dict[str, Any]]]
    still: frozenset[int] = frozenset()  # the scenes that stand still
    asked: list[float] = field(default_factory=list)
    with_clip: int = 0

    @property
    def ends(self) -> list[float]:
        return [sum(seconds for seconds, _ in self.scenes[: at + 1]) for at in range(len(self.scenes))]

    def scene(self, moment: float) -> int:
        return next(at for at, end in enumerate(self.ends) if moment < end)


async def judged(
    folder: Path, patch: pytest.MonkeyPatch, one: Film, *, seconds: float = 11.1, origin: str = "recorded", **more: Any
) -> Verdict:
    async def cuts(*_: Any) -> tuple[float, ...]:
        return tuple(one.ends[:-1])

    async def facts(*_: Any) -> Any:
        return SimpleNamespace(seconds=one.ends[-1])

    async def check_clip(*_: Any, start_seconds: float, seconds: float, needs_motion: bool) -> list[Check]:
        assert one.scene(start_seconds) == one.scene(start_seconds + seconds - 0.01), "a piece has a cut in it"
        status = "fail" if one.scene(start_seconds) in one.still else "pass"
        return [Check(name="not_frozen", status=status, says="It was measured.", by="ffmpeg")]

    async def cut_out(*_: Any) -> Path:
        return Path("/part")

    async def pictures(_: Any, path: Path, moments: list[float], to: Path) -> list[Path]:
        return [Path(f"/{to.name}/{moment:.3f}") for moment in moments]

    async def look(_: Any, video: Any, picture: Path, wanted: str, to: Path, clip: Path | None = None) -> Look:
        moment = float(picture.name)
        assert moment not in one.asked, "a picture is asked about twice"
        one.asked.append(moment)
        one.with_clip += clip is not None
        says = one.scenes[one.scene(moment)][1]
        begins = one.ends[one.scene(moment)] - one.scenes[one.scene(moment)][0]
        # A scene can come out of the one before slowly, which no cut tells.
        into = moment - begins
        is_early = into < says.get("fades_in", 0) or into > says.get("is_shown_until", 99)
        told = NO if is_early else {name: value for name, value in says.items() if name not in ("fades_in", "is_shown_until", "look", "by_itself")}
        seen = Seen.model_validate(GOOD | told)
        by_itself = says.get("by_itself", 0.4)
        return Look(seen, SimpleNamespace(by_itself=by_itself, camera=0) if clip else None)  # type: ignore[arg-type]

    async def looks(_: Any, path: Path, moments: list[float]) -> list[bytes]:
        """White where a scene shows it and blue where it does not, or as the scene says."""
        found = []
        for moment in moments:
            says = one.scenes[one.scene(moment)][1]
            look = says.get("look", 40 if says.get("matches") is False else 230)
            found.append(bytes([look(moment) if callable(look) else look] * 12))
        return found

    patch.setattr(film, "looks", looks)
    for name, stand_in in (("cuts", cuts), ("facts", facts), ("check_clip", check_clip)):
        patch.setattr(clips, name, stand_in)
    patch.setattr(proving, "_cut_out", cut_out)
    patch.setattr(film, "check_clip", check_clip)
    for module in (eyes, proving):
        patch.setattr(module, "pictures", pictures)
        patch.setattr(module, "look_at", look)
    video = production(intent=intent(**more.pop("goal", {})))
    at = step(bench(folder, [Footage([], origin=origin), Eye()]), video)
    at.a_person_decides = more.pop("decides", False)
    order = ShotOrder(wanted="A robot arm welds", seconds=seconds + 0.25, aspect="9:16")
    take: Any = SimpleNamespace(order=order, tool_id="stand-in-shot", source=None, tool_name="Library", part="shot:arm")
    return await clips._judged(at, video, take, Path("/film"), folder, **more)


def check(found: Verdict, name: str) -> Check:
    (one,) = [check for check in found.checks if check.name == name]
    return one


DOCUMENTARY = [(4.0, NO), (4.0, {}), (3.0, NO), (4.5, {}), (1.5, {}), (4.0, NO), (4.2, {}), (4.0, NO)]


async def test_a_long_shot_is_made_of_short_pieces_of_one_film(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = Film(DOCUMENTARY)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and found.seconds is not None and found.seconds >= 11.1
    assert [one.scene(piece.start_seconds) for piece in found.pieces] == [1, 3, 6]  # in the order of the film
    assert all(2 <= piece.seconds <= 5 for piece in found.pieces)
    assert sum(piece.seconds for piece in found.pieces) == pytest.approx(found.seconds)
    assert found.start_seconds == found.pieces[0].start_seconds
    # Every piece is proved as a stretch is: with four pictures, one of them asked with the piece itself.
    assert one.with_clip == len({one.scene(moment) for moment in one.asked}) and len(one.asked) <= 16
    for number in (1, 3, 6):
        assert sum(one.scene(moment) == number for moment in one.asked) == 4
    assert check(found, "shows_what_was_asked").status == "pass" and "3 pieces" in check(found, "pieces").says


async def test_one_picture_of_each_scene_comes_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, NO)] * 7)
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and sorted(one.asked) == [pytest.approx(4 * at + 2, abs=0.11) for at in range(7)]
    assert found.reason.startswith("Only 0.0 of the 11.1 seconds that are needed were found in it")
    assert "One shows: a map." in found.reason and check(found, "shows_what_was_asked").status == "fail"


async def test_a_film_that_never_shows_it_is_soon_given_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A good film is worth more pictures than one that has nothing to do with the wish."""
    one = Film([(4.0, NO | {"look": 6 * at}) for at in range(40)])
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and len(one.asked) == 8 and "after 8 pictures" in found.reason
    # They were not of scenes that look alike.
    looks = sorted(one.scenes[one.scene(moment)][1]["look"] for moment in one.asked)
    assert min(other - look for look, other in pairwise(looks)) >= 12


async def test_a_film_is_looked_through_for_as_long_as_it_gives_pieces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    doubt = {"harm": "unclear"}
    # A piece after every seven scenes in vain: the third comes after 33 pictures, and that was worth it.
    row = [*[(4.0, doubt)] * 7, (4.0, {})]
    monkeypatch.setattr(film, "change", lambda one, other: 0.0)  # all look alike, so they come in their order
    one = Film(row * 3)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and len(one.asked) == 33
    # After eight in a row that gave none it is given up, and after forty in any case.
    one = Film([(4.0, {}), *[(4.0, doubt)] * 30])
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and len(one.asked) == 4 + 8
    monkeypatch.setattr(film, "_MOST_PICTURES", 20)
    assert not (await judged(tmp_path, monkeypatch, Film(row * 3))).good


async def test_a_scene_that_hardly_moves_costs_one_picture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first question about a scene is asked with the scene itself, which tells its motion and its lettering too."""
    one = Film([(4.0, {"by_itself": 0.001})] * 5)
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and len(one.asked) == one.with_clip == 5


async def test_it_is_said_when_doubt_about_harm_is_what_stood_in_the_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = Film([(4.0, {}), *[(4.0, {"harm": "unclear"})] * 3, (4.0, NO)])
    reason = (await judged(tmp_path, monkeypatch, one)).reason
    assert "3 more scenes show it, but harm in them could not be ruled out." in reason


async def test_scenes_that_look_like_one_that_showed_it_come_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In a long film they lie far apart: the clean room comes back again and again between talks and drawings."""
    good = {2, 17, 30, 44}
    one = Film([(4.0, {} if at in good else NO | {"look": 20 + at}) for at in range(50)])
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and {one.scene(piece.start_seconds) for piece in found.pieces} <= good
    assert len(one.asked) <= 12 + 7


async def test_a_piece_that_was_begun_is_proved_to_its_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With a picture too few, what comes in at the end of it would not be seen."""
    monkeypatch.setattr(film, "_MOST_PICTURES", 10)
    one = Film([(4.0, {})] * 4)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and all(sum(one.scene(at) == number for at in one.asked) in (0, 4) for number in range(4))


async def test_a_likely_short_scene_comes_before_an_unlikely_long_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = [(3.4, {})] * 4  # at most one picture in vain, before anything is known
    one = Film([(3.9, {}), *[(5.0, NO)] * 12, *good])
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and len(one.asked) <= 16 + 1


async def test_what_goes_on_from_a_good_piece_must_look_like_it_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One scene can come slowly out of another, so what goes on after a good piece can be something else."""
    fades = {"look": lambda moment: 230 if moment < 5 else 40, "is_shown_until": 4.9}
    one = Film([(9.8, fades), *[(4.0, NO), (4.0, {})] * 3])
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and not [moment for moment in one.asked if 5 < moment < 9.8]


async def test_what_fades_into_a_scene_is_cut_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Three pictures of four would do for a whole shot. In a short piece the fourth is a second of something else."""
    one = Film([(5.0, {"fades_in": 1.2}), (4.0, {}), (5.0, {})])
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and found.pieces[0].start_seconds >= 1.2 and found.pieces[0].seconds >= 2
    one = Film([(4.0, {"fades_in": 1.2}), (4.0, {}), (4.0, {})])
    assert not (await judged(tmp_path, monkeypatch, one)).good


async def test_pieces_that_touch_are_one_unbroken_stretch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, NO), (13.0, {}), (4.0, NO)])
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and found.pieces == () and len(one.asked) <= 14
    assert 4 <= found.start_seconds and found.start_seconds + (found.seconds or 0) <= 17
    assert "one unbroken stretch" in check(found, "pieces").says


async def test_what_comes_right_after_a_good_piece_is_tried_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is the likeliest to show the same, and the scene goes on without a jump."""
    one = Film([(4.0, {}), (9.6, {}), (4.0, {}), (4.0, {})])
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good
    ends = [piece.start_seconds + piece.seconds for piece in found.pieces]
    scenes = [one.scene(piece.start_seconds) for piece in found.pieces]
    assert len(scenes) == len(set(scenes)), ends  # no scene jumps


async def test_what_a_tool_made_stays_one_stretch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = await judged(tmp_path, monkeypatch, Film(DOCUMENTARY), origin="generated")
    assert not found.good and "no scene that lasts the 11.1 seconds" in found.reason


async def test_a_short_shot_stays_one_stretch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film(DOCUMENTARY)
    found = await judged(tmp_path, monkeypatch, one, seconds=4.0)
    assert found.good and found.pieces == () and one.scene(found.start_seconds) in (1, 3, 6)


@pytest.mark.parametrize("bad", [{"overlay": "seen"}, {"made": "drawn"}, {"harm": "unclear"}, NO], ids=str)
async def test_a_piece_that_fails_is_left_out_and_another_is_tried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: dict[str, Any]
) -> None:
    one = Film([(4.0, {}), (4.0, bad), (4.0, {}), (4.0, {})], still=frozenset({2}))
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and "Only 7.8 of the 11.1 seconds" in found.reason
    one = Film([*one.scenes, (4.0, {})], still=one.still)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and [one.scene(piece.start_seconds) for piece in found.pieces] == [0, 3, 4]
    # A scene that stands still costs no picture.
    assert not [moment for moment in one.asked if one.scene(moment) == 2]


async def test_harm_that_is_seen_refuses_the_film(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, {}), (4.0, {}), (4.0, {"harm": "seen"}), (4.0, {}), (4.0, {})])
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and check(found, "nobody_is_harmed").status == "fail" and found.seconds is None


async def test_doubt_about_a_piece_is_a_persons_question(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    doubt = {"harm": "unclear"}
    found = await judged(tmp_path, monkeypatch, Film([(4.0, {}), (4.0, doubt), (4.0, {})]), decides=True)
    assert not found.good and len(found.pieces) == 3 and found.reason == check(found, "nobody_is_harmed").says
    # Pieces without doubt go first.
    found = await judged(tmp_path, monkeypatch, Film([(4.0, {}), (4.0, doubt), (4.0, {}), (4.0, {})]), decides=True)
    assert found.good and len(found.pieces) == 3
    # What they leave is all that is still looked for, so a short scene will do.
    one = Film([(5.0, doubt), (5.0, doubt), *[(3.0, doubt | {"look": 90})] * 2, *[(5.0, NO)] * 9])
    found = await judged(tmp_path, monkeypatch, one, decides=True)
    assert len(found.pieces) == 3 and len(one.asked) <= 16 + 3  # a piece that was begun is proved to its end
    # Once those with a doubt fill the shot too, no more than a few others are looked for.
    one = Film([(4.0, doubt)] * 40)
    found = await judged(tmp_path, monkeypatch, one, decides=True)
    assert not found.good and found.seconds and found.seconds >= 11.1 and len(one.asked) <= 16


async def test_what_another_shot_shows_is_not_shown_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, {})] * 7)
    found = await judged(tmp_path, monkeypatch, one, taken=[(0.1, 8.0), (13.0, 14.0)])
    assert found.good and {one.scene(piece.start_seconds) for piece in found.pieces} <= {2, 4, 5, 6}
    assert not (await judged(tmp_path, monkeypatch, Film([(4.0, {})] * 4), taken=[(0.1, 8.0)])).good


async def test_a_long_scene_gives_several_pieces_when_there_is_nothing_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = Film([(9.0, {}), (4.0, {})])
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and [one.scene(piece.start_seconds) for piece in found.pieces] == [0, 1]
    assert found.pieces[0].seconds == pytest.approx(8.9) and found.seconds == pytest.approx(12.8)


async def test_a_shot_that_four_pieces_cannot_fill_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(6.0, {})] * 9)
    found = await judged(tmp_path, monkeypatch, one, seconds=21.0)
    assert not found.good and one.asked == [] and "4 pieces of at most 5 seconds" in found.reason
