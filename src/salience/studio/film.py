"""Finding the few pieces of a film that make up a shot.

A documentary changes its picture every few seconds, so a long shot is hardly ever there in one piece. An editor would
put some short ones together, and so does this. Each piece lies inside one scene and is proved like a whole shot.

Every film is looked through once: a picture of each scene is described, whatever is wanted, and that is kept with the
film's hash. Which scenes to prove is then read from the descriptions, for this shot and for every later one.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from itertools import batched
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, ValidationError

from salience.shared.wording import listed
from salience.studio.bench import Step, Trouble
from salience.studio.contracts import Check
from salience.studio.edit.measure import check_clip, cuts, dissolves, facts, pictures
from salience.studio.edit.shots import file_sha256
from salience.studio.eyes import MOST_FOR_A_SHOT, NoMoreLooks, Seen, eyes_of, harm_check, look_at_all, other_than_asked
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.names import is_not_the_thing, real
from salience.studio.orders import named_check
from salience.studio.production import SCENES_IN_DOUBT, Piece, Production, is_a_doubt
from salience.studio.proving import Wish, prove_stretch, verdict_of
from salience.studio.search import pick, shared
from salience.studio.takes import Verdict

SHORTEST_PIECE, LONGEST_PIECE = 2.0, 6.0  # seconds
MOST_PIECES = 4
KEPT_SECONDS = 0.5  # beyond what a shot needs, for a line that becomes a little longer
_ALIKE_WORDS = 2  # that a description has in common with a wish
_MOST_TRIED = 2  # scenes that are proved in vain in one film
_MOST_PLACES = 16  # of one film that are described
_TOGETHER = 8  # pictures in one question
_LONGEST_PLACE = 12.0  # seconds; a longer scene can show something else later on
_EDGE_SECONDS = 0.1  # left out beside a cut
_TOUCHING_SECONDS = 0.05  # between two pieces that go on from one another; two scenes are further apart
_BY_WEIGHT = {"pass": 0, "not_checked": 1, "fail": 2}

Stretch = tuple[float, float]  # start and end


class Place(BaseModel):
    """A scene of a film, or a part of a long one, with what its middle picture shows."""

    model_config = ConfigDict(frozen=True)

    start: float
    end: float
    seen: Seen
    # What its proof found against it, whatever was wanted: "doubt" when only a person may take it, "no" for everyone, and
    # "harm" for the whole film, in this video and every other.
    against: Literal["", "doubt", "no", "harm"] = ""
    # The longest part of it in which every picture of a proof was free of harm. An eye is unsure of another second of the
    # same scene as if by chance, so what was cleared stays cleared: only harm that is seen counts against it.
    cleared: Stretch | None = None

    @property
    def is_harmful(self) -> bool:
        return self.seen.is_harmful or self.against == "harm"

    @property
    def middle(self) -> float:
        return (self.start + self.end) / 2


class _Notes(BaseModel):
    places: tuple[Place, ...]


def _write(kept: Path, places: Sequence[Place]) -> None:
    kept.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    half = kept.with_name(f".{uuid4().hex}")
    half.write_text(_Notes(places=tuple(places)).model_dump_json(), encoding="utf-8")
    os.replace(half, kept)


def may_be_shown(place: Place, *, a_person_decides: bool) -> bool:
    """Whether what is known of a scene leaves it open."""
    if place.is_harmful or place.against == "no":
        return False
    return a_person_decides or place.cleared is not None or not (place.seen.is_doubtful or place.against == "doubt")


def notes_on(step: Step, video: Production, sha256: str) -> tuple[Place, ...] | None:
    """What is kept of a film that was looked through before, or None."""
    with suppress(OSError, ValidationError):
        return _Notes.model_validate_json(_kept_at(step, video, sha256).read_bytes()).places
    return None


def _kept_at(step: Step, video: Production, sha256: str) -> Path:
    key = hashlib.sha256(json.dumps([sha256, eyes_of(step, video), _MOST_PLACES]).encode()).hexdigest()
    return step.bench.folder / "films" / f"{key}.json"


async def places_in(step: Step, video: Production, path: Path) -> tuple[Place, ...]:
    """The scenes of a film with what they show, in its order: the longest ones, when there are many. It is looked
    through once, and what was seen is kept."""
    sha256 = await asyncio.to_thread(file_sha256, path)
    kept = _kept_at(step, video, sha256)
    async with step.bench.locks.setdefault(f"film:{sha256}", asyncio.Lock()):
        if (places := notes_on(step, video, sha256)) is not None:
            return places
        await step.pulse.doing("Looking through a new film.")
        lasts = (await facts(step.media, path)).seconds
        changes, slow = await asyncio.gather(cuts(step.media, path), dissolves(step.media, path))
        parts = [part for scene in scenes_of(changes, lasts, SHORTEST_PIECE, slow) for part in _parts(scene)]
        parts = sorted(sorted(parts, key=lambda part: part[0] - part[1])[:_MOST_PLACES])
        if not parts:
            return ()
        async with step.scratch() as folder:
            shown = await pictures(step.media, path, [(start + end) / 2 for start, end in parts], folder)
            looks = [
                look
                for some in batched(shown, _TOGETHER)
                for look in await look_at_all(step, video, some, "", folder)
            ]
        # Writing is told of all the pictures together, so it says nothing of one scene. Its proof looks for that.
        places = tuple(
            Place(start=start, end=end, seen=look.seen.model_copy(update={"overlay": "unclear"}))
            for (start, end), look in zip(parts, looks, strict=True)
            if look.seen.shows or look.seen.is_harmful  # the others got no answer, and nobody knows what they show
        )
        if not places:
            raise Trouble("The tool that looks at pictures gave no answer about this film.")
        if (theirs := notes_on(step, video, sha256)) is not None:
            return theirs  # another worker was faster, and may have found something against a scene already
        _write(kept, places)
        return places


async def _note_against(
    step: Step, video: Production, path: Path, place: Place, against: Literal["doubt", "no", "harm"]
) -> None:
    """Keep what a proof found against a scene, so that no later shot tries it in vain."""
    sha256 = await asyncio.to_thread(file_sha256, path)
    async with step.bench.locks.setdefault(f"film:{sha256}", asyncio.Lock()):
        places = notes_on(step, video, sha256) or ()
        new = [
            one.model_copy(update={"against": against}) if (one.start, one.end) == (place.start, place.end) else one
            for one in places
        ]
        if new:
            _write(_kept_at(step, video, sha256), new)


async def _note_cleared(step: Step, video: Production, path: Path, place: Place, clear: Stretch) -> None:
    """Keep the part of a scene that a proof found free of harm, when it is the longest so far."""
    sha256 = await asyncio.to_thread(file_sha256, path)
    async with step.bench.locks.setdefault(f"film:{sha256}", asyncio.Lock()):
        places = notes_on(step, video, sha256) or ()
        new = [
            one.model_copy(update={"cleared": clear})
            if (one.start, one.end) == (place.start, place.end) and _lasts(one.cleared) < _lasts(clear)
            else one
            for one in places
        ]
        if new:
            _write(_kept_at(step, video, sha256), new)


def cleared_mark(step: Step, video: Production, item: str) -> Path:
    """What is there when a still picture was free of harm each time it was looked at for a video of this shape. As with
    the seconds of a film, a later doubt about it then says nothing, and only harm that is seen does."""
    what = f"{item} {video.settings.aspect}"
    return _kept_at(step, video, hashlib.sha256(what.encode()).hexdigest()).with_suffix(".clear")


def _lasts(one: Stretch | None) -> float:
    return one[1] - one[0] if one is not None else 0.0


def scenes_of(changes: Sequence[float], length: float, least: float, taken: Sequence[Stretch] = ()) -> list[Stretch]:
    """The parts of a film without a cut, and without what is `taken`, that last at least so long."""
    edges = [0.0, *changes, length]
    scenes = [
        (start + (_EDGE_SECONDS if start else 0), end - (_EDGE_SECONDS if end < length else 0))
        for start, end in zip(edges, edges[1:], strict=False)
    ]
    return _free(scenes, least, taken)


def _free(scenes: Sequence[Stretch], least: float, taken: Sequence[Stretch]) -> list[Stretch]:
    for from_, to in taken:
        halves = [part for start, end in scenes for part in ((start, min(end, from_)), (max(start, to), end))]
        scenes = [(start, end) for start, end in halves if start < end]
    return [(start, end) for start, end in scenes if end - start >= least]


def _parts(scene: Stretch) -> list[Stretch]:
    start, end = scene
    count = math.ceil((end - start) / _LONGEST_PLACE - 1e-6)
    each = (end - start) / count
    return [(start + at * each, start + (at + 1) * each) for at in range(count)]


@dataclass(frozen=True)
class Film:
    """One film that is looked through for one shot. `taken` are the parts that other shots show, and `kept` the pieces
    that this one shows already."""

    wish: Wish
    needed: float
    taken: Sequence[Stretch] = ()
    kept: Sequence[Verdict] = ()

    async def pieces(self) -> Verdict:
        """The film judged for the shot, with the pieces that fill it."""
        wish, good, doubtful = self.wish, list(self.kept), list[Verdict]()
        places = await places_in(wish.step, wish.video, wish.path)
        wish.looks.seen.extend(place.seen for place in places)
        if any(place.is_harmful for place in places):
            harmful = [place.seen.model_copy(update={"harm": "seen"}) for place in places if place.is_harmful]
            return verdict_of([harm_check(harmful)])
        decides = wish.step.a_person_decides
        safe = [place for place in places if may_be_shown(place, a_person_decides=decides)]
        chosen = [safe[at] for at in await pick(wish.step, wish.video, wish.wanted, [one.seen.shows for one in safe])]
        # A small model points at one of several that would do. What was cleared before costs least to try.
        alike = [one for one in safe if one.cleared is not None and shared(one.seen.shows, wish.wanted) >= _ALIKE_WORDS]
        chosen += [one for one in alike if one not in chosen]
        of_the_news: list[Place] = []
        if wish.news is not None:
            # The film is of what is spoken of, so any scene of it will do that shows more than lettering: one that was
            # cleared before anything else, and the others where none was described as what is wanted.
            of_the_news = [one for one in safe if one.seen.made != "drawn" and not is_not_the_thing(one.seen.shows)]
            of_the_news = [one for one in of_the_news if one not in chosen and (one.cleared is not None or not chosen)]
            chosen = [*chosen, *of_the_news]
        # What nobody has to answer for comes first, and then what fills the shot alone.
        fills = [any(b - a >= self.needed for a, b in _free([(one.start, one.end)], 0, self.taken)) for one in chosen]
        order = sorted(
            range(len(chosen)),
            key=lambda at: (chosen[at].cleared is None, chosen[at].seen.is_doubtful, not fills[at]),
        )
        chosen = [chosen[at] for at in order]
        failed: list[Verdict] = []
        gives_up, shows_the_news = "", False
        used: list[Stretch] = [_stretch(one) for one in good]
        for place in chosen:
            while True:  # a long scene can give more than one piece
                both = [*good, *doubtful]
                missing = self.needed - _seconds(both)
                parts = _free([(place.start, place.end)], SHORTEST_PIECE, [*self.taken, *used])
                sure = _free([place.cleared], SHORTEST_PIECE, [*self.taken, *used]) if place.cleared else []
                is_open = decides or not (place.seen.is_doubtful or place.against == "doubt")
                parts = [*sure, *parts] if is_open else sure
                if missing <= 0 or not parts or len(both) >= MOST_PIECES or len(failed) >= _MOST_TRIED:
                    break
                if not wish.step.may_look_on:
                    gives_up = "There was no time left to look at more of it."
                    break
                part = parts[0]
                try:
                    goes_on = any(part[0] == end for _, end in used)  # without a jump, where its scene gave a piece already
                    found = await self._proved(place, part, missing, goes_on, place in of_the_news, bool(sure))
                except NoMoreLooks:
                    gives_up = f"No more than {MOST_FOR_A_SHOT} pictures are looked at for one shot, over all films."
                    break
                if any(one.is_harmful for one in wish.looks.seen):
                    await _note_against(wish.step, wish.video, wish.path, place, "harm")
                    return verdict_of([harm_check(wish.looks.seen)])
                if found.good:
                    good.append(found)
                    shows_the_news = shows_the_news or place in of_the_news
                    if not sure:
                        await _note_cleared(wish.step, wish.video, wish.path, place, _stretch(found))
                elif decides and is_a_doubt(found.checks, found.reason):
                    doubtful.append(found)
                else:
                    failed.append(found)
                    if against := _whatever_is_wanted(found):
                        await _note_against(wish.step, wish.video, wish.path, place, against)
                    break
                used.append(_stretch(found))
            if gives_up:
                break
        both = [*good, *doubtful]
        if _seconds(both) >= self.needed:
            whole = _put_together(both)
            if shows_the_news and wish.news is not None:
                whole = replace(whole, checks=(*whole.checks, named_check(wish.news, wish.title)))
            return whole
        return self._not_enough(both, places, chosen, failed, gives_up)

    async def _proved(self, place: Place, part: Stretch, missing: float, goes_on: bool, is_of_the_news: bool, is_cleared: bool
    ) -> Verdict:
        """One piece around the picture that was described, as long as the shot needs it."""
        wish, (start, end) = self.wish, part
        wish = replace(wish, is_cleared=is_cleared)
        if is_of_the_news and wish.news is not None:
            wish = replace(wish, wanted=real(wish.news))
        length = min(end - start, LONGEST_PIECE, max(SHORTEST_PIECE, missing + KEPT_SECONDS))
        if is_cleared and length <= end - start <= LONGEST_PIECE + KEPT_SECONDS:
            length = end - start  # just what was looked at then, so that the same pictures are shown to the eye
        elif missing > LONGEST_PIECE and end - start >= missing:
            # It takes more than one piece, and this scene has them all: they follow each other from its beginning.
            length = missing / math.ceil(missing / LONGEST_PIECE)
        elif not goes_on:
            start = min(max(start, place.middle - length / 2), end - length)
        # In whole milliseconds, so that the same seconds are the same pictures the next time too, which costs no question.
        start, length = round(start, 3), round(length, 3)
        measured = await check_clip(
            wish.step.media, wish.path, start_seconds=start, seconds=length, needs_motion=wish.must_move
        )
        if any(check.status != "pass" for check in measured):
            return verdict_of(measured)
        return await prove_stretch(wish, start, length, measured=measured, seen={place.middle: place.seen})

    def _not_enough(
        self,
        both: Sequence[Verdict],
        places: Sequence[Place],
        chosen: Sequence[Place],
        failed: Sequence[Verdict],
        gives_up: str,
    ) -> Verdict:
        there = f"Only {_seconds(both):.1f} of the {self.needed:.1f} seconds that are needed were found in it"
        if not places:
            return verdict_of([_check("long_enough", "fail", f"{there}, in scenes of at least 2 seconds.")])
        in_doubt = [place for place in places if place.seen.is_doubtful]
        told = [f"{there}, after its {len(places)} longest scenes were looked at.", gives_up]
        if failed:
            told.append(failed[0].reason)
        elif not chosen:
            told.append(other_than_asked([place.seen for place in places]))
        if in_doubt and not self.wish.step.a_person_decides:
            told.append(f"In {len(in_doubt)} of them harm could not be ruled out.")
        says = cut_to_a_sentence(" ".join(filter(None, told)))
        # What is in doubt has not said no, and neither has a limit.
        doubts = any(is_a_doubt(one.checks, one.reason) for one in failed) or (bool(in_doubt) and not chosen)
        # Neither has an eye that would not judge what was picked.
        unjudged = any(check.says == one.reason and check.status == "not_checked" for one in failed for check in one.checks)
        status = "not_checked" if doubts or unjudged or gives_up else "fail"
        found = verdict_of([_check("shows_what_was_asked", status, says, "eye")])
        return replace(found, checks=(*found.checks, SCENES_IN_DOUBT)) if doubts else found


def _put_together(found: Sequence[Verdict]) -> Verdict:
    # In the order of the film. Those that are framed alike stand together, so that the framing changes only once.
    first = min(found, key=lambda one: one.start_seconds).framing
    found = sorted(found, key=lambda one: (one.framing != first, one.start_seconds))
    pieces = _joined(found)
    lengths = [f"{piece.seconds:.1f}" for piece in pieces]
    says = f"It is made of {len(pieces)} pieces of one film, of {listed(lengths)} seconds."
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


# The findings that say something of a scene itself, and not of how it fits a wish.
_OF_THE_SCENE = ("no_foreign_lettering", "is_filmed", "moves_by_itself", "not_frozen", "not_black", "no_cut_inside")


def _whatever_is_wanted(found: Verdict) -> Literal["", "doubt", "no"]:
    wrong = next((check for check in found.checks if check.says == found.reason), None)
    if is_a_doubt(found.checks, found.reason):
        return "doubt"
    return "no" if wrong is not None and wrong.status == "fail" and wrong.name in _OF_THE_SCENE else ""


def _stretch(one: Verdict) -> Stretch:
    return one.start_seconds, one.start_seconds + (one.seconds or 0)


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
