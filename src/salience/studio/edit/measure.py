"""What a clip is and whether a stretch of it can be used, measured from its pictures and not from what it claims.

Times are in the clip's own time: 0 is where the file starts, whatever its inner clock says.
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from itertools import pairwise
from math import ceil, isfinite
from operator import sub
from pathlib import Path
from typing import Any

from salience.studio.contracts import Check
from salience.studio.edit.ffmpeg import FileRefused, Media, NothingMade, reading
from salience.studio.edit.motion import PICTURE_BYTES, Stops, as_it_is, small_shifted, stops

# How far a clip's picture may end before its shot does. That little is covered by holding the last picture.
SHORT_SECONDS = 0.2
BLACK_SECONDS = 0.1
STILL_SECONDS = 0.7
_STILL_SHARE = 0.15
_JUMP_EARLY_SECONDS = 20.0
_FPS = 30  # clips are judged at the rate a video has, so that what is counted is what will be seen
SMALL = 48  # pictures are compared as 48 by 48 greys
_DARK = bytes(level <= 25 for level in range(256))
_BLACK_SHARE = 0.98
SCENES = "scdet=t=10"
_SCENE_CHANGE = re.compile(r"^\[Parsed_scdet_\d+ @ .*lavfi\.scd\.time: *([0-9.]+)")
_LINES = re.compile(r"^\[Parsed_idet_\d+ @ .*Single frame detection: *TFF: *(\d+) *BFF: *(\d+) *Progressive: *(\d+)")
_TWO_MOMENTS = 0.3
# Slow dissolves, as measured in eleven real films: 24 by 24 greys, ten a second, compared over 0.8 seconds.
_TINY, _SLOW_FPS, _AROUND = 24, 10, 4
_MUCH_CHANGE, _UNEVEN = 25.0, 0.2  # of 255, and as a share of that change
_LONGEST_DISSOLVE, _SHORTEST_SCENE = 2.5, 0.5  # seconds
_PART_OF_IT = 0.3  # of the fastest step; slower ones before and after it belong to the scenes
_BY = "ffmpeg"


@dataclass(frozen=True)
class ClipFacts:
    """A clip as it is shown: turned as its tag says, with square pixels. `seconds` is how long its picture runs."""

    seconds: float
    width: int
    height: int
    fps: float
    has_sound: bool
    codec: str


@dataclass(frozen=True)
class Track:
    """A clip's picture, with what is needed to cut from it exactly."""

    facts: ClipFacts
    # Whether a jump into the file lands on the asked picture. In other kinds of file it can land seconds away.
    jumps: bool
    colours: str  # options for the scale filter that read its colours rightly
    stored: tuple[int, int]  # width and height before its pixels are made square, but turned as its tag says


async def facts(media: Media, path: Path) -> ClipFacts:
    """What the clip is. Raises EditFailed when it is not one."""
    return (await track(media, path)).facts


async def track(media: Media, path: Path) -> Track:
    try:
        found = json.loads(await media.probe([*reading(path), "-show_format", "-show_streams", "-of", "json"]))
    except (FileRefused, ValueError):
        raise FileRefused("This file could not be read as a video.") from None
    streams: list[dict[str, Any]] = found.get("streams", [])
    container: dict[str, Any] = found.get("format", {})
    real = [stream for stream in streams if not _is_cover(stream)]
    picture = next((stream for stream in real if stream.get("codec_type") == "video"), None)
    if picture is None or not picture.get("width") or not picture.get("height"):
        raise FileRefused("There is no moving picture in this file.")

    began = _number(container.get("start_time")) or 0.0
    seconds = _said_length(picture, container, began, alone=len(real) == 1)
    fps = next(filter(None, (_rate(picture.get(name)) for name in ("avg_frame_rate", "r_frame_rate"))), None)
    if seconds is None or fps is None:
        counted_seconds, counted_fps = await _counted(media, path, picture["index"], began)
        seconds, fps = seconds or counted_seconds, fps or counted_fps

    stored, (width, height) = _sizes(picture)
    return Track(
        facts=ClipFacts(
            seconds=seconds,
            width=width,
            height=height,
            fps=fps,
            has_sound=any(stream.get("codec_type") == "audio" for stream in streams),
            codec=picture.get("codec_name", "unknown"),
        ),
        jumps=bool({"mov", "matroska"} & set(container.get("format_name", "").split(","))),
        colours=_colours(picture, min(width, height)),
        stored=stored,
    )


def stretch(
    clip: Track, path: Path, start_seconds: float, frames: int, fps: int, *, first: str = ""
) -> tuple[list[str | Path], str]:
    """The arguments and the filters that give exactly the pictures of one stretch, at `fps`, counted from 0.

    There are fewer than `frames` only where the clip's picture ends sooner. `first` is a filter for the clip's own
    pictures, before their rate or anything else is changed.
    """
    inputs, own = _own_pictures(clip, path, start_seconds, frames / fps + 1)
    return inputs, f"{own},{first + ',' if first else ''}fps={fps}:start_time=0,trim=end_frame={frames}"


def _own_pictures(clip: Track, path: Path, start_seconds: float, seconds: float) -> tuple[list[str | Path], str]:
    """The arguments and the filters that give a part of the clip as it is, counted from 0."""
    start, length = f"{start_seconds:.6f}", f"{seconds:.6f}"
    # A clip can change its size on the way. FFmpeg would then start the filters, and their counting, all over.
    whole = ["-reinit_filter", "0", *reading(path)]
    size = f"scale={clip.stored[0]}:{clip.stored[1]}"
    if clip.jumps:
        return ["-ss", start, "-t", length, *whole], size
    part = f"trim=start={start}:duration={length},setpts=PTS-{start}/TB,{size}"
    early = start_seconds - _JUMP_EARLY_SECONDS
    if early <= 0:
        return whole, part
    # Land somewhere well before the part, and find it by the file's own clock. Playing a long file from its start
    # would take so long without a sign of life that it would be given up.
    clock = ["-copyts", "-start_at_zero", "-ss", f"{early:.6f}"]
    return [*clock, *whole], part


async def mend_lines(media: Media, clip: Track, path: Path, start_seconds: float, seconds: float) -> str:
    """The filter that a part of old television needs, in which every second line shows a later moment. Else "".

    It is the pictures that tell. The file's own mark is often lost when film is stored anew, and sometimes wrong.
    """
    inputs, own = _own_pictures(clip, path, start_seconds, seconds)
    hard = 120 + clip.facts.seconds + 20 * seconds
    # Sideways, a smaller picture has less grain and just as many lines.
    look = ["-map", "0:V:0", "-vf", f"{own},scale=iw/4:ih:flags=area,idet", "-f", "null", "-"]
    ran = await media.run([*inputs, *look], hard_seconds=hard)
    found = [counts for line in ran.said if (counts := _LINES.match(line))]
    if not found:
        return ""
    even, odd, whole = map(int, found[-1].groups())
    if max(even, odd) < max(5, 4 * min(even, odd), 0.2 * (even + odd + whole)):
        return ""
    parity = f"parity={'tff' if even > odd else 'bff'}:deint=all"
    # A thin line that moves up or down can look the same. So take each picture apart into its two halves: only in old
    # television does as much move between the halves of one picture as from there to the next.
    _, halves = await small_pictures(media, inputs, f"{own},bwdif=mode=send_field:{parity}", hard)
    steps = [change(one, other) for one, other in pairwise(halves)]
    inside, between = sum(steps[2:-2:2]), sum(steps[3:-2:2])
    return f"bwdif=mode=send_frame:{parity}" if inside > _TWO_MOMENTS * between else ""


async def check_clip(
    media: Media,
    path: Path,
    *,
    start_seconds: float,
    seconds: float,
    needs_motion: bool,
    min_height: int = 480,
) -> tuple[Check, ...]:
    """Judge the stretch of a clip that a shot would use. `min_height` counts its shorter side.

    Raises EditFailed only for what is not the clip's fault, such as a full disk.
    """
    try:
        clip = await track(media, path)
    except FileRefused as refused:
        return _unplayable(str(refused))
    smaller = min(clip.facts.width, clip.facts.height)
    size = verdict(
        "large_enough",
        smaller >= min_height,
        f"It is {clip.facts.width} by {clip.facts.height}.",
        f"It is {clip.facts.width} by {clip.facts.height}, and its shorter side must be at least {min_height}.",
    )
    wanted = max(1, round(seconds * _FPS))
    inputs, stretched = stretch(clip, path, start_seconds, wanted, _FPS)
    hard = 60 + 20 * seconds + clip.facts.seconds
    try:
        said, shifted = await small_pictures(
            media, inputs, f"{stretched},{SCENES}", hard, small=small_shifted(), size=PICTURE_BYTES
        )
    except FileRefused as refused:
        return _unplayable(f"The part that is needed does not play to its end. {refused}", size)

    small = [as_it_is(picture) for picture in shifted]
    long_enough = verdict(
        "long_enough",
        len(small) >= wanted - round(SHORT_SECONDS * _FPS),
        f"It has all of the {seconds:.1f} seconds that are needed.",
        f"It has {len(small) / _FPS:.1f} of the {seconds:.1f} seconds that are needed.",
    )
    plays = verdict("plays", True, "The part that is needed plays without a fault.", "")
    if not small:
        rest = ("not_black", "not_frozen", "no_cut_inside")
        return (plays, long_enough, size, *(_unchecked(name, "It has no picture there.") for name in rest))
    # In a thread, because it can take a second or two in which other work must go on.
    found = await asyncio.to_thread(stops, shifted, clip.stored[0])
    return (plays, long_enough, size, _not_black(small), _not_frozen(found, len(small), needs_motion), _no_cut(said))


async def cuts(media: Media, path: Path) -> tuple[float, ...]:
    """When the scene changes, in seconds from the start of the clip."""
    clip = await track(media, path)
    # Sudden change shows as well in a small picture, and is found much sooner.
    look = ["-map", "0:V:0", "-vf", f"scale=320:-2,{SCENES}", "-f", "null", "-"]
    ran = await media.run([*reading(path), *look], hard_seconds=120 + 10 * clip.facts.seconds)
    return scene_changes(ran.said)


async def dissolves(media: Media, path: Path) -> tuple[tuple[float, float], ...]:
    """From when to when one scene comes slowly out of another, which is no sudden change. It takes about as long as to
    find the cuts. A camera that sweeps past something can look the same for a moment, which costs only that. What
    lasts longer than any dissolve is movement, and is left alone."""
    clip = await track(media, path)
    hard = 120 + 10 * clip.facts.seconds
    small = f"scale={_TINY}:{_TINY}:flags=area,format=gray"
    inputs = [*reading(path)]
    _, found = await small_pictures(media, inputs, f"fps={_SLOW_FPS}", hard, small=small, size=_TINY * _TINY)
    # In a thread, since a long film has many thousand pictures.
    return await asyncio.to_thread(_slow_changes, found)


def _slow_changes(tiny: Sequence[bytes]) -> tuple[tuple[float, float], ...]:
    """Halfway through a dissolve the picture is the mean of those before and after it, and it changes at an even pace.
    When something moves instead, it is no mean, and at a cut all of the change comes at once."""
    around, found = _AROUND, list[tuple[int, int]]()
    for at in range(around, len(tiny) - around):
        before, here, after = tiny[at - around], tiny[at], tiny[at + around]
        whole = change(before, after)
        if whole < _MUCH_CHANGE:
            continue
        off = sum(abs(2 * b - a - c) for a, b, c in zip(before, here, after, strict=True)) / 2 / len(here)
        fastest = max(change(tiny[one], tiny[one + 1]) for one in range(at - around, at + around))
        if max(off, fastest) < _UNEVEN * whole:
            if found and at - around <= found[-1][1]:
                found[-1] = found[-1][0], at + around
            else:
                found.append((at - around, at + around))
    rows: list[list[tuple[int, int]]] = []
    for first, last in found:
        # What was compared reaches beyond the dissolve on both sides, where hardly anything changes.
        steps = [change(tiny[one], tiny[one + 1]) for one in range(first, last)]
        fast = [first + number for number, step in enumerate(steps) if step >= _PART_OF_IT * max(steps)]
        begins, ends = fast[0], fast[-1] + 1
        if rows and begins - rows[-1][-1][1] < _SHORTEST_SCENE * _SLOW_FPS:
            rows[-1].append((begins, ends))
        else:
            rows.append([(begins, ends)])
    # Hardly apart they are one movement, such as a lamp that goes on and off.
    short = [row for row in rows if row[-1][1] - row[0][0] <= _LONGEST_DISSOLVE * _SLOW_FPS]
    return tuple((begins / _SLOW_FPS, ends / _SLOW_FPS) for row in short for begins, ends in row)


async def pictures(
    media: Media,
    path: Path,
    at_seconds: Sequence[float],
    out_dir: Path,
    *,
    width: int = 512,
    part: tuple[int, int, int, int] | None = None,
) -> tuple[Path, ...]:
    """One JPEG for each asked moment, in the same order. A moment past the end gives the last picture. With `part` it
    is only that part of each: from which point across and down, and how wide and high."""
    clip = await track(media, path)
    out_dir.mkdir(parents=True, exist_ok=True)
    left, top, wide, high = part or (0, 0, clip.facts.width, clip.facts.height)
    cut = f"crop={wide}:{high}:{left}:{top}," if part is not None else ""
    # Whole pairs of lines, as JPEG stores colour for two at a time.
    height = max(2, 2 * round(width * high / wide / 2))
    last = max(0.0, clip.facts.seconds - 1.5 / clip.facts.fps)
    look = f"{cut}scale={width}:{height}{clip.colours}:out_color_matrix=bt601:out_range=pc,format=yuvj420p"
    made = []
    for moment in at_seconds:
        moment = min(max(0.0, moment), last)
        inputs, stretched = stretch(clip, path, moment, 1, _FPS)
        out = out_dir / f"at-{round(moment * 1000):07d}.jpg"
        save = ["-map", "0:V:0", "-vf", f"{stretched},{look}", "-frames:v", "1", "-q:v", "3", "-f", "image2"]
        await media.run([*inputs, *save, "-update", "1", out], hard_seconds=120 + clip.facts.seconds)
        made.append(out)
    return tuple(made)


async def looks(media: Media, path: Path, at_seconds: Sequence[float]) -> list[bytes]:
    """The colours of one picture for each moment, as a few bytes, to tell which scenes look alike."""
    clip = await track(media, path)
    colours = f"scale=8:8:flags=area{clip.colours},format=rgb24"
    found = []
    for moment in at_seconds:
        inputs, stretched = stretch(clip, path, moment, 1, _FPS)
        hard = 120 + clip.facts.seconds
        _, small = await small_pictures(media, inputs, stretched, hard, small=colours, size=8 * 8 * 3)
        found.append(small[0] if small else bytes(8 * 8 * 3))
    return found


async def small_pictures(
    media: Media,
    inputs: Sequence[str | Path],
    filters: str,
    hard_seconds: float,
    *,
    small: str = f"scale={SMALL}:{SMALL}:flags=area,format=gray",
    size: int = SMALL * SMALL,
) -> tuple[tuple[str, ...], list[bytes]]:
    """What the filters said, and every picture as a small grey one of `size` bytes, as the filter `small` makes it.

    Any fault on the way is a refusal.
    """
    with tempfile.TemporaryDirectory(prefix="look-") as folder:
        out = Path(folder) / "small.raw"
        save = ["-map", "0:V:0", "-vf", f"{filters},{small}", "-fps_mode", "passthrough", "-f", "rawvideo"]
        try:
            ran = await media.run(["-xerror", *inputs, *save, out], hard_seconds=hard_seconds)
        except NothingMade:
            return (), []
        data = out.read_bytes()
    return ran.said, [data[at : at + size] for at in range(0, len(data) - size + 1, size)]


def scene_changes(said: Sequence[str]) -> tuple[float, ...]:
    return tuple(float(found[1]) for line in said if (found := _SCENE_CHANGE.match(line)))


def is_black(picture: bytes) -> bool:
    return sum(picture.translate(_DARK)) >= _BLACK_SHARE * len(picture)


def change(one: bytes, other: bytes) -> float:
    """How much the picture as a whole has changed, from 0 to 255."""
    total: int = sum(map(abs, map(sub, one, other)))
    return total / len(one)


def _not_black(small: Sequence[bytes]) -> Check:
    dark = [is_black(picture) for picture in small]
    longest = max(_runs(dark), default=0)
    return verdict(
        "not_black",
        longest < BLACK_SECONDS * _FPS,
        "It is never black.",
        f"It is black for {sum(dark) / _FPS:.1f} of its {len(small) / _FPS:.1f} seconds.",
    )


def _not_frozen(found: Stops, count: int, needs_motion: bool) -> Check:
    return verdict(
        "not_frozen",
        found.longest <= STILL_SECONDS * _FPS and (found.total <= _STILL_SHARE * count or not needs_motion),
        f"It is never still for longer than {max(found.longest / _FPS, 0.3):.1f} seconds.",
        f"It is still for {found.total / _FPS:.1f} of its {count / _FPS:.1f} seconds. "
        f"No part of it changes by more than {ceil(found.change)} of 255 in that time.",
    )


def _no_cut(said: Sequence[str]) -> Check:
    changes = scene_changes(said)
    when = ", ".join(f"{moment:.1f}" for moment in changes[:5])
    return verdict(
        "no_cut_inside",
        not changes,
        "It is one scene all through.",
        f"The scene changes inside it, after {when} seconds.",
    )


def _runs(flags: Sequence[bool]) -> list[int]:
    """How long each unbroken row of True is."""
    runs = [0]
    for flag in flags:
        if flag:
            runs[-1] += 1
        elif runs[-1]:
            runs.append(0)
    return runs


def verdict(name: str, passes: bool, good: str, bad: str) -> Check:
    return Check(name=name, status="pass" if passes else "fail", says=good if passes else bad, by=_BY)


def _unchecked(name: str, why: str) -> Check:
    return Check(name=name, status="not_checked", says=why, by=_BY)


def _unplayable(why: str, size: Check | None = None) -> tuple[Check, ...]:
    def unchecked(name: str) -> Check:
        return _unchecked(name, "This could not be looked at, because the clip does not play.")

    return (
        verdict("plays", False, "", why),
        unchecked("long_enough"),
        size or unchecked("large_enough"),
        *(unchecked(name) for name in ("not_black", "not_frozen", "no_cut_inside")),
    )


# --- Reading what FFprobe says


def _is_cover(stream: dict[str, Any]) -> bool:
    kind = stream.get("disposition", {})
    return bool(kind.get("attached_pic") or kind.get("timed_thumbnails"))


def _said_length(picture: dict[str, Any], container: dict[str, Any], began: float, *, alone: bool) -> float | None:
    """When the picture ends as the file says it, or None when it says nothing about the picture itself.

    The length of the whole file will not do when there is sound too: the sound may be the longer one.
    """
    own = _number(picture.get("duration"))
    if own:
        return (_number(picture.get("start_time")) or began) - began + own
    ends = re.fullmatch(r"(\d+):(\d\d):(\d\d(?:\.\d+)?)", picture.get("tags", {}).get("DURATION", ""))
    if ends:
        return (int(ends[1]) * 3600 + int(ends[2]) * 60 + float(ends[3]) - began) or None
    return _number(container.get("duration")) if alone else None


async def _counted(media: Media, path: Path, index: int, began: float) -> tuple[float, float]:
    """The length and the rate, from the pictures themselves."""
    entries = ["-show_entries", "frame=best_effort_timestamp_time,duration_time", "-of", "csv=p=0"]
    printed = await media.probe([*reading(path), "-select_streams", str(index), *entries], hard_seconds=300)
    moments = []
    lasts = 0.0
    for line in printed.decode("ascii", "replace").splitlines():
        moment, _, rest = line.partition(",")
        with suppress(ValueError):
            moments.append(float(moment))
            lasts = _number(rest.partition(",")[0]) or lasts
    if len(moments) < 2 or moments[-1] <= moments[0]:
        raise FileRefused("There is no moving picture in this file.")
    fps = (len(moments) - 1) / (moments[-1] - moments[0])
    return moments[-1] - began + (lasts or 1 / fps), fps


def _sizes(picture: dict[str, Any]) -> tuple[tuple[int, int], tuple[int, int]]:
    """The picture's size as it is stored and as it is shown, both turned as its tag says."""
    width, height = int(picture["width"]), int(picture["height"])
    across, _, down = picture.get("sample_aspect_ratio", "1:1").partition(":")
    shown = width
    if across.isdigit() and down.isdigit() and int(across) and int(down):
        shown = max(1, round(width * int(across) / int(down)))
    turned = next((data["rotation"] for data in picture.get("side_data_list", []) if "rotation" in data), 0)
    if round(float(turned) / 90) % 2:
        return (height, width), (height, shown)
    return (width, height), (shown, height)


def _colours(picture: dict[str, Any], smaller_side: int) -> str:
    options = ""
    if picture.get("color_space", "unknown") == "unknown" and smaller_side >= 720:
        # Large clips without a mark are made in the colours of HD, but FFmpeg would take them for old television.
        options += ":in_color_matrix=bt709"
    if picture.get("color_transfer") in ("smpte2084", "arib-std-b67"):
        # High dynamic range looks grey and flat unless it is brought to ordinary colours.
        options += ":out_primaries=bt709:out_transfer=bt709"
    return options


def _rate(value: object) -> float | None:
    above, _, below = str(value or "").partition("/")
    top, bottom = _number(above), _number(below or 1)
    rate = top / bottom if top and bottom else None
    # A file without a steady rate can claim thousands a second.
    return rate if rate is not None and 1 <= rate <= 480 else None


def _number(value: object) -> float | None:
    try:
        number = float(str(value))
    except ValueError:
        return None
    return number if isfinite(number) else None

