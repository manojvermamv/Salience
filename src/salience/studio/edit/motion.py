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
_FAR, _NEAR = 16, 3  # pictures between two averages that are compared
# In clips made of still pictures, grain, flicker, weave by a pixel and coding change a square by up to 5.4 of 255 over
# 16 pictures, and by 10 where the film weaves most. Clouds that drift by 10 pixels a second change some by 7.6.
_SHIMMER = 6.5
_WEAVE_PIXELS = 3.0  # or this much of the width, as film weaves more the larger it is scanned
_WEAVE_SHARE = 1 / 400
# A short stop is one in which hardly anything moves compared with the rest of the clip. A slow clip has none.
_USUAL_SHARE = 1 / 4
# Something that goes back and forth hardly moves as it turns round, which is no stop. Neither is one low step.
_STEPS_OF_A_STOP = 4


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
    """Find where nothing moves. `width` is the clip's own, in pixels.

    A part that is too short to tell counts as one stop, as it must not pass for motion.
    """
    count = len(pictures)
    averages = count - _AVERAGED + 1
    if averages <= _NEAR:
        return Stops(count, count, 0.0)
    far = min(_FAR, averages - 1)
    calm = _Calm(pictures, max(_WEAVE_PIXELS, width * _WEAVE_SHARE) * _BEFORE_WIDTH / width)
    still = [False] * count
    longest = 0
    most = 0.0

    begins = None
    steps = []
    for at in range(averages - _NEAR):
        steps.append(calm.change(at, _NEAR, 0.0))
        if at + far < averages:
            change = calm.change(at, far, _SHIMMER)
            # On the way there as well, for something that swings and is back at the same place.
            for part in (2, 4):
                if change <= _SHIMMER:
                    change = max(change, calm.change(at, max(1, far // part), _SHIMMER))
            if change <= _SHIMMER:
                begins = at if begins is None else begins
                end = at + far + _AVERAGED
                still[at:end] = [True] * (end - at)
                longest = max(longest, end - begins)
                most = max(most, change)
            else:
                begins = None
        calm.forget(at)

    low = min(_SHIMMER, sorted(steps)[len(steps) * 3 // 4] * _USUAL_SHARE)
    for at in range(len(steps) - _STEPS_OF_A_STOP + 1):
        change = max(steps[at : at + _STEPS_OF_A_STOP])
        if change <= low:
            end = at + _STEPS_OF_A_STOP - 1 + _NEAR + _AVERAGED
            still[at:end] = [True] * (end - at)
            longest = max(longest, end - at)
            most = max(most, change)
    return Stops(longest, sum(still), most)


class _Calm:
    """Averages of several pictures in a row, and how much really changes from one to another."""

    def __init__(self, pictures: Sequence[bytes], weave: float) -> None:
        self._pictures = pictures
        self._weave = weave
        self._averages: dict[int, list[float]] = {}
        self._shifts: dict[int, list[list[float]]] = {}

    def forget(self, at: int) -> None:
        """Let go of what only `at` needed. All of a long clip would fill the memory."""
        self._averages.pop(at, None)
        self._shifts.pop(at, None)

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

    def _average(self, at: int) -> list[float]:
        if at not in self._averages:
            self._averages[at] = self._averaged(at, 0)
        return self._averages[at]

    def _averaged(self, at: int, shift: int) -> list[float]:
        part = slice(shift * _SIZE, (shift + 1) * _SIZE)
        rows = zip(*(picture[part] for picture in self._pictures[at : at + _AVERAGED]), strict=True)
        return [total / _AVERAGED for total in map(sum, rows)]

    def _weave_of(self, at: int) -> list[list[float]]:
        """What a shift by one pixel changes, sideways and up or down, and how that bends when the shift grows."""
        if at not in self._shifts:
            here = self._average(at)
            left, right, up, down = (self._averaged(at, shift) for shift in range(1, len(_SHIFTS)))
            self._shifts[at] = [
                [(b - a) / 2 for a, b in zip(left, right, strict=True)],
                [(b - a) / 2 for a, b in zip(up, down, strict=True)],
                [a + b - 2 * c for a, b, c in zip(left, right, here, strict=True)],
                [a + b - 2 * c for a, b, c in zip(up, down, here, strict=True)],
            ]
        return self._shifts[at]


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
