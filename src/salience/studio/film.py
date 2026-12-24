"""Finding the few pieces of a film that make up a shot.

A documentary changes its picture every few seconds, so a long shot is hardly ever there in one piece. An editor would
put some short ones together, and so does this. Each piece lies inside one scene and is proved like a whole shot.

Every picture that the eye looks at costs many seconds. So a scene is measured before it is looked at, the scenes that
look like one that showed it come first, and a film is given up when it has not given a piece for a while.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

from salience.studio.contracts import Check
from salience.studio.edit.measure import change, check_clip, looks
from salience.studio.eyes import Seen, harm_check, other_than_asked
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.production import Piece, is_a_doubt
from salience.studio.proving import Wish, prove_stretch, verdict_of, wrong_with
from salience.studio.takes import Verdict

SHORTEST_PIECE, LONGEST_PIECE = 2.0, 5.0  # seconds
_MOST_PIECES = 4
# A film is given up when so many pictures in a row gave no piece. A fixed number for the whole film gave up a real one
# with 10.8 of 11.1 seconds found, and spent too much on one that had nothing to do with the wish.
_MOST_IN_VAIN = 8
_MOST_PICTURES = 40  # in any case; a piece that was begun before that is proved to its end
_MOST_IN_DOUBT = 16  # when a person has to be asked, but could take what there is
# Kept beyond what the shot needs, so that a small change of the timeline does not ask for another take.
KEPT_SECONDS = 0.5
_EDGE_SECONDS = 0.1  # kept away from a cut, whose moment is only known to the picture
_TOUCHING_SECONDS = 0.05
_OTHER_COLOURS = 30.0  # of 255; scenes that differ by more most likely show different things
_BY_WEIGHT = {"pass": 0, "not_checked": 1, "fail": 2}

Stretch = tuple[float, float]  # start and end


def scenes_of(changes: Sequence[float], length: float, least: float, taken: Sequence[Stretch] = ()) -> list[Stretch]:
    """The parts of a film without a cut, and without what is `taken`, that last at least so long."""
    edges = [0.0, *changes, length]
    scenes = [
        (start + (_EDGE_SECONDS if start else 0), end - (_EDGE_SECONDS if end < length else 0))
        for start, end in zip(edges, edges[1:], strict=False)
    ]
    for from_, to in taken:
        halves = [part for start, end in scenes for part in ((start, min(end, from_)), (max(start, to), end))]
        scenes = [(start, end) for start, end in halves if start < end]
    return [(start, end) for start, end in scenes if end - start >= least]


@dataclass(frozen=True)
class _Place:
    """Where a piece could come from: a scene, or a part of a long one."""

    start: float
    end: float
    scene: Stretch

    @property
    def middle(self) -> float:
        return (self.start + self.end) / 2

    @property
    def seconds(self) -> float:
        return self.end - self.start


class Film:
    """One film that is looked through for one shot."""

    def __init__(self, wish: Wish, needed: float, scenes: Sequence[Stretch]) -> None:
        self._wish, self._needed = wish, needed
        self._left = [place for scene in scenes for place in _places(scene)]
        self._looks: dict[_Place, bytes] = {}  # their colours
        self._answers: dict[_Place, bool] = {}  # whether what was looked at showed it
        self._seen: dict[float, Seen] = {}  # every picture, by its moment
        self._good: list[Verdict] = []
        self._doubtful: list[Verdict] = []  # nothing else is wrong with them
        self._gave = 0  # how many pictures there were when the last piece was found
        self._in_doubt: set[Stretch] = set()  # scenes that show it and were left out for a doubt about harm
        self._measured: Sequence[Check] = ()  # of the last one that did not pass

    async def pieces(self) -> Verdict:
        """The film judged for the shot, with the pieces that fill it."""
        if self._needed > _MOST_PIECES * LONGEST_PIECE:
            says = (
                f"The shot lasts {self._needed:.1f} seconds, and at most {_MOST_PIECES} pieces of at most "
                f"{LONGEST_PIECE:.0f} seconds are put together."
            )
            return verdict_of([_check("long_enough", "fail", says)])
        wish = self._wish
        colours = await looks(wish.step.media, wish.path, [place.middle for place in self._left])
        self._looks = dict(zip(self._left, colours, strict=True))
        while self._may_go_on() and (place := self._next()) is not None:
            self._left.remove(place)
            await self._try(place)
            if any(one.is_harmful for one in self._seen.values()):
                return verdict_of([harm_check(tuple(self._seen.values()))])
            if _seconds(self._good) >= self._needed:
                return self._put_together(self._good)
        both = self._with_doubtful()
        return self._put_together(both) if _seconds(both) >= self._needed else self._not_enough()

    def _with_doubtful(self) -> list[Verdict]:
        """Only a person can answer for those with a doubt, so no more of them come in than are needed."""
        both = list(self._good)
        for one in sorted(self._doubtful, key=lambda one: -(one.seconds or 0)):
            if len(both) < _MOST_PIECES and _seconds(both) < self._needed:
                both.append(one)
        return both

    def _may_go_on(self) -> bool:
        looked = len(self._seen)
        if _seconds(self._with_doubtful()) >= self._needed and looked >= _MOST_IN_DOUBT:
            return False
        return looked - self._gave < _MOST_IN_VAIN and looked < _MOST_PICTURES

    def _next(self) -> _Place | None:
        """The place that is most likely to show it: one that looks like one that did, or else unlike those that did
        not. The first is one that many others look like, since a film comes back to what it is about. What would leave
        too much for the pieces after it is not tried."""
        proved = [*self._good, *self._doubtful]
        have = proved if len(proved) < _MOST_PIECES else self._good
        slots, missing = _MOST_PIECES - len(have), max(SHORTEST_PIECE, self._needed - _seconds(have))
        # What still fills the shot when all after it are as long as can be.
        fits = [place for place in self._left if place.seconds + (slots - 1) * LONGEST_PIECE >= missing]
        if not fits:
            return None
        fair = min(LONGEST_PIECE, missing / math.ceil(missing / LONGEST_PIECE))
        edges = [edge for one in proved for edge in (one.start_seconds, one.start_seconds + (one.seconds or 0))]

        def unlike(one: _Place, other: _Place) -> float:
            return change(self._looks[one], self._looks[other])

        def order(place: _Place) -> tuple[bool, bool, bool, bool, float]:
            # Two pieces of one scene make it jump, unless one goes on where the other ends. Then it is the likeliest
            # of all to show the same.
            goes_on = any(abs(edge - at) < _TOUCHING_SECONDS for edge in edges for at in (place.start, place.end))
            jumps = not goes_on and any(place.scene[0] <= edge <= place.scene[1] for edge in edges)
            near = min(self._answers, key=lambda one: unlike(one, place), default=None)
            is_short = place.seconds < fair - 1e-6
            if near is None:
                nearest = sorted(unlike(place, other) for other in self._looks)
                return True, False, False, is_short, sum(nearest[: len(nearest) // 3 + 1])
            far = unlike(near, place)
            is_shown = self._answers[near]
            likeliest = goes_on and is_shown and far < _OTHER_COLOURS
            return not likeliest, jumps, not is_shown, is_short, far if is_shown else -far

        return min(fits, key=order)

    async def _try(self, place: _Place) -> None:
        """Prove the piece at a place, or what is left of it without something else that fades into it."""
        found: Verdict | None = await self._proved(place, place.start, place.end - place.start)
        if (rest := self._without_what_is_wrong(place.start, place.end)) is not None:
            is_enough = rest[1] - rest[0] >= SHORTEST_PIECE
            found = await self._proved(place, rest[0], rest[1] - rest[0]) if is_enough else None
        if found is not None and found.good:
            self._good.append(found)
        elif found is not None and self._wish.step.a_person_decides and is_a_doubt(found.checks, found.reason):
            self._doubtful.append(found)
        else:
            return
        self._gave = len(self._seen)

    async def _proved(self, place: _Place, start: float, length: float) -> Verdict:
        wish, decides = self._wish, self._wish.step.a_person_decides
        measured = await check_clip(
            wish.step.media, wish.path, start_seconds=start, seconds=length, needs_motion=wish.must_move
        )
        if any(check.status != "pass" for check in measured):
            self._measured = measured
            return verdict_of(measured)
        inside = {moment: one for moment, one in sorted(self._seen.items()) if start <= moment <= start + length}
        if wrong := wrong_with(inside.values(), wish.must_be_filmed, may_be_doubtful=decides):
            return verdict_of(wrong)
        # The first question is about the picture in the middle, and the clip itself goes with it. So one answer tells
        # whether anything else about this place is worth asking.
        begin = place.middle if place.middle not in self._seen else None
        found = await prove_stretch(
            wish, start, length, measured=measured, seen=inside, asked=self._seen, begin=begin
        )
        first = self._seen[place.middle]
        self._answers[place] = first.shows_it and not (wish.must_be_filmed and first.made == "drawn")
        # Doubt says nothing against the scenes that look like this one.
        if self._answers[place] and first.is_doubtful and not decides:
            self._in_doubt.add(place.scene)
        return found

    def _without_what_is_wrong(self, start: float, end: float) -> Stretch | None:
        """The part of a piece around its longest row of right pictures, when one of them shows something else. One
        scene can come slowly out of another, and no cut tells that. In a short piece a second of it is too much."""
        inside = [(moment, one) for moment, one in sorted(self._seen.items()) if start <= moment <= end and one.judged]
        wrong = [moment for moment, one in inside if not one.matches]
        if not wrong:
            return None
        rows = []
        for after, before in pairwise([start - 1, *wrong, end + 1]):
            right = [moment for moment, _ in inside if after < moment < before]
            if right:
                # Where it is next to something else, it begins and ends with a picture that is known to be right.
                rows.append((start if after < start else right[0], end if before > end else right[-1]))
        return max(rows, key=lambda row: row[1] - row[0], default=(start, start))

    def _put_together(self, found: Sequence[Verdict]) -> Verdict:
        found = sorted(found, key=lambda one: one.start_seconds)
        pieces = _joined(found)
        lengths = [f"{piece.seconds:.1f}" for piece in pieces]
        lasting = f"{', '.join(lengths[:-1])} and {lengths[-1]} seconds"
        says = f"It is made of {len(pieces)} pieces of one film, of {lasting}."
        if len(pieces) == 1:
            says = f"It is one unbroken stretch of {lengths[0]} seconds."
        checks = _of_all(found)
        return replace(
            found[0],
            good=all(one.good for one in found),
            reason=next((one.reason for one in found if one.reason), ""),
            seconds=_seconds(found),
            focus=pieces[0].focus,
            pieces=pieces if len(pieces) > 1 else (),
            checks=(*checks, _check("pieces", "pass", says)),
        )

    def _not_enough(self) -> Verdict:
        looked = tuple(self._seen.values())
        if not looked and self._measured:
            return verdict_of(self._measured)
        there = (
            f"Only {_seconds(self._with_doubtful()):.1f} of the {self._needed:.1f} seconds that are needed were found "
            "in it"
        )
        if not looked:
            return verdict_of([_check("long_enough", "fail", f"{there}, in scenes of at least 2 seconds.")])
        judged = [one for one in looked if one.judged]
        wrong = [one for one in judged if not one.matches]
        doubts = len(self._in_doubt)
        scenes = "1 more scene shows it" if doubts == 1 else f"{doubts} more scenes show it"
        doubt = f"{scenes}, but harm in {'it' if doubts == 1 else 'them'} could not be ruled out. " if doubts else ""
        says = f"{there}, after {len(looked)} pictures were looked at. {doubt}{other_than_asked(wrong)}".strip()
        # An eye that would judge none of them has not said no.
        return verdict_of([_check("shows_what_was_asked", "fail" if judged else "not_checked", says, "eye")])


def _places(scene: Stretch) -> list[_Place]:
    start, end = scene
    count = math.ceil((end - start) / LONGEST_PIECE - 1e-6)
    each = (end - start) / count
    return [_Place(start + at * each, start + (at + 1) * each, scene) for at in range(count)]


def _joined(found: Sequence[Verdict]) -> tuple[Piece, ...]:
    """The pieces in the order of the film. Those that touch are one, which keeps to one part of the picture."""
    pieces: list[Piece] = []
    for one in found:
        piece = Piece(start_seconds=one.start_seconds, seconds=one.seconds or 0, focus=one.focus or (0.5, 0.5))
        before = pieces[-1] if pieces else None
        ends = before.start_seconds + before.seconds if before else 0.0
        if before is None or abs(piece.start_seconds - ends) >= _TOUCHING_SECONDS:
            pieces.append(piece)
            continue
        whole = before.seconds + piece.seconds
        middle = [
            (a * before.seconds + b * piece.seconds) / whole for a, b in zip(before.focus, piece.focus, strict=True)
        ]
        pieces[-1] = Piece(start_seconds=before.start_seconds, seconds=whole, focus=(middle[0], middle[1]))
    return tuple(pieces)


def _seconds(found: Sequence[Verdict]) -> float:
    return sum(one.seconds or 0 for one in found)


def _of_all(found: Sequence[Verdict]) -> list[Check]:
    """One check for each thing that was looked at in every piece: the worst of them, told for all."""
    names = dict.fromkeys(check.name for one in found for check in one.checks)
    whole = []
    for name in names:
        same = [check for one in found for check in one.checks if check.name == name]
        worst = max(same, key=lambda check: _BY_WEIGHT[check.status])
        says = dict.fromkeys(check.says for check in same)
        if worst.status == "pass" and len(says) > 1:
            told = " ".join(f"Piece {number}: {check.says}" for number, check in enumerate(same, 1))
            worst = worst.model_copy(update={"says": cut_to_a_sentence(told)})
        whole.append(worst)
    return whole


def _check(name: str, status: str, says: str, by: str = "studio") -> Check:
    return Check.model_validate({"name": name, "status": status, "says": says, "by": by})
