"""An upright video of a wide film: a piece is cropped where that shows the wish, and shown whole where it does not."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from salience.studio import eyes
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


@pytest.mark.asyncio
async def test_what_no_crop_shows_is_shown_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = wide(*[(4.0, NOWHERE), (4.0, NO)] * 3)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and framings(found) == ["whole"] * 3
    # Each is tried as cropped with four pictures, and then proved whole with four others.
    assert one.calls == [4] * 6 and len(one.crops) == len(one.asked) == 12
    assert "shown whole" in check(found, "shows_what_was_asked").says


@pytest.mark.asyncio
async def test_a_crop_that_shows_it_is_preferred(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = wide(*[(4.0, {}), (4.0, NO)] * 3)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and framings(found) == ["fill"] * 3 and one.asked == []


@pytest.mark.asyncio
async def test_pieces_that_are_framed_alike_stand_together(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """So that the framing changes only once, though the pieces are not in the order of the film."""
    one = wide((4.0, {}), (4.0, NO), (4.0, NOWHERE), (4.0, NO), (4.0, {}))
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and framings(found) == ["fill", "fill", "whole"]
    assert [one.scene(piece.start_seconds) for piece in found.pieces] == [0, 4, 2]


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [{"overlay": "seen"}, {"harm": "seen"}, {"made": "drawn", "matches": True}])
async def test_what_a_crop_showed_counts_however_the_piece_is_framed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: dict[str, Any]
) -> None:
    """All that a crop shows is in the whole picture too, where a small mark is easier to miss."""
    one = wide(*[(4.0, NOWHERE | {"in_crop": bad})] * 4)
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and found.pieces == ()
    assert one.asked == []  # it is refused before the whole picture is tried


@pytest.mark.asyncio
async def test_what_the_whole_picture_shows_counts_when_it_is_shown_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lettered = NOWHERE | {"in_proof": {"overlay": "seen"}}  # beside the crop, and only at its edges
    one = wide(*[(4.0, lettered), (4.0, NO)], *[(4.0, NOWHERE), (4.0, NO)] * 3)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and [one.scene(piece.start_seconds) for piece in found.pieces] == [2, 4, 6]


@pytest.mark.asyncio
async def test_no_picture_is_asked_about_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stand-in eye refuses to be asked twice, whatever is cropped and then proved whole."""
    for tenths in range(0, 49, 6):
        for width in (3, 7, 12):
            spell = {"wrong_at": [(tenths / 10, (tenths + width) / 10)]}
            for number, kind in enumerate(({}, NOWHERE, {"stands_at": lambda into: 0.5 if into < 2.4 else 0.95})):
                one = wide(*[(4.9, spell | kind), (4.0, NO)] * 4)
                found = await judged(tmp_path / f"{tenths}-{width}-{number}", monkeypatch, one)
                for piece in found.pieces:
                    ends = piece.start_seconds + piece.seconds
                    whole = [at for at in one.asked if piece.start_seconds <= at <= ends]
                    assert len(whole) == (4 if piece.framing == "whole" else 0)


def an_eye(patch: pytest.MonkeyPatch, says: Callable[[float], dict[str, Any]]) -> list[list[float]]:
    """Puts an eye in the place of the real one, and gives the moments of each question."""
    asked: list[list[float]] = []

    async def pictures(_: Any, path: Path, moments: list[float], to: Path, part: Any = None) -> list[Path]:
        return [Path(f"/{moment}") for moment in moments]

    async def look(_: Any, __: Any, shown: Sequence[Path], *___: Any, **____: Any) -> list[Look]:
        asked.append([float(one.name) for one in shown])
        return [Look(Seen.model_validate(GOOD | says(float(one.name))), None) for one in shown]

    patch.setattr(eyes, "pictures", pictures)
    patch.setattr(eyes, "look_at_all", look)
    return asked


@pytest.mark.asyncio
async def test_a_known_picture_is_not_asked_about_in_the_place_of_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the eye will not judge the first ones, others take their place, and one of those can be known already."""
    asked = an_eye(monkeypatch, lambda _: {"judged": False, "matches": False})
    at = step(bench(tmp_path, []), production())
    known, before = {0.8: Seen.model_validate(GOOD)}, (1.6, 3.5)
    await eyes.prove(at, production(), Path("/film"), 0, 4, "x", tmp_path, known=known, asked_before=before)
    moments = [round(one, 2) for some in asked for one in some]
    assert not {0.8, 1.6, 3.5} & set(moments) and len(set(moments)) == len(moments) >= 4 and len(asked) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first", "calls"),
    [
        ({}, [4]),
        ({"judged": False, "matches": False}, [4, 1]),  # one that would not say is replaced
        ({"matches": False}, [4]),
        ({"harm": "seen", "judged": False, "matches": False}, [4]),  # nothing that comes after harm changes it
    ],
    ids=str,
)
async def test_only_what_was_not_judged_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: dict[str, Any], calls: list[int]
) -> None:
    # Two of the four are like the first one, or only one of them.
    asked = an_eye(monkeypatch, lambda at: first if at in ((0.5, 1.5) if "judged" in first else (0.5,)) else {})
    at = step(bench(tmp_path, []), production())
    proof = await eyes.prove(at, production(), Path("/film"), 0, 4, "x", tmp_path)
    if calls == [4, 1]:
        calls = [4, 2]
    assert [len(one) for one in asked] == calls
    assert proof.shows is (None if first.get("harm") == "seen" else True)


@pytest.mark.asyncio
async def test_what_leaves_the_crop_is_shown_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """In recorded footage one crop without the wish is enough: there are other pieces."""
    leaves = {"stands_at": lambda into: 0.5 if into < 3 else 0.95}
    one = wide(*[(4.0, leaves), (4.0, NO)] * 3)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and framings(found) == ["whole"] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["recorded", "generated"])
async def test_one_stretch_can_be_shown_whole_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    one = wide((4.6, NOWHERE))
    found = await judged(tmp_path, monkeypatch, one, seconds=4.0, origin=origin)
    assert found.good and framings(found) == ["whole"] and found.pieces[0].seconds == found.seconds
    assert one.calls == [4, 4]


@pytest.mark.asyncio
async def test_a_film_that_nearly_fits_is_never_shown_with_narrow_bars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = Film([(4.0, NOWHERE)] * 4, size=(700, 1080))
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and one.asked == [] and "as it is cropped for this video" in found.reason


@pytest.mark.asyncio
@pytest.mark.parametrize("decides", [True, False])
async def test_doubt_about_a_crop_counts_for_the_whole_picture_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, decides: bool
) -> None:
    doubt = NOWHERE | {"in_crop": {"harm": "unclear"}}
    rows = [(4.0, doubt), (4.0, NO)] * 3
    found = await judged(tmp_path / "1", monkeypatch, wide(*rows), decides=decides)
    assert not found.good and bool(found.pieces) == decides
    seen = await judged(tmp_path / "2", monkeypatch, wide(*[(4.0, NOWHERE | {"in_crop": {"harm": "seen"}})] * 3))
    assert check(seen, "nobody_is_harmed").status == "fail"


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
