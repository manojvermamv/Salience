"""What to try in a goal's next video, and what its results have shown so far, without being fooled by chance.

Two things vary, one at a time: first how a video opens, at a steady pace, and then its pace, with the best opening.
The choices of a kind take turns in shuffled rounds, so that a good week or a busy hour falls on all of them alike.

They are compared only when each has 10, 20, 40 and 80 results, and always by the first of each that became known.
Looking after every video would sooner or later take a lucky run for a real difference. The limits below keep the
chance of that to at most 1 in 20 for all comparisons of a goal together. A comparison once made does not change, so
what was told stays told.

A channel also tries forms (a video, a post, a thread) and times of day, each in turns of its own (`next_turn`). Turns are
independent of each other and of the rest, so all can go on at once. Their comparisons have a limit of 1 in 20 of their own.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from itertools import combinations, groupby
from math import comb, erfc, sqrt
from statistics import median
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict

from salience.shared.clock import in_utc
from salience.shared.wording import listed
from salience.studio.contracts import Sentence

Opening = Literal["question", "fact", "scene"]
Pace = Literal["calm", "steady", "brisk"]
Form = Literal["video", "post", "thread"]
Kind = Literal["opening", "pace", "form", "time"]

RESULTS_OF_EACH = (10, 20, 40, 80)  # when the choices of a kind are compared; after the last, comparing stops
FALSE_ALARMS = 0.05  # how often a goal with no real difference may ever be told that there is one
_COMPARISONS = 6  # three pairs of openings and three of paces
_OF_TURNS = 9  # three pairs of forms, and six of at most four times
MOST_TIMES = 4
_TRY_ANOTHER_EVERY = 5
_COUNTED_UP_TO = 20
_SHUFFLE = "salience posting"
_OPENINGS: tuple[Opening, ...] = ("question", "fact", "scene")
_PACES: tuple[Pace, ...] = ("calm", "steady", "brisk")
_USUAL_PACE: Pace = "steady"
_NAMES = {
    "question": "a question", "fact": "a fact", "scene": "the scene", "video": "a video", "post": "a post", "thread": "a thread",
}
_DOES = {
    "question": "opens with a question", "fact": "opens with a fact", "scene": "goes straight into the scene",
    "video": "is a video", "post": "is a post", "thread": "is a thread",
}


@dataclass(frozen=True, slots=True)
class Tried:
    """One video that was made. It counts as tried from that day, long before its result is known.

    `standing` is its result against the goal's usual (see `results.standing`), and `standing_at` when that was
    written down. Both are set together, once, and then kept. They are None while the post is younger than 72 hours,
    and stay None when there was nothing fair to compare it with.
    """

    number: int
    opening: Opening
    pace: Pace
    standing: float | None
    made_at: datetime
    standing_at: datetime | None = None

    def __post_init__(self) -> None:
        if (self.standing is None) != (self.standing_at is None):
            raise ValueError("a result and the time it was known come together")


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Choice(_Model):
    opening: Opening
    pace: Pace
    why: Sentence


class Lesson(_Model):
    """What the results say about one kind of choice; mostly that they do not say much yet."""

    kind: Kind
    winner: str | None  # None as long as no choice is clearly ahead of both others
    says: Sentence


def choose(history: Sequence[Tried], *, number: int, can_open: Sequence[Opening] = _OPENINGS) -> Choice:
    """The opening and pace for video `number` of a goal, and why. `can_open` are the openings that can be made. With only one,
    nothing is tried about openings, and the pace is tried from the start.

    Only videos with a lower number count, so asking again gives the same answer even when this video or later ones
    were written down since. A result that came in between can change it, so the choice is to be kept once made.
    """
    before = _in_order(tried for tried in history if tried.number < number)
    openings, paces = _review(before, can_open)
    # Seeded with a text, which gives the same order in every process.
    shuffle = random.Random(f"{_SHUFFLE} {len(before)}")
    if openings.best is None:
        opening = _least_tried(openings.tried, shuffle)
        why = f"{_because_least_tried(openings, opening)} {_unclear(openings)} The pace stays steady until then."
        return Choice(opening=opening, pace=_USUAL_PACE, why=why)

    if number % _TRY_ANOTHER_EVERY == 0 and (another := _another(openings, paces, shuffle)) is not None:
        return another
    if paces.winner is not None:
        return Choice(
            opening=openings.best,
            pace=paces.winner,
            why=(
                f"This video {_does(paces.winner)}, which {_did_better(paces, paces.winner)}. {_why_opening(openings)}"
            ).rstrip(),
        )
    # Trying paces starts with one that is not steady, which marks where it began (see `_review`).
    begins = len(can_open) > 1 and not any(paces.tried.values())
    turns = paces.tried if not begins else {one: 0 for one in _PACES if one != _USUAL_PACE}
    pace = _least_tried(turns, shuffle)
    why = f"{_because_least_tried(paces, pace)} {_unclear(paces)} {_why_opening(openings)}".rstrip()
    return Choice(opening=openings.best, pace=pace, why=why)


@dataclass(frozen=True, slots=True)
class Turn:
    """One thing that was tried of a kind, such as a thread among forms, and how it did once that is known."""

    choice: str
    standing: float | None
    made_at: datetime
    standing_at: datetime | None = None


def next_turn[K: str](kind: Kind, choices: Sequence[K], before: Sequence[Turn], *, number: int) -> tuple[K, str]:
    """What of this kind a channel's post of this number tries, and why. `before` is in the order it was made."""
    if len(choices) == 1:
        return choices[0], ""
    known = _of_turns(kind, choices, before)
    shuffle = random.Random(f"{_SHUFFLE} {kind} {len(before)}")
    if known.best is None:
        turn = _least_tried(known.tried, shuffle)
        return turn, f"It {_does(turn)}, since every {kind} has its turn. {_unclear(known)}"
    if known.others and number % _TRY_ANOTHER_EVERY == 0:
        turn = _least_tried({one: known.tried[one] for one in known.others}, shuffle)
        return turn, f"It {_does(turn)} to keep testing, as one in {_TRY_ANOTHER_EVERY} does."
    if known.winner is None:
        return known.best, f"It {_does(known.best)}, which had the highest middle result, but that may be chance."
    return known.winner, f"It {_does(known.winner)}, which {_did_better(known, known.winner)}."


def lesson_of(kind: Kind, choices: Sequence[str], before: Sequence[Turn]) -> Lesson:
    """What the results say about the forms or the times of a channel so far."""
    if len(choices) == 1:
        return Lesson(kind=kind, winner=None, says=f"There is only one {kind}, so nothing is tried there.")
    known = _of_turns(kind, choices, before)
    return Lesson(kind=kind, winner=known.winner, says=_lesson(known))


def _of_turns[K: str](kind: Kind, choices: Sequence[K], before: Sequence[Turn]) -> _Known[K]:
    known = {str(choice): choice for choice in choices}  # what a channel no longer tries is left out
    results = sorted(
        ((in_utc(one.standing_at or one.made_at), at, one) for at, one in enumerate(before) if one.standing is not None),
        key=lambda one: one[:2],
    )
    return _compare(
        kind,
        choices,
        (known[one.choice] for one in before if one.choice in known),
        ((known[one.choice], one.standing) for _, _, one in results if one.choice in known and one.standing is not None),
        comparisons=_OF_TURNS,
    )


def _another(openings: _Known[Opening], paces: _Known[Pace], shuffle: random.Random) -> Choice | None:
    """What was tried least beside the winners, changing one thing only. None while there is no winner."""
    assert openings.best is not None
    pace = paces.best or _USUAL_PACE
    others: list[tuple[int, Choice]] = []
    for opening in openings.others:
        why = _why_another(openings, opening)
        others.append((openings.tried[opening], Choice(opening=opening, pace=pace, why=why)))
    for other in paces.others:
        others.append((paces.tried[other], Choice(opening=openings.best, pace=other, why=_why_another(paces, other))))
    shuffle.shuffle(others)
    return min(others, key=lambda other: other[0])[1] if others else None


def learned(history: Sequence[Tried], can_open: Sequence[Opening] = _OPENINGS) -> tuple[Lesson, ...]:
    """What a goal's results say so far: one lesson about openings and one about pace."""
    openings, paces = _review(_in_order(history), can_open)
    if len(can_open) == 1:
        one_way = "Videos can only be opened in one way here, so nothing is tried there."
        return (
            Lesson(kind="opening", winner=None, says=one_way),
            Lesson(kind="pace", winner=paces.winner, says=_lesson(paces)),
        )
    about_pace = _lesson(paces) if openings.best is not None else (
        "The pace has not been varied yet. Only one thing changes at a time, and the opening comes first."
    )
    return (
        Lesson(kind="opening", winner=openings.winner, says=_lesson(openings)),
        Lesson(kind="pace", winner=paces.winner, says=about_pace),
    )


@dataclass(frozen=True)
class _Known[K: str]:
    """What is known about the choices of one kind."""

    kind: Kind
    tried: Mapping[K, int]
    results: Mapping[K, Sequence[float]]
    each: int  # how many results of each the last comparison had; 0 before the first
    found: Mapping[tuple[K, K], int]  # what did better than what, and how many results of each showed it
    winner: K | None  # did better than both others, and its middle result is the highest at the last comparison

    @property
    def middles(self) -> dict[K, float]:
        return _middles(self.results, self.each)

    @property
    def best(self) -> K | None:
        """What to go on with: the only one, the winner, or after the last comparison the highest middle result. None
        until then."""
        if len(self.tried) == 1:
            return next(iter(self.tried))
        if self.winner is not None or self.each < RESULTS_OF_EACH[-1]:
            return self.winner
        middles = self.middles
        return max(middles, key=lambda one: middles[one])

    def beaten_by(self, better: K) -> dict[K, int]:
        """What `better` did better than, and how many results of each showed it."""
        return {worse: each for (one, worse), each in self.found.items() if one == better}

    @property
    def others(self) -> list[K]:
        """What is still tried now and then beside a winner."""
        return [one for one in self.tried if one != self.winner] if self.winner is not None else []


def _review(before: Sequence[Tried], can_open: Sequence[Opening]) -> tuple[_Known[Opening], _Known[Pace]]:
    """What is known about openings, from steady videos, and about paces, from those with the best opening.

    Steady videos from before the pace was varied are left out of the second: they had their own time and company.
    """
    # In the order they became known, so that a result that comes late is never put among the first ones, where it
    # would change a comparison that was already made and told.
    results = [(tried, tried.standing) for tried in sorted(before, key=_known_at) if tried.standing is not None]
    openings = _compare(
        "opening",
        can_open,
        (tried.opening for tried in before if tried.opening in can_open),
        ((tried.opening, standing) for tried, standing in results if tried.pace == _USUAL_PACE and tried.opening in can_open),
    )
    best = openings.best
    began = next((tried.number for tried in before if tried.pace != _USUAL_PACE), None)

    def compares_pace(tried: Tried) -> bool:
        if len(can_open) == 1:
            return tried.opening == best
        return began is not None and tried.number >= began and tried.opening == best

    paces = _compare(
        "pace",
        _PACES,
        (tried.pace for tried in before if compares_pace(tried)),
        ((tried.pace, standing) for tried, standing in results if compares_pace(tried)),
    )
    return openings, paces


def _known_at(tried: Tried) -> tuple[datetime, int]:
    return in_utc(tried.standing_at or tried.made_at), tried.number


def _compare[K: str](
    kind: Kind,
    choices: Sequence[K],
    tries: Iterable[K],
    known: Iterable[tuple[K, float]],
    *,
    comparisons: int = _COMPARISONS,
) -> _Known[K]:
    tried = dict.fromkeys(choices, 0)
    for choice in tries:
        tried[choice] += 1
    results: dict[K, list[float]] = {one: [] for one in choices}
    for choice, standing in known:
        results[choice].append(standing)
    each = 0
    found: dict[tuple[K, K], int] = {}
    winner: K | None = None
    for look, wanted in enumerate(RESULTS_OF_EACH, start=1):
        if len(choices) < 2 or winner is not None or min(map(len, results.values())) < wanted:
            break
        each = wanted
        for one, other in combinations(choices, 2):
            if (one, other) in found or (other, one) in found:
                continue
            ahead, chance = rank_test(results[one][:each], results[other][:each])
            # Halved at each look and shared among the comparisons, so that all of them together stay below the limit.
            if chance <= FALSE_ALARMS / 2**look / comparisons:
                found[(one, other) if ahead > 0.5 else (other, one)] = each
        # A pair found at an early look can have turned round since. Nobody is told of a winner whose own numbers at
        # this look are not the highest; the next look can still find one.
        middles = _middles(results, each)
        for one in choices:
            others = [other for other in choices if other != one]
            if all((one, other) in found and middles[one] > middles[other] for other in others):
                winner = one
    return _Known(kind, tried, results, each, found, winner)


def _middles[K: str](results: Mapping[K, Sequence[float]], each: int) -> dict[K, float]:
    return {one: median(values[:each]) for one, values in results.items()}


def _in_order(history: Iterable[Tried]) -> list[Tried]:
    return sorted(history, key=lambda tried: tried.number)


def _least_tried[K: str](tried: Mapping[K, int], shuffle: random.Random) -> K:
    choices = list(tried)
    shuffle.shuffle(choices)
    return min(choices, key=lambda one: tried[one])


def _because_least_tried[K: str](known: _Known[K], choice: K) -> str:
    if len(set(known.tried.values())) == 1:
        return (
            f"This video {_does(choice)}, as a new round of all {known.kind}s begins "
            f"({_count(known.tried[choice], 'video')} of each so far)."
        )
    return f"This video {_does(choice)}, because that has been tried least ({_share(known, choice)})."


def _share[K: str](known: _Known[K], choice: K) -> str:
    # Not every video counts for the pace: not those from before it varied, nor those that tried another opening.
    which = "" if known.kind == "opening" else " that compare paces"
    return f"{known.tried[choice]} of {_count(sum(known.tried.values()), 'video')}{which}"


def _unclear[K: str](known: _Known[K]) -> str:
    if known.each == 0:
        fewest = min(map(len, known.results.values()))
        return (
            f"Not enough results yet to say which {known.kind} works: each needs {RESULTS_OF_EACH[0]}, and the fewest "
            f"so far is {fewest}."
        )
    still = "still not clear" if known.each == RESULTS_OF_EACH[-1] else "not clear yet"
    return f"After {known.each} results of each it is {still} which {known.kind} works."


def _beaten[K: str](known: _Known[K], better: K) -> str:
    return " and ".join(f"{_name(other)} ({each} results of each)" for other, each in known.beaten_by(better).items())


def _did_better[K: str](known: _Known[K], winner: K) -> str:
    return f"did better than {_beaten(known, winner)}, at {_times_usual(known, winner)}"


def _times_usual[K: str](known: _Known[K], best: K) -> str:
    middles = known.middles
    others = known.beaten_by(best) or [other for other in middles if other != best]
    return f"{_times(middles[best])} times the usual against {' and '.join(_times(middles[one]) for one in others)}"


def _why_opening(openings: _Known[Opening]) -> str:
    assert openings.best is not None
    if len(openings.tried) == 1:
        return ""
    if openings.winner is not None:
        return f"It {_does(openings.winner)}, which {_did_better(openings, openings.winner)}."
    return (
        f"It {_does(openings.best)}, which had the highest middle result after {openings.each} results of each "
        f"opening ({_times_usual(openings, openings.best)}), but that may be chance."
    )


def _why_another[K: str](known: _Known[K], another: K) -> str:
    assert known.winner is not None
    return (
        f"This video {_does(another)} to keep testing ({_share(known, another)} so far). "
        f"{_name(known.winner).capitalize()} {_did_better(known, known.winner)}, but one video in "
        f"{_TRY_ANOTHER_EVERY} still tries something else, the least tried first."
    )


def _lesson[K: str](known: _Known[K]) -> str:
    kind, each = known.kind, known.each
    names = [_name(one) for one in known.tried]
    if each == 0:
        has = [len(values) for values in known.results.values()]
        return (
            f"Not enough results yet to say which {kind} works: {names[0]} has {has[0]}, "
            f"{listed([f'{name} {count}' for name, count in zip(names[1:], has[1:], strict=True)])}, "
            f"and each needs {RESULTS_OF_EACH[0]}."
        )
    after, middles = f"After {each} results of each", known.middles
    if known.winner is not None:
        others = listed([_times(middles[beaten]) for beaten in known.beaten_by(known.winner)])
        return (
            f"{_pairs(known)} {after}, its middle result is {_times(middles[known.winner])} times the goal's usual, "
            f"against {others}. The real difference may be smaller."
        )
    again = next((wanted for wanted in RESULTS_OF_EACH if wanted > each), None)
    if known.found:
        times = [_times(middle) for middle in middles.values()]
        then = "comparing has stopped" if again is None else f"the next comparison is at {again} of each"
        return (
            f"{_pairs(known)} {after}, the middle results are {times[0]} times the goal's usual for {names[0]}, "
            f"{listed([f'{time} for {name}' for time, name in zip(times[1:], names[1:], strict=True)])}. "
            f"None is clearly ahead of {'both others' if len(names) > 2 else 'the other'}, and "
            f"{then}."
        )
    if again is None:
        return (
            f"{after} {kind}, none stands out. There may be a difference that this cannot show. Comparing has stopped."
        )
    return f"{after} {kind}, none stands out. They are compared again at {again} results of each."


def _pairs[K: str](known: _Known[K]) -> str:
    """Every pair that was told apart, each with how many results showed it. With a winner, only its own pairs."""
    sentences = []
    for better in known.tried if known.winner is None else [known.winner]:
        if known.beaten_by(better):
            sentences.append(f"{_name(better).capitalize()} did better than {_beaten(known, better)}.")
    return " ".join(sentences)



def _name(choice: str) -> str:
    return _NAMES.get(choice, choice)


def _does(choice: str) -> str:
    return _DOES.get(choice, f"goes out at {choice}" if ":" in choice else f"has a {choice} pace")


def _times(middle: float) -> str:
    # Kept short, because a sentence for a person has a limit.
    return f"{middle:.1f}" if middle < 1000 else "over 1000"


def _count(many: int, thing: str) -> str:
    return f"{many} {thing}" if many == 1 else f"{many} {thing}s"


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
        all_ways, nearer = comb(size, len(ones)), sum(ways[middle - off + 1 : middle + off])
        return Ranked(ahead, (all_ways - nearer) / all_ways)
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
