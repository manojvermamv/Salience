"""The parts of telling motion from grain that need no FFmpeg. Real clips are in test_studio_edit_measure.py."""

from __future__ import annotations

import random
import tracemalloc
from math import pi, sin

import pytest

from salience.studio.edit.motion import PICTURE_BYTES, SIDE, stops


def grainy(count: int, *, grain: int = 2) -> list[bytes]:
    """The same picture again and again, each time with other grain."""
    chance = random.Random(3)
    still = [chance.randrange(30, 220) for _ in range(PICTURE_BYTES)]
    return [bytes(level + chance.randint(-grain, grain) for level in still) for _ in range(count)]


def lamp(pictures: list[bytes], first: int, last: int) -> list[bytes]:
    """Something bright that goes on between two pictures, in one square of each of the five views."""
    lit = []
    for at, picture in enumerate(pictures):
        changed = bytearray(picture)
        if first <= at < last:
            for square in range(1000, PICTURE_BYTES, PICTURE_BYTES // 5):
                changed[square] = 255
        lit.append(bytes(changed))
    return lit


def test_a_part_too_short_to_judge_is_not_called_motion() -> None:
    for count in (1, 5, 8, 15, 21):
        found = stops(grainy(count), 640)

        assert (found.longest, found.total) == (count, count)


def test_motion_in_a_short_part_is_seen() -> None:
    assert stops(lamp(grainy(15), 5, 15), 640).total < 15


def test_something_that_swings_back_to_the_same_place_moves() -> None:
    pictures = grainy(64)
    for begins in range(8, 64, 16):
        pictures = lamp(pictures, begins, begins + 8)

    assert stops(pictures, 640).longest < 22


def swinging(count: int, reach: float, every: float, stop: tuple[int, int] = (0, 0)) -> list[bytes]:
    """A bright thing that goes `reach` squares to each side and back, once in so many pictures. In `stop` it rests."""
    pictures = []
    for at in range(count):
        when = stop[0] if stop[0] <= at < stop[1] else at
        left = SIDE / 2 - 6 + reach * sin(2 * pi * when / every)
        row = [60 + round(150 * max(0.0, min(1.0, x + 1 - left, left + 12 - x))) for x in range(SIDE)]
        view = b"".join(bytes(row) if 20 <= y < 40 else bytes([60] * SIDE) for y in range(SIDE))
        pictures.append(view * (PICTURE_BYTES // len(view)))
    return pictures


@pytest.mark.parametrize(
    ("reach", "every"),
    [(1.0, 24), (8.0, 30), (2.5, 48), (15.0, 72)],
    ids=["a head that nods", "a hammer", "push-ups", "a swing"],
)
def test_someone_who_goes_back_and_forth_moves(reach: float, every: float) -> None:
    pictures = swinging(120, reach, every)

    assert stops(pictures, 1280).total <= 0.15 * len(pictures)


def test_a_rest_between_two_swings_is_still_found() -> None:
    assert stops(swinging(120, 8.0, 30, stop=(40, 70)), 1280).longest >= 24


def test_a_still_picture_is_still_from_its_first_picture_to_its_last() -> None:
    found = stops(grainy(60), 640)

    assert (found.longest, found.total) == (60, 60)
    assert 0 < found.change < 4


def test_a_long_part_takes_no_more_memory_than_a_short_one() -> None:
    pictures = grainy(90)
    tracemalloc.start()
    try:
        stops(pictures, 640)
        most = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert most < 30_000_000
