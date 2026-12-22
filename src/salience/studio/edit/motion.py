"""Tells a clip in which nothing moves from one in which something does, also in old film.

Old film is never still by itself: it has grain, its light flickers, and the whole picture weaves by a pixel or so.
Sold as motion, that would let a photograph pass for a shot. So three things are taken out before two moments are
compared: grain, by averaging several pictures in a row; flicker, as a change that all of the picture shares; and
weave, as a small shift of the whole picture. What is left is something that moves, or a camera that does. Which of
the two it is cannot be told here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import sumprod
from operator import sub

SIDE = 64  # finer finds smaller things that move, but also more of the grain
_SIZE = SIDE * SIDE
# Five small pictures of each picture, one under the other: as it is, and shifted left, right, up and down by a little.
# They show what a shift does to each square, which cannot be known from the squares alone.
_SHIFTS = ((1, 1), (0, 1), (2, 1), (1, 0), (1, 2))
PICTURE_BYTES = len(_SHIFTS) * _SIZE
_BEFORE_WIDTH = 480

_AVERAGED = 6  # pictures
_FAR, _HALF_WAY, _NEAR = 16, 8, 3  # pictures between two averages that are compared
# In clips made of still pictures, grain, flicker, weave by a pixel and coding change a square by up to 5.4 of 255 over
# 16 pictures, and by 10 where the film weaves most. Clouds that drift by 10 pixels a second change some by 7.6.
_SHIMMER = 6.5
_WEAVE_PIXELS = 3.0  # or this much of the width, as film weaves more the larger it is scanned
_WEAVE_SHARE = 1 / 400
# A short stop is one in which hardly anything moves compared with the rest of the clip. A slow clip has none.
_USUAL_SHARE = 1 / 4


@dataclass(frozen=True)
class Stops:
    """How many pictures the longest stop lasts, and all together, and the most that a square changes in them."""

    longest: int
    total: int
    change: float


def small_shifted() -> str:
    """The filters that give each picture in the shape that `stops` takes."""
    names = [f"s{at}" for at in range(len(_SHIFTS))]
    split = f"scale={_BEFORE_WIDTH}:-2:flags=bilinear,format=gray,split={len(names)}" + "".join(f"[{n}]" for n in names)
    crops = [
        f"[{name}]crop=iw-2:ih-2:{x}:{y}:exact=1,scale={SIDE}:{SIDE}:flags=bilinear[{name}s]"
        for name, (x, y) in zip(names, _SHIFTS, strict=True)
    ]
    return ";".join([split, *crops, "".join(f"[{name}s]" for name in names) + f"vstack={len(names)}"])


def as_it_is(picture: bytes) -> bytes:
    """The first of the five: the picture itself, in 64 by 64 greys."""
    return picture[:_SIZE]


def stops(pictures: Sequence[bytes], width: int) -> Stops:
    """Find where nothing moves. `width` is the clip's own, in pixels."""
    count = len(pictures)
    calm = _Calm(pictures, max(_WEAVE_PIXELS, width * _WEAVE_SHARE) * _BEFORE_WIDTH / width)
    still = [False] * count
    longest = 0
    change = 0.0

    begins = None
    for at in range(count - _FAR - _AVERAGED + 1):
        # Half way as well, for something that swings and is back at the same place.
        left = calm.change(at, _FAR, _SHIMMER)
        if left <= _SHIMMER:
            left = max(left, calm.change(at, _HALF_WAY, _SHIMMER))
        if left > _SHIMMER:
            begins = None
            continue
        begins = at if begins is None else begins
        end = at + _FAR + _AVERAGED
        still[at:end] = [True] * (end - at)
        longest = max(longest, end - begins)
        change = max(change, left)

    steps = [calm.change(at, _NEAR, 0.0) for at in range(count - _NEAR - _AVERAGED + 1)]
    usual = sorted(steps)[len(steps) * 3 // 4] if steps else 0.0
    for at, left in enumerate(steps):
        if left <= min(_SHIMMER, usual * _USUAL_SHARE):
            end = at + _NEAR + _AVERAGED
            still[at:end] = [True] * (end - at)
            longest = max(longest, end - at)
            change = max(change, left)
    return Stops(longest, sum(still), change)


class _Calm:
    """Averages of several pictures in a row, and how much really changes from one to another."""

    def __init__(self, pictures: Sequence[bytes], weave: float) -> None:
        self._pictures = pictures
        self._weave = weave
        self._averages: dict[tuple[int, int], list[float]] = {}

    def change(self, at: int, later: int, enough: float) -> float:
        """The most that one square changes, of 255. Weave is taken out only when the change is above `enough`."""
        one, other = self._average(at), self._average(at + later)
        change = list(map(sub, other, one))
        flicker = [[1.0] * _SIZE, one]  # more light on all, and more on what is light already
        left = _without(change, flicker)[0]
        most = max(map(abs, left))
        if most <= enough:
            return most
        weave = self._weave_of(at)
        where = max(range(_SIZE), key=lambda square: abs(left[square]))
        sideways, upright, bent, bent_upright = (abs(part[where]) for part in weave)
        limit = self._weave
        if limit * (sideways + upright) + limit * limit * (bent + bent_upright) + enough < most:
            return most  # no shift this small could do that
        left, parts = _without(change, [*flicker, *weave])
        if max(abs(parts[2]), abs(parts[3])) > limit:
            return most
        return max(map(abs, left))

    def _average(self, at: int, shift: int = 0) -> list[float]:
        found = self._averages.get((at, shift))
        if found is None:
            part = slice(shift * _SIZE, (shift + 1) * _SIZE)
            rows = zip(*(picture[part] for picture in self._pictures[at : at + _AVERAGED]), strict=True)
            found = self._averages[at, shift] = [total / _AVERAGED for total in map(sum, rows)]
        return found

    def _weave_of(self, at: int) -> list[list[float]]:
        """What a shift by one pixel changes, sideways and up or down, and how that bends when the shift grows."""
        here, left, right, up, down = (self._average(at, shift) for shift in range(len(_SHIFTS)))
        return [
            [(b - a) / 2 for a, b in zip(left, right, strict=True)],
            [(b - a) / 2 for a, b in zip(up, down, strict=True)],
            [a + b - 2 * c for a, b, c in zip(left, right, here, strict=True)],
            [a + b - 2 * c for a, b, c in zip(up, down, here, strict=True)],
        ]


def _without(change: Sequence[float], causes: Sequence[Sequence[float]]) -> tuple[list[float], list[float]]:
    """Take out of a change as much as the causes can explain together. Gives what is left, and each cause's part."""
    count = len(causes)
    table = [[*(sumprod(one, other) for other in causes), sumprod(one, change)] for one in causes]
    for row in range(count):
        table[row][row] += 1e-6 * (table[row][row] + 1)  # a cause that does nothing in this picture is no trouble
        table[row] = [value / table[row][row] for value in table[row]]
        for other in range(count):
            if other != row:
                share = table[other][row]
                table[other] = [value - share * taken for value, taken in zip(table[other], table[row], strict=True)]
    parts = [row[-1] for row in table]
    left = list(change)
    for part, cause in zip(parts, causes, strict=True):
        left = [value - part * by for value, by in zip(left, cause, strict=True)]
    return left, parts
