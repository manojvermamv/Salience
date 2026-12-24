"""Finding the few pieces of a film that make up a shot.

A documentary changes its picture every few seconds, so a long shot is hardly ever there in one piece. An editor would
put some short ones together, and so does this. Each piece lies inside one scene and is proved like a whole shot.

Every picture that the eye looks at costs many seconds. So a scene is measured before it is looked at, the scenes near
one that showed it come first, and a film is given up after a fixed number of pictures.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

from salience.studio.contracts import Check
from salience.studio.edit.measure import check_clip
from salience.studio.eyes import Seen, harm_check, other_than_asked
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.production import NOBODY_IS_HARMED, Piece
from salience.studio.proving import Wish, prove_stretch, verdict_of, wrong_with
from salience.studio.takes import Verdict

SHORTEST_PIECE, LONGEST_PIECE = 2.0, 5.0  # seconds
_MOST_PIECES = 4
_MOST_PICTURES = 16  # of one film that the eye looks at
# Kept beyond what the shot needs, so that a small change of the timeline does not ask for another take.
KEPT_SECONDS = 0.5
_EDGE_SECONDS = 0.1  # kept away from a cut, whose moment is only known to the picture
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
        scenes = [
            part for start, end in scenes for part in ((start, min(end, from_)), (max(start, to), end)) if part[0] < part[1]
        ]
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
        return min(self.end - self.start, LONGEST_PIECE)


class Film:
    """One film that is looked through for one shot."""

    def __init__(self, wish: Wish, needed: float, scenes: Sequence[Stretch]) -> None:
        self._wish, self._needed = wish, needed
        self._left = [place for scene in scenes for place in _places(scene)]
        self._answers: dict[_Place, bool] = {}  # whether what was looked at showed it
        self._seen: dict[float, Seen] = {}  # every picture, by its moment
        self._good: list[Verdict] = []
        self._doubtful: list[Verdict] = []  # nothing else is wrong with them
        self._whole: set[Stretch] = set()  # scenes that were tried in one stretch
        self._measured: Sequence[Check] = ()  # of the last one that did not pass

    async def pieces(self) -> Verdict:
        """The film judged for the shot, with the pieces that fill it."""
        if self._needed > _MOST_PIECES * LONGEST_PIECE:
            says = (
                f"The shot lasts {self._needed:.1f} seconds, and at most {_MOST_PIECES} pieces of at most "
                f"{LONGEST_PIECE:.0f} seconds are put together."
            )
            return verdict_of([_check("long_enough", "fail", says)])
        while len(self._seen) < _MOST_PICTURES and (place := self._next()) is not None:
            self._left.remove(place)
            found = await self._tried(place)
            if any(one.is_harmful for one in self._seen.values()):
                return verdict_of([harm_check(tuple(self._seen.values()))])
            if found is not None and found.seconds is not None and found.seconds >= self._needed:
                return found
            if _seconds(self._good) >= self._needed:
                return self._put_together(self._good)
        # Those with a doubt only a person can answer for, so they come in when the others are not enough.
        most = _MOST_PIECES - len(self._good)
        both = [*self._good, *sorted(self._doubtful, key=lambda one: -(one.seconds or 0))[:most]]
        return self._put_together(both) if _seconds(both) >= self._needed else self._not_enough()

    def _next(self) -> _Place | None:
        """The place that is most likely to show it: near one that did, or else far from those that did not. What
        would leave too much for the pieces after it is tried last, or not at all."""
        slots, missing = _MOST_PIECES - len(self._good), self._needed - _seconds(self._good)
        # What still fills the shot when all after it are as long as can be.
        fits = [place for place in self._left if place.seconds + (slots - 1) * LONGEST_PIECE >= missing]
        if not fits:
            return None
        fair = min(LONGEST_PIECE, missing / math.ceil(missing / LONGEST_PIECE))
        shown = {place.scene for place, is_shown in self._answers.items() if is_shown}
        middle = (fits[0].start + fits[-1].end) / 2

        def order(place: _Place) -> tuple[bool, bool, bool, float]:
            near = min(self._answers, key=lambda one: abs(one.middle - place.middle), default=None)
            is_short = place.seconds < fair - 1e-6
            if near is None:
                return False, is_short, False, abs(place.middle - middle)
            far = abs(near.middle - place.middle)
            # Two pieces of one scene make it jump, so other scenes come first.
            is_shown = self._answers[near]
            return place.scene in shown, is_short, not is_shown, far if is_shown else -far

        return min(fits, key=order)

    async def _tried(self, place: _Place) -> Verdict | None:
        """Prove the piece in the middle of a place. The whole scene when that alone can fill the shot."""
        begins, ends = place.scene
        if ends - begins >= self._needed and place.scene not in self._whole and not self._good:
            self._whole.add(place.scene)
            length = min(ends - begins, self._needed + KEPT_SECONDS)
            found = await self._proved(place, min(max(begins, place.middle - length / 2), ends - length), length)
            if found is None or found.good:
                return found
        found = await self._proved(place, place.middle - place.seconds / 2, place.seconds)
        if found is not None and found.good:
            self._good.append(found)
        elif found is not None and _is_only_doubtful(found):
            self._doubtful.append(found)
        return None

    async def _proved(self, place: _Place, start: float, length: float) -> Verdict | None:
        """None when the picture in the middle of the place already says no."""
        wish = self._wish
        measured = await check_clip(
            wish.step.media, wish.path, start_seconds=start, seconds=length, needs_motion=wish.must_move
        )
        if any(check.status != "pass" for check in measured):
            self._measured = measured
            return verdict_of(measured)
        if place.middle not in self._seen:
            self._seen[place.middle] = await wish.look(place.middle)
        decides = wish.step.a_person_decides
        first = self._seen[place.middle]
        self._answers[place] = wish.is_met_by(first) and (decides or not first.is_doubtful)
        if not self._answers[place]:
            return None
        inside = {moment: one for moment, one in sorted(self._seen.items()) if start <= moment <= start + length}
        if wrong := wrong_with(inside.values(), wish.must_be_filmed, may_be_doubtful=decides):
            return verdict_of(wrong)
        most = _MOST_PICTURES - len(self._seen)
        if most < 1:
            return None
        return await prove_stretch(wish, start, length, measured=measured, seen=inside, asked=self._seen, most=most)

    def _put_together(self, found: Sequence[Verdict]) -> Verdict:
        found = sorted(found, key=lambda one: one.start_seconds)
        pieces = tuple(
            Piece(start_seconds=one.start_seconds, seconds=one.seconds or 0, focus=one.focus or (0.5, 0.5))
            for one in found
        )
        lengths = [f"{piece.seconds:.1f}" for piece in pieces]
        says = f"It is made of {len(pieces)} pieces of one film, of {', '.join(lengths[:-1])} and {lengths[-1]} seconds."
        checks = _of_all(found)
        return replace(
            found[0],
            good=all(one.good for one in found),
            reason=next((one.reason for one in found if one.reason), ""),
            seconds=_seconds(found),
            pieces=pieces,
            checks=(*checks, _check("pieces", "pass", says)),
        )

    def _not_enough(self) -> Verdict:
        looked = tuple(self._seen.values())
        if not looked and self._measured:
            return verdict_of(self._measured)
        there = f"Only {_seconds(self._good):.1f} of the {self._needed:.1f} seconds that are needed were found in it"
        if not looked:
            return verdict_of([_check("long_enough", "fail", f"{there}, in scenes of at least 2 seconds.")])
        judged = [one for one in looked if one.judged]
        wrong = [one for one in judged if not one.matches]
        says = f"{there}, after {len(looked)} pictures were looked at. {other_than_asked(wrong)}".strip()
        # An eye that would judge none of them has not said no.
        return verdict_of([_check("shows_what_was_asked", "fail" if judged else "not_checked", says, "eye")])


def _places(scene: Stretch) -> list[_Place]:
    start, end = scene
    count = max(1, round((end - start) / LONGEST_PIECE))
    each = (end - start) / count
    return [_Place(start + at * each, start + (at + 1) * each, scene) for at in range(count)]


def _seconds(found: Sequence[Verdict]) -> float:
    return sum(one.seconds or 0 for one in found)


def _is_only_doubtful(found: Verdict) -> bool:
    harm = next((check for check in found.checks if check.name == NOBODY_IS_HARMED), None)
    return harm is not None and harm.status == "not_checked" and found.reason == harm.says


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
