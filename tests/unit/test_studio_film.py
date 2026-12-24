"""Finding the pieces of a film that make up a long shot. FFmpeg and the eye are stand-ins here: a film is its scenes,
and what each of them shows."""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from salience.studio import film
from support.studio_film import NO, Film, check, judged

pytestmark = pytest.mark.asyncio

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


async def test_a_film_whose_title_names_the_wish_is_given_up_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A few short scenes of it can be among many others."""
    for title, seconds, most in (
        ("Robot Arms at Work", 11.1, 20),
        ("A Visit to the Factory", 11.1, 8),
        ("Robot Arms at Work", 3.0, 20),
        ("A Visit to the Factory", 3.0, 8),
    ):
        one = Film([(4.0, NO)] * 40)
        found = await judged(tmp_path, monkeypatch, one, title=title, seconds=seconds)
        assert not found.good and len(one.asked) == most, (title, seconds)
    # A film of a few scenes is not looked at more closely for that.
    one = Film([(9.0, NO)] * 3)
    await judged(tmp_path, monkeypatch, one, title="Robot Arms at Work", seconds=3.0)
    assert len(one.asked) == 8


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
    one = Film([(4.0, {}), *[(4.0, NO)] * 30])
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


async def test_pieces_are_counted_as_the_video_shows_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    by_itself = {"by_itself": 0.3}
    one = Film([(9.0, {}), (4.0, NO), (4.0, by_itself)])
    found = await judged(tmp_path, monkeypatch, one)
    assert "It is made of 2 pieces" in check(found, "pieces").says
    assert "Piece 2:" in check(found, "moves_by_itself").says and "Piece 3:" not in str(found.checks)


async def test_a_slow_dissolve_is_in_no_piece(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fades = ((3.5, 4.6), (8.4, 9.5))
    one = Film([(4.0, {}), (5.0, {}), (6.0, {})], dissolves=fades)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and len(found.pieces) >= 3
    for piece in found.pieces:
        ends = piece.start_seconds + piece.seconds
        assert all(ends <= begins or piece.start_seconds >= stops for begins, stops in fades)
    # So also in a short shot.
    short = await judged(tmp_path, monkeypatch, Film([(8.0, {})], dissolves=((3.0, 4.0),)), seconds=3.5)
    assert short.good and short.start_seconds >= 4.0


async def test_a_look_that_ended_at_a_limit_is_no_clear_no(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def status(one: Film, **more: Any) -> str:
        return check(await judged(tmp_path, monkeypatch, one, **more), "shows_what_was_asked").status

    assert await status(Film([(4.0, NO)] * 5)) == "fail"  # all of it was looked at
    assert await status(Film([(4.0, NO)] * 20)) == "not_checked"  # eight in vain
    assert await status(Film([(4.0, NO)] * 5), looked={"shot:arm": 58}) == "not_checked"
    assert await status(Film([(8.0, NO)]), looked={"shot:arm": 58}, seconds=4.0) == "not_checked"
    assert await status(Film([(4.0, {}), (4.0, {"by_itself": 0.001})])) == "not_checked"  # nothing shows something else
    monkeypatch.setattr(film, "_MOST_PICTURES", 3)
    assert await status(Film([(4.0, NO)] * 5)) == "not_checked"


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


async def test_a_scene_gives_the_part_of_it_that_is_right(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Six scenes with a second of something else at the beginning, as when one comes slowly out of another."""
    one = Film([(4.0, {"fades_in": 1.0})] * 6)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and len(found.pieces) >= 3
    for piece in found.pieces:
        assert piece.start_seconds % 4 >= 1 and piece.seconds >= 2


async def test_pictures_that_show_it_are_not_in_vain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Of each scene only 1.5 seconds are right, which is too little. But most of its pictures show it.
    one = Film([(4.0, {"wrong_at": [(0, 1.2), (2.7, 4)]})] * 9)
    found = await judged(tmp_path, monkeypatch, one)
    wrong = sum(not 1.2 <= moment % 4 < 2.7 for moment in one.asked)
    assert not found.good and wrong >= 8 and len(one.asked) > wrong and "after 8 in vain" in found.reason


async def test_no_picture_that_was_judged_wrong_is_in_a_good_piece(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gave = 0
    for tenths in range(10, 48, 2):
        spells = [(0, 0.8), (tenths / 10, tenths / 10 + 0.3)]
        for seconds in (11.1, 6.0):
            one = Film([(5.0, {"wrong_at": spells})] * 6)
            found = await judged(tmp_path, monkeypatch, one, seconds=seconds)
            wrong = [at for at in one.asked if any(from_ <= at % 5 < to for from_, to in spells)]
            shown = [(piece.start_seconds, piece.start_seconds + piece.seconds) for piece in found.pieces]
            gave += found.good
            assert not [at for at in wrong if any(from_ <= at <= to for from_, to in shown)], spells
    assert gave > 19


async def test_one_unbroken_scene_serves_a_shot_of_any_length(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = Film([(3.0, NO), (25.0, {}), (3.0, NO)])
    found = await judged(tmp_path, monkeypatch, one, seconds=22.0)
    assert found.good and found.pieces == () and found.seconds is not None and found.seconds >= 22
    assert one.scene(found.start_seconds) == 1


async def test_a_very_long_film_is_looked_through_evenly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    measured: list[float] = []
    one = Film([(4.0, NO)] * 900)
    looks = film.looks

    async def counted(media: Any, path: Path, moments: list[float]) -> list[bytes]:
        measured.extend(moments)
        return [bytes(12)] * len(moments)

    assert looks is not counted
    real = monkeypatch.setattr

    def patched(where: Any, name: str, value: Any) -> None:
        real(where, name, counted if name == "looks" else value)

    monkeypatch.setattr = patched  # type: ignore[method-assign, assignment]
    await judged(tmp_path, monkeypatch, one)
    assert len(measured) == 200 and max(b - a for a, b in pairwise(measured)) <= 24 and measured[-1] > 3500


async def test_a_shot_has_so_many_pictures_for_all_its_films(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    looked: dict[str, int] = {}
    counts = []
    for _ in range(9):
        one = Film([(4.0, NO)] * 20)
        found = await judged(tmp_path, monkeypatch, one, looked=looked)
        counts.append(len(one.asked))
    assert counts == [8] * 7 + [4, 0] and sum(counts) == 60
    assert "No more than 60 are looked at for one shot, over all films." in found.reason
    # A short shot is told too, and what a tool made is looked at all the same, since it may have been paid for.
    short = await judged(tmp_path, monkeypatch, Film([(9.0, {})]), seconds=4.0, looked=looked)
    assert not short.good and "No more than 60 pictures" in short.reason
    assert (await judged(tmp_path, monkeypatch, Film([(9.0, {})]), origin="generated", seconds=4, looked=looked)).good


async def test_it_is_said_which_limit_was_reached(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = await judged(tmp_path, monkeypatch, Film([(4.0, NO)] * 20))
    assert "No more are looked at after 8 in vain." in found.reason
    monkeypatch.setattr(film, "_MOST_PICTURES", 6)
    found = await judged(tmp_path, monkeypatch, Film([(4.0, NO)] * 20))
    assert "No more than 6 are looked at in one film." in found.reason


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
