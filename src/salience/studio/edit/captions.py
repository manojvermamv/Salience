"""Captions: the script's own words, at the moments the voice says them.

What a voice reports may be spelt its own way ("five dollars" for "$5"), so it only gives the times. The words shown
always come from the script.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from itertools import accumulate, pairwise
from typing import Literal

from salience.studio.contracts import WordTime

LINE_WIDTH = 32
LINES = 2
SHORTEST_MS = 1000
LONGEST_MS = 6000
_PAUSE_MS = 700  # a silence this long parts two cues
_BLINK_MS = 300  # a shorter gap between two cues would only flicker, so the first one stays
# A word longer than a line is cut to pieces of this width, small enough to fill lines well.
_PIECE_WIDTH = LINE_WIDTH // 2


@dataclass(frozen=True)
class _Shape:
    """How large a caption is, and what it costs to part the words otherwise than they are said."""

    line_width: int = LINE_WIDTH  # letters; a word that is longer has a line of its own
    lines: int = LINES
    most_words: int | None = None
    shortest_ms: int = SHORTEST_MS
    pause_ms: int = _PAUSE_MS
    # To end in the middle of a phrase, at a pause for breath, at the end of a sentence, and where somebody else goes on.
    ends: tuple[float, float, float, float] = (4.0, 1.0, 0.0, 0.0)
    over_a_pause: float = 3.0
    over_a_sentence: float = 1.5
    one_word: float = 0.0


_LINES = _Shape()
# Groups of two to five words, parted at a breath of 150 ms: varg's `caption-styles` (vargHQ/skills, MIT) and HyperFrames'
# `captions.md` (Apache-2.0), as noted in docs/research/2026-12-26-video-projects.md, sections 2.1 and 2.2.
_POP = _Shape(
    line_width=12,  # what fits beside the buttons of an app at the size of `pop` in stage/titles.js
    most_words=5,
    shortest_ms=660,  # two words at the 0.33 seconds that varg counts for reading each
    pause_ms=150,
    # There are many groups, so one more matters less than where it ends. Only a group that nobody could read costs more
    # than one that runs over the end of a sentence.
    ends=(1.0, 0.2, 0.0, 0.0),
    over_a_pause=1.5,
    over_a_sentence=8.0,
    one_word=3.0,
)
Kind = Literal["lines", "words", "pop"]

_SENTENCE_ENDS = ".!?…。！？؟۔।"
_CLAUSE_ENDS = ",;:–—،؛、；：，"
_CLOSING = "\"'”’»)]}」』"
# Scripts that are written without spaces, so that every letter counts as a word when times are looked up.
_SPACELESS = "\u0e00-\u0eff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff"
_UNIT = re.compile(rf"[{_SPACELESS}]|[^\W_{_SPACELESS}]+")
_HAS_SPACELESS = re.compile(rf"[{_SPACELESS}]")
_AFTER_JOINT = re.compile(r"(?<=[-/?&=.,;:!。、，！？；：])")
_JOINER = "\u200d"
# The same scripts, with Burmese and Khmer. In them nobody can count words.
_UNSPACED = re.compile(rf"[{_SPACELESS}\u1000-\u109f\u1780-\u17ff]")


@dataclass(frozen=True)
class CueWord:
    """A word as the caption has it, and when it is said, counted from the start of the video."""

    text: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class Cue:
    """A caption. Its `words` are all that stands in it, in order; without spaces between them, each is a letter."""

    start_ms: int
    end_ms: int
    text: str  # one or two lines
    words: tuple[CueWord, ...] = field(default=(), compare=False)  # what is shown and when tells two captions apart


@dataclass(frozen=True)
class SpokenPiece:
    """One spoken part of the script. `start_ms` and `end_ms` are its place in the video.

    The times in `words` count from the start of the piece's own sound, as a voice gives them.
    """

    text: str
    start_ms: int
    end_ms: int
    words: tuple[WordTime, ...] = ()
    speaker: str = ""
    is_heard_so: bool = True  # False when somebody else says it than the voice that gave these times


@dataclass(frozen=True)
class _Word:
    text: str
    width: int
    joined: bool  # goes on from the one before without a space
    ends: int  # what may come after it: 0 the middle of a phrase, 1 a pause for breath, 2 a new sentence, 3 somebody else
    start_ms: float = 0
    end_ms: float = 0
    said: tuple[CueWord, ...] = ()  # itself, or its letters where a script puts no spaces between words


def is_unspaced(text: str) -> bool:
    """Whether most of a text is in a script that puts no spaces between words, so that no group of words can be made."""
    letters = [letter for letter in text if letter.isalpha()]
    return 2 * sum(_UNSPACED.match(letter) is not None for letter in letters) > len(letters)


def cues(pieces: Sequence[SpokenPiece], *, kind: Kind = "lines", end_ms: int | None = None) -> tuple[Cue, ...]:
    """Captions of at most 2 lines of 32 characters, 1 to 6 seconds long, that never overlap. As `pop` they are groups of
    two to five words, each there for at least 0.66 seconds.

    A cue breaks at the end of a sentence if it can, then at a comma or pause, and only then in between. The last
    one may stay a little after the last word. Where the video ends at `end_ms`, it comes a little sooner instead.
    """
    shape = _POP if kind == "pop" else _LINES
    words: list[_Word] = []
    for at, piece in enumerate(pieces):
        timed = _timed(piece)
        if timed and at + 1 < len(pieces) and pieces[at + 1].speaker != piece.speaker:
            timed[-1] = replace(timed[-1], ends=3)
        words += timed
    made: list[Cue] = []
    groups = _grouped(words, shape)
    starts = [group[0].start_ms for group in groups]
    for at, group in enumerate(groups):
        start = max(starts[at], made[-1].end_ms if made else 0)
        end = max(group[-1].end_ms, start + shape.shortest_ms)
        if at + 1 < len(groups) and 0 < starts[at + 1] - end < _BLINK_MS:
            end = starts[at + 1]
        text, said = "\n".join(_lines(group, shape) or ()), tuple(part for word in group for part in word.said)
        said = said if all(word.said for word in group) else ()  # none is lit where one could be lit at a wrong moment
        made.append(Cue(round(start), round(min(end, start + LONGEST_MS)), text, said))
    return tuple(made if end_ms is None else _ended_by(end_ms, made, shape.shortest_ms))


def _ended_by(end_ms: int, made: Sequence[Cue], shortest_ms: int) -> list[Cue]:
    """Move the last cues forward as far as it takes, each as long as it has to be to be read."""
    moved: list[Cue] = []
    latest = end_ms
    for left, cue in zip(range(len(made), 0, -1), reversed(made), strict=True):
        end = min(cue.end_ms, latest)
        # When there are too many for the time, they share what there is.
        start = min(cue.start_ms, max(0, end - min(shortest_ms, end // left)))
        moved.append(Cue(start, end, cue.text, cue.words))
        latest = start
    return moved[::-1]


def webvtt(cues: Sequence[Cue]) -> str:
    """The captions as a WebVTT file."""
    blocks = ["WEBVTT\n"]
    for cue in cues:
        text = cue.text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        blocks.append(f"{_clock(cue.start_ms)} --> {_clock(cue.end_ms)}\n{text}\n")
    return "\n".join(blocks)


def _clock(milliseconds: int) -> str:
    seconds, rest = divmod(milliseconds, 1000)
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}.{rest:03}"


# --- Which words go together


def _grouped(words: Sequence[_Word], shape: _Shape) -> list[Sequence[_Word]]:
    """The cheapest way to part the words, looked for from the end backwards."""
    count = len(words)
    best = [0.0] * (count + 1)
    ends = [count] * count
    for first in range(count - 1, -1, -1):
        options = []
        width = 0
        passed_over = 0.0  # what it costs to run on over the ends of sentences and pauses
        for last in range(first, count):
            word = words[last]
            width += word.width + (last > first and not word.joined)
            group = words[first : last + 1]
            too_long = word.end_ms - words[first].start_ms > LONGEST_MS
            is_of_two = last > first and words[last - 1].ends == 3
            too_many = shape.most_words is not None and len(group) > shape.most_words
            if last > first and (is_of_two or too_many or too_long or _lines(group, shape) is None):
                break
            cost = 0.5 + 0.5 * (1 - width / (shape.lines * shape.line_width)) ** 2 + passed_over + best[last + 1]
            cost += shape.one_word if last == first else 0.0
            if last + 1 < count:
                following = words[last + 1]
                pause = following.start_ms - word.end_ms > shape.pause_ms
                cost += 0 if pause else shape.ends[word.ends]
                over_a_sentence = shape.over_a_sentence if word.ends >= 2 else 0.0
                passed_over += max(over_a_sentence, shape.over_a_pause if pause else 0.0)
                missing = shape.shortest_ms - (following.start_ms - words[first].start_ms)
                if missing > 0:
                    cost += 6 + missing / 100
            options.append((cost, last + 1))
        best[first], ends[first] = min(options)

    groups = []
    at = 0
    while at < count:
        groups.append(words[at : ends[at]])
        at = ends[at]
    return groups


def _lines(group: Sequence[_Word], shape: _Shape) -> tuple[str, ...] | None:
    """The words on one line, or on two of about the same length, or None when they do not fit."""

    def joined(words: Sequence[_Word]) -> tuple[str, int]:
        text = "".join(word.text if word.joined or not at else f" {word.text}" for at, word in enumerate(words))
        return text, sum(word.width + (at > 0 and not word.joined) for at, word in enumerate(words))

    most = max(shape.line_width, *(word.width for word in group))
    whole, width = joined(group)
    if width <= most:
        return (whole,)
    options = []
    for at in range(1, len(group)):
        (upper, above), (lower, below) = joined(group[:at]), joined(group[at:])
        if above <= most and below <= most:
            options.append((abs(above - below) - (shape.line_width // 2 if group[at - 1].ends else 0), upper, lower))
    return min(options)[1:] if options else None


# --- When each word is said


def _timed(piece: SpokenPiece) -> list[_Word]:
    words = _split(piece.text)
    # What times are looked up by: the bare letters. A word that has none, such as an emoji, gets a stand-in.
    owners: list[int] = []
    units: list[str] = []
    for at, word in enumerate(words):
        found = _units(word.text) or [f" {at}"]
        owners += [at] * len(found)
        units += found
    times = _unit_times(units, piece)
    spans: list[list[tuple[float, float]]] = [[] for _ in words]
    for owner, span in zip(owners, times, strict=True):
        spans[owner].append(span)
    return [
        _Word(
            word.text,
            word.width,
            word.joined,
            # A piece is said by itself, so its end is as good as a full stop.
            2 if at + 1 == len(words) else word.ends,
            piece.start_ms + spans[at][0][0],
            piece.start_ms + spans[at][-1][1],
            _said(word.text, spans[at], piece.start_ms) if piece.is_heard_so else (),
        )
        for at, word in enumerate(words)
    ]


def _said(text: str, spans: Sequence[tuple[float, float]], begins: int) -> tuple[CueWord, ...]:
    """A word with its time, or its letters with theirs where a script puts no spaces between words."""
    letters: list[str] = []
    counts: list[int] = []
    for letter in _letters(text) if _HAS_SPACELESS.search(text) else (text,):
        count = len(_units(letter)) or (not letters)
        if count:
            letters.append(letter)
            counts.append(count)
        else:
            letters[-1] += letter  # a mark that nobody says
    if sum(counts) != len(spans):  # such as a name in other letters in the middle of it
        letters, counts = [text], [len(spans)]
    ends = list(accumulate(counts))
    return tuple(
        CueWord(letter, begins + round(spans[end - count][0]), begins + round(spans[end - 1][1]))
        for letter, count, end in zip(letters, counts, ends, strict=True)
    )


def _unit_times(units: Sequence[str], piece: SpokenPiece) -> list[tuple[float, float]]:
    """A start and an end for every unit, never going back in time."""
    length = float(max(0, piece.end_ms - piece.start_ms))
    heard: list[str] = []
    heard_times: list[tuple[float, float]] = []
    reached = 0.0
    for word in piece.words:
        if word.end_ms <= reached or word.start_ms >= length:
            continue  # out of order or outside the sound, so its time says nothing
        start = max(word.start_ms, reached)
        reached = min(max(word.end_ms, start), length)
        found = _units(word.text)
        heard += found
        heard_times += _shared(start, reached, found)

    times: list[tuple[float, float] | None] = [None] * len(units)
    for block in SequenceMatcher(None, units, heard, autojunk=False).get_matching_blocks():
        times[block.a : block.a + block.size] = heard_times[block.b : block.b + block.size]

    # Those that were not heard as written share the time between the ones around them.
    known = [-1, *(at for at, span in enumerate(times) if span is not None), len(units)]
    filled = list(times)
    for before, after in pairwise(known):
        left, right = times[before] if before >= 0 else None, times[after] if after < len(units) else None
        start, end = left[1] if left else 0.0, right[0] if right else length
        filled[before + 1 : after] = _shared(start, end, units[before + 1 : after])
    return [span for span in filled if span is not None]


def _shared(start: float, end: float, units: Sequence[str]) -> list[tuple[float, float]]:
    """The time from `start` to `end`, given out by how long each unit is written."""
    letters = sum(map(len, units))
    shares = []
    at = start
    for unit in units:
        following = at + (end - start) * len(unit) / letters
        shares.append((at, following))
        at = following
    return shares


def _units(text: str) -> list[str]:
    return _UNIT.findall(re.sub("['’]", "", text.casefold()))


# --- The script's words


def _split(text: str) -> list[_Word]:
    clean = "".join(" " if letter.isspace() else letter for letter in text if letter.isspace() or _shows(letter))
    words = []
    for token in clean.split():
        parts = [token] if _width(token) <= LINE_WIDTH else list(_cut(token))
        words += [_Word(part, _width(part), at > 0, _ends(part)) for at, part in enumerate(parts)]
    return words


def _shows(letter: str) -> bool:
    return unicodedata.category(letter) not in ("Cc", "Cs", "Co", "Cn")


def _ends(word: str) -> int:
    last = word.rstrip(_CLOSING)[-1:]
    if not last:
        return 0
    return 2 if last in _SENTENCE_ENDS else 1 if last in _CLAUSE_ENDS else 0


def _width(text: str) -> int:
    """How many letters wide it is. An emoji or a Chinese character takes the place of two."""
    return sum(2 if unicodedata.east_asian_width(letter) in "WF" else 1 for letter in text)


def _cut(token: str) -> Iterator[str]:
    """A word that is wider than a line, in pieces: after its own punctuation, or else where the room ends."""
    for part in filter(None, _AFTER_JOINT.split(token)):
        piece = ""
        for letter in _letters(part):
            if piece and _width(piece + letter) > _PIECE_WIDTH:
                yield piece
                piece = ""
            piece += letter
        yield piece


def _letters(text: str) -> Iterator[str]:
    """Letters as they are seen, each with its accents, and an emoji with all it is built of."""
    seen = ""
    for letter in text:
        belongs = (
            unicodedata.category(letter) in ("Mn", "Me", "Mc")
            or letter == _JOINER
            or seen.endswith(_JOINER)
            or "\U0001f3fb" <= letter <= "\U0001f3ff"  # skin colours
            or "\U000e0020" <= letter <= "\U000e007f"  # the parts of a region's flag
            or (_is_flag_half(letter) and len(seen) == 1 and _is_flag_half(seen))
        )
        # Without a limit, a heap of accents would be one letter wider than a line.
        if seen and not (belongs and _width(seen + letter) <= LINE_WIDTH):
            yield seen
            seen = ""
        seen += letter
    if seen:
        yield seen


def _is_flag_half(letter: str) -> bool:
    return "\U0001f1e6" <= letter <= "\U0001f1ff"
