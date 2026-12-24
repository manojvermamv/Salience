"""An upright video of a wide film: a piece is cropped where that shows the wish, and shown whole where it does not."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.studio import film
from salience.studio.edit.editlist import CutShot, Frame
from salience.studio.edit.measure import facts, looks, small_pictures
from salience.studio.edit.shots import cut_shot, file_sha256
from salience.studio.production import Piece, Take
from support.studio_bench import media
from support.studio_clips import H264, ffmpeg, needs_ffmpeg
from support.studio_film import NO, Film, check, judged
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
    # A crop is tried for the first two. Then it is clear that the shot is shown whole, so none is tried any more.
    assert [looks_in(one, piece)[0] for piece in found.pieces] == [4, 4, 4] and len(one.crops) == 2
    assert "shown whole" in check(found, "shows_what_was_asked").says


@pytest.mark.asyncio
async def test_a_crop_that_shows_it_is_preferred(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = wide((4.0, {}), (4.0, NOWHERE), (4.0, {}))
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and framings(found) == ["fill", "whole", "fill"]


@pytest.mark.asyncio
async def test_a_shot_with_more_than_one_whole_piece_is_shown_whole_throughout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(film, "change", lambda one, other: 0.0)  # in their order
    one = wide((4.0, {}), (4.0, NOWHERE), (4.0, NOWHERE))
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
    assert found.good and framings(found) == ["whole", "fill", "fill"] and found.pieces[0].seconds > 3.8


@pytest.mark.asyncio
async def test_one_crop_without_the_wish_is_enough_to_leave_the_crop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    middle_only = {"stands_at": lambda into: 0.5 if 1.6 < into < 2.4 else 0.95}
    one = wide(*[(4.0, middle_only)] * 4)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and framings(found) == ["whole"] * 3
    assert [looks_in(one, piece) for piece in found.pieces][:1] == [(4, 2)] and len(one.crops) == 4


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
