"""The edit list: everything that decides what a finished video looks and sounds like."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from salience.studio.contracts import Aspect


Join = Literal["cut", "crossfade", "dip", "slide", "wipe", "zoom"]


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    fps: int = 30

    def __post_init__(self) -> None:
        if min(self.width, self.height) < 2 or self.width % 2 or self.height % 2 or self.fps < 1:
            raise ValueError("a frame has an even width and height, and at least one picture a second")


@dataclass(frozen=True)
class CutShot:
    """A stretch of a clip as one shot. `frames` counts pictures of the video, and `focus` is what matters in the
    clip's picture, from (0, 0) at the top left to (1, 1). `join` is how the shot follows the one before.
    """

    clip: Path
    clip_sha256: str
    start_seconds: float
    frames: int
    focus: tuple[float, float] = (0.5, 0.5)
    framing: Literal["fill", "whole"] = "fill"  # whether the picture is cropped, or shown whole over a dark copy
    top: int | None = None  # where a whole picture begins, in pixels of the video from above; None for the middle
    share: float = 1.0  # how large it is, of the size at which it just fits
    join: Join = "cut"
    join_frames: int = 0
    # From when to when the clip was looked at and found good. No join shows anything beyond it. None for all of it.
    proved: tuple[float, float] | None = None
    number: int | None = None  # which shot of the video it is a piece of; None when each cut is a shot

    def __post_init__(self) -> None:
        if self.start_seconds < 0 or self.frames < 1 or self.join_frames < 0:
            raise ValueError("a shot starts inside its clip, has a picture or more, and joins for none or more")


@dataclass(frozen=True)
class Speech:
    """One spoken file and when it starts in the video. With `in_clip` it is a clip's own sound, in which people speak
    and all else is heard that is around them."""

    sound: Path
    start_ms: int
    in_clip: bool = False


@dataclass(frozen=True)
class Music:
    """`level_db` is its loudness where nobody speaks, on the same scale as the loudness of the whole video."""

    sound: Path
    level_db: float = -20.0


@dataclass(frozen=True)
class Lettering:
    """A see-through PNG of the video's size, and when it is shown. One that is named later lies on top.

    With `clip` it moves: that is a see-through clip as long as the video, as `master.see_through` stores one, and what
    it has at this time is shown. The PNG is then how it looks in the middle of its time. What moves lies on top.
    `role` is what it is for: a headline that moves can be heard when it comes in.
    """

    picture: Path
    start_ms: int
    end_ms: int
    clip: Path | None = None
    role: Literal["caption", "headline"] = "caption"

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
    # Plain is the speech as it is, and music. Full is what `sound.build_sound` tells.
    sound: Literal["plain", "full"] = "plain"

    def __post_init__(self) -> None:
        if not self.shots or any(piece.start_ms < 0 for piece in self.speech):
            raise ValueError("a video has at least one shot, and nobody speaks before it starts")

    @property
    def frames(self) -> int:
        return sum(shot.frames for shot in self.shots)

    def number_of(self, at: int) -> int:
        """Which shot of the video a cut belongs to, for a sentence to a person."""
        return self.shots[at].number or at + 1

    def shown(self, item: Lettering) -> tuple[int, int]:
        """The picture of the video that a lettering is first on, and the one that it is gone from."""
        first = round(item.start_ms * self.frame.fps / 1000)
        return first, min(self.frames, max(first + 1, round(item.end_ms * self.frame.fps / 1000)))


_FRAMES: dict[Aspect, Frame] = {
    "9:16": Frame(1080, 1920),
    "16:9": Frame(1920, 1080),
    "1:1": Frame(1080, 1080),
    "4:5": Frame(1080, 1350),
}


def frame_for(aspect: Aspect) -> Frame:
    return _FRAMES[aspect]
