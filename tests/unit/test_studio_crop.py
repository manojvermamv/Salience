"""An upright video keeps a third of a wide film's picture. What counts is what is left of it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from salience.studio import proving
from salience.studio.edit.editlist import CutShot, frame_for
from salience.studio.edit.measure import ClipFacts, change, facts, looks
from salience.studio.edit.shots import crop_at, cut_shot, file_sha256, kept_share
from salience.studio.eyes import Looks
from salience.studio.proving import Wish
from support.studio_bench import bench, step
from support.studio_clips import H264, ffmpeg, needs_ffmpeg
from support.studio_film import NO, Film, check, judged
from support.studio_productions import production
from support.studio_standins import Eye

pytestmark = pytest.mark.asyncio
WIDE = (1920, 1080)
HINT = 0.5  # where the eye says that something is, of every whole picture


def wide(*scenes: tuple[float, dict[str, Any]], **more: Any) -> Film:
    return Film(list(scenes), size=WIDE, **more)


def narrow(*scenes: tuple[float, dict[str, Any]]) -> Film:
    """A film that nearly fits, so that it is cropped or not used, and never shown whole."""
    return Film(list(scenes), size=(700, 1080))


async def test_a_piece_is_judged_as_it_will_be_cropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = wide((4.0, {}), (4.0, {}), (4.0, {}))
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and [piece.focus[0] for piece in found.pieces] == [HINT] * 3
    # For each piece one whole picture and four crops at the very place that the edit will use.
    assert len(one.asked) == 3 and len(one.crops) == 12 and {across for _, across in one.crops} == {HINT}
    for piece in found.pieces:
        inside = sorted(at for at, _ in one.crops if 0 <= at - piece.start_seconds <= piece.seconds)
        assert len(inside) == 4 and inside[0] - piece.start_seconds < 1
        assert piece.start_seconds + piece.seconds - inside[-1] < 1
    # The eye measures motion and lettering in the crop too.
    assert one.clips.count(HINT) == 3
    assert "as it is cropped for this video" in check(found, "shows_what_was_asked").says


async def test_a_film_of_the_videos_own_shape_costs_no_more(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, {})] * 3)
    assert (await judged(tmp_path, monkeypatch, one)).good
    assert len(one.asked) == 12 and one.crops == [] and one.clips == [None] * 3


@pytest.mark.parametrize("at", [0.2, 0.8])
async def test_the_crop_is_where_the_eye_saw_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, at: float
) -> None:
    one = wide(*[(4.0, {"stands_at": at, "names": lambda _: at})] * 3)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and all(abs(piece.focus[0] - at) < 0.158 for piece in found.pieces)
    assert len(one.crops) == 3 * 4 and found.pieces[0].framing == "fill"


async def test_a_piece_that_no_place_keeps_fails_and_another_scene_is_tried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nowhere = {"stands_at": -1.0}
    one = narrow((4.0, {}), (4.0, nowhere), (4.0, {}), (4.0, {}))
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and [one.scene(piece.start_seconds) for piece in found.pieces] == [0, 2, 3]
    refused = await judged(tmp_path, monkeypatch, narrow((4.0, {}), (4.0, nowhere), (4.0, {})))
    assert not refused.good and "1 more scene shows it, but not in the part that this video keeps." in refused.reason


async def test_it_stays_in_through_the_whole_piece(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Somebody walks out of the part that is kept. What is left of the piece ends with them still in it."""
    leaves = {"stands_at": lambda into: 0.5 if into < 3.2 else 0.95}
    one = narrow((4.9, leaves), (4.9, {}), (4.9, {}))
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and found.pieces[0].start_seconds + found.pieces[0].seconds <= 3.2
    soon = {"stands_at": lambda into: 0.5 if 1.2 < into < 2.8 else 0.95}
    assert not (await judged(tmp_path, monkeypatch, narrow((4.0, soon), (4.0, {}), (4.0, {})))).good


@pytest.mark.parametrize(
    ("in_crop", "name"),
    [({"harm": "seen"}, "nobody_is_harmed"), ({"overlay": "seen"}, None), ({"made": "drawn"}, None),
     ({"harm": "unclear"}, None)],
)  # fmt: skip
async def test_what_is_only_found_in_the_part_that_is_kept_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_crop: dict[str, Any], name: str | None
) -> None:
    found = await judged(tmp_path, monkeypatch, wide((4.0, {}), (4.0, {"in_crop": in_crop}), (4.0, {})))
    assert not found.good
    if name is not None:
        assert check(found, name).status == "fail"  # harm that is seen refuses the film


@pytest.mark.parametrize("bad", [{"harm": "seen"}, {"harm": "unclear"}, {"overlay": "seen"}, {"made": "drawn"}])
async def test_what_the_whole_picture_shows_counts_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: dict[str, Any]
) -> None:
    fine = {"harm": "none", "overlay": "none", "made": "filmed"}
    one = wide((4.0, {}), (4.0, bad | {"in_crop": fine}), (4.0, {}))
    assert not (await judged(tmp_path, monkeypatch, one)).good


async def test_pieces_that_touch_keep_one_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An unbroken scene must not jump from one part of the picture to another in the middle."""
    one = wide((12.0, {"stands_at": 0.75, "names": lambda into: 0.7 + into / 100}))
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and found.pieces == () and found.focus is not None
    assert {across for at, across in one.crops if across == found.focus[0]} and abs(found.focus[0] - 0.75) < 0.158
    judged_there = [at for at, across in one.crops if across == found.focus[0]]
    assert len(judged_there) >= 12  # every piece of it at that very place


async def test_crops_count_as_pictures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = narrow(*[(4.0, {"stands_at": -1.0})] * 40)
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and len(one.asked) + len(one.crops) == 40 and "No more than 40" in found.reason


@pytest.mark.parametrize("spell", [(3.9, 4.9), (0, 0.9), (0, 1.3), (4.2, 4.9)])
async def test_a_crop_that_was_not_judged_stays_known_when_its_piece_is_cut_shorter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spell: tuple[float, float]
) -> None:
    told = 0
    for number in range(1, 7):
        one = wide((4.9, {"wrong_at": [spell]}), *[(4.9, {})] * 3, not_judged=number)
        found = await judged(tmp_path, monkeypatch, one, decides=True)
        shown = [(piece.start_seconds, piece.start_seconds + piece.seconds) for piece in found.pieces]
        if any(begins <= at <= ends for at in one.refused for begins, ends in shown):
            assert not found.good and check(found, "nobody_is_harmed").status == "not_checked", number
            told += 1
    assert told


async def test_a_short_shot_is_judged_as_cropped_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = wide((4.6, NO), (4.6, {"stands_at": 0.8, "names": lambda _: 0.8}), (4.6, NO))
    found = await judged(tmp_path, monkeypatch, one, seconds=4.0)
    assert found.good and found.focus is not None and abs(found.focus[0] - 0.8) < 0.158
    assert one.scene(found.start_seconds) == 1


async def test_a_made_clip_is_judged_as_cropped_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kept = await judged(tmp_path, monkeypatch, wide((6.3, {"stands_at": 0.2, "names": lambda _: 0.2})), seconds=6.0, origin="generated")
    assert kept.good and kept.focus is not None and abs(kept.focus[0] - 0.2) < 0.158
    lost = await judged(tmp_path, monkeypatch, narrow((6.3, {"stands_at": -1.0})), seconds=6.0, origin="generated")
    assert not lost.good and check(lost, "shows_what_was_asked").status == "fail"


async def test_the_part_that_is_judged_is_the_part_that_is_cut() -> None:
    clip = ClipFacts(10, 1920, 1080, 30, True, "h264")
    upright, same = frame_for("9:16"), frame_for("16:9")
    assert kept_share(clip, same) == (1.0, 1.0) and kept_share(clip, upright)[0] == pytest.approx(0.3164, abs=1e-4)
    assert crop_at(clip, upright, (0.1, 0.5)).startswith("crop=iw*0.316406:ih*1.000000:iw*0.000000:")


@needs_ffmpeg
async def test_the_eye_sees_the_colours_of_the_edit(tmp_path: Path) -> None:
    """The film does not say which colours it uses, as with most that are old."""
    film = tmp_path / "film.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=3,select=eq(n\\,0),loop=90:1", *H264, film)
    at, upright = step(bench(tmp_path, [Eye()]), production()), frame_for("9:16")
    kept = kept_share(await facts(at.media, film), upright)
    wish = Wish(at, production(), film, "x", tmp_path, False, False, None, Looks(at, "shot:arm", True), kept=kept)
    for across in (0.1582, 0.5, 0.8418):
        part = await proving._cut_out(wish, 0.5, 2.0, (across, 0.5))
        shot = CutShot(film, file_sha256(film), 0.5, 60, (across, 0.5))
        cut = await cut_shot(at.media, shot, upright, tmp_path)
        (seen,), (shown,) = await looks(at.media, part, [1.0]), await looks(at.media, cut.path, [1.2])
        assert change(seen, shown) < 1.5  # it was 12 when each had colours of its own
    # The whole clip, which motion and lettering are looked for in, has the colours of the pictures from the film.
    (whole,) = await looks(at.media, await proving._cut_out(wish, 0.5, 2.0), [1.0])
    (own,) = await looks(at.media, film, [1.5])
    assert change(whole, own) < 1.5


@needs_ffmpeg
async def test_the_real_cut_shows_what_the_edit_keeps(tmp_path: Path) -> None:
    """Red on the left, green in the middle, blue on the right: what the eye gets has the video's shape."""
    film = tmp_path / "film.mp4"
    thirds = "drawbox=x=0:w=iw/3:c=red:t=fill,drawbox=x=2*iw/3:w=iw/3:c=blue:t=fill"
    ffmpeg("-f", "lavfi", "-i", f"color=green:s=1280x720:r=30:d=3,{thirds}", *H264, film)
    at = step(bench(tmp_path, [Eye()]), production())
    kept = kept_share(await facts(at.media, film), frame_for("9:16"))
    wish = Wish(at, production(), film, "x", tmp_path, False, False, None, Looks(at, "shot:arm", True), kept=kept)
    assert wish.is_cropped
    for across, loudest in ((0.1, 0), (0.5, 1), (0.9, 2)):
        part = await proving._cut_out(wish, 0.5, 2.0, (across, 0.5))
        said = await facts(at.media, part)
        assert said.width / said.height == pytest.approx(9 / 16, abs=0.01)
        assert said.seconds == pytest.approx(2, abs=0.05)
        (colours,) = await looks(at.media, part, [1.0])
        red_green_blue = [sum(colours[one::3]) for one in range(3)]
        assert red_green_blue.index(max(red_green_blue)) == loudest
    assert (await wish.look(1.0, (0.5, 0.5))).judged and wish.looks.seen
