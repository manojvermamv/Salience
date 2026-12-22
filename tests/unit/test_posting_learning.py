from __future__ import annotations

import random
from collections.abc import Sequence
from itertools import combinations
from math import comb

import pytest

from salience.posting.learning import rank_test

# Critical values of U for a two-sided test, first group of each size against second groups of 5, 8, 10, 15 and 20:
# the largest U of the lower group that is still significant. Published at statscalculator.org/mann-whitney-u-table.
TABLE = {
    0.05: {
        5: (2, 6, 8, 14, 20),
        8: (6, 13, 17, 29, 41),
        10: (8, 17, 23, 39, 55),
        15: (14, 29, 39, 64, 90),
        20: (20, 41, 55, 90, 127),
    },
    0.01: {
        5: (0, 2, 4, 8, 13),
        8: (2, 7, 11, 20, 30),
        10: (4, 11, 16, 29, 42),
        15: (8, 20, 29, 51, 73),
        20: (13, 30, 42, 73, 105),
    },
}
# Birth weights in kilograms, with ties. Published at psiaims.github.io/CAMIS/R/nonpara_wilcoxon_ranksum.html, with
# 45.5 for U and 0.008181 as the exact chance.
SMOKED = (3.18, 2.74, 2.9, 3.27, 3.65, 3.42, 3.23, 2.86, 3.6, 3.65, 3.69, 3.53, 2.38, 2.34)
DID_NOT = (3.99, 3.89, 3.6, 3.73, 3.31, 3.7, 4.08, 3.61, 3.83, 3.41, 4.13, 3.36, 3.54, 3.51, 2.71)


def two_groups(below: int, first: int, second: int) -> tuple[list[float], list[float]]:
    """Two groups without ties, where one of the first is above one of the second in exactly `below` pairs."""
    beats = [min(second, max(0, below - second * place)) for place in range(first)]
    return [each + place / 1000 + 0.5 for place, each in enumerate(reversed(beats))], [*range(1, second + 1)]


def chance_by_counting(ones: Sequence[float], others: Sequence[float]) -> float:
    """The same chance the slow way: every way to deal the values into two groups of these sizes."""
    values = [*ones, *others]
    ranks = [sum(v < value for v in values) + (sum(v == value for v in values) + 1) / 2 for value in values]
    middle = len(ones) * (len(values) + 1) / 2
    off = abs(sum(ranks[: len(ones)]) - middle)
    dealt = [abs(sum(hand) - middle) >= off for hand in combinations(ranks, len(ones))]
    return sum(dealt) / len(dealt)


@pytest.mark.parametrize("limit", TABLE)
def test_the_rank_test_agrees_with_published_tables(limit: float) -> None:
    for first, row in TABLE[limit].items():
        for second, critical in zip(TABLE[limit], row, strict=True):
            for below, significant in ((critical, True), (critical + 1, False)):
                ahead, chance = rank_test(*two_groups(below, first, second))
                assert ahead * first * second == pytest.approx(below)
                assert (chance <= limit) is significant, (first, second, below, chance)


def test_the_rank_test_agrees_with_a_published_example_with_ties() -> None:
    ahead, chance = rank_test(SMOKED, DID_NOT)
    assert ahead * len(SMOKED) * len(DID_NOT) == pytest.approx(45.5)
    assert chance == pytest.approx(0.008181, abs=5e-7)


def test_the_rank_test_agrees_with_counting_every_deal() -> None:
    rng = random.Random(1)
    for _ in range(60):
        first, second = rng.randint(1, 6), rng.randint(1, 6)
        ones = [float(rng.randint(0, 4)) for _ in range(first)]
        others = [float(rng.randint(0, 5)) for _ in range(second)]
        assert rank_test(ones, others)[1] == pytest.approx(chance_by_counting(ones, others))


def test_the_rank_test_uses_the_normal_curve_for_larger_groups() -> None:
    # By hand: U is 580 of 1600 with a middle of 800 and a spread of sqrt(40 * 40 * 81 / 12) = 103.92, so with half
    # a step off, z is 219.5 / 103.92 = 2.112, which both ends of the curve pass with a chance of 0.0347.
    ahead, chance = rank_test(*two_groups(580, 40, 40))
    assert ahead == pytest.approx(580 / 1600)
    assert chance == pytest.approx(0.0347, abs=5e-5)


def test_the_rank_test_corrects_the_normal_curve_for_ties() -> None:
    # By hand: 85 values are 0 and 75 are 1. U is 3000 with a middle of 3200, and a spread of
    # sqrt(80 * 80 / 12 * (161 - (85**3 - 85 + 75**3 - 75) / (160 * 159))) = 253.28, so z is 199.5 / 253.28 = 0.788.
    # Without the correction for ties the spread would be 293.03 and the chance 0.496.
    ones, others = [0.0] * 45 + [1.0] * 35, [0.0] * 40 + [1.0] * 40
    assert rank_test(ones, others)[1] == pytest.approx(0.4309, abs=5e-5)


def test_values_that_are_all_the_same_say_nothing() -> None:
    for each in (10, 80):
        assert rank_test([1.0] * each, [1.0] * each) == (0.5, 1.0)


def test_the_rank_test_does_not_care_which_group_comes_first() -> None:
    for ones, others in ((SMOKED, DID_NOT), two_groups(580, 40, 40)):
        there, back = rank_test(ones, others), rank_test(others, ones)
        assert there[0] == pytest.approx(1 - back[0])
        assert there[1] == pytest.approx(back[1])


def test_the_smallest_groups_that_are_compared_can_be_told_apart() -> None:
    assert rank_test(range(10, 20), range(10))[1] == pytest.approx(2 / comb(20, 10))


def test_an_empty_group_cannot_be_compared() -> None:
    with pytest.raises(ValueError, match="two groups"):
        rank_test([], [1.0])
