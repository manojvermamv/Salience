"""Finding the few pieces of a film that make up a shot.

A documentary changes its picture every few seconds, so a long shot is hardly ever there in one piece. An editor would
put some short ones together, and so does this. Each piece lies inside one scene and is proved like a whole shot.

Every picture that the eye looks at costs many seconds. So a scene is measured before it is looked at, the scenes that
look like one that showed it come first, and a film is given up when it has not given a piece for a while.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise

from salience.studio.contracts import Check
from salience.studio.edit.measure import change, check_clip, looks
from salience.studio.eyes import MOST_FOR_A_SHOT, NoMoreLooks, Seen, harm_check, other_than_asked
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.production import SCENES_IN_DOUBT, Framing, Piece, is_a_doubt
from salience.studio.proving import Crops, Focus, Wish, prove_stretch, verdict_of, wrong_with
from salience.studio.takes import Verdict

SHORTEST_PIECE, LONGEST_PIECE = 2.0, 5.0  # seconds
MOST_PIECES = 4
# A film is given up after so many pictures in vain since the last piece. A fixed number for the whole film gave up a
# real one with 10.8 of 11.1 seconds found, and spent too much on one that had nothing to do with the wish.
MOST_IN_VAIN = 8
IN_VAIN_WHEN_NAMED = 20  # when its title names the wish: a few short scenes of it can be among many others
_MOST_PICTURES = 40  # in any case; a piece that was begun before that is proved to its end
_MOST_PLACES = 200  # of a very long film that are looked through, evenly spread
_NEAR_ENOUGH = 0.25  # seconds between a right and a wrong picture, when what lies between is looked for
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

    def __init__(
        self, wish: Wish, needed: float, scenes: Sequence[Stretch], kept: Sequence[Verdict] = ()
    ) -> None:
        """`kept` are pieces that were proved before, and `scenes` have nothing of them."""
        self._wish, self._needed = wish, needed
        self._left = _evenly([place for scene in scenes for place in _places(scene)], _MOST_PLACES)
        self._looks: dict[_Place, bytes] = {}  # their colours
        self._answers: dict[_Place, bool] = {}  # whether what was looked at showed it
        self._seen: dict[float, Seen] = {}  # every whole picture, by its moment
        self._crops: Crops = {}  # and every one that was looked at as the video crops it
        self._good: list[Verdict] = list(kept)
        self._doubtful: list[Verdict] = []  # nothing else is wrong with them
        self._most_in_vain = IN_VAIN_WHEN_NAMED if wish.is_named else MOST_IN_VAIN
        self._in_vain = 0  # whole pictures since the last piece that did not show it
        self._gives_up = ""  # why no more is looked at
        self._in_doubt: set[Stretch] = set()  # scenes that show it and were left out for a doubt about harm
        self._cut_off: set[Stretch] = set()  # scenes that show it, but not in the part that the video keeps
        self._measured: Sequence[Check] = ()  # of the last one that did not pass
        self._complete: list[Verdict] = []  # the last pieces that filled the shot
        self._only_cropped: list[Verdict] = []  # those that could not be proved whole

    async def pieces(self) -> Verdict:
        """The film judged for the shot, with the pieces that fill it."""
        wish = self._wish
        colours = await looks(wish.step.media, wish.path, [place.middle for place in self._left])
        self._looks = dict(zip(self._left, colours, strict=True))
        try:
            while True:
                # In a thread, since all places are compared with each other, and other work must go on.
                while _seconds(self._good) < self._needed and self._may_go_on():
                    if (place := await asyncio.to_thread(self._next)) is None:
                        break
                    self._left.remove(place)
                    await self._try(place)
                    if any(one.is_harmful for one in wish.looks.seen):
                        return verdict_of([harm_check(wish.looks.seen)])
                found = self._good if _seconds(self._good) >= self._needed else self._with_doubtful()
                if _seconds(found) < self._needed:
                    break
                self._complete = found
                cropped = [one for one in found if one.framing == "fill" and one not in self._only_cropped]
                if not cropped or all(one.framing == "fill" for one in found):
                    return self._put_together(found)
                await self._show_whole(cropped[0])
                if any(one.is_harmful for one in wish.looks.seen):
                    return verdict_of([harm_check(wish.looks.seen)])
        except NoMoreLooks:
            self._gives_up = f"No more than {MOST_FOR_A_SHOT} are looked at for one shot, over all films."
            if any(one.is_harmful for one in wish.looks.seen):
                return verdict_of([harm_check(wish.looks.seen)])
        # Better a shot with two framings than none.
        is_done = _seconds(self._complete) >= self._needed
        return self._put_together(self._complete) if is_done else self._not_enough()

    def _with_doubtful(self) -> list[Verdict]:
        """Only a person can answer for those with a doubt, so no more of them come in than are needed."""
        both = list(self._good)
        for one in sorted(self._doubtful, key=lambda one: -(one.seconds or 0)):
            if len(both) < MOST_PIECES and _seconds(both) < self._needed:
                both.append(one)
        return both

    def _may_go_on(self) -> bool:
        looked = len(self._wish.looks.seen)
        if _seconds(self._with_doubtful()) >= self._needed and looked >= _MOST_IN_DOUBT:
            return False
        if self._in_vain >= self._most_in_vain:
            self._gives_up = f"No more are looked at after {self._most_in_vain} in vain."
        elif looked >= _MOST_PICTURES:
            self._gives_up = f"No more than {_MOST_PICTURES} are looked at in one film."
        return not self._gives_up

    def _next(self) -> _Place | None:
        """The place that is most likely to show it: one that looks like one that did, or else unlike those that did
        not. The first is one that many others look like, since a film comes back to what it is about. What would leave
        too much for the pieces after it is not tried."""
        proved = [*self._good, *self._doubtful]
        have = proved if len(proved) < MOST_PIECES else self._good
        slots, missing = MOST_PIECES - len(have), max(SHORTEST_PIECE, self._needed - _seconds(have))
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
        before = len(self._seen)
        beside = self._beside(place)
        focus = beside[0].focus if beside and self._wish.is_cropped else None
        framing: Framing | None = None
        if self._wish.may_be_whole:
            # One shot has one framing, so once a piece is shown whole no crop is tried any more.
            is_whole = any(one.framing == "whole" for one in (*self._good, *self._doubtful))
            if is_whole or len({one.focus for one in beside}) > 1:
                framing, focus = "whole", None
        elif self._wish.is_cropped and len({one.focus for one in beside}) > 1:
            return  # it would lead from one part of the picture to another within one scene
        found = await self._cut_down(place, place.start, place.end, focus, framing)
        middle = self._seen.get(place.middle)
        if framing == "whole" and not beside and _loses_it(found) and middle is not None and middle.shows_it:
            # A shot with two framings is better than none, so a piece that is only right as it is cropped counts too.
            found = await self._cut_down(place, place.start, place.end, None, "fill", is_again=True)
            self._only_cropped += [found] if found is not None else []
        if self._keep(found):
            self._in_vain = 0
            return
        decides, new = self._wish.step.a_person_decides, list(self._seen.values())[before:]
        # A doubt, somebody's lettering, a scene that stands still, or a crop that loses it say nothing against the film.
        self._in_vain += sum(not one.shows_it for one in new)
        if self._wish.is_cropped and self._answers.get(place) and (found is None or found.seconds is not None):
            if decides or not any(one.is_doubtful for one in new):
                # Scenes that look like this one are most likely framed like it too.
                self._answers[place] = False
                self._cut_off.add(place.scene)

    async def _cut_down(
        self,
        place: _Place,
        start: float,
        end: float,
        focus: Focus | None,
        framing: Framing | None,
        *,
        is_again: bool = False,
    ) -> Verdict | None:
        """The verdict on a stretch, or on what is left of it without what is wrong at its edges. None when that is too
        little."""
        found = await self._proved(place, start, end, focus, framing, is_again=is_again)
        # Each new proof asks about pictures that nobody saw before, so there can be something wrong in them too.
        while found.seconds is not None:
            focus = found.focus if self._wish.is_cropped and found.framing == "fill" else None
            rest = await self._without_what_is_wrong(start, end, focus)
            if rest is None:
                break
            start, end = rest
            if end - start < SHORTEST_PIECE:
                return None
            found = await self._proved(
                place, start, end, focus, "whole" if found.framing == "whole" else None, is_again=True
            )
        return found

    def _keep(self, found: Verdict | None) -> bool:
        """Whether it is a piece, and be it one that only a person can answer for."""
        if found is not None and found.good:
            self._good.append(found)
        elif found is not None and self._wish.step.a_person_decides and is_a_doubt(found.checks, found.reason):
            self._doubtful.append(found)
        else:
            return False
        return True

    async def _show_whole(self, one: Verdict) -> None:
        """Prove a piece as a whole that was proved as it is cropped, since another one is shown whole. What the crop
        cut off was not looked at yet, but for a picture or two."""
        start, end = one.start_seconds, one.start_seconds + (one.seconds or 0)
        found = await self._cut_down(_Place(start, end, (start, end)), start, end, None, "whole", is_again=True)
        is_ruled_out = found is not None and found.seconds is None and any(one.by == "eye" for one in found.checks)
        is_a_piece = found is not None and (found.good or is_a_doubt(found.checks, found.reason))
        if not is_ruled_out and not is_a_piece:
            self._only_cropped.append(one)  # as it is cropped it is right all the same
            return
        # Lettering, a drawing or harm beside the crop says something against the piece itself.
        self._good = [other for other in self._good if other is not one]
        self._doubtful = [other for other in self._doubtful if other is not one]
        if not self._keep(found):
            self._complete = [other for other in self._complete if other is not one]

    def _beside(self, place: _Place) -> list[Verdict]:
        """The pieces that this one goes on from, or leads to."""
        return [
            one
            for one in (*self._good, *self._doubtful)
            if abs(one.start_seconds - place.end) < _TOUCHING_SECONDS
            or abs(one.start_seconds + (one.seconds or 0) - place.start) < _TOUCHING_SECONDS
        ]

    async def _proved(
        self,
        place: _Place,
        start: float,
        end: float,
        focus: Focus | None,
        framing: Framing | None,
        *,
        is_again: bool = False,
    ) -> Verdict:
        wish, length = self._wish, end - start
        measured = await check_clip(
            wish.step.media, wish.path, start_seconds=start, seconds=length, needs_motion=wish.must_move
        )
        if any(check.status != "pass" for check in measured):
            self._measured = measured
            return verdict_of(measured)
        inside = self._inside(start, end)
        # Where only the crop is right, the whole pictures are known to show something else.
        whole = [one for one in inside.values() if framing != "fill" or not one.is_wrong]
        known = (*whole, *(self._inside(start, end, focus).values() if focus is not None else ()))
        if wrong := wrong_with(known, wish.must_be_filmed, may_be_doubtful=wish.step.a_person_decides):
            return verdict_of(wrong)
        # The first question is about the picture in the middle, and the clip itself goes with it. So one answer tells
        # whether anything else about this place is worth asking.
        begin = place.middle if place.middle not in self._seen and not is_again else None
        found = await prove_stretch(
            wish,
            start,
            length,
            measured=measured,
            seen=inside,
            asked=self._seen,
            begin=begin,
            crops=self._crops,
            focus=focus,
            framing=framing,
            is_again=is_again,
        )
        if place not in self._looks:
            return found  # it was a piece already
        first = self._seen[place.middle]
        self._answers[place] = first.shows_it and not (wish.must_be_filmed and first.made == "drawn")
        # Doubt says nothing against the scenes that look like this one.
        if self._answers[place] and not wish.step.a_person_decides and is_a_doubt(found.checks, found.reason):
            self._in_doubt.add(place.scene)
        return found

    def _inside(self, start: float, end: float, focus: Focus | None = None) -> dict[float, Seen]:
        """What was seen in a stretch, by its moment: in the whole pictures, or in the part around a focus."""
        seen = self._seen
        if focus is not None:
            seen = {moment: one for (place, moment), one in self._crops.items() if place == focus}
        return {moment: one for moment, one in sorted(seen.items()) if start <= moment <= end}

    async def _without_what_is_wrong(self, start: float, end: float, focus: Focus | None) -> Stretch | None:
        """The part of a piece around its longest row of right pictures, when one of them shows something else. One
        scene can come slowly out of another, and no cut tells that. In a short piece a second of it is too much."""
        inside = [(moment, one) for moment, one in self._inside(start, end, focus).items() if one.judged]
        wrong = [moment for moment, one in inside if not one.matches]
        if not wrong:
            return None
        rows = []
        for after, before in pairwise([start - 1, *wrong, end + 1]):
            right = [moment for moment, _ in inside if after < moment < before]
            if right:
                # Where it is next to something else, it begins and ends with a picture that is known to be right.
                rows.append((start if after < start else right[0], end if before > end else right[-1], after, before))
        first, last, after, before = max(rows, key=lambda row: row[1] - row[0], default=(start, start, start, start))
        after, before = max(after, start), min(before, end)
        # More of it may be right than is known. That is looked for as long as the shot needs it.
        slots = max(1, MOST_PIECES - len(self._good))
        least = max(SHORTEST_PIECE, (self._needed - _seconds(self._good)) / slots)
        while last - first < least and before - after >= SHORTEST_PIECE:
            is_early = first - after > before - last
            moment = (after + first) / 2 if is_early else (last + before) / 2
            if max(first - after, before - last) < _NEAR_ENOUGH:
                break
            known = self._seen.get(moment) if focus is None else self._crops.get((focus, moment))
            seen = known or await self._wish.look(moment, focus)
            if focus is None:
                self._seen[moment] = seen
            else:
                self._crops[focus, moment] = seen
            if seen.is_harmful:
                break
            if is_early:
                first, after = (moment, after) if seen.shows_it else (first, moment)
            else:
                last, before = (moment, before) if seen.shows_it else (last, moment)
        return first, last

    def _put_together(self, found: Sequence[Verdict]) -> Verdict:
        # In the order of the film. When some could not be shown whole, those that are framed alike stand together, so
        # that the framing changes only once.
        first = min(found, key=lambda one: one.start_seconds).framing
        found = sorted(found, key=lambda one: (one.framing != first, one.start_seconds))
        pieces = _joined(found)
        lengths = [f"{piece.seconds:.1f}" for piece in pieces]
        lasting = f"{', '.join(lengths[:-1])} and {lengths[-1]} seconds"
        says = f"It is made of {len(pieces)} pieces of one film, of {lasting}."
        if len(pieces) == 1:
            says = f"It is one unbroken stretch of {lengths[0]} seconds."
        checks = _of_all(found, pieces)
        return replace(
            found[0],
            good=all(one.good for one in found),
            reason=next((one.reason for one in found if one.reason), ""),
            seconds=_seconds(found),
            focus=pieces[0].focus,
            pieces=pieces if len(pieces) > 1 or pieces[0].framing == "whole" else (),
            checks=(*checks, _check("pieces", "pass", says)),
        )

    def _not_enough(self) -> Verdict:
        looked = self._wish.looks.seen
        if not looked and self._measured:
            return verdict_of(self._measured)
        there = (
            f"Only {_seconds(self._with_doubtful()):.1f} of the {self._needed:.1f} seconds that are needed were found "
            "in it"
        )
        if not looked:
            says = f"{there}. {self._gives_up}" if self._gives_up else f"{there}, in scenes of at least 2 seconds."
            return verdict_of([_check("long_enough", "fail", says)])
        judged = [one for one in looked if one.judged]
        doubts, cut_off = len(self._in_doubt), len(self._cut_off)
        told = [f"{there}, after {len(looked)} pictures were looked at.", self._gives_up]
        if doubts:
            told.append(f"{_more(doubts)}, but harm in {'it' if doubts == 1 else 'them'} could not be ruled out.")
        if cut_off:
            told.append(f"{_more(cut_off)}, but not in the part that this video keeps.")
        told.append(other_than_asked([one for one in judged if not one.matches]))
        says = cut_to_a_sentence(" ".join(filter(None, told)))
        # It is a clear no only when an eye saw something else, and there was nothing left to look at. One that was in
        # doubt has not said no, and a limit says nothing about the rest of the film.
        is_else = any(one.is_wrong or one.made == "drawn" for one in judged)
        status = "fail" if is_else and not self._in_doubt and not self._gives_up else "not_checked"
        found = verdict_of([_check("shows_what_was_asked", status, says, "eye")])
        if not doubts:
            return found
        return replace(found, checks=(*found.checks, SCENES_IN_DOUBT))


def _more(scenes: int) -> str:
    return "1 more scene shows it" if scenes == 1 else f"{scenes} more scenes show it"


def _evenly(places: list[_Place], most: int) -> list[_Place]:
    return places if len(places) <= most else [places[at * len(places) // most] for at in range(most)]


def _places(scene: Stretch) -> list[_Place]:
    start, end = scene
    count = math.ceil((end - start) / LONGEST_PIECE - 1e-6)
    each = (end - start) / count
    return [_Place(start + at * each, start + (at + 1) * each, scene) for at in range(count)]


def _loses_it(found: Verdict | None) -> bool:
    """Whether a stretch failed for nothing but what it shows, somewhere in it."""
    wrong = [] if found is None else [check.name for check in found.checks if check.status != "pass"]
    return found is None or (found.seconds is not None and "shows_what_was_asked" in wrong)


def _joined(found: Sequence[Verdict]) -> tuple[Piece, ...]:
    """The pieces in the order in which they are shown. Those that touch are one, which keeps to one part of the
    picture. Where the video crops them, they were proved at the same."""
    pieces: list[Piece] = []
    for one in found:
        piece = Piece(
            start_seconds=one.start_seconds,
            seconds=one.seconds or 0,
            focus=one.focus or (0.5, 0.5),
            framing=one.framing,
        )
        before = pieces[-1] if pieces else None
        ends = before.start_seconds + before.seconds if before else 0.0
        is_next = abs(piece.start_seconds - ends) < _TOUCHING_SECONDS
        if before is None or not is_next or piece.framing != before.framing:
            pieces.append(piece)
            continue
        whole = before.seconds + piece.seconds
        if piece.focus == before.focus:
            pieces[-1] = before.model_copy(update={"seconds": whole})
            continue
        middle = [
            (a * before.seconds + b * piece.seconds) / whole for a, b in zip(before.focus, piece.focus, strict=True)
        ]
        pieces[-1] = before.model_copy(update={"seconds": whole, "focus": (middle[0], middle[1])})
    return tuple(pieces)


def _seconds(found: Sequence[Verdict]) -> float:
    return sum(one.seconds or 0 for one in found)


def _of_all(found: Sequence[Verdict], pieces: Sequence[Piece]) -> list[Check]:
    """One check for each thing that was looked at in every piece: the worst of them, told for all. They are counted as
    the video shows them, so those that touch count as one."""
    numbers = [
        next(
            number
            for number, piece in enumerate(pieces, 1)
            if -1e-3 <= one.start_seconds - piece.start_seconds < piece.seconds
        )
        for one in found
    ]
    names = dict.fromkeys(check.name for one in found for check in one.checks)
    whole = []
    for name in names:
        same = [(number, check) for number, one in zip(numbers, found, strict=True) for check in one.checks]
        same = [(number, check) for number, check in same if check.name == name]
        worst = max((check for _, check in same), key=lambda check: _BY_WEIGHT[check.status])
        says: dict[int, dict[str, None]] = {}
        for number, check in same:
            says.setdefault(number, {})[check.says] = None
        if worst.status == "pass" and len(says) > 1 and len({check.says for _, check in same}) > 1:
            told = " ".join(f"Piece {number}: {' '.join(these)}" for number, these in says.items())
            worst = worst.model_copy(update={"says": cut_to_a_sentence(told)})
        whole.append(worst)
    return whole


def _check(name: str, status: str, says: str, by: str = "studio") -> Check:
    return Check.model_validate({"name": name, "status": status, "says": says, "by": by})
