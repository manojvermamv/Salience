"""What to try in a goal's next video, and what its results have shown so far, without being fooled by chance."""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from itertools import groupby
from math import comb, erfc, sqrt
from typing import NamedTuple

_COUNTED_UP_TO = 20


class Ranked(NamedTuple):
    ahead: float  # how often one of the first group is above one of the second; a tie is half
    chance: float  # how likely a gap at least this wide is, either way, when there is no difference


def rank_test(ones: Sequence[float], others: Sequence[float]) -> Ranked:
    """The Mann-Whitney test. It looks only at the order of the values, so one huge result cannot decide it.

    Equal values share their rank. The chance is counted exactly for groups of up to 20 and taken from the normal
    curve for larger ones.
    """
    if not ones or not others:
        raise ValueError("a comparison needs two groups with at least one value each")
    # Ranks are doubled, so that a shared rank stays a whole number.
    doubled: list[int] = []
    rank_of: dict[float, int] = {}
    ties = 0
    for value, same in groupby(sorted([*ones, *others])):
        many = len(list(same))
        rank_of[value] = 2 * len(doubled) + many + 1
        doubled += [rank_of[value]] * many
        ties += many**3 - many
    total = sum(rank_of[value] for value in ones)
    size, pairs = len(doubled), len(ones) * len(others)
    ahead = (total - len(ones) * (len(ones) + 1)) / (2 * pairs)
    middle = len(ones) * (size + 1)
    off = abs(total - middle)
    if max(len(ones), len(others)) <= _COUNTED_UP_TO:
        ways = _ways(tuple(doubled), len(ones))
        as_far = sum(many for reached, many in enumerate(ways) if abs(reached - middle) >= off)
        return Ranked(ahead, as_far / sum(ways))
    spread = 2 * sqrt(pairs / 12 * (size + 1 - ties / (size * (size - 1))))
    # Half a rank is taken off, because sums of ranks go in steps and the curve does not.
    return Ranked(ahead, erfc((off - 1) / spread / sqrt(2)) if off > 1 else 1.0)


@lru_cache(maxsize=32)
def _ways(ranks: tuple[int, ...], chosen: int) -> tuple[int, ...]:
    """In how many ways `chosen` of the ranks add up to 0, to 1, to 2, and so on."""
    # The counts for all sums sit side by side in one large number, a fixed number of bytes each. Moving that number
    # up by a rank adds the rank to every sum at once, which is far quicker than going through the sums.
    width = comb(len(ranks), chosen).bit_length() // 8 + 1
    ways = [1] + [0] * chosen  # by how many ranks were chosen so far
    for rank in ranks:
        for many in range(chosen, 0, -1):
            ways[many] += ways[many - 1] << (8 * width * rank)
    packed = ways[chosen].to_bytes(width * (sum(ranks) + 1), "little")
    return tuple(int.from_bytes(packed[at : at + width], "little") for at in range(0, len(packed), width))
