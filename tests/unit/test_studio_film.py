"""Finding the pieces of a film that make up a shot: every scene is described once, the likely ones are picked from
that, and each of those is proved. FFmpeg and the eye are stand-ins here: a film is its scenes, and what each of them
shows."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from salience.studio.bench import Trouble
from salience.studio.production import SCENES_IN_DOUBT
from support.studio_film import NO, Film, check, judged

pytestmark = pytest.mark.asyncio

DOCUMENTARY = [(4.0, NO), (4.0, {}), (3.0, NO), (4.5, {}), (1.5, {}), (4.0, NO), (4.2, {}), (4.0, NO)]
DOUBT = {"harm": "unclear"}


def scenes(one: Film, found: Any) -> list[int]:
    return [one.scene(piece.start_seconds) for piece in found.pieces]


# --- Described once


async def test_a_shot_is_made_of_the_scenes_that_are_described_as_the_wish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = Film(DOCUMENTARY)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and found.seconds is not None and found.seconds >= 11.1
    assert scenes(one, found) == [1, 3, 6]  # in the order of the film
    assert all(2 <= piece.seconds <= 6 for piece in found.pieces)
    assert sum(piece.seconds for piece in found.pieces) == pytest.approx(found.seconds)
    assert found.start_seconds == found.pieces[0].start_seconds
    assert check(found, "shows_what_was_asked").status == "pass" and "3 pieces" in check(found, "pieces").says
    # One picture of each scene that lasts long enough was described, in its middle.
    assert sorted(one.scene(at) for at in one.described) == [0, 1, 2, 3, 5, 6, 7]
    assert one.described[0] == pytest.approx(2, abs=0.11)
    # Every piece is proved by four pictures together, shown with the piece itself, and no other scene is looked at.
    assert one.calls == [4, 4, 4] and len(one.clips) == 3
    assert [one.proved(at) for at in range(8)] == [0, 4, 0, 4, 0, 0, 4, 0]


async def test_a_film_is_described_once_for_every_wish(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first, again = Film(DOCUMENTARY), Film(DOCUMENTARY)
    assert (await judged(tmp_path, monkeypatch, first)).good and first.described
    found = await judged(tmp_path, monkeypatch, again, wanted="Somebody holds a map", seconds=3.0)
    assert again.described == [] and not found.good  # its pictures show a robot, and the wish is another one
    assert list((tmp_path / "work" / "films").glob("*.json"))


async def test_at_most_sixteen_scenes_are_described_the_longest_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = Film([(4.0 if at % 2 else 2.5, NO) for at in range(40)])
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and len(one.described) == 16 and one.asked == []
    assert all(one.scene(at) % 2 for at in one.described) and one.described == sorted(one.described)
    assert found.reason.startswith("Only 0.0 of the 11.1 seconds that are needed were found in it")
    assert "One shows: a map." in found.reason and check(found, "shows_what_was_asked").status == "fail"


async def test_a_long_scene_is_described_in_its_parts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It can show something else later on."""
    one = Film([(30.0, {})])
    await judged(tmp_path, monkeypatch, one, seconds=4.0)
    assert one.described == [pytest.approx(at) for at in (5, 15, 25)]


async def test_a_film_without_a_long_enough_scene_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(1.5, {})] * 20)
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and "in scenes of at least 2 seconds" in found.reason and one.described == []


async def test_what_the_eye_would_not_judge_is_no_clear_no(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mute = {"in_proof": {"judged": False, "matches": False}}
    found = await judged(tmp_path, monkeypatch, Film([(4.0, mute)] * 2))
    assert not found.good and check(found, "shows_what_was_asked").status == "not_checked"


async def test_a_film_that_got_no_answer_is_looked_at_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(Trouble, match="no answer about this film"):
        await judged(tmp_path, monkeypatch, Film([(4.0, {"as_described": {"shows": ""}})] * 3))
    one = Film([(4.0, {})] * 3)
    assert (await judged(tmp_path, monkeypatch, one)).good and len(one.described) == 3


# --- Picked from that


async def test_the_likeliest_scene_is_tried_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, {})] * 5)
    found = await judged(tmp_path, monkeypatch, one, seconds=3.0, picks=lambda _: {"numbers": [4, 2]})
    assert found.good and one.scene(found.start_seconds) == 3 and one.proved(1) == 0


async def test_what_the_writer_picks_without_any_word_of_the_wish_is_not_proved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A small model picks something also when nothing fits."""
    one = Film([(4.0, NO)] * 4)
    found = await judged(tmp_path, monkeypatch, one, picks=lambda _: {"numbers": [1, 2, 3, 4]})
    assert not found.good and one.asked == []


@pytest.mark.parametrize("answer", [None, {"numbers": "none"}, {"numbers": [0, 9, 99]}], ids=str)
async def test_without_a_writers_answer_the_words_decide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    one = Film([(4.0, NO), (4.0, {}), (4.0, NO)])
    found = await judged(tmp_path, monkeypatch, one, seconds=3.0, picks=[answer])
    if answer is not None and answer["numbers"] != "none":
        assert not found.good  # it answered, and there are no such scenes
    else:
        assert found.good and one.scene(found.start_seconds) == 1


# --- Proved


async def test_a_film_is_given_up_after_two_scenes_in_vain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, {"in_proof": NO})] * 9)
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and one.calls == [4, 4]
    assert "do not show what was asked for. One shows: a map." in found.reason


@pytest.mark.parametrize("bad", [{"overlay": "seen"}, {"made": "drawn"}, DOUBT, NO], ids=str)
async def test_a_piece_that_fails_is_left_out_and_another_is_tried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: dict[str, Any]
) -> None:
    rows = [(4.0, {}), (4.0, {"in_proof": bad}), (4.0, {}), (4.0, NO)]
    found = await judged(tmp_path / "1", monkeypatch, Film(rows))
    assert not found.good and "Only 7.7 of the 11.1 seconds" in found.reason
    one = Film([*rows, (4.0, {})])
    found = await judged(tmp_path / "2", monkeypatch, one)
    assert found.good and scenes(one, found) == [0, 2, 4]


async def test_a_scene_that_stands_still_costs_no_picture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, {})] * 4, still=frozenset({1}))
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and scenes(one, found) == [0, 2, 3] and one.proved(1) == 0


async def test_what_does_not_move_by_itself_is_no_piece(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = await judged(tmp_path, monkeypatch, Film([(4.0, {"by_itself": 0.001})] * 5))
    assert not found.good and "moves by itself was measured as 0.1%" in found.reason


async def test_three_pictures_of_four_are_enough(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fades = {"wrong_at": [(0, 1.0)]}
    assert (await judged(tmp_path, monkeypatch, Film([(4.0, fades)] * 3))).good
    found = await judged(tmp_path, monkeypatch, Film([(4.0, {"wrong_at": [(0, 1.8)]})] * 3))
    assert not found.good and "2 of 4 pictures" in found.reason


def goes_over_a_cut(one: Film, found: Any) -> bool:
    ends = [(piece.start_seconds, piece.start_seconds + piece.seconds) for piece in found.pieces]
    ends = ends or [(found.start_seconds, found.start_seconds + (found.seconds or 0))]
    return any(begins < cut < stops for begins, stops in ends for cut in one.ends)


async def test_no_piece_goes_over_a_cut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, {})] * 3)
    found = await judged(tmp_path, monkeypatch, one)
    assert found.good and len(found.pieces) == 3 and not goes_over_a_cut(one, found)


async def test_two_scenes_beside_each_other_keep_each_its_own_part_of_the_picture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What was proved is a crop on the left, and one on the right. In the middle between them is neither."""
    rows = [(4.0, {"stands_at": at, "names": lambda _, at=at: at}) for at in (0.2, 0.8)]
    one = Film(rows, size=(1920, 1080))
    found = await judged(tmp_path, monkeypatch, one, seconds=7.6)
    assert found.good and [round(piece.focus[0], 1) for piece in found.pieces] == [0.2, 0.8]


async def test_pieces_are_told_apart_in_what_was_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, {}), (4.0, NO), (4.0, {"by_itself": 0.3})])
    found = await judged(tmp_path, monkeypatch, one, seconds=7.0)
    assert "It is made of 2 pieces" in check(found, "pieces").says
    assert "Piece 2:" in check(found, "moves_by_itself").says and "Piece 3:" not in str(found.checks)


async def test_a_slow_dissolve_is_in_no_piece(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fades = ((3.5, 4.6), (8.4, 9.5))
    found = await judged(tmp_path, monkeypatch, Film([(4.0, {}), (5.0, {}), (6.0, {})], dissolves=fades))
    assert found.good and len(found.pieces) == 3
    for piece in found.pieces:
        ends = piece.start_seconds + piece.seconds
        assert all(ends <= begins or piece.start_seconds >= stops for begins, stops in fades)


async def test_what_another_shot_shows_is_not_shown_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, {})] * 7)
    found = await judged(tmp_path, monkeypatch, one, taken=[(0.1, 8.0), (13.0, 14.0)])
    assert found.good and set(scenes(one, found)) <= {2, 4, 5, 6}
    assert not (await judged(tmp_path, monkeypatch, Film([(4.0, {})] * 4), taken=[(0.1, 8.0)])).good


async def test_what_is_left_beside_another_shot_is_proved_by_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The middle of the scene, which was described, is in the part that the other shot shows."""
    one = Film([(10.0, {})])
    found = await judged(tmp_path, monkeypatch, one, seconds=3.0, taken=[(4.0, 10.0)])
    assert found.good and found.start_seconds + (found.seconds or 0) <= 4.0 and one.calls == [4]


async def test_what_a_tool_made_stays_one_stretch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = await judged(tmp_path, monkeypatch, Film(DOCUMENTARY), origin="generated")
    assert not found.good and "no scene that lasts the 11.1 seconds" in found.reason
    one = Film([(12.0, {})])
    found = await judged(tmp_path, monkeypatch, one, origin="generated")
    assert found.good and found.pieces == () and one.described == [] and one.calls == [4]


@pytest.mark.parametrize(
    ("bad", "failed"),
    [
        ({"made": "drawn"}, "is_filmed"),
        ({"overlay": "seen"}, "no_foreign_lettering"),
        (DOUBT, "nobody_is_harmed"),
        ({"harm": "seen"}, "nobody_is_harmed"),
        (NO, "shows_what_was_asked"),
        ({"by_itself": 0.001}, "moves_by_itself"),
    ],
    ids=str,
)
async def test_a_clip_that_a_tool_made_is_proved_as_strictly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: dict[str, Any], failed: str
) -> None:
    one = Film([(6.5, bad)])
    found = await judged(tmp_path, monkeypatch, one, seconds=6.0, origin="generated")
    assert not found.good and check(found, failed).status != "pass" and one.calls == [4]
    # The clip itself is given to the eye once, which measures its motion and its lettering.
    assert len(one.clips) == 1


async def test_a_shot_has_so_many_pictures_for_all_its_films(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    looked = {"shot:arm": 54}
    one = Film([(4.0, {})] * 4)
    found = await judged(tmp_path, monkeypatch, one, looked=looked)
    assert not found.good and len(one.asked) == 6 and looked == {"shot:arm": 60}
    assert "No more than 60 pictures are looked at for one shot, over all films." in found.reason
    assert check(found, "shows_what_was_asked").status == "not_checked"  # a limit has not said no
    # What a tool made is looked at all the same, since it may have been paid for.
    made = await judged(tmp_path, monkeypatch, Film([(9.0, {})]), origin="generated", seconds=4, looked=looked)
    assert made.good


# --- Harm


async def test_harm_in_any_picture_rules_the_film_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Also in a scene that nobody wants to show."""
    one = Film([(4.0, {}), (4.0, {}), (4.0, {}), (4.0, NO | {"harm": "seen"})])
    found = await judged(tmp_path, monkeypatch, one, decides=True)
    assert not found.good and check(found, "nobody_is_harmed").status == "fail" and found.seconds is None
    assert one.asked == []
    # So also for the next shot, whatever it wishes for.
    again = await judged(tmp_path, monkeypatch, Film(one.scenes), seconds=3.0)
    assert check(again, "nobody_is_harmed").status == "fail"


async def test_harm_that_only_a_proof_shows_rules_the_film_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, {}), (4.0, {"in_proof": {"harm": "seen"}}), (4.0, {})])
    found = await judged(tmp_path, monkeypatch, one, decides=True)
    assert not found.good and check(found, "nobody_is_harmed").status == "fail" and found.seconds is None


async def test_harm_that_a_proof_showed_is_kept_with_the_film(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A later video of the same workspace looks through the film too, and knows nothing of the takes of this one."""
    rows = [(4.0, {"in_proof": {"harm": "seen"}}), (4.0, {})]
    assert not (await judged(tmp_path, monkeypatch, Film(rows), seconds=3.0)).good
    again = Film([(4.0, {}), (4.0, {})])
    again.scenes = [(4.0, rows[0][1] | {"in_proof": {}}), (4.0, {})]  # the same file, and other pictures of it
    found = await judged(tmp_path, monkeypatch, again, seconds=3.0, picks=lambda _: {"numbers": [2]})
    assert not found.good and check(found, "nobody_is_harmed").status == "fail"


async def test_what_another_worker_found_meanwhile_is_not_written_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [(4.0, {"in_proof": {"harm": "seen"}}), (4.0, {})]
    assert not (await judged(tmp_path / "1", monkeypatch, Film(rows), seconds=3.0)).good

    class Slow(list[float]):
        """While this worker looks at the pictures, the other one is done with the film."""

        def append(self, moment: float) -> None:
            super().append(moment)
            shutil.copytree(tmp_path / "1/work/films", tmp_path / "2/work/films", dirs_exist_ok=True)

    one = Film(rows)
    one.described = Slow()
    found = await judged(tmp_path / "2", monkeypatch, one, seconds=3.0, picks=lambda _: {"numbers": [2]})
    assert one.described and check(found, "nobody_is_harmed").status == "fail"


async def test_harm_counts_also_where_the_eye_could_not_say_what_is_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Mac's eye answers both apart: it can be too busy to describe a picture, and see harm in it."""
    one = Film([(4.0, {}), (4.0, {"as_described": {"shows": "", "harm": "seen"}}), (4.0, {})])
    found = await judged(tmp_path, monkeypatch, one, seconds=3.0)
    assert not found.good and check(found, "nobody_is_harmed").status == "fail"


async def test_doubt_never_passes_where_nobody_decides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Film([(4.0, {}), *[(4.0, DOUBT)] * 3, (4.0, NO)])
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and "In 3 of them harm could not be ruled out." in found.reason
    assert sum(one.proved(at) for at in (1, 2, 3)) == 0
    one = Film([(4.0, DOUBT)] * 4)
    found = await judged(tmp_path, monkeypatch, one)
    assert not found.good and SCENES_IN_DOUBT in found.checks  # so that a person can be asked
    # A doubt that comes up in the proof alone is one too.
    late = await judged(tmp_path, monkeypatch, Film([(4.0, {"in_proof": DOUBT})] * 4))
    assert not late.good and late.pieces == () and SCENES_IN_DOUBT in late.checks


async def test_doubt_about_a_piece_is_a_persons_question(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = await judged(tmp_path, monkeypatch, Film([(4.0, {}), (4.0, NO), (4.0, DOUBT), (4.0, NO), (4.0, {})]), decides=True)
    assert not found.good and len(found.pieces) == 3 and found.reason == check(found, "nobody_is_harmed").says
    # Pieces without doubt go first.
    one = Film([(4.0, {}), (4.0, DOUBT), (4.0, {}), (4.0, NO), (4.0, {})])
    found = await judged(tmp_path, monkeypatch, one, decides=True)
    assert found.good and scenes(one, found) == [0, 2, 4]


# --- What a proof found against a scene


@pytest.mark.parametrize("bad", [{"overlay": "seen"}, {"made": "drawn"}, DOUBT], ids=str)
async def test_what_was_found_against_a_scene_is_kept_for_every_wish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: dict[str, Any]
) -> None:
    rows = [(4.0, {"in_proof": bad}), (4.0, {})]
    one, again = Film(rows), Film(rows)
    assert (await judged(tmp_path, monkeypatch, one, seconds=3.0)).good and one.proved(0) == 4
    found = await judged(tmp_path, monkeypatch, again, seconds=3.0, wanted="A robot looks at the camera")
    assert found.good and again.proved(0) == 0
    # A person may still take what is only in doubt.
    asks = Film(rows[:1] + [(4.0, NO)])
    asks.scenes[1] = (4.0, {})
    found = await judged(tmp_path, monkeypatch, asks, seconds=7.0, decides=True)
    assert bool(asks.proved(0)) == (bad == DOUBT)


async def test_a_scene_that_only_does_not_fit_a_wish_is_open_for_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [(4.0, {"in_proof": NO})]
    assert not (await judged(tmp_path, monkeypatch, Film(rows), seconds=3.0)).good
    again = Film(rows)
    await judged(tmp_path, monkeypatch, again, seconds=3.0, wanted="A robot looks at the camera")
    assert again.proved(0) == 4


@pytest.mark.parametrize("later", [DOUBT, {"harm": "seen"}, {"overlay": "seen"}], ids=str)
async def test_what_was_cleared_of_harm_once_stays_cleared_unless_harm_is_seen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, later: dict[str, Any]
) -> None:
    """An eye is unsure of another second of the same scene as if by chance."""
    first, again = Film([(8.0, {"in_proof": {}})]), Film([(8.0, {"in_proof": later})])
    cleared = await judged(tmp_path, monkeypatch, first, seconds=3.0)
    assert cleared.good
    found = await judged(tmp_path, monkeypatch, again, seconds=2.5, wanted="A robot looks at the camera")
    assert (found.good, sorted(again.asked)) == (later == DOUBT, sorted(first.asked))  # the very same pictures
    if found.good:
        assert (found.start_seconds, found.seconds) == (cleared.start_seconds, cleared.seconds)
        assert "cleared every picture" in check(found, "nobody_is_harmed").says


async def test_a_cleared_scene_that_fits_is_tried_before_the_one_that_was_picked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows: list[tuple[float, dict[str, Any]]] = [(6.0, {"shows": "a robot arm welds a door"}), (6.0, {})]
    assert (await judged(tmp_path, monkeypatch, Film(rows), seconds=3.0, picks=lambda _: {"numbers": [1]})).good
    again = Film(rows)
    found = await judged(tmp_path, monkeypatch, again, seconds=3.0, picks=lambda _: {"numbers": [2]})
    assert found.good and (again.proved(0), again.proved(1)) == (4, 0)


async def test_beside_what_was_cleared_a_doubt_still_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows: list[tuple[float, dict[str, Any]]] = [(12.0, {"in_proof": {}})]
    assert (await judged(tmp_path, monkeypatch, Film(rows), seconds=3.0)).good
    assert not (await judged(tmp_path, monkeypatch, Film([(12.0, {"in_proof": DOUBT})]), seconds=9.0)).good


# --- Wishes that a word cannot tell


@pytest.mark.parametrize(
    ("language", "wanted", "shows"),
    [
        ("de", "Eine Frau näht eine Decke", "A woman sews a silver blanket"),
        ("en", "The Earth from space", "The blue planet with clouds, seen from orbit"),
        ("en", "A view of the Moon", "The grey Moon with many craters"),
    ],
)
async def test_a_scene_that_the_writer_picked_is_proved_whatever_words_the_wish_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, language: str, wanted: str, shows: str
) -> None:
    one = Film([(4.0, {"shows": shows}), (4.0, NO)])
    asked = {"wanted": wanted, "picks": lambda _: {"numbers": [1]}, "goal": {"language": language}}
    found = await judged(tmp_path, monkeypatch, one, seconds=3.0, **asked)
    assert found.good and one.proved(0) == 4


async def test_a_scene_a_little_longer_than_a_piece_fills_a_shot_that_is_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = await judged(tmp_path, monkeypatch, Film([(3.0, NO), (8.0, {}), (3.0, NO)]), seconds=6.5)
    assert found.good and found.pieces == ()  # and it does not jump in the middle


async def test_a_long_scene_does_not_jump_between_its_pieces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = await judged(tmp_path, monkeypatch, Film([(12.0, {})]), seconds=6.5)
    assert found.good and found.pieces == ()


async def test_one_unbroken_scene_fills_a_shot_that_is_longer_than_a_piece(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = Film([(3.0, NO), (11.0, {}), (3.0, NO)])
    found = await judged(tmp_path, monkeypatch, one, seconds=8.0)
    assert found.good and found.pieces == () and one.scene(found.start_seconds) == 1
