"""An upright video of a wide film: a piece is cropped where that shows the wish, and shown whole where it does not."""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from salience.studio import eyes, film
from salience.studio.edit.editlist import CutShot, Frame
from salience.studio.edit.measure import facts, looks, small_pictures
from salience.studio.edit.shots import cut_shot, file_sha256
from salience.studio.eyes import Look, Seen
from salience.studio.production import Piece, Take
from support.studio_bench import bench, media, step
from support.studio_clips import H264, ffmpeg, needs_ffmpeg
from support.studio_film import GOOD, NO, Film, check, judged
from support.studio_productions import production, take

WIDE = (1920, 1080)
NOWHERE = {"stands_at": -1.0}  # no crop shows it


def wide(*scenes: tuple[float, dict[str, Any]], **more: Any) -> Film:
    return Film(list(scenes), size=WIDE, **more)


def framings(found: Any) -> list[str]:
    return [piece.framing for piece in found.pieces]


def looks_in(one: Film, piece: Piece) -> tuple[int, int]:
    """How many whole pictures and how many crops of a piece were looked at."""
    ends = piece.start_seconds + piece.seconds
    whole = [at for at in one.asked if piece.start_seconds <= at <= ends]
    return len(whole), len([at for at, _ in one.crops if piece.start_seconds <= at <= ends])


@pytest.mark.asyncio
async def test_what_no_crop_shows_is_shown_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = wide(*[(4.0, NOWHERE)] * 4)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and framings(found) == ["whole"] * 3
    # A crop is tried for the first. Then it is clear that the shot is shown whole, so none is tried any more.
    assert [looks_in(one, piece)[0] for piece in found.pieces] == [4, 4, 4] and len(one.crops) == 1
    assert "shown whole" in check(found, "shows_what_was_asked").says


@pytest.mark.asyncio
async def test_a_crop_that_shows_it_is_preferred(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = wide((4.0, {}), (4.0, NOWHERE), (4.0, {}))
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and framings(found) == ["whole"] * 3  # but one shot has one framing
    one = wide(*[(4.0, {})] * 3)
    assert framings(await judged(tmp_path, monkeypatch, one)) == ["fill"] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize("nowhere", [0, 1, 2])
async def test_a_shot_with_one_whole_piece_is_shown_whole_throughout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nowhere: int
) -> None:
    monkeypatch.setattr(film, "change", lambda one, other: 0.0)  # in their order
    one = wide(*[(4.0, NOWHERE if at == nowhere else {}) for at in range(3)])
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and framings(found) == ["whole"] * 3
    # What was only proved as cropped is proved whole before it is shown so.
    assert [looks_in(one, piece)[0] for piece in found.pieces] == [4, 4, 4]


@pytest.mark.asyncio
async def test_a_cropped_piece_that_is_wrong_when_shown_whole_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(film, "change", lambda one, other: 0.0)
    lettered = {"after_the_first": {"overlay": "seen"}}  # beside the crop, and only at its edges
    one = wide((4.0, lettered), (4.0, NOWHERE), (4.0, NOWHERE), (4.0, NOWHERE))
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and [one.scene(piece.start_seconds) for piece in found.pieces] == [1, 2, 3]


@pytest.mark.asyncio
async def test_no_crop_is_tried_of_what_is_wrong_as_a_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(film, "change", lambda one, other: 0.0)
    one = wide((4.0, NOWHERE), (4.0, NO), (4.0, NO), (4.0, {}), (4.0, {}))
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and len(one.crops) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [{"overlay": "seen"}, {"harm": "seen"}, {"made": "drawn", "matches": True}])
async def test_what_a_crop_showed_counts_however_the_piece_is_framed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: dict[str, Any]
) -> None:
    """All that a crop shows is in the whole picture too, where a small mark is easier to miss."""
    one = wide(*[(4.0, NOWHERE | {"in_crop": bad})] * 4)
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and found.pieces == ()
    # It is refused before the whole picture is tried.
    assert len(one.asked) == len(one.crops)


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", ["whole", "limit"])
async def test_a_shot_that_was_found_is_not_lost_while_it_is_turned_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    monkeypatch.setattr(film, "change", lambda one, other: 0.0)
    cropped = {"stands_at": 0.5}
    if fails == "whole":  # beside the crop the eye sees something else, from the second look at the whole picture on
        cropped |= {"after_the_first": NO}
    one = wide((4.0, cropped), (4.0, NOWHERE), (4.0, cropped))
    # The three pieces take 5, 5 and 4 pictures. One more is left for turning the first of them whole.
    looked = {"shot:arm": 60 - 15} if fails == "limit" else {}
    found = await judged(tmp_path, monkeypatch, one, looked=looked)
    assert found.good and sorted(framings(found)) == (
        ["fill", "fill", "whole"] if fails == "whole" else ["fill", "whole", "whole"]
    )
    # Then it changes only once, though the pieces are not in the order of the film.
    assert sum(a != b for a, b in pairwise(framings(found))) == 1
    assert {one.scene(piece.start_seconds) for piece in found.pieces} == {0, 1, 2}


@pytest.mark.asyncio
async def test_no_picture_is_asked_about_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stand-in eye refuses to be asked twice, whatever is cut off and proved again."""
    for tenths in range(0, 49, 3):
        for width in (3, 7, 12):
            spell = {"wrong_at": [(tenths / 10, (tenths + width) / 10)]}
            for kind in ({}, NOWHERE, {"stands_at": lambda into: 0.5 if into < 2.4 else 0.95}):
                for decides in (False, True):
                    one = wide(*[(4.9, spell | kind)] * 5, not_judged=3)
                    found = await judged(tmp_path, monkeypatch, one, decides=decides)
                    for piece in found.pieces:
                        inside = [at for at in one.asked if 0 <= at - piece.start_seconds <= piece.seconds]
                        assert len({round(at, 1) for at in inside}) == len(inside)


@pytest.mark.asyncio
async def test_a_known_picture_is_not_asked_about_in_the_place_of_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the eye will not judge the first ones, others take their place, and one of those can be known already."""
    asked: list[float] = []

    async def pictures(_: Any, path: Path, moments: list[float], to: Path, part: Any = None) -> list[Path]:
        assert part is None, "only a finished file is judged by a part of its picture"
        asked.extend(moments)
        return [Path("/one")]

    async def look(*_: Any, **__: Any) -> Look:
        return Look(Seen.model_validate(GOOD | {"judged": False, "matches": False}), None)

    monkeypatch.setattr(eyes, "pictures", pictures)
    monkeypatch.setattr(eyes, "look_at", look)
    at = step(bench(tmp_path, []), production())
    known, before = {0.8: Seen.model_validate(GOOD)}, (1.6, 3.5)
    await eyes.prove(at, production(), Path("/film"), 0, 4, "x", tmp_path, known=known, asked_before=before)
    assert not {0.8, 1.6, 3.5} & {round(one, 2) for one in asked} and len(set(asked)) == len(asked) >= 4


@pytest.mark.asyncio
async def test_one_scene_does_not_change_its_framing_in_the_middle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = wide((12.0, {"stands_at": lambda into: 0.5 if into < 8 else 0.95}))
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and framings(found) == ["whole"] and found.pieces[0].seconds >= 11.1


@pytest.mark.asyncio
async def test_what_fades_in_does_not_cost_the_crop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = wide(*[(4.9, {"fades_in": 0.9})] * 4)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and set(framings(found)) == {"fill"}
    assert all(piece.start_seconds % 4.9 >= 0.9 for piece in found.pieces)


@pytest.mark.asyncio
async def test_what_leaves_the_crop_is_shown_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    leaves = {"stands_at": lambda into: 0.5 if into < 2.4 else 0.95}
    found = await judged(tmp_path, monkeypatch, wide((4.0, leaves), (4.0, {}), (4.0, {})))
    assert found.good and framings(found) == ["whole"] * 3 and found.pieces[0].seconds > 3.8


@pytest.mark.asyncio
async def test_one_crop_without_the_wish_is_enough_to_leave_the_crop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    middle_only = {"stands_at": lambda into: 0.5 if 1.6 < into < 2.4 else 0.95}
    one = wide(*[(4.0, middle_only)] * 4)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and framings(found) == ["whole"] * 3
    assert sorted(looks_in(one, piece) for piece in found.pieces) == [(4, 0), (4, 0), (4, 2)]


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["recorded", "generated"])
async def test_one_stretch_can_be_shown_whole_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    one = wide((4.6, NOWHERE))
    found = await judged(tmp_path, monkeypatch, one, seconds=4.0, origin=origin)
    assert found.good and framings(found) == ["whole"] and found.pieces[0].seconds == found.seconds
    assert len(one.crops) == 1


@pytest.mark.asyncio
async def test_a_film_that_nearly_fits_is_never_shown_with_narrow_bars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = Film([(4.0, NOWHERE)] * 4, size=(700, 1080))
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and "not in the part that this video keeps" in found.reason


@pytest.mark.asyncio
@pytest.mark.parametrize("decides", [True, False])
async def test_doubt_about_a_crop_counts_for_the_whole_picture_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, decides: bool
) -> None:
    doubt = NOWHERE | {"in_crop": {"harm": "unclear"}}
    found = await judged(tmp_path, monkeypatch, wide(*[(4.0, doubt)] * 3), decides=decides)
    assert not found.good and bool(found.pieces) == decides
    seen = await judged(tmp_path, monkeypatch, wide(*[(4.0, NOWHERE | {"in_crop": {"harm": "seen"}})] * 3))
    assert check(seen, "nobody_is_harmed").status == "fail"


@pytest.mark.asyncio
async def test_a_second_place_is_only_tried_when_the_eye_named_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # In a film that is searched the eye names a place for each picture: here on the left, and later on the right.
    named = {"names": lambda into: 0.2 if into < 5 else 0.8, "stands_at": 0.8}
    one = wide((9.6, named))
    found = await judged(tmp_path, monkeypatch, one, seconds=4.5)
    assert found.good and len({across for _, across in one.crops}) <= 2


# --- What is in vain


@pytest.mark.asyncio
async def test_only_pictures_without_the_wish_are_in_vain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(film, "change", lambda one, other: 0.0)
    doubt = {"harm": "unclear"}
    # Ten scenes in doubt and two that no crop shows do not keep it from what comes after them.
    one = Film([*[(4.0, doubt)] * 10, *[(4.0, {})] * 3])
    assert (await judged(tmp_path, monkeypatch, one)).good
    # Neither do scenes that stand still, or have somebody's lettering.
    kinds = [(4.0, {"by_itself": 0.001}), (4.0, {"overlay": "seen"})]
    assert (await judged(tmp_path, monkeypatch, Film([*kinds * 5, *[(4.0, {})] * 3]))).good
    one = Film([(4.0, doubt)] * 60)
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and len(one.asked) == 40 and "No more than 40" in found.reason
    one = Film([(4.0, NO)] * 60)
    assert not (await judged(tmp_path, monkeypatch, one)).good and len(one.asked) == 8


# --- As data, and in the edit


def test_an_old_piece_fills_the_picture() -> None:
    assert Piece.model_validate({"start_seconds": 1, "seconds": 2}).framing == "fill"
    old = take(production(), "shot:arm", "a" * 64, seconds=4.5, start_seconds=2)
    document = old.model_dump(mode="json")
    assert Take.model_validate(document).stretches[0].framing == "fill"


@needs_ffmpeg
@pytest.mark.asyncio
async def test_a_whole_picture_stands_in_the_middle_over_a_dark_soft_copy(tmp_path: Path) -> None:
    clip = tmp_path / "clip.mp4"
    # White, with a red edge on the left and a blue one on the right that a crop would lose.
    edges = "drawbox=x=0:w=iw/10:c=red:t=fill,drawbox=x=9*iw/10:w=iw/10:c=blue:t=fill"
    ffmpeg("-f", "lavfi", "-i", f"color=white:s=1280x720:r=30:d=3,{edges}", *H264, clip)
    on, frame = media(), Frame(360, 640)
    shot = CutShot(clip, file_sha256(clip), 0.5, 45, framing="whole")
    cut = await cut_shot(on, shot, frame, tmp_path)
    said = await facts(on, cut.path)
    assert (said.width, said.height, cut.own) == (360, 640, 45)
    size = "scale=36:64:flags=area,format=rgb24"
    _, found = await small_pictures(on, ["-i", cut.path], "null", 60, small=size, size=36 * 64 * 3)
    picture = found[len(found) // 2]

    def at(x: int, y: int) -> tuple[int, ...]:
        return tuple(picture[3 * (36 * y + x) : 3 * (36 * y + x) + 3])

    left, middle, right, above, below = at(1, 32), at(18, 32), at(34, 32), at(18, 8), at(18, 55)
    assert left[0] > 180 > left[2] and right[2] > 180 > right[0] and min(middle) > 230  # all of it is there
    assert all(60 < sum(one) / 3 < 160 for one in (above, below))  # dark, and still a picture
    # Another framing is another cut, and one that fills the picture is the one it was.
    assert (await cut_shot(on, shot, frame, tmp_path)).reused
    assert (await cut_shot(on, CutShot(clip, file_sha256(clip), 0.5, 45), frame, tmp_path)).path != cut.path
    assert await looks(on, cut.path, [0.5])
