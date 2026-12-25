from __future__ import annotations

import random
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import cache
from itertools import combinations
from math import comb
from statistics import median
from typing import Any

import pytest

from salience.posting import learning
from salience.posting.learning import (
    Choice, Lesson, Opening, Pace, Ranked, Tried, Turn, choose, learned, lesson_of, next_turn, rank_test,
)  # fmt: skip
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


def on_day(day: float) -> datetime:
    return datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=day)


def video(
    number: int,
    opening: Opening,
    pace: Pace = "steady",
    result: float | None = None,
    known_on: float | None = None,
) -> Tried:
    """One video a day. Its result is known three days later unless `known_on` says another day."""
    known = None if result is None else on_day(number + TOO_YOUNG if known_on is None else known_on)
    return Tried(number, opening, pace, result, on_day(number), known)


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
    history[-1] = replace(history[-1], standing=None, standing_at=None)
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


def test_a_result_that_comes_late_does_not_take_back_a_winner() -> None:
    def close(opening: Opening, turn: int) -> float:
        # Put in the place of the eleventh result, the first two would undo what the ten before it showed.
        return question_wins(opening, turn) if opening != "question" or turn > 1 else 0.1

    history = [*rounds_of_openings(10, close), video(31, "question", result=2.5), video(32, "fact"), video(33, "scene")]
    waiting = [video(1, "question"), *history[1:]]
    late = [video(1, "question", result=0.1, known_on=40), *history[1:]]
    assert learned(waiting)[0].winner == "question"
    assert learned(late) == learned(waiting)
    assert choose(late, number=34) == choose(waiting, number=34)


def told(lessons: Sequence[Lesson]) -> set[tuple[str, str]]:
    """What did better than what, with the number of results that showed it, as the lessons say it."""
    pairs = set()
    for lesson in lessons:
        for better, others in re.findall(r"([A-Z][a-z ]+) did better than ([^.]+)\.", lesson.says):
            pairs |= {(better, other) for other in others.split(" and ")}
    return pairs


def test_what_was_said_stays_said_in_whatever_order_results_arrive() -> None:
    said_something = gone_on = 0
    for seed in range(20):
        rng = random.Random(seed)
        history: list[Tried] = []
        arriving: dict[int, list[Tried]] = {}  # by the day they are known: half of them up to 30 days late
        lessons = learned([])
        for day in range(1, 201):
            choice = choose(history, number=day)
            # Differences that are not easy to see, so that much hangs on which results are the first.
            better = (2 if choice.opening == "question" else 1) * (2 if choice.pace == "brisk" else 1)
            known_on = day + TOO_YOUNG + (rng.randint(1, 30) if rng.random() < 0.5 else 0)
            result = rng.lognormvariate(0, SPREAD) * better
            arriving.setdefault(known_on, []).append(video(day, choice.opening, choice.pace, result, known_on))
            history.append(video(day, choice.opening, choice.pace))
            for late in arriving.pop(day, []):
                history[late.number - 1] = late
            before, lessons = lessons, learned(history)
            assert told(before) <= told(lessons)
            assert all(old.winner in (None, new.winner) for old, new in zip(before, lessons, strict=True))
            assert "has not been varied" in before[1].says or "has not been varied" not in lessons[1].says
        said_something += bool(told(lessons))
        gone_on += "has not been varied" not in lessons[1].says
    assert said_something >= 15 and gone_on >= 5


def test_a_result_and_its_time_come_together() -> None:
    with pytest.raises(ValueError, match="come together"):
        Tried(1, "fact", "steady", 1.0, on_day(1), None)
    with pytest.raises(ValueError, match="come together"):
        Tried(1, "fact", "steady", None, on_day(1), on_day(4))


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
    assert {tried.opening for tried in others[2:4]} == {"fact", "scene"}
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


def test_a_choice_says_why_with_the_numbers_behind_it() -> None:
    assert choose([], number=1).why == (
        "This video goes straight into the scene, as a new round of all openings begins "
        "(0 videos of each so far). Not enough results yet to say which opening works: each needs 10, and the fewest "
        "so far is 0. The pace stays steady until then."
    )
    fourth = choose([video(1, "scene"), video(2, "question"), video(3, "scene")], number=4)
    assert "This video opens with a fact, because that has been tried least (0 of 3 videos)." in fourth.why


def test_a_choice_that_follows_a_winner_gives_its_numbers() -> None:
    history = rounds_of_openings(10, question_wins)
    won = "did better than a fact (10 results of each) and the scene (10 results of each), at 2.0 times the usual "
    kept = choose(history, number=31).why
    assert kept.endswith(f"It opens with a question, which {won}against 1.0 and 1.0.")
    assert "(0 videos of each so far)" in kept
    assert choose(history, number=35).why.endswith(
        f"to keep testing (10 of 30 videos so far). A question {won}against 1.0 and 1.0, but one video in 5 still "
        "tries something else, the least tried first."
    )
    paces = carry_on(history, lambda choice: {"calm": 3.0, "steady": 1.0, "brisk": 1.0}[choice.pace], 60)
    assert choose(paces, number=91).why.startswith("This video has a calm pace, which did better than ")
    assert "at 3.0 times the usual against 1.0 and 1.0." in choose(paces, number=91).why
    # Counted among the videos in which the pace varies with the best opening, and not among all.
    assert re.search(r"tried least \(\d of (8|7) videos that compare paces\)", choose(paces[:40], number=41).why)


def test_a_choice_without_a_winner_gives_its_numbers() -> None:
    rng = random.Random(1)
    history = rounds_of_openings(80, lambda opening, turn: rng.lognormvariate(0, SPREAD))
    middles = {one: median(tried.standing or 0 for tried in history if tried.opening == one) for one in OPENINGS}
    assert not says_better(history) and max(middles, key=lambda one: middles[one]) == "question"
    assert choose(history, number=241).why.endswith(
        f"It opens with a question, which had the highest middle result after 80 results of each opening "
        f"({middles['question']:.1f} times the usual against {middles['fact']:.1f} and {middles['scene']:.1f}), but "
        "that may be chance."
    )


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
        "A question did better than a fact (10 results of each) and the scene (10 results of each). "
        "After 10 results of each, its middle result is 2.0 times the goal's usual, against 1.0 and 1.0. The real "
        "difference may be smaller."
    )


def test_a_lesson_names_for_each_pair_how_many_results_showed_it() -> None:
    def scene_falls_back(opening: Opening, turn: int) -> float:
        scene = 2.0 if turn < 4 else 0.5
        return {"question": 1.9, "fact": 1.0, "scene": scene}[opening] + turn / 1000

    lesson = learned(rounds_of_openings(20, scene_falls_back))[0]
    assert lesson.winner == "question"
    assert "than a fact (10 results of each) and the scene (20 results of each)." in lesson.says


def fact_shoots_up(opening: Opening, turn: int) -> float:
    """A question beats a fact in the first 10 results of each and the scene in the first 20, but then a fact soars."""
    if turn < 10:
        return {"question": 2.0, "fact": 1.9, "scene": 1.9 if turn >= 2 else 2.1}[opening] + turn / 1000
    return {"question": 2.0, "fact": 30.0 if turn < 20 else 0.5, "scene": 0.5}[opening] + turn / 1000


def test_no_winner_is_named_against_its_own_numbers() -> None:
    history = rounds_of_openings(20, fact_shoots_up)
    lesson = learned(history)[0]
    assert lesson.winner is None
    assert lesson.says == (
        "A question did better than a fact (10 results of each) and the scene (20 results of each). A fact did better "
        "than the scene (20 results of each). After 20 results of each, the middle results are 2.0 times the goal's "
        "usual for a question, 16.0 for a fact and 1.2 for the scene. None is clearly ahead of both others, and the "
        "next comparison is at 40 of each."
    )
    choice = choose(history, number=61)
    assert choice.pace == "steady" and "not clear yet which opening works" in choice.why


def test_a_winner_is_named_once_its_numbers_agree() -> None:
    lesson = learned(rounds_of_openings(40, fact_shoots_up))[0]
    assert lesson.winner == "question"
    assert "After 40 results of each, its middle result is 2.0 times the goal's usual" in lesson.says


def test_a_lesson_tells_one_pair_apart_without_calling_a_winner() -> None:
    def fact_is_poor(opening: Opening, turn: int) -> float:
        return turn / 100 if opening == "fact" else 1 + turn / 100

    lesson = learned(rounds_of_openings(10, fact_is_poor))[0]
    assert lesson.winner is None
    assert lesson.says == (
        "A question did better than a fact (10 results of each). The scene did better than a fact (10 results "
        "of each). After 10 results of each, the middle results are 1.0 times the goal's usual for a question, "
        "0.0 for a fact and 1.0 for the scene. None is clearly ahead of both others, and the next comparison is "
        "at 20 of each."
    )


def test_a_lesson_without_a_difference_does_not_say_how_large_one_could_be() -> None:
    says = learned(rounds_of_openings(80, no_difference))[0].says
    assert says == (
        "After 80 results of each opening, none stands out. There may be a difference that this cannot show. "
        "Comparing has stopped."
    )


def test_sentences_stay_short_enough_with_huge_results() -> None:
    def huge(opening: Opening, turn: int) -> float:
        return fact_shoots_up(opening, turn) * 1e12

    paces = {"calm": 3e12, "steady": 1e12, "brisk": 2e12}
    history = carry_on(rounds_of_openings(40, huge), lambda choice: paces[choice.pace], 200)
    assert [lesson.winner for lesson in learned(history)] == ["question", "calm"]
    assert "over 1000 times" in learned(history)[0].says
    assert learned(rounds_of_openings(20, huge))[0].winner is None


def test_the_longest_sentence_fits(monkeypatch: pytest.MonkeyPatch) -> None:
    # A longer one would be refused and stop the goal. The longest comes when each choice beats one other in a circle,
    # which chance could do some day, so the test is made to say so here.
    size = {"question": 3e9, "fact": 2e9, "scene": 1e9}

    def in_a_circle(ones: Sequence[float], others: Sequence[float]) -> Ranked:
        return Ranked(0.0 if {ones[0], others[0]} == {3e9, 1e9} else 1.0, 0.0)

    monkeypatch.setattr(learning, "rank_test", in_a_circle)
    says = learned(rounds_of_openings(10, lambda opening, turn: size[opening]))[0].says
    assert says.count("did better than") == 3 and says.count("over 1000") == 3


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
            result = standing(numbers[at], numbers[:at])
            history[at] = video(at + 1, history[at].opening, history[at].pace, result)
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


# --- The forms and times of a channel

START = datetime(2026, 12, 25, tzinfo=UTC)


def turns(kind: str, choices: tuple[str, ...], count: int, result: Any) -> list[Turn]:
    """What a channel makes by these rules when each result is `result(choice, number)`."""
    made: list[Turn] = []
    for number in range(1, count + 1):
        choice, why = next_turn(kind, choices, made, number=number)  # type: ignore[arg-type]
        assert why
        made.append(Turn(choice, result(choice, number), START + timedelta(days=number)))
    return made


def test_every_form_has_its_turn_and_one_that_does_better_is_found_and_kept() -> None:
    forms = ("video", "post", "thread")
    chance = random.Random(4)
    made = turns("form", forms, 150, lambda form, _: chance.lognormvariate(1.1 if form == "thread" else 0, 0.5))
    assert Counter(one.choice for one in made[:30]) == {"video": 10, "post": 10, "thread": 10}
    assert lesson_of("form", forms, made).winner == "thread"
    late = Counter(one.choice for one in made[-50:])
    assert late["thread"] == 40 and late["video"] and late["post"]


def test_without_a_difference_a_channel_is_hardly_ever_told_of_one() -> None:
    times = ("08:00", "12:00", "18:00", "21:00")
    told = 0
    for seed in range(60):
        chance = random.Random(seed)
        told += lesson_of("time", times, turns("time", times, 90, lambda *_: chance.lognormvariate(0, 1))).winner is not None
    assert told <= 4


def test_one_form_alone_is_no_choice() -> None:
    assert next_turn("form", ("post",), [], number=1) == ("post", "")
    assert "nothing is tried" in lesson_of("form", ("post",), []).says
