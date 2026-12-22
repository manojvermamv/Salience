"""Turns an edit list into the finished video, and checks the file that came out.

Each shot is cut once and kept. Joining, lettering and coding happen in one last pass, with sound that was built to
the length of the picture. The file gets its name only after it has been played to its end.
"""

from __future__ import annotations

import tempfile
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from secrets import token_hex
from typing import Literal

from salience.studio.contracts import Aspect
from salience.studio.edit.ffmpeg import THREADS, EditFailed, FileRefused, Media
from salience.studio.edit.shots import HD_COLOURS, Cut, CutShot, Frame, cut_shot, file_sha256
from salience.studio.edit.sound import Music, Speech, build_sound

__all__ = [
    "CutShot",
    "EditList",
    "Frame",
    "Lettering",
    "MasterFacts",
    "Music",
    "Speech",
    "frame_for",
    "render_master",
]

_FRAMES: dict[Aspect, Frame] = {
    "9:16": Frame(1080, 1920),
    "16:9": Frame(1920, 1080),
    "1:1": Frame(1080, 1080),
    "4:5": Frame(1080, 1350),
}
_ENCODE = (
    f"-c:v libx264 -preset veryfast -crf 19 -maxrate 16M -bufsize 32M -profile:v high -pix_fmt yuv420p "
    f"-threads {THREADS} -c:a aac -b:a 192k -movflags +faststart -map_metadata -1 -bitexact"
).split()
# Room on the disk, on the safe side: kept cuts by their size in pixels, the rest by the second.
_CUT_BYTES_PER_PIXEL_SECOND = 3
_BYTES_PER_SECOND = 4_000_000
_LEFT_OVER_SECONDS = 24 * 3600


@dataclass(frozen=True)
class Lettering:
    """A see-through PNG of the video's size, and when it is shown. One that is named later lies on top."""

    picture: Path
    start_ms: int
    end_ms: int

    def __post_init__(self) -> None:
        if not 0 <= self.start_ms < self.end_ms:
            raise ValueError("lettering is shown from one moment to a later one")


@dataclass(frozen=True)
class EditList:
    frame: Frame
    shots: tuple[CutShot, ...]
    speech: tuple[Speech, ...] = ()
    music: Music | None = None
    lettering: tuple[Lettering, ...] = ()
    loudness: float = -14.0  # LUFS
    peak: float = -1.0  # dB

    def __post_init__(self) -> None:
        if not self.shots or any(piece.start_ms < 0 for piece in self.speech):
            raise ValueError("a video has at least one shot, and nobody speaks before it starts")

    @property
    def frames(self) -> int:
        return sum(shot.frames for shot in self.shots)


@dataclass(frozen=True)
class MasterFacts:
    sha256: str
    seconds: float
    reused_shots: int
    notes: tuple[str, ...] = ()  # what came out otherwise than the edit list says, each as a sentence


@dataclass(frozen=True)
class _Join:
    """How a shot follows the one before: `early` pictures before the change and `late` ones after it are shared."""

    kind: Literal["cut", "crossfade", "dip"] = "cut"
    early: int = 0
    late: int = 0


@dataclass(frozen=True)
class _Card:
    picture: Path
    first: int  # the picture of the video it is first shown on
    end: int  # and the one it is gone on


def frame_for(aspect: Aspect) -> Frame:
    return _FRAMES[aspect]


async def render_master(
    media: Media, edit: EditList, out: Path, cache: Path, *, on_progress: Callable[[float], None] | None = None
) -> MasterFacts:
    """Make the video. Cuts that `cache` already holds are used again, also after a failure or a stop.

    `on_progress` hears the share that is done, from 0 to 1. Raises EditFailed, and then `out` is as it was.
    """
    fps, frames = edit.frame.fps, edit.frames
    cards, notes = _cards(edit)
    cache.mkdir(parents=True, exist_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    _clear_left_overs(cache)
    pixels = edit.frame.width * edit.frame.height
    media.require_space(cache, round(frames / fps * (pixels * _CUT_BYTES_PER_PIXEL_SECOND + _BYTES_PER_SECOND)))
    # In seconds of video, by how long each takes: cutting, the last pass, and playing the result.
    seconds = frames / fps
    progress = _Progress(on_progress, seconds + 2 * seconds + seconds / 2)

    unproved = out.with_name(f".master-{token_hex(8)}.mp4")
    with tempfile.TemporaryDirectory(prefix=".work-", dir=cache) as folder:
        work = Path(folder)
        sound = await build_sound(
            media,
            speech=edit.speech,
            music=edit.music,
            frames=frames,
            fps=fps,
            loudness=edit.loudness,
            peak=edit.peak,
            work=work,
        )
        cuts = []
        for number, shot in enumerate(edit.shots, 1):
            try:
                cuts.append(await cut_shot(media, shot, edit.frame, cache, progress.step(shot.frames / fps)))
            except FileRefused as refused:
                raise EditFailed(f"Shot {number} could not be cut. {refused}") from None
        joins, plain = _joins(edit.shots, cuts, fps)
        lanes = [
            await _lane_file(media, lane, edit.frame, work, f"lane-{at}") for at, lane in enumerate(_lanes(cards))
        ]
        inputs: list[str | Path] = []
        for file in [*(cut.path for cut in cuts), *lanes, sound]:
            inputs += ["-threads", "1", "-i", file]
        graph = ";".join([*_picture(edit, cuts, joins), *_overlays(_lanes(cards), len(cuts), fps)])
        streams = ["-map", "[picture]", "-map", f"{len(cuts) + len(lanes)}:a:0", "-frames:v", str(frames)]
        try:
            coding = [*_ENCODE, "-g", str(2 * fps)]
            await media.run(
                ["-xerror", *inputs, "-filter_complex", graph, *streams, *coding, unproved],
                hard_seconds=180 + 30 * seconds,
                on_progress=progress.step(2 * seconds),
            )
            await _prove(media, unproved, frames, seconds, progress.step(seconds / 2))
            digest = file_sha256(unproved)
            unproved.replace(out)
        finally:
            unproved.unlink(missing_ok=True)
    progress.end()
    return MasterFacts(digest, seconds, sum(cut.reused for cut in cuts), (*plain, *notes))


async def _prove(
    media: Media, video: Path, frames: int, seconds: float, on_progress: Callable[[float], None] | None
) -> None:
    """Play the file to its end, so that one that was cut short never gets the name of a finished one."""
    play = ["-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"]
    try:
        ran = await media.run([*_opening(video), *play], hard_seconds=120 + 10 * seconds, on_progress=on_progress)
    except FileRefused:
        raise EditFailed("The finished video does not play to its end, so it was not kept.") from None
    if ran.frames != frames:
        raise EditFailed(f"The finished video has {ran.frames} pictures instead of {frames}, so it was not kept.")


def _opening(video: Path) -> list[str | Path]:
    """The arguments that open a file of our own, where any fault at all is a failure."""
    return ["-xerror", "-threads", str(THREADS), "-i", video]


# --- The picture


def _joins(shots: Sequence[CutShot], cuts: Sequence[Cut], fps: int) -> tuple[list[_Join], list[str]]:
    """How each shot joins the one before without moving anything, and a note for each that has to be a plain cut."""
    joins = [_Join()]
    notes = []
    for number in range(1, len(shots)):
        shot, wanted = shots[number], shots[number].join_frames
        if shot.join == "cut" or wanted < 2:
            joins.append(_Join())
            continue
        # Pictures of the shot before that the join before has not used.
        free = shots[number - 1].frames - joins[-1].late
        if shot.join == "crossfade":
            # The next shot can show early only what it has before its start, and this one stay on only while it has more.
            least = max(0, wanted - cuts[number - 1].after, wanted - shot.frames)
            most = min(wanted, cuts[number].before, free)
            early = min(max(wanted // 2, least), most)
            fits = least <= most
            why = f"the clips have no extra picture for a crossfade of {wanted / fps:.1f} seconds"
        else:
            early = wanted // 2
            fits = early <= free and wanted - early <= shot.frames
            why = f"the shots are too short for a dip to black of {wanted / fps:.1f} seconds"
        if fits:
            joins.append(_Join(shot.join, early, wanted - early))
        else:
            joins.append(_Join())
            notes.append(f"Shot {number + 1} follows with a plain cut: {why}.")
    return joins, notes


def _picture(edit: EditList, cuts: Sequence[Cut], joins: Sequence[_Join]) -> list[str]:
    """The filters that trim every cut to its pictures and put them one after the other, as [joined]."""
    fps = edit.frame.fps
    chains = []
    rows: list[tuple[str, int]] = []  # shots that crossfade into each other, and how many pictures they have together
    for at, (shot, cut, into) in enumerate(zip(edit.shots, cuts, joins, strict=True)):
        out_of = joins[at + 1] if at + 1 < len(joins) else _Join()
        earlier = into.early if into.kind == "crossfade" else 0
        later = out_of.late if out_of.kind == "crossfade" else 0
        first = cut.skip + cut.before - earlier
        length = earlier + shot.frames + later
        steps = [
            f"trim=start_frame={first}:end_frame={cut.skip + cut.before + cut.own + later}",
            "setpts=PTS-STARTPTS",
            f"fps={fps}",
        ]
        if cut.own < shot.frames:
            steps.append(f"tpad=stop_mode=clone:stop={shot.frames - cut.own}")
        if into.kind == "dip":
            steps.append(f"fade=t=in:start_frame=0:nb_frames={into.late}")
        if out_of.kind == "dip":
            steps.append(f"fade=t=out:start_frame={length - out_of.early}:nb_frames={out_of.early}")
        chains.append(f"[{at}:v]{','.join(steps)}[shot{at}]")
        if into.kind == "crossfade":
            row, had = rows[-1]
            shared = into.early + into.late
            offset = f"duration={shared / fps:.6f}:offset={(had - shared) / fps:.6f}"
            chains.append(f"[{row}][shot{at}]xfade=transition=fade:{offset}[row{at}]")
            rows[-1] = (f"row{at}", had + length - shared)
        else:
            rows.append((f"shot{at}", length))
    chains.append("".join(f"[{row}]" for row, _ in rows) + f"concat=n={len(rows)}:v=1:a=0[joined]")
    return chains


# --- Lettering


def _cards(edit: EditList) -> tuple[list[_Card], list[str]]:
    """The lettering in pictures of the video. Refuses what would cover the video or not fit on it."""
    cards = []
    notes = []
    for number, item in enumerate(edit.lettering, 1):
        width, height, see_through = _png(item.picture, number)
        if (width, height) != (edit.frame.width, edit.frame.height):
            raise EditFailed(
                f"Lettering {number} is {width} by {height}, "
                f"but the video is {edit.frame.width} by {edit.frame.height}."
            )
        if not see_through:
            raise EditFailed(f"Lettering {number} is not see-through, so it would hide the video.")
        first = round(item.start_ms * edit.frame.fps / 1000)
        end = min(edit.frames, max(first + 1, round(item.end_ms * edit.frame.fps / 1000)))
        if first < end:
            cards.append(_Card(item.picture, first, end))
        else:
            notes.append(f"Lettering {number} comes after the video has ended, so it is not shown.")
    return cards, notes


def _png(path: Path, number: int) -> tuple[int, int, bool]:
    """A PNG's width and height, and whether anything can be seen through it."""
    start = b""
    with suppress(OSError), path.open("rb") as file:
        start = file.read(65_536)
    if start[:8] != b"\x89PNG\r\n\x1a\n" or start[12:16] != b"IHDR":
        raise EditFailed(f"Lettering {number} is not a PNG picture.")
    has_alpha = start[25] in (4, 6) or b"tRNS" in start.partition(b"IDAT")[0]
    return int.from_bytes(start[16:20]), int.from_bytes(start[20:24]), has_alpha


def _lanes(cards: Sequence[_Card]) -> list[list[_Card]]:
    """The cards in as few rows as keep every card above the earlier ones that it meets.

    Each row is one stream, so a video with a hundred captions needs no more memory than one with two.
    """
    lanes: list[list[_Card]] = []
    for card in cards:
        meets = [at for at, lane in enumerate(lanes) if any(o.first < card.end and card.first < o.end for o in lane)]
        at = max(meets, default=-1) + 1
        if at == len(lanes):
            lanes.append([])
        lanes[at].append(card)
    return [sorted(lane, key=lambda card: card.first) for lane in lanes]


async def _lane_file(media: Media, lane: Sequence[_Card], frame: Frame, work: Path, name: str) -> Path:
    """One row of cards as a see-through video with one picture for each card. It starts when the first one appears.

    It is made apart from the last pass, because pictures stored in different ways would restart that one's filters.
    """
    lines = ["ffconcat version 1.0"]
    ends = [*(card.first for card in lane[1:]), lane[-1].end]
    out = work / f"{name}.nut"
    # A place with a plain name, because FFmpeg reads a "?" or a "%d" in a folder's name as a sign to it.
    with tempfile.TemporaryDirectory(prefix="lettering-") as folder:
        for at, (card, end) in enumerate(zip(lane, ends, strict=True)):
            (Path(folder) / f"{at}.png").symlink_to(card.picture.resolve())
            lasts = (end - card.first) / frame.fps
            lines += [f"file {at}.png", f"option framerate {frame.fps}", f"duration {lasts:.6f}"]
        listed = Path(folder) / "list.ffconcat"
        listed.write_text("\n".join(lines) + "\n", encoding="ascii")
        given: list[str | Path] = ["-xerror", "-f", "concat", "-safe", "0", "-protocol_whitelist", "file", "-i", listed]
        # The clock must be the video's own, or the moments are rounded to a coarser one.
        look = ["-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuva420p", "-fps_mode", "passthrough"]
        save: list[str | Path] = ["-enc_time_base", f"1/{frame.fps}", "-c:v", "ffv1", "-threads", str(THREADS), out]
        ran = await media.run([*given, *look, *save], hard_seconds=120)
    if ran.frames != len(lane):
        raise EditFailed("The lettering could not be put together.")
    return out


def _overlays(lanes: Sequence[Sequence[_Card]], first_input: int, fps: int) -> list[str]:
    """The filters that lay the lettering over [joined], as [picture]."""
    chains = []
    below = "joined"
    for at, lane in enumerate(lanes):
        # Half a picture early, so that rounding cannot move a card to the next one.
        shown = "+".join(f"between(t,{(c.first - 0.5) / fps:.4f},{(c.end - 0.5) / fps:.4f})" for c in lane)
        # Without the mark, FFmpeg would take these for the colours of old television and change them.
        chains.append(f"[{first_input + at}:v]setpts=PTS+{lane[0].first}/({fps}*TB),{HD_COLOURS}[lane{at}]")
        chains.append(f"[{below}][lane{at}]overlay=format=yuv420:enable='{shown}'[lettered{at}]")
        below = f"lettered{at}"
    chains.append(f"[{below}]format=yuv420p,{HD_COLOURS}[picture]")
    return chains


# --- Housekeeping


class _Progress:
    """Turns the seconds each step has done into one share of the whole that only grows."""

    def __init__(self, hear: Callable[[float], None] | None, whole: float) -> None:
        self._hear = hear
        self._whole = whole
        self._begun = 0.0
        self._told = 0.0

    def step(self, size: float) -> Callable[[float], None]:
        """Begin the next step. What comes back takes the seconds that it has done."""
        before = self._begun
        self._begun += size
        self._tell(before)
        return lambda seconds: self._tell(before + min(seconds, size))

    def end(self) -> None:
        self._tell(self._whole)

    def _tell(self, done: float) -> None:
        share = min(1.0, done / self._whole)
        if self._hear is not None and share > self._told:
            self._told = share
            self._hear(share)


def _clear_left_overs(cache: Path) -> None:
    """Remove what a worker that was killed left behind. Another worker's own files are never that old."""
    for path in cache.glob(".*"):
        with suppress(OSError):
            if path.name.startswith((".cut-", ".part-")) and time.time() - path.stat().st_mtime > _LEFT_OVER_SECONDS:
                path.unlink()
