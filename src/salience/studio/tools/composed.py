"""A quiet piece of music to lay under speech, composed and played by calculation, wherever this runs.

There are no recordings and no sound fonts in it, so it belongs to nobody else. The name of the job decides the piece,
so the same job gives the same file on one computer. On another kind of computer it is the same piece, note for note,
though a sample may differ by the least that can be told.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import math
import re
import wave
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import numpy as np
import numpy.typing as npt
from scipy import signal  # type: ignore[import-untyped]

from salience.studio.contracts import Cancelled, Charge, Job, Limits, MusicOrder, Option, Order, Plan, ToolCard
from salience.studio.tools.http import WebProblem, file_tag, save_first
from salience.studio.tools.recorded import job_done, job_failed

RATE = 48_000
LONGEST_SECONDS = 600.0

Feel = Literal["calm", "lively", "serious"]
Sound = npt.NDArray[np.float64]

_CALM = "calm|quiet|gentle|soft|relaxed|peaceful|warm"
_LIVELY = (
    "lively|upbeat|up-beat|energetic|energy|happy|cheerful|playful|fun|bright|fast|driving|exciting|excited|joyful"
    "|optimistic|uplifting|dynamic|positive|modern"
)
_SERIOUS = (
    r"serious|sad|somber|sombre|dark|tense|tension|dramatic|melanchol\w+|grave|urgent|worried|worrying|mysterious"
    r"|suspense\w*|thoughtful|reflective|sober"
)


def feel_of(mood: str) -> Feel:
    """The first word that says something decides, as in "calm, a little sad". Whatever else a mood says is calm."""
    first: tuple[int, Feel] | None = None
    words: tuple[tuple[str, Feel], ...] = ((_CALM, "calm"), (_LIVELY, "lively"), (_SERIOUS, "serious"))
    for known, feel in words:
        found = re.search(rf"\b(?:{known})\b", mood, re.IGNORECASE)
        if found is not None and (first is None or found.start() < first[0]):
            first = (found.start(), feel)
    return first[1] if first is not None else "calm"


# --- Chance

_ALL_BITS = 2**64 - 1
_STEP = 0x9E37_79B9_7F4A_7C15
_MIX_ONE, _MIX_TWO = 0xBF58_476D_1CE4_E5B9, 0x94D0_49BB_1331_11EB


class Chance:
    """Chance that is always the same for one name."""

    def __init__(self, name: str) -> None:
        self._state = int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big")

    def next(self) -> int:
        self._state = (self._state + _STEP) & _ALL_BITS
        mixed = self._state
        mixed = ((mixed ^ (mixed >> 30)) * _MIX_ONE) & _ALL_BITS
        mixed = ((mixed ^ (mixed >> 27)) * _MIX_TWO) & _ALL_BITS
        return mixed ^ (mixed >> 31)

    def below(self, count: int) -> int:
        return self.next() * count >> 64

    def one[Choice](self, choices: Sequence[Choice]) -> Choice:
        return choices[self.below(len(choices))]

    def number(self, low: float, high: float) -> float:
        return low + (high - low) * ((self.next() >> 11) / 2**53)

    def noise(self, count: int) -> Sound:
        """As many numbers from -1 to 1 as asked for, the same as `next` would give one by one."""
        mixed = np.arange(1, count + 1, dtype=np.uint64) * np.uint64(_STEP) + np.uint64(self._state)
        self._state = (self._state + count * _STEP) & _ALL_BITS
        mixed = (mixed ^ (mixed >> np.uint64(30))) * np.uint64(_MIX_ONE)
        mixed = (mixed ^ (mixed >> np.uint64(27))) * np.uint64(_MIX_TWO)
        mixed ^= mixed >> np.uint64(31)
        noise: Sound = mixed.view(np.int64) / 2.0**63
        return noise


# --- The piece


@dataclass(frozen=True)
class Note:
    beat: float
    beats: float
    pitch: int  # as on a keyboard, where 60 is the middle C
    loud: float


@dataclass
class Piece:
    """All that is played, in beats from the start. There are four beats in a bar, and one chord."""

    feel: Feel
    beat_seconds: float
    chords: list[Note] = field(default_factory=list)
    melody: list[Note] = field(default_factory=list)
    broken: list[Note] = field(default_factory=list)  # the notes of the chords one after another
    bass: list[Note] = field(default_factory=list)
    kicks: list[float] = field(default_factory=list)
    shakes: list[tuple[float, float]] = field(default_factory=list)  # the beat, and how loud


Rhythm = tuple[tuple[float, float], ...]  # of each note the beat and how many beats it lasts

_TEMPO: Mapping[Feel, tuple[float, float]] = {"calm": (68, 80), "lively": (100, 114), "serious": (60, 70)}
_STEPS: Mapping[Feel, tuple[tuple[int, ...], ...]] = {
    "calm": ((0, 4, 5, 3), (0, 5, 3, 4), (0, 2, 3, 4), (0, 3, 5, 4), (0, 3, 0, 4)),
    "lively": ((0, 4, 5, 3), (0, 3, 5, 4), (0, 5, 3, 4), (0, 3, 0, 4)),
    "serious": ((0, 5, 2, 6), (0, 3, 5, 6), (0, 5, 3, 6), (0, 2, 5, 6)),
}
_RHYTHMS: Mapping[Feel, tuple[Rhythm, ...]] = {
    "calm": (
        ((0, 2), (2, 1), (3, 1), (4, 3)),
        ((0, 1.5), (1.5, 0.5), (2, 2), (4, 2), (6, 1.5)),
        ((1, 1), (2, 2), (5, 1), (6, 2)),
        ((0, 3), (3, 1), (4, 1), (5, 2)),
    ),
    "lively": (
        ((0, 1), (1, 0.5), (1.5, 1), (3, 1), (4, 1.5), (5.5, 0.5), (6, 1.5)),
        ((0, 0.5), (0.5, 0.5), (1, 1), (2.5, 1), (4, 0.5), (4.5, 1), (6, 1.5)),
        ((0, 1.5), (1.5, 1.5), (3, 1), (4, 1), (5, 0.5), (5.5, 2)),
    ),
    "serious": (((0, 3), (3, 1), (4, 4)), ((0, 2), (2, 2), (4, 3)), ((1, 1), (2, 2), (4, 2), (6, 2))),
}


def composed(feel: Feel, seconds: float, chance: Chance) -> Piece:
    tempo = chance.number(*_TEMPO[feel])
    # The tempo gives way a little, so that the piece ends with a whole bar.
    bars = max(1, math.floor(seconds * tempo / 240 + 0.5))
    piece = Piece(feel, seconds / (bars * 4))

    scale = (0, 2, 3, 5, 7, 8, 10) if feel == "serious" else (0, 2, 4, 5, 7, 9, 11)
    five = (0, 3, 5, 7, 10) if feel == "serious" else (0, 2, 4, 7, 9)  # of which any two go together
    key = chance.below(12)
    steps = _chord_steps(feel, bars, chance)
    tunes = (_tune(feel, chance), _tune(feel, chance))
    order = chance.one(((0, 1, 2, 1), (0, 2, 1, 2), (2, 1, 0, 1), (0, 1, 2, 3)))

    last = 76  # the note that the melody was on
    for bar, step in enumerate(steps):
        start = bar * 4.0
        is_end = bar == bars - 1
        triad = [(key + scale[(step + above) % 7]) % 12 for above in (0, 2, 4)]
        # The chord lies around the middle of the keyboard, so that it moves little from one to the next.
        voices = sorted(_nearest(pitch_class, 58) for pitch_class in triad)
        piece.chords += [Note(start, 4, pitch, 1) for pitch in voices]
        # A ninth makes the first and the fourth chord softer.
        if step in (0, 3) and not is_end:
            piece.chords.append(Note(start, 4, _nearest((key + scale[(step + 1) % 7]) % 12, 65), 0.6))

        root = _nearest(triad[0], 40)
        if feel == "lively" and not is_end:
            for beat, beats in ((0.0, 1.4), (1.5, 0.5), (2.0, 1.4), (3.5, 0.5)):
                pitch = _nearest(triad[2], 43) if beat == 3.5 else root
                piece.bass.append(Note(start + beat, beats, pitch, 1 if beat == 0 else 0.75))
        else:
            piece.bass.append(Note(start, 3.9, root, 1))

        joined = bar > 0 or bars < 4  # the chords are alone in the first bar
        if joined and not is_end:
            high = [*voices, voices[0] + 12]
            each = 1.0 if feel == "serious" else 0.5
            for place in range(int(4 / each)):
                pitch = high[order[place % 4] % len(high)] + 12
                loud = (0.55 if place % 4 == 0 else 0.4) * chance.number(0.8, 1)
                piece.broken.append(Note(start + place * each, each, pitch, loud))
            if feel == "lively":
                piece.kicks += [start, start + 2]
                piece.shakes += [(start + place / 2, 1 if place % 2 == 1 else 0.45) for place in range(8)]

        # Four phrases of four bars, of which the third is another one. Each ends with a bar that breathes.
        if not (joined or bars < 3):
            continue
        if is_end:
            piece.melody.append(Note(start, 4, _nearest(triad[0], last), 0.9))
            continue
        rhythm, moves = tunes[1] if (bar // 4) % 4 == 2 else tunes[0]
        half = bar % 2
        if bar % 4 == 3:
            last = _nearest(triad[1], last)
            piece.melody.append(Note(start, 3, last, 0.8))
            continue
        for (beat, beats), move in zip(rhythm, moves, strict=True):
            if int(beat / 4) != half:
                continue
            in_bar = beat - half * 4
            wanted = min(84, max(67, last + move))
            # Long notes and the first of a bar belong to the chord. Those between only have to be in the key.
            fits = triad if in_bar == 0 or beats >= 1.5 else [(key + one) % 12 for one in five]
            near = [_nearest(pitch_class, wanted) for pitch_class in fits]
            closest = min(near, key=lambda pitch: abs(pitch - wanted))
            last = min(86, max(65, closest))
            piece.melody.append(Note(start + in_bar, beats, last, (1 if in_bar == 0 else 0.8) * chance.number(0.85, 1)))
    return piece


def _chord_steps(feel: Feel, bars: int, chance: Chance) -> list[int]:
    """The chord of each bar, as a step of the scale. It comes home at the end."""
    known = _STEPS[feel]
    first = chance.one(known)
    second = chance.one([one for one in known if one != first])
    steps = [(second if bar // 4 % 4 == 2 else first)[bar % 4] for bar in range(bars)]
    steps[-1] = 0
    if bars > 2:
        steps[-2] = 6 if feel == "serious" else chance.one((3, 4))
    return steps


def _tune(feel: Feel, chance: Chance) -> tuple[Rhythm, list[int]]:
    """Two bars of rhythm, and how the melody moves with it."""
    rhythm = chance.one(_RHYTHMS[feel])
    # It goes one way in the first bar and comes back in the second.
    way = chance.one((1, -1))
    moves = []
    for beat, _ in rhythm:
        size = chance.one((1, 2, 2, 3, 4))
        moves.append((way if beat < 4 else -way) * size * (-1 if chance.number(0, 1) < 0.2 else 1))
    return rhythm, moves


def _nearest(pitch_class: int, pitch: int) -> int:
    below = pitch - (pitch - pitch_class) % 12
    return below if pitch - below <= 6 else below + 12


# --- Playing it

_SPEECH_LIKES = 10 ** (-19 / 20)  # 19 dB below full
_PARTS = 2048
# Of each tone of a bell: how many times the note's pitch, how loud, and how much sooner it dies away.
_BELL = ((1.0, 1.0, 1.0), (2.0, 0.45, 0.6), (3.0, 0.2, 0.4), (4.02, 0.12, 0.25), (6.05, 0.05, 0.1))


def _hertz(pitch: int) -> float:
    return float(440 * 2 ** ((pitch - 69) / 12))


def _moments(count: int) -> Sound:
    return np.arange(count) / RATE


def _tone(hertz: float, moments: Sound) -> Sound:
    return np.sin(2 * np.pi * hertz * moments)


def _warm() -> Sound:
    """One wave of a soft, warm sound: six tones, each weaker than the one below it."""
    turns = 2 * np.pi * np.arange(_PARTS + 1) / _PARTS
    wave = np.zeros(_PARTS + 1)
    for tone in range(1, 7):
        wave += np.sin(tone * turns) / tone**1.7
    return wave


class _Player:
    """The sound of both sides while it is put together."""

    def __init__(self, piece: Piece, seconds: float) -> None:
        self.count = max(1, math.floor(seconds * RATE + 0.5))
        self.sides = np.zeros((2, self.count))
        self._beat = piece.beat_seconds
        self._lively = piece.feel == "lively"
        self._warm = _warm()
        self._known: dict[tuple[object, ...], Sound] = {}

    def add(self, first: int, sound: Sound, side: float = 0.0) -> None:
        self.sides[0, first : first + len(sound)] += sound * (1 - side)
        self.sides[1, first : first + len(sound)] += sound * (1 + side)

    def span(self, start: float, length: float) -> tuple[int, int]:
        """Where a sound is, dying away included. It has no moments when it lies beyond the end."""
        first = int(start * RATE)
        return first, min(int(length * RATE), self.count - first)

    def swell(self, note: Note, start_part: float) -> None:
        """A note of the chords, which comes and goes slowly and runs over into the next. It is played twice, a
        little apart in pitch and far apart in place."""
        held, fall, loud = note.beats * self._beat, 1.1, 0.034
        first, count = self.span(note.beat * self._beat, held + fall)
        if count <= 0:
            return
        shape = self._known.get(("swell", count, held))
        if shape is None:
            moments = _moments(count)
            shape = np.clip(np.minimum(moments / min(0.7, held / 3), 1 - (moments - held) / fall), 0, 1)
            shape = shape * shape * (3 - 2 * shape)
            self._known[("swell", count, held)] = shape
        parts = np.arange(_PARTS + 1.0)
        for side in (-1.0, 1.0):
            step = _hertz(note.pitch) * (1 + side * 0.0012) / RATE * _PARTS
            value = np.interp((start_part + np.arange(count) * step) % _PARTS, parts, self._warm)
            self.add(first, value * shape * (note.loud * loud), side * 0.7)

    def pluck(self, note: Note, ring: float, side: float, loud: float) -> None:
        """A soft bell. Its upper tones die away first, and sooner on high notes."""
        if self._lively:
            ring *= 0.6
        hertz = _hertz(note.pitch)
        dies = ring * (440 / hertz) ** 0.4
        first, longest = self.span(note.beat * self._beat, 5 * dies)
        if longest <= 0:
            return
        bell = self._known.get(("bell", note.pitch, ring, longest))
        if bell is None:
            bell = np.zeros(longest)
            for tone, share, sooner in _BELL:
                count = min(int(5 * dies * sooner * RATE), longest)
                if count <= 0:
                    break
                if hertz * tone >= 9_000:
                    continue
                moments = _moments(count)
                rings = _tone(hertz * tone, moments) * np.exp(-moments / (dies * sooner))
                bell[:count] += _rounded(rings, 240) * share
            self._known[("bell", note.pitch, ring, longest)] = bell
        self.add(first, bell * (note.loud * loud), side)

    def low(self, note: Note) -> None:
        held = note.beats * self._beat
        first, count = self.span(note.beat * self._beat, held + 0.15)
        if count <= 0:
            return
        low = self._known.get(("low", note.pitch, held, count))
        if low is None:
            hertz, moments = _hertz(note.pitch), _moments(count)
            low = _tone(hertz, moments) + 0.4 * _tone(2 * hertz, moments) + 0.12 * _tone(3 * hertz, moments)
            low *= np.clip(moments / 0.02, 0, 1) * np.clip((held + 0.15 - moments) / 0.15, 0, 1)
            low *= np.exp(-moments / 1.8)
            self._known[("low", note.pitch, held, count)] = low
        self.add(first, low * (note.loud * (0.17 if self._lively else 0.15)))

    def kick(self, start: float) -> None:
        """A soft drum: a low tone that falls."""
        first, count = self.span(start, 0.3)
        if count <= 0:
            return
        drum = self._known.get(("kick", count))
        if drum is None:
            moments = _moments(count)
            turns = np.cumsum(2 * np.pi * (48 + 70 * np.exp(-moments / 0.03)) / RATE)
            shape = np.clip(moments / 0.003, 0, 1) * np.exp(-moments / 0.08)
            drum = _rounded(np.sin(turns) * shape, 0) * 0.26
            self._known[("kick", count)] = drum
        self.add(first, drum)

    def shakers(self, shakes: Sequence[tuple[float, float]], chance: Chance) -> None:
        """Seeds in a shaker: breaths of high noise."""
        length = int(0.09 * RATE)
        placed = [(self.span(beat * self._beat, 0.09)[0], loud) for beat, loud in shakes]
        placed = [(first, loud) for first, loud in placed if first + length <= self.count]
        if not placed:
            return
        noise = chance.noise(len(placed) * length).reshape(len(placed), length)
        slow = signal.lfilter([0.45], [1, -0.55], noise)  # what is below about 4 kHz, which is taken away
        soft = signal.lfilter([0.6], [1, -0.4], noise - slow)
        moments = _moments(length)
        soft *= _rounded(np.clip(moments / 0.012, 0, 1) * np.exp(-moments / 0.022), 0)
        for breath, (first, loud) in zip(soft, placed, strict=True):
            self.add(first, breath * (0.4 * loud), 0.25)


def _rounded(sound: Sound, rise: int) -> Sound:
    """The sound with a soft start of `rise` moments and a soft end, so that neither clicks."""
    count = len(sound)
    if rise:
        sound[:rise] *= np.arange(min(rise, count)) / rise
    ending = min(count, 480)
    sound[count - ending + 1 :] *= np.arange(ending - 1, 0, -1) / ending
    return sound


def _room(sound: Sound) -> Sound:
    """The sound of a room: echoes that come back again and again, each duller than the last."""
    count = sound.shape[1]
    wider = (0, 31)  # the right side's echoes are a little longer
    delays = [length + more for more in wider for length in (1687, 1931, 2203, 2473)]
    # A part no longer than the shortest echo is worked out at once, since all that comes back in it is known. A
    # filter over a whole line would take one step for each moment of its length, which is far too slow.
    part, kept = min(delays), max(delays)
    given = (sound[0] + sound[1]) / 2
    lines = np.zeros((len(delays), kept + part))
    back = np.empty((len(delays), part))
    dull_was = np.zeros((len(delays), 1))
    room = np.empty((2, count))
    for start in range(0, count, part):
        size = min(part, count - start)
        for line, delay in enumerate(delays):
            back[line, :size] = lines[line, kept - delay : kept - delay + size]
        now = back[:, :size]
        dull, dull_was = signal.lfilter([0.55], [1, -0.45], now, zi=dull_was)
        room[0, start : start + size] = now[:4].sum(axis=0) * 0.25
        room[1, start : start + size] = now[4:].sum(axis=0) * 0.25
        lines[:, kept : kept + size] = given[start : start + size] + dull * 0.82
        lines[:, :kept] = lines[:, size : size + kept]
    # Two short echoes that make the others many. Moments one echo apart stand under each other, so that the echo is
    # a filter down each column.
    for side, more in enumerate(wider):
        for length in (557 + more, 211 + more):
            rows = -(-count // length)
            columns = np.zeros(rows * length)
            columns[:count] = room[side]
            through = signal.lfilter([-0.5, 1], [1, -0.5], columns.reshape(rows, length), axis=0)
            room[side] = through.reshape(-1)[:count]
    return room


def _without_rumble(sound: Sound) -> Sound:
    """Take away what is too low to be heard, twice over."""
    keep = np.exp(-2 * np.pi * 28 / RATE)
    once = [keep, -keep, 0, 1, -keep, 0]
    quiet: Sound = signal.sosfilt([once, once], sound)
    return quiet


def _faded(sound: Sound, seconds: float) -> Sound:
    """Come in and go out softly."""
    places = np.arange(len(sound))
    inward, outward = min(0.8, seconds / 5) * RATE, min(3.0, seconds * 0.3) * RATE
    fade = np.clip(places / inward, 0, 1) * np.clip((len(sound) - 1 - places) / outward, 0, 1)
    faded: Sound = sound * np.sin(fade * np.pi / 2) ** 2
    return faded


def played(piece: Piece, seconds: float, chance: Chance) -> bytes:
    """The whole piece as a WAV file of two sides."""
    player = _Player(piece, seconds)
    # First what goes into the room as well.
    for note in piece.chords:
        player.swell(note, chance.number(0, _PARTS - 1))  # the same on both sides, or one of them could be much louder
    for place, note in enumerate(piece.broken):
        player.pluck(note, 0.55, -0.45 if place % 2 == 0 else 0.45, 0.13)
    for note in piece.melody:
        player.pluck(note, 1.1, 0, 0.24)
    player.sides += 0.3 * _room(player.sides)
    for note in piece.bass:
        player.low(note)
    for start in piece.kicks:
        player.kick(start * piece.beat_seconds)
    player.shakers(piece.shakes, chance)

    sides = [_faded(_without_rumble(side), seconds) for side in player.sides]
    del player
    # Both sides alike, as loud as speech likes it, and never so loud that a peak would be cut off.
    gains = [_SPEECH_LIKES / max(1e-9, float(np.sqrt(np.mean(side * side)))) for side in sides]
    peak = max(float(np.abs(side).max()) * gain for side, gain in zip(sides, gains, strict=True))
    samples = np.empty((len(sides[0]), 2), dtype="<i2")
    for number, (side, gain) in enumerate(zip(sides, gains, strict=True)):
        samples[:, number] = np.rint(np.clip(side * (gain * min(1.0, 0.84 / max(peak, 1e-9))), -1, 1) * 32767)
    file = io.BytesIO()
    with wave.open(file, "wb") as written:
        written.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        written.writeframes(samples.tobytes())
    return file.getvalue()


# --- The tool


class ComposedMusic:
    def __init__(self, environment: Mapping[str, str]) -> None:
        self._one = asyncio.Lock()

    @property
    def card(self) -> ToolCard:
        return ToolCard(
            tool_id="composed-music",
            version="1",
            name="Music made by calculation",
            ability="music",
            origin="generated",
            limits=Limits(max_seconds=LONGEST_SECONDS),
            charge=Charge(kind="free"),
            cancel="never",
            same_key_same_job=True,
            quiet_seconds=900,
        )

    async def check(self) -> str | None:
        return None

    async def plan(self, order: Order, out_dir: Path) -> Plan:
        if not isinstance(order, MusicOrder):
            return Plan(why_not=f"{self.card.name} cannot do this kind of work.")
        if order.seconds > LONGEST_SECONDS:
            return Plan(why_not=f"It can make at most {LONGEST_SECONDS / 60:g} minutes of music.")
        if not order.seconds > 0:
            return Plan(why_not="A piece of music needs a length.")
        return Plan(options=(Option(settings={"feel": feel_of(order.mood)}, price_micros=0, seconds=order.seconds),))

    async def start(self, order: Order, option: Option, key: str, out_dir: Path) -> Job:
        plan = await self.plan(order, out_dir)
        if plan.why_not is not None or not isinstance(order, MusicOrder):
            return job_failed(key, plan.why_not or "This length cannot be made.", "never")
        # The feel that was planned. Its name is one of the words that say it.
        feel = feel_of(str(option.settings.get("feel") or order.mood))
        file = _file(key, out_dir)
        # One piece at a time, since a long one takes much memory.
        async with self._one:
            if not file.is_file():
                try:
                    await asyncio.to_thread(_make, key, feel, order.seconds, file)
                except WebProblem as problem:
                    return job_failed(key, str(problem), "later")
                except MemoryError:
                    return job_failed(key, "There is not enough memory to make a piece this long.", "later")
        return job_done(key, file, "audio/wav")

    async def look(self, job_id: str, out_dir: Path) -> Job:
        file = _file(job_id, out_dir)
        if not file.is_file():
            return job_failed(job_id, "This job was not finished. Making it again costs nothing.", "now")
        return job_done(job_id, file, "audio/wav")

    async def cancel(self, job_id: str) -> Cancelled:
        return Cancelled(result="too_late")

    async def aclose(self) -> None:
        """Nothing is kept open between calls."""


def _make(name: str, feel: Feel, seconds: float, file: Path) -> None:
    chance = Chance(name)
    save_first(file, played(composed(feel, seconds, chance), seconds, chance))


def _file(key: str, out_dir: Path) -> Path:
    return out_dir / f"music-{file_tag(key)}.wav"
