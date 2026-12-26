"""Checks the finished video against its edit list, from its own pictures and samples and not from how it was made."""

from __future__ import annotations

import tempfile
from array import array
from collections.abc import Iterator, Sequence, Set
from dataclasses import dataclass
from itertools import pairwise
from math import sqrt, sumprod
from pathlib import Path
from statistics import median

from salience.studio.contracts import Check
from salience.studio.edit.editlist import EditList
from salience.studio.edit.ffmpeg import FileRefused, Media, reading
from salience.studio.edit.measure import BLACK_SECONDS, ClipFacts, change, facts, is_black, small_pictures, verdict
from salience.studio.edit.sound import VOICE_TONE, Heard, measure_sound

_NAMES = ("plays", "exact_length", "loudness", "not_black", "clean_joins", "has_speech")
_LOUDNESS_ROOM = 1.0  # LU
_SOUND_ROOM_SECONDS = 0.05
# Around a join, this many pictures on each side are looked at for a flash.
_NEAR = 5
_USUAL = 15  # pictures that show how much moves from one to the next
# A jump is a change of the whole picture by this much, of 255, and by several times what is usual there.
_JUMP = 15.0
_TIMES_USUAL = 4.0
_SPEECH_RATE = 8000
_ALIKE = 0.5
_PAUSE_SHARE = 0.05  # of the power of the loudest second


async def check_master(media: Media, path: Path, edit: EditList) -> tuple[Check, ...]:
    """Look at and listen to all of the finished file. Raises EditFailed only for what is not the file's fault."""
    seconds = edit.frames / edit.frame.fps
    try:
        shown = await facts(media, path)
        _, small = await small_pictures(media, reading(path), "null", 120 + 20 * seconds)
        heard = await measure_sound(media, path, strict=True) if shown.has_sound else None
    except FileRefused as refused:
        why = "This could not be looked at, because the video does not play."
        rest = (Check(name=name, status="not_checked", says=why, by="ffmpeg") for name in _NAMES[1:])
        return (verdict("plays", False, "", f"It does not play to its end. {refused}"), *rest)

    if heard is None:
        why = "It has no sound track to listen to."
        loudness, speech = (
            Check(name=name, status="not_checked", says=why, by="ffmpeg") for name in ("loudness", "has_speech")
        )
    else:
        loudness, speech = _loudness(heard, edit), await _has_speech(media, path, edit)
    planned = list(_planned_joins(edit))
    return (
        _plays(shown, edit),
        _exact_length(len(small), heard.seconds if heard else 0.0, edit),
        loudness,
        _not_black(small, planned, edit.frame.fps),
        _clean_joins(small, planned, {at for item in edit.lettering for at in edit.shown(item)}, edit),
        speech,
    )


def _plays(shown: ClipFacts, edit: EditList) -> Check:
    frame = edit.frame
    if not shown.has_sound:
        return verdict("plays", False, "", "It has no sound track.")
    size = f"{shown.width} by {shown.height} at {shown.fps:g} pictures a second"
    right = (shown.width, shown.height, round(shown.fps, 2)) == (frame.width, frame.height, frame.fps)
    return verdict(
        "plays",
        right,
        f"It plays to its end, {size}.",
        f"It is {size}, instead of {frame.width} by {frame.height} at {frame.fps}.",
    )


def _exact_length(pictures: int, sound_seconds: float, edit: EditList) -> Check:
    seconds = pictures / edit.frame.fps
    if pictures != edit.frames:
        return verdict("exact_length", False, "", f"It has {pictures} pictures instead of {edit.frames}.")
    return verdict(
        "exact_length",
        abs(sound_seconds - seconds) <= _SOUND_ROOM_SECONDS,
        f"It is {seconds:.1f} seconds long, with all of its {pictures} pictures.",
        f"Its sound is {sound_seconds:.1f} seconds long and its picture {seconds:.1f}.",
    )


def _loudness(heard: Heard, edit: EditList) -> Check:
    planned = bool(edit.speech) or edit.music is not None
    if heard.loudness is None or heard.peak is None:
        return verdict("loudness", not planned, "No sound is planned, and it is silent.", "It is silent.")
    found = f"Its loudness is {heard.loudness:.1f} LUFS and its peaks reach {heard.peak:.1f} dB"
    return verdict(
        "loudness",
        planned and abs(heard.loudness - edit.loudness) <= _LOUDNESS_ROOM and heard.peak <= edit.peak,
        f"{found}.",
        f"{found}, instead of {edit.loudness:.1f} LUFS and at most {edit.peak:.1f} dB."
        if planned
        else "No sound is planned, but it is not silent.",
    )


# --- The picture


@dataclass(frozen=True)
class _Planned:
    """A join: its picture, and how many pictures a change that takes time may reach before and after it."""

    at: int
    early: int = 0
    late: int = 0
    dip: bool = False


def _planned_joins(edit: EditList) -> Iterator[_Planned]:
    at = 0
    for before, after in pairwise(edit.shots):
        at += before.frames
        if after.join == "cut":
            yield _Planned(at)
        elif after.join == "dip":
            yield _Planned(at, after.join_frames // 2, after.join_frames - after.join_frames // 2, dip=True)
        else:  # one that both shots share lies wherever the clips have pictures for it
            yield _Planned(at, after.join_frames, after.join_frames)


def _not_black(small: Sequence[bytes], joins: Sequence[_Planned], fps: int) -> Check:
    wanted = {at for join in joins if join.dip for at in range(join.at - join.early, join.at + join.late)}
    dark = [at not in wanted and is_black(picture) for at, picture in enumerate(small)]
    total = 0
    first = None
    began = None
    for at, black in enumerate([*dark, False]):
        if black and began is None:
            began = at
        elif not black and began is not None:
            if at - began >= BLACK_SECONDS * fps:
                total += at - began
                first = began if first is None else first
            began = None
    return verdict(
        "not_black",
        first is None,
        "It is never black where it should not be.",
        f"It is black for {total / fps:.1f} seconds, first after {(first or 0) / fps:.1f} seconds.",
    )


def _clean_joins(small: Sequence[bytes], joins: Sequence[_Planned], lettered: Set[int], edit: EditList) -> Check:
    """Whether the picture changes only once at each join, at the very picture that was planned.

    A stray picture of another scene, or a black one, makes it change a second time a moment earlier or later. On the
    pictures in `lettered`, lettering comes or goes, which is a sudden change as well.
    """
    fps = edit.frame.fps
    steps = [0.0, *(change(one, other) for one, other in pairwise(small))]
    ends = [0, *(join.at for join in joins), len(small)]
    flashes = []
    for number, join in enumerate(joins, 1):
        first, last = join.at - join.early, join.at + join.late
        before = range(max(ends[number - 1] + 1, first - _USUAL), max(0, first))
        after = range(last + 1, min(ends[number + 1], last + 1 + _USUAL))
        if any(
            _jumps([steps[at] for at in side if at not in lettered], [steps[at] for at in near if at not in lettered])
            for side, near in ((before, before[-_NEAR:]), (after, after[:_NEAR]))
        ):
            flashes.append(f"where {_which(edit, number)} begins, after {join.at / fps:.1f} seconds")
    return verdict(
        "clean_joins",
        not flashes,
        "Every shot follows the one before without a flash.",
        f"The picture flashes {'; '.join(flashes[:5])}.",
    )


def _which(edit: EditList, at: int) -> str:
    number = edit.number_of(at)
    return f"another piece of shot {number}" if number == edit.number_of(at - 1) else f"shot {number}"


def _jumps(side: Sequence[float], near: Sequence[float]) -> bool:
    usual = median(side) if side else 0.0
    return any(step > max(_JUMP, _TIMES_USUAL * usual) for step in near)


# --- The speech


async def _has_speech(media: Media, path: Path, edit: EditList) -> Check:
    """Whether each spoken file can be found in the video's sound, at its moment and to its end.

    The samples themselves are compared, because loud music would pass for speech if only the level were looked at.
    It is done second by second, so that a line that breaks off is noticed. A full sound has another tone than the file
    that was spoken, and a filter also turns the waves of its lowest tones. So the file gets that tone before it is
    looked for, or a very deep voice would not be found.
    """
    speech, tone = edit.speech, [VOICE_TONE] if edit.sound == "full" else []
    if not speech:
        return verdict("has_speech", True, "No speech is planned.", "")
    whole = await _samples(media, path)
    missing = []
    for piece in speech:
        spoken = await _samples(media, piece.sound, *tone)
        start = round(piece.start_ms * _SPEECH_RATE / 1000)
        there = whole[start : start + len(spoken)]
        for at in _spoken_seconds(spoken):
            second = slice(at, at + _SPEECH_RATE)
            if _likeness(spoken[second], there[second]) < _ALIKE:
                missing.append(f"{(start + at) / _SPEECH_RATE:.1f}")
                break
    return verdict(
        "has_speech",
        not missing,
        "Speech is heard everywhere it is planned.",
        f"Nobody is heard after {', '.join(missing[:8])} seconds, where speech is planned.",
    )


def _spoken_seconds(spoken: Sequence[int]) -> list[int]:
    """Where the seconds begin in which someone speaks. Pauses are left out, as there is nothing to compare in them."""
    begins = range(0, max(1, len(spoken) - _SPEECH_RATE // 2), _SPEECH_RATE)
    power = [sumprod(part, part) for part in (spoken[at : at + _SPEECH_RATE] for at in begins)]
    return [at for at, loud in zip(begins, power, strict=True) if loud >= _PAUSE_SHARE * max(power)]


async def _samples(media: Media, path: Path, *filters: str) -> array[int]:
    with tempfile.TemporaryDirectory(prefix="listen-") as folder:
        out = Path(folder) / "sound.raw"
        look = ["-af", ",".join(filters)] if filters else []
        plain = ["-map", "0:a:0", *look, "-ac", "1", "-ar", str(_SPEECH_RATE), "-c:a", "pcm_s16le", "-f", "s16le"]
        await media.run([*reading(path), *plain, out], hard_seconds=300)
        samples = array("h")
        samples.frombytes(out.read_bytes())
    return samples


def _likeness(one: Sequence[int], other: Sequence[int]) -> float:
    """1 when both sounds are the same whatever their level, and near 0 when they have nothing in common."""
    length = min(len(one), len(other))
    one, other = one[:length], other[:length]
    power = sqrt(sumprod(one, one)) * sqrt(sumprod(other, other))
    return sumprod(one, other) / power if power else 0.0
