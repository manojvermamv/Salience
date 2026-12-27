"""Where every shot and line of a production is in time."""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate

from salience.studio.parts import line_part, shot_part
from salience.studio.tried import Take, current_take
from salience.studio.wanted import SHORTEST_SHOT_SECONDS, Line, Pace, Production

# How long nothing is said after a line. This is what the pace decides, so changing it makes nothing out of date.
_PAUSE_MS: dict[Pace, int] = {"calm": 500, "steady": 300, "brisk": 150}
_END_MS = 1200  # that the last picture stays after the last word
_WORDS_A_SECOND = 2.4
_WIDE_LETTERS_A_SECOND = 5  # Chinese, Japanese and Korean, which are not counted in words
_FASTEST_SPEECH_PERCENT = 200


@dataclass(frozen=True)
class ShotPlace:
    shot_id: str
    start_frame: int
    frames: int


@dataclass(frozen=True)
class LinePlace:
    line_id: str
    start_ms: int
    end_ms: int
    measured: bool  # False while the line was not spoken yet, so its length is an estimate


@dataclass(frozen=True)
class Timeline:
    """Where every shot and line is. Or neither, and `why_not` as a sentence for a person."""

    fps: int
    shots: tuple[ShotPlace, ...] = ()
    lines: tuple[LinePlace, ...] = ()
    why_not: str | None = None
    # How much faster the speech must be to fit, 1.08 for 8% faster. None when it fits, or when no speed would help.
    speed_to_fit: float | None = None

    @property
    def seconds(self) -> float:
        return sum(shot.frames for shot in self.shots) / self.fps


def says_shorter(ordered: float, seconds: float) -> str | None:
    """What whoever ordered a video has to know when it is clearly shorter than that; None when it is not."""
    if seconds >= ordered * 0.85:
        return None
    return (
        f"It is {round(seconds)} seconds long and not {round(ordered)} as ordered: there was no more that is checked, "
        "fits and can be spoken clearly, and nobody looks at seconds in which nothing is told."
    )


def timeline(production: Production, takes: Sequence[Take], *, fps: int = 30, speed: float = 1) -> Timeline:
    """Where everything is, with the takes that count now. The shots together last as long as the intent says, or only
    as long as what is said once all of that is spoken: nobody looks at seconds in which nothing is told.

    Every shot lasts at least 1.5 seconds. What is said over it runs on over the shots after it that have no line of
    their own, unless it is said in the picture, and together they last as long as that. The rest of the time goes to the shots
    by their wished `seconds`, so they last exactly that when their wishes add up. The clips that are already there are
    kept inside their lengths, so that a change elsewhere does not ask for new ones. When all of them together are too
    short, one shot gets all that is missing. So a shot whose clip is shorter than its place here has to be made again:
    that one, and any whose words need more than its clip has. `speed` is how fast the lines that are not spoken yet are
    going to be; a take says itself how long it lasts.
    """
    shots, lasts = production.shots, production.intent.duration_seconds
    if not shots:
        return Timeline(fps, why_not="The video has no shots yet.")
    total = lasts * fps
    shortest = math.ceil(SHORTEST_SHOT_SECONDS * fps)
    usual = _PAUSE_MS[production.settings.pace]
    if len(shots) * shortest > total:
        return Timeline(
            fps,
            why_not=f"{len(shots)} shots of at least {SHORTEST_SHOT_SECONDS} seconds each do not fit "
            f"into {lasts} seconds.",
        )
    speech = {line.line_id: _speech_ms(production, line, takes, speed) for line in production.lines}
    over = _over_each_shot(production, {line_id: ms for line_id, (ms, _) in speech.items()})

    def needs(spoken: tuple[list[int], int], pause: int, percent: int = 100) -> int:
        """The frames a shot needs, with this pause after every line and speech at this speed."""
        said, shared_by = spoken
        whole = sum(ms * 100 + pause * percent for ms in said) * fps
        return max(shortest, _ceil_divide(whole, 1000 * percent * shared_by))

    after = 0  # pictures that the last shot has for itself, once it is known when the last word is said
    if speech and all(measured for _, measured in speech.values()):
        after = _ceil_divide(_END_MS * fps, 1000)
        total = min(total, sum(needs(spoken, usual) for spoken in over) + after)
    least = [needs(spoken, 0) for spoken in over]
    if sum(least) > total:
        faster = range(101, _FASTEST_SPEECH_PERCENT + 1)
        fits = next((percent for percent in faster if sum(needs(s, 0, percent) for s in over) <= total), None)
        return Timeline(
            fps,
            why_not=f"With at least {SHORTEST_SHOT_SECONDS} seconds for each shot, what is said needs "
            f"{_at_least(sum(least), fps)} seconds, but the video lasts {lasts} seconds.",
            speed_to_fit=fits / 100 if fits is not None else None,
        )
    kept = [current_take(production, shot_part(shot.shot_id), takes) for shot in shots]
    lengths = [None if take is None or take.seconds is None else int(round(take.seconds * fps, 6)) for take in kept]
    too_short = _choice_too_short(production, lengths, least, shortest, total, fps)
    if too_short is not None:
        return Timeline(fps, why_not=too_short)
    # A clip that cannot hold what is said over it holds its shot to nothing: it has to be made again anyway.
    ends = [length if length is not None and length >= need else None for length, need in zip(lengths, least)]

    def pauses(usual: int) -> list[int]:
        """The usual pause for each shot, closed as far as its clip asks for."""
        shorter = range(usual, -1, -10)
        each = [
            next(ms for ms in shorter if end is None or needs(spoken, ms) <= end) for spoken, end in zip(over, ends)
        ]
        # Shots that share a line share its pauses too.
        at = 0
        while at < len(each):
            shared_by = over[at][1]
            each[at : at + shared_by] = [min(each[at : at + shared_by])] * shared_by
            at += shared_by
        return each

    # Without any pause everything fits, as was checked above.
    each = (pauses(most) for most in range(usual, -1, -10))
    pause, needed = next(
        (pause, needed)
        for pause in each
        if sum(needed := [needs(spoken, ms) for spoken, ms in zip(over, pause)]) <= total
    )
    room = total - sum(needed) if ends[-1] is None else min(total - sum(needed), ends[-1] - needed[-1])
    needed[-1] += min(after, max(0, room))
    frames = _lengths(production, total, needed, ends, kept)
    return _placed(production, frames, speech, pause, fps)


def _over_each_shot(production: Production, speech: Mapping[str, int]) -> list[tuple[list[int], int]]:
    """What is said over each shot, in milliseconds for each line, and how many shots share it: the one that it begins
    with and those after it without a line of their own. Whoever is seen speaking has to be seen to the end."""
    with_lines = {line.shot_id for line in production.lines}
    seen_speaking = {line.shot_id for line in production.lines if line.in_picture}
    groups: list[list[str]] = []
    for shot in production.shots:
        if shot.shot_id in with_lines or not groups or groups[-1][0] not in with_lines - seen_speaking:
            groups.append([])
        groups[-1].append(shot.shot_id)
    found = []
    for group in groups:
        said = [speech[line.line_id] for line in production.lines if line.shot_id == group[0]]
        found += [(said, len(group))] * len(group)
    return found


def _lengths(
    production: Production,
    total: int,
    needed: Sequence[int],
    ends: Sequence[int | None],
    kept: Sequence[Take | None],
) -> list[int]:
    """The frames of each shot, with as few clips to make again as possible. `ends` are the clips' own lengths."""
    wishes = [Fraction(shot.seconds) for shot in production.shots]
    wished = _shared(total, wishes, needed, [total] * len(wishes))
    if all(end is None or frames <= end for frames, end in zip(wished, ends)):
        return wished
    # What is missing goes to clips that have room, while the other shots stay as long as was wished.
    most = [frames if end is None else end for frames, end in zip(wished, ends)]
    if sum(most) >= total:
        return _shared(total, wishes, needed, most)
    # Then to shots that have to be made anyway. Then to one that is made again: the one that cost least, or has least.
    growing = [number for number, end in enumerate(ends) if end is None]
    if not growing:
        costs = [
            ((take.charged_micros or 0) if take else 0, end or 0, number)
            for number, (shot, take, end) in enumerate(zip(production.shots, kept, ends))
            if shot.chosen is None
        ]
        growing = [min(costs)[2]]
    least = [needed[n] if n in growing else most[n] for n in range(len(most))]
    return _shared(total, wishes, least, [total if n in growing else most[n] for n in range(len(most))])


def _placed(
    production: Production,
    frames: Sequence[int],
    speech: dict[str, tuple[int, bool]],
    pauses: Sequence[int],
    fps: int,
) -> Timeline:
    starts = list(accumulate(frames, initial=0))
    places: list[LinePlace] = []
    for shot, start, pause in zip(production.shots, starts, pauses):
        at = start * 1000 // fps
        for line in production.lines:
            if line.shot_id == shot.shot_id:
                milliseconds, measured = speech[line.line_id]
                places.append(LinePlace(line.line_id, at, at + milliseconds, measured))
                at += milliseconds + pause
    shots = tuple(
        ShotPlace(shot.shot_id, start, length) for shot, start, length in zip(production.shots, starts, frames)
    )
    return Timeline(fps, shots, tuple(places))


def _choice_too_short(
    production: Production, lengths: Sequence[int | None], needed: Sequence[int], shortest: int, total: int, fps: int
) -> str | None:
    """Why the takes a person chose cannot fill their shots. Only a person can put that right."""
    chosen = [length if shot.chosen is not None else None for shot, length in zip(production.shots, lengths)]
    for number, (length, need) in enumerate(zip(chosen, needed), 1):
        if length is not None and length < need:
            if need == shortest:
                return (
                    f"The take chosen for shot {number} lasts {_at_most(length, fps)} seconds, "
                    f"but a shot lasts at least {SHORTEST_SHOT_SECONDS} seconds."
                )
            return (
                f"The take chosen for shot {number} lasts {_at_most(length, fps)} seconds, "
                f"but what is said over it needs {_at_least(need, fps)} seconds."
            )
    known = [length for length in chosen if length is not None]
    if len(known) == len(chosen) and sum(known) < total:
        together = _at_most(sum(known), fps)
        return f"The chosen takes last {together} seconds together, but the video lasts {total / fps:g} seconds."
    return None


def _shared(total: int, wishes: Sequence[Fraction], least: Sequence[int], most: Sequence[int]) -> list[int]:
    """Whole numbers that add up to `total`, in proportion to the wishes as far as the limits allow.

    The limits must allow it: `least` adds up to no more than `total`, and `most` to no less.
    """
    held: dict[int, int] = {}
    while True:
        free = [n for n in range(len(wishes)) if n not in held]
        rest = total - sum(held.values())
        weight = sum(wishes[n] for n in free)
        shares = {n: rest * wishes[n] / weight for n in free}
        within = {n: min(max(share, Fraction(least[n])), Fraction(most[n])) for n, share in shares.items()}
        # Too much was given or taken by the limits as a whole. The ones that did it stay where they are.
        off = sum(within.values()) - rest
        if off == 0:
            break
        held |= {n: int(within[n]) for n in free if (within[n] > shares[n] if off > 0 else within[n] < shares[n])}
    whole = held | {n: math.floor(share) for n, share in within.items()}
    missing = total - sum(whole.values())
    for n in sorted(within, key=lambda n: whole[n] - within[n])[:missing]:
        whole[n] += 1
    return [whole[n] for n in range(len(wishes))]


def _speech_ms(production: Production, line: Line, takes: Sequence[Take], speed: float) -> tuple[int, bool]:
    """How long a line takes to say, and whether that was measured."""
    take = current_take(production, line_part(line.line_id), takes)
    if take is not None and take.seconds is not None:
        return math.ceil(round(take.seconds * 1000, 3)), True
    wide = sum(unicodedata.east_asian_width(letter) in "WF" for letter in line.text)
    words = len("".join(" " if unicodedata.east_asian_width(c) in "WF" else c for c in line.text).split())
    return math.ceil(1000 * (words / _WORDS_A_SECOND + wide / _WIDE_LETTERS_A_SECOND) / speed), False


def _at_most(frames: int, fps: int) -> float:
    """Seconds to show to a person, rounded so that too short never looks long enough."""
    return frames * 10 // fps / 10


def _at_least(frames: int, fps: int) -> float:
    return _ceil_divide(frames * 10, fps) / 10


def _ceil_divide(number: int, by: int) -> int:
    return -(-number // by)
