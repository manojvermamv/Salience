from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import cache
from itertools import combinations
from math import comb

import pytest

from salience.posting.learning import Choice, Opening, Pace, Tried, choose, learned, rank_test
from salience.posting.results import standing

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


OPENINGS: tuple[Opening, ...] = ("question", "fact", "scene")
PACES: tuple[Pace, ...] = ("calm", "steady", "brisk")
TOO_YOUNG = 3  # with a post a day, the last three are younger than 72 hours
# In made-up goals the middle two thirds of posts get between 0.45 and 2.2 times the usual number, by chance alone.
SPREAD = 0.8
# How long a goal lasts in which nothing is ever told apart: the first 3 posts have no standing, then come 80 results
# of each opening and 80 of each pace, and both times 3 videos are made while the last results are waited for.
OPENING_VIDEOS = 3 + 240 + TOO_YOUNG
ALL_VIDEOS = OPENING_VIDEOS + 240 + TOO_YOUNG


def video(number: int, opening: Opening, pace: Pace = "steady", result: float | None = None) -> Tried:
    return Tried(number, opening, pace, result, datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=number))


def carry_on(history: Sequence[Tried], result: Callable[[Choice], float | None], posts: int) -> list[Tried]:
    """The history after more videos, each made as `choose` says and with the result known at once."""
    longer = list(history)
    for number in range(len(longer) + 1, len(longer) + posts + 1):
        choice = choose(longer, number=number)
        longer.append(video(number, choice.opening, choice.pace, result(choice)))
    return longer


def rounds_of_openings(each: int, result: Callable[[Opening, int], float | None]) -> list[Tried]:
    """`each` videos of every opening at a steady pace, with a result from the opening and its turn."""
    turns = [(opening, turn) for turn in range(each) for opening in OPENINGS]
    return [video(number, opening, result=result(opening, turn)) for number, (opening, turn) in enumerate(turns, 1)]


def question_wins(opening: Opening, turn: int) -> float:
    return 2 + turn / 100 if opening == "question" else 1 + turn / 100 + 0.001 * (opening == "fact")


def no_difference(opening: Opening, turn: int) -> float:
    return 1 + turn / 100


def says_better(history: Sequence[Tried]) -> bool:
    return any("better" in lesson.says for lesson in learned(history))


def test_openings_are_tried_in_shuffled_rounds_at_a_steady_pace() -> None:
    history = carry_on([], lambda choice: None, 600)
    assert {tried.pace for tried in history} == {"steady"}
    rounds = [tuple(tried.opening for tried in history[start : start + 3]) for start in range(0, 600, 3)]
    assert all(set(one) == set(OPENINGS) for one in rounds)
    # Each of the 6 orders would come 33 times; far off that would mean that the order is not left to chance.
    orders = Counter(rounds)
    assert len(orders) == 6 and all(18 <= times <= 50 for times in orders.values())


def test_the_same_history_gives_the_same_choice() -> None:
    history = rounds_of_openings(12, question_wins)
    choice = choose(history, number=37)
    assert choose(list(reversed(history)), number=37) == choice
    # Asked again after the choice was written down, or while later videos are already on their way.
    later = [*history, video(37, choice.opening, choice.pace), video(38, "fact")]
    assert choose(later, number=37) == choice


def test_a_post_too_young_for_a_result_counts_as_tried() -> None:
    assert choose([video(1, "scene"), video(2, "question")], number=3).opening == "fact"


def test_nothing_is_compared_before_every_opening_has_ten_results() -> None:
    history = rounds_of_openings(10, question_wins)
    history[-1] = replace(history[-1], standing=None)
    choice = choose(history, number=31)
    assert choice.pace == "steady"
    assert "Not enough results yet" in choice.why and "better" not in choice.why
    assert not says_better(history)
    assert says_better(rounds_of_openings(10, question_wins))


def test_a_difference_that_shows_between_two_comparisons_waits_for_the_next() -> None:
    def late(opening: Opening, turn: int) -> float:
        return no_difference(opening, turn) if turn < 3 else question_wins(opening, turn)

    assert rank_test([late("question", turn) for turn in range(19)], [late("fact", t) for t in range(19)])[1] < 0.0001
    assert not says_better(rounds_of_openings(10, late))
    assert not says_better(rounds_of_openings(19, late))
    assert says_better(rounds_of_openings(20, late))


def test_what_was_found_is_not_taken_back_by_later_results() -> None:
    def early(opening: Opening, turn: int) -> float:
        return question_wins(opening, turn) if turn < 10 else 4 - question_wins(opening, turn)

    assert [lesson.winner for lesson in learned(rounds_of_openings(30, early))] == ["question", None]


def test_a_clear_opening_is_kept_while_the_pace_varies() -> None:
    history = carry_on(rounds_of_openings(10, question_wins), lambda choice: 1.0, 100)[30:]
    kept = [tried for tried in history if tried.number % 5]
    assert {tried.opening for tried in kept} == {"question"}
    assert kept[0].pace != "steady"
    for start in range(0, 78, 3):
        assert {tried.pace for tried in kept[start : start + 3]} == set(PACES)


def test_after_a_clear_opening_one_video_in_five_tries_another_the_least_tried_first() -> None:
    history = rounds_of_openings(10, question_wins)
    history += [video(31, "fact"), video(32, "fact"), video(33, "question"), video(34, "question")]
    others = [tried for tried in carry_on(history, lambda choice: 1.0, 26) if tried.number % 5 == 0][6:]
    assert [tried.opening for tried in others[:2]] == ["scene", "scene"]
    assert set(others[2:4]) and {tried.opening for tried in others[2:4]} == {"fact", "scene"}
    assert {tried.pace for tried in others} == {"steady"}


def test_without_a_clear_opening_the_pace_varies_after_80_results_of_each() -> None:
    def scene_a_little_ahead(opening: Opening, turn: int) -> float:
        return 1 + turn / 100 + 0.001 * (opening == "scene")

    assert choose(rounds_of_openings(79, scene_a_little_ahead), number=238).pace == "steady"
    history = carry_on(rounds_of_openings(80, scene_a_little_ahead), lambda choice: 1.0, 30)
    assert {tried.opening for tried in history[240:]} == {"scene"}
    assert Counter(tried.pace for tried in history[240:]) == {"calm": 10, "steady": 10, "brisk": 10}
    why = choose(history[:240], number=241).why
    assert "better" not in why and "may be chance" in why


def test_only_videos_that_differ_in_pace_alone_are_compared_by_pace() -> None:
    openings = rounds_of_openings(10, question_wins)
    # Many good steady videos from before the pace was varied, and calm ones with another opening.
    before = [video(number, "question", result=9.0) for number in range(31, 41)]
    paces = [video(41 + turn, "question", PACES[(turn * 2) % 3], 1.0 + turn / 100) for turn in range(27)]
    other = [video(68 + turn, "fact", "calm", 9.0) for turn in range(10)]
    lesson = learned([*openings, *before, *paces, *other])[1]
    assert lesson.winner is None
    assert "calm has 9, steady 9 and brisk 9" in lesson.says


def test_only_steady_videos_are_compared_by_opening() -> None:
    history = rounds_of_openings(9, question_wins)
    history += [video(28 + turn, opening, "brisk", 1.0) for turn, opening in enumerate(OPENINGS)]
    assert "a question has 9, a fact 9 and the scene 9" in learned(history)[0].says


def test_a_clear_pace_is_kept_and_one_video_in_five_still_tries_something_else() -> None:
    def result(choice: Choice) -> float:
        return {"calm": 1.0, "steady": 1.1, "brisk": 3.0}[choice.pace]

    history = carry_on(rounds_of_openings(10, question_wins), result, 170)
    assert [lesson.winner for lesson in learned(history)] == ["question", "brisk"]
    late = history[-100:]
    assert {(tried.opening, tried.pace) for tried in late if tried.number % 5} == {("question", "brisk")}
    others = Counter((tried.opening, tried.pace) for tried in late if tried.number % 5 == 0)
    assert set(others) == {("fact", "brisk"), ("scene", "brisk"), ("question", "calm"), ("question", "steady")}


def test_without_a_clear_pace_rounds_go_on() -> None:
    history = carry_on(rounds_of_openings(10, question_wins), lambda choice: 1.0, 330)
    late = [tried for tried in history[-60:] if tried.number % 5]
    assert Counter(tried.pace for tried in late) == {"calm": 16, "steady": 16, "brisk": 16}
    assert "none stands out" in learned(history)[1].says


def test_a_choice_says_why_in_plain_sentences() -> None:
    first = choose([], number=1)
    assert first.why.startswith("This video ") and "Not enough results yet" in first.why
    fourth = choose([video(1, "scene"), video(2, "question"), video(3, "scene")], number=4)
    assert "This video opens with a fact, because that has been tried least (0 of 3 videos)." in fourth.why
    kept = choose(rounds_of_openings(10, question_wins), number=31)
    assert "opens with a question, which did better than the other openings after 10 results of each" in kept.why
    another = choose(rounds_of_openings(10, question_wins), number=35)
    assert "one video in 5 still tries something else" in another.why


def test_with_few_results_the_lesson_is_that_nothing_is_known_yet() -> None:
    opening, pace = learned([])
    assert (opening.kind, opening.winner, pace.kind, pace.winner) == ("opening", None, "pace", None)
    history = [video(1, "question", result=1.0), video(2, "fact", result=9.0), video(3, "scene")]
    assert learned(history)[0].says == (
        "Not enough results yet to say which opening works: a question has 1, a fact 1 and the scene 0, "
        "and each needs 10."
    )
    assert "one thing" in pace.says


def test_a_lesson_gives_the_numbers_behind_it() -> None:
    assert learned(rounds_of_openings(10, question_wins))[0].says == (
        "A question did better than a fact and the scene after 10 results of each opening: its middle result was 2.0 "
        "times the goal's usual, against 1.0 and 1.0. The real difference may be smaller."
    )


def test_a_lesson_tells_one_pair_apart_without_calling_a_winner() -> None:
    def fact_is_poor(opening: Opening, turn: int) -> float:
        return turn / 100 if opening == "fact" else 1 + turn / 100

    lesson = learned(rounds_of_openings(10, fact_is_poor))[0]
    assert lesson.winner is None
    assert lesson.says == (
        "A question did better than a fact (10 results of each opening). The scene did better than a fact (10 results "
        "of each opening). The rest is not clear yet, and they are compared again at 20 results of each."
    )


def with_results(choices: Sequence[tuple[Opening, Pace]], numbers: Sequence[float]) -> list[Tried]:
    """The history on the day after the last of these videos: the newest posts are too young for a result."""
    known = len(numbers) - TOO_YOUNG
    return [
        video(at + 1, opening, pace, standing(numbers[at], numbers[:at]) if at < known else None)
        for at, (opening, pace) in enumerate(choices)
    ]


def goal_day_by_day(number_for: Callable[[Opening, Pace], float], videos: int) -> list[Tried]:
    """A goal's whole life, where each video is chosen from what was known on its day."""
    history: list[Tried] = []
    numbers: list[float] = []
    for number in range(1, videos + 1):
        choice = choose(history, number=number)
        numbers.append(number_for(choice.opening, choice.pace))
        history.append(video(number, choice.opening, choice.pace))
        if (at := number - 1 - TOO_YOUNG) >= 0:
            history[at] = replace(history[at], standing=standing(numbers[at], numbers[:at]))
    return history


@cache
def usual_choices() -> tuple[tuple[Opening, Pace], ...]:
    """The choices of a goal in which every post gets the same number, so that nothing is ever told apart."""
    return tuple((tried.opening, tried.pace) for tried in goal_day_by_day(lambda opening, pace: 100, ALL_VIDEOS))


def made_up_goal(number_for: Callable[[Opening, Pace], float]) -> list[Tried]:
    """The same as day by day, but quick: until something is told apart, choices follow only from how many there were.

    The one thing that depends on the results is which opening is kept while the pace varies. Once something was told
    apart the real choices would go on differently, but by then it has been said.
    """
    choices = list(usual_choices()[:OPENING_VIDEOS])
    numbers = [number_for(*choice) for choice in choices]
    kept = choose(with_results(choices, numbers), number=OPENING_VIDEOS + 1).opening
    choices += [(kept, pace) for _, pace in usual_choices()[OPENING_VIDEOS:]]
    numbers += [number_for(*choice) for choice in choices[OPENING_VIDEOS:]]
    return with_results(choices, numbers)


def by_chance(seed: int, doubled: Opening | Pace | None = None) -> Callable[[Opening, Pace], float]:
    """Numbers that differ by chance alone, but for one choice that doubles them."""
    rng = random.Random(seed)
    return lambda opening, pace: rng.lognormvariate(5, SPREAD) * (2 if doubled in (opening, pace) else 1)


def test_the_quick_made_up_goals_are_the_same_as_going_day_by_day() -> None:
    nothing_found = 0
    for seed in range(2):
        quick, slow = made_up_goal(by_chance(seed)), goal_day_by_day(by_chance(seed), ALL_VIDEOS)
        assert says_better(quick) == says_better(slow)
        if not says_better(slow):
            nothing_found += 1
            assert quick == slow
    assert nothing_found
    quick, slow = (
        made_up_goal(by_chance(1, "fact")),
        goal_day_by_day(by_chance(1, "fact"), OPENING_VIDEOS),
    )
    assert learned(quick)[0] == learned(slow)[0]
    assert learned(slow)[0].winner == "fact"


def test_chance_is_called_a_difference_in_at_most_one_goal_in_twenty() -> None:
    goals = [learned(made_up_goal(by_chance(seed))) for seed in range(1000)]
    # Every one of them went all the way, so none is quiet only because it had too few results.
    assert all(opening.winner or "80 results of each" in opening.says for opening, _ in goals)
    assert all(pace.winner or "80 results of each" in pace.says for _, pace in goals)
    assert sum(any("better" in lesson.says for lesson in goal) for goal in goals) <= 50


@pytest.mark.parametrize("doubled", ["scene", "calm"])
def test_a_choice_that_doubles_the_result_is_found_in_at_least_eight_goals_in_ten(doubled: Opening | Pace) -> None:
    winners = Counter(
        lesson.winner
        for seed in range(200)
        for lesson in learned(made_up_goal(by_chance(seed, doubled)))
        if lesson.kind == ("opening" if doubled in OPENINGS else "pace")
    )
    assert winners[doubled] >= 160, winners
    assert winners[doubled] + winners[None] >= 198, winners
