"""How much moves in a clip by itself, apart from the camera. It runs the same on every system.

It is the twin of `tools/studio-mac/motion.swift` and gives the same two numbers. Pairs of pictures a fifth of a second
apart are taken from all over the clip. In each pair the second picture is laid over the first as the camera's own move
took it there: shifted, turned, zoomed or tilted. What is then still not found within one pixel is what moved by
itself. FFmpeg reads the pictures and numpy does the rest: no model looks at anything.

The Swift asks Apple's Vision how the camera moved, and this asks OpenCV: for the shift of the whole picture, and for
the move that most corners and edges in it agree on. All that follows is the Swift's, line by line and with its numbers:
the size of the pictures, the smoothing, what counts as grain, and the pixel of room for a lining up that is never
exact. So `MOVES` in `eyes.py` keeps its meaning.

It was checked by building `motion.swift` alone on a Mac and giving both the same clips, made by FFmpeg from one
photograph: still, panned slowly and fast, zoomed, turned, with grain, badly coded, fading out, dissolving into another,
and with a square that moves over it. Where nothing moves by itself both said 0.0000 to 0.0002. With the square both
said between 0.002 and 0.05 and never differed by more than 0.013, and the camera's move by no more than 0.002.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from math import floor, inf
from pathlib import Path

import cv2
import numpy as np
import numpy.typing as npt

from salience.studio.contracts import SeenMotion
from salience.studio.edit.ffmpeg import FileRefused, Media, NothingMade, reading
from salience.studio.edit.measure import facts

type _Greys = npt.NDArray[np.float32]  # one picture, rows from the top, 0 to 1
type _Move = npt.NDArray[np.float64]  # 3 by 3: where a pixel of the first picture is in the second

APART = 0.2  # seconds between two pictures that are compared
_MOST_PAIRS = 12
_FPS = 10  # so that pictures two apart are `APART` apart, and the one between them is halfway
_LONG = 640  # pixels on the longer side
_SLACK = 0.02  # how much a pixel may always differ and still count as the same, for the traces of compression
_MOST_SLACK = 0.06
_ALIKE = 0.004  # two pictures whose middle pixel differs by less lie well enough over each other
_MIXED = 0.03
_SOME_MOVES = 0.002  # under this, nothing is asked about a dissolve
_PLACES = 600  # corners and edges that are followed from one picture to the other, at most
_FEW_PLACES = 8  # fewer do not tell how the camera moved
_AGREES = 1.0  # pixels: a place this near to where the camera's move takes it went with the camera
_STAYS = np.eye(3)

TOO_SHORT = "The clip is too short to see whether anything in it moves."
TOO_FEW = "Too many of the clip's frames could not be read."


@dataclass(frozen=True)
class _Picture:
    sharp: _Greys
    pixels: _Greys  # the same, smoothed
    bytes: npt.NDArray[np.uint8]  # the smoothed one as it was read, 0 to 255


@dataclass(frozen=True)
class _Over:
    """The second picture, moved so that it lies over the first and with the same brightness, as after a fade."""

    move: _Move
    pixels: _Greys | None  # not a number outside the second picture; None when hardly any of it lies over the first
    rest: float  # how much the pixel in the middle of all differs


async def clip_motion(media: Media, path: Path) -> SeenMotion:
    """Measure the clip. Raises FileRefused, with a sentence for a person, when it cannot be told."""
    clip = await facts(media, path)
    if clip.seconds < 2 * APART:
        raise FileRefused(TOO_SHORT)
    count = max(1, min(_MOST_PAIRS, int(clip.seconds / (2 * APART))))
    room = clip.seconds - APART - 0.05  # the last pair starts a little before the end
    firsts = [int(room * (number + 0.5) / count * _FPS) for number in range(count)]
    wanted = sorted({first + step for first in firsts for step in range(3)})
    scale = _LONG / max(clip.width, clip.height)
    width, height = max(16, int(clip.width * scale)), max(16, int(clip.height * scale))
    chosen = "+".join(f"between(n,{first},{first + 2})" for first in firsts)
    small = f"fps={_FPS}:start_time=0,select='{chosen}',scale={width}:{height}:flags=bicubic:out_range=pc,format=gray"
    with tempfile.TemporaryDirectory(prefix="motion-") as folder:
        out = Path(folder) / "greys.raw"
        save = ["-map", "0:V:0", "-vf", small, "-fps_mode", "passthrough", "-f", "rawvideo"]
        try:
            await media.run(
                ["-xerror", "-reinit_filter", "0", *reading(path), *save, out], hard_seconds=120 + clip.seconds
            )
        except NothingMade:
            raise FileRefused(TOO_FEW) from None
        data = await asyncio.to_thread(out.read_bytes)
    # A clip that ends sooner than it says lacks the last ones.
    greys = np.frombuffer(data[: len(data) // (width * height) * width * height], np.uint8).reshape(-1, height, width)
    read = dict(zip(wanted, greys, strict=False))
    pairs = [
        (read[first], read.get(first + 1), read[first + 2]) for first in firsts if first + 2 in read and first in read
    ]
    if len(pairs) * 2 < count:
        raise FileRefused(TOO_FEW)
    return await asyncio.to_thread(motion_of, pairs)


def motion_of(
    pairs: Sequence[tuple[npt.NDArray[np.uint8], npt.NDArray[np.uint8] | None, npt.NDArray[np.uint8]]],
) -> SeenMotion:
    """The middle one of pairs of grey pictures, each with the picture halfway between them where there is one.

    So a cut, a flash or a dissolve between two stills, which change the whole picture for a moment, do not make a
    slide show look alive.
    """
    shares, cameras = [], []
    for before, halfway, after in pairs:
        first, second = _picture(before), _picture(after)
        share, camera = _compared(first, second)
        # A dissolve, a flicker of light or a light leak changes the picture without moving anything. Halfway it is
        # just the mix of what was before and what comes after. A thing that moves is not, as far as sharp edges show.
        if share > _SOME_MOVES and halfway is not None:
            mix = (first.sharp + second.sharp) / 2
            if _changed(_picture(halfway).sharp, mix) < _changed(first.sharp, second.sharp) / 20:
                share = 0.0
        shares.append(share)
        cameras.append(camera)
    return SeenMotion(by_itself=min(1.0, _middle(shares)), camera=_middle(cameras))


def _middle(values: Sequence[float]) -> float:
    return floor(sorted(values)[(len(values) - 1) // 2] * 10_000 + 0.5) / 10_000


def _picture(grey: npt.NDArray[np.uint8]) -> _Picture:
    """Each pixel also as the mean of the 5 by 5 around it, so that film grain does not count as things that move."""
    smooth = np.asarray(cv2.blur(grey, (5, 5), borderType=cv2.BORDER_REPLICATE), np.uint8)
    return _Picture(_greys(grey), _greys(smooth), smooth)


def _greys(grey: npt.NDArray[np.uint8]) -> _Greys:
    return np.asarray(grey, np.float32) / np.float32(255)


def _compared(first: _Picture, second: _Picture) -> tuple[float, float]:
    """Line the second picture up with the first in several ways and keep the one that leaves least: the share that
    is left, and how far the camera went, in picture widths a second."""
    tried = [_over(first, second, _STAYS)]
    for start in (_shift(first, second), _STAYS):
        if start is not _STAYS:
            tried.append(_over(first, second, start))
        tried += [_over(first, second, move) for move in _followed(first, second, start)]
        if tried[-1].rest < _ALIKE:
            break
    # What differs all over the picture, even where it lies best, is grain. Taken from the best place alone, so that
    # a wrong one, where everything differs, cannot excuse itself.
    grain = min(one.rest for one in tried)
    left, best = min((_share_not_in(first, one, grain), at) for at, one in enumerate(tried))
    return left, _distance(tried[best].move, first.pixels.shape) / APART


def _shift(first: _Picture, second: _Picture) -> _Move:
    """The shift of the whole picture, which is found also when it jumps far."""
    high, wide = first.pixels.shape
    (across, down), _ = cv2.phaseCorrelate(first.pixels, second.pixels, cv2.createHanningWindow((wide, high), cv2.CV_32F))
    move = np.eye(3)
    move[:2, 2] = across, down
    return move


def _followed(first: _Picture, second: _Picture, start: _Move) -> list[_Move]:
    """The camera's move as the picture's corners and edges show it, looked for near `start`: first as a shift, a
    turn and a zoom alone, then with a tilt too, which is all that a camera does to a flat picture. Most places must
    agree on it, so a thing that moves does not pull the camera along."""
    high, wide = first.pixels.shape
    places = cv2.goodFeaturesToTrack(first.bytes, _PLACES, 0.01, max(4.0, wide / 80))
    if places is None or len(places) < _FEW_PLACES:
        return []
    guess = cv2.perspectiveTransform(places.astype(np.float64), start).astype(np.float32)
    found, kept, _ = cv2.calcOpticalFlowPyrLK(
        first.bytes, second.bytes, places, guess, winSize=(21, 21), maxLevel=3, flags=cv2.OPTFLOW_USE_INITIAL_FLOW
    )
    kept = kept.ravel() == 1
    if int(kept.sum()) < _FEW_PLACES:
        return []
    here, there = places[kept], found[kept]
    moves = []
    plain, _ = cv2.estimateAffinePartial2D(here, there, method=cv2.RANSAC, ransacReprojThreshold=_AGREES)
    if plain is not None:
        moves.append(np.vstack([plain, [0.0, 0.0, 1.0]]))
    tilted, _ = cv2.findHomography(here, there, cv2.RANSAC, _AGREES)
    if tilted is not None and abs(tilted[2, 2]) > 1e-9:
        moves.append(tilted / tilted[2, 2])
    return moves


def _light(mine: _Greys, theirs: _Greys) -> tuple[float, float]:
    """What turns the brightness of one picture into that of the other, as in a fade: so many times, and so much
    more. Places without a value are skipped."""
    known = ~np.isnan(theirs)
    if not known.any():
        return 1.0, 0.0
    one, other = mine[known].astype(np.float64), theirs[known].astype(np.float64)
    spread = float(other.var())
    slope = (float((one * other).mean()) - float(one.mean()) * float(other.mean())) / spread if spread > 0.0001 else 1.0
    gain = max(0.25, min(4.0, slope))
    return gain, float(one.mean()) - gain * float(other.mean())


def _over(first: _Picture, second: _Picture, move: _Move) -> _Over:
    high, wide = first.pixels.shape
    laid = cv2.warpPerspective(
        second.pixels, move, (wide, high), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
        borderMode=cv2.BORDER_CONSTANT, borderValue=float("nan"),
    )  # fmt: skip
    there: _Greys = np.asarray(laid, np.float32)
    known = ~np.isnan(there)
    if int(known.sum()) * 4 <= known.size:
        return _Over(move, None, inf)
    gain, lift = _light(first.pixels, there)
    there = np.asarray(gain * there + lift, np.float32)
    # One in some hundred pixels is enough to know the middle one.
    rests = np.abs(first.pixels.ravel()[::97] - there.ravel()[::97])
    rests = np.sort(rests[~np.isnan(rests)])
    return _Over(move, there, float(rests[len(rests) // 2]) if len(rests) else inf)


def _share_not_in(first: _Picture, over: _Over, grain: float) -> float:
    """The share of the first picture that is not found in the one that lies over it. One pixel to any side is still
    found, because no lining up is exact."""
    there = over.pixels
    if there is None:
        return 1.0
    # Water or leaves that move all over the picture look like grain too, so there is an end to what it explains.
    slack = min(_MOST_SLACK, max(_SLACK, 4.5 * grain))
    high, wide = there.shape
    around = [(down, across) for down in range(3) for across in range(3)]
    near = [there[down : high - 2 + down, across : wide - 2 + across] for down, across in around]
    # A place outside the other picture is not a number, and neither is then the least or the most.
    least, most = np.minimum.reduce(near), np.maximum.reduce(near)
    looked = ~np.isnan(least)
    if not looked.any():
        return 1.0
    inner = first.pixels[1:-1, 1:-1]
    with np.errstate(invalid="ignore"):
        gone_inside = looked & ((inner < least - slack) | (inner > most + slack))
    gone = np.zeros((high, wide), np.int8)
    gone[1:-1, 1:-1] = gone_inside
    # A pixel almost alone is grain and not a thing that moved.
    beside = sum(gone[down : high - 2 + down, across : wide - 2 + across] for down, across in around)
    return float(np.count_nonzero(gone_inside & (beside >= 4))) / float(np.count_nonzero(looked))


def _changed(one: _Greys, other: _Greys) -> float:
    """The share of a picture that is not the same in the other one, pixel by pixel."""
    gain, lift = _light(one, other)
    return float(np.mean(np.abs(one - gain * other - lift) > _MIXED))


def _distance(move: _Move, full: tuple[int, ...]) -> float:
    """How far a move takes the middle of each quarter of the picture, on average, in picture widths."""
    high, wide = full
    quarters = np.array([[[wide * across, high * down]] for across in (0.25, 0.75) for down in (0.25, 0.75)])
    moved = cv2.perspectiveTransform(quarters, move)
    return float(np.linalg.norm(moved - quarters, axis=2).mean()) / wide
