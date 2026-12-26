"""A still picture as a clip: it is pushed in on slowly, and says whose picture it is.

It never looks like something that was filmed. A picture that would lose too much in the video's shape stands whole
over a dark copy of itself, and every one carries its credit from the first moment to the last.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from salience.studio.edit.editlist import Frame
from salience.studio.edit.ffmpeg import THREADS, EditFailed, FileRefused, Media
from salience.studio.edit.shots import HD_COLOURS
from salience.studio.lettering import drawn_box, opened
from salience.studio.safe import is_upright, safe_area

MOST_ENLARGED = 1.35  # how much larger than it is a picture may be shown and still look sharp
MOST_PIXELS = 120_000_000  # a larger picture would take too much memory to open

_FILLS_FROM = 0.6  # a picture that would lose more than the rest of this is shown whole
_WIDEST = 4 / 3  # of a whole picture, and turned the tallest; what lies beyond is cut off its ends
_CAPTIONS = 0.163  # how tall captions of two lines are, as a share of the frame's shorter side
_PUSH_A_SECOND, _MOST_PUSH = 0.012, 0.1  # how much larger the picture gets
_BAND = 0.55  # how dark the band behind the credit is, without which it is lost on a bright picture
_BAND_EDGE = 6  # rows of it above the credit, and as many below
_GAP = 0.005  # between the end of the safe area and the credit, as a share of the frame's height
_CREDIT = 0.045  # how tall a credit in an upright video may be, as a share of its height: two lines at 9 by 16
_ENCODE = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-threads", str(THREADS)]


@dataclass(frozen=True)
class _Shown:
    """The part of a picture that is seen, and the place in the frame where it is, both as width and height."""

    part: tuple[int, int]
    place: tuple[int, int]


async def picture_size(media: Media, picture: Path) -> tuple[int, int]:
    """Width and height as a person sees it, so after it was turned. Raises FileRefused for what is no picture."""
    asked = ["-show_entries", "frame=width,height:frame_side_data=rotation", "-read_intervals", "%+#1", "-of", "json"]
    try:
        frame = json.loads(await media.probe([*opened(picture), *asked]))["frames"][0]
        width, height = int(frame["width"]), int(frame["height"])
        turned = next((side["rotation"] for side in frame.get("side_data_list", []) if "rotation" in side), 0)
    except (FileRefused, ValueError, LookupError, TypeError):
        raise FileRefused("This file could not be read as a picture.") from None
    return (height, width) if round(turned) % 180 else (width, height)


def enlarged(width: int, height: int, frame: Frame) -> float:
    """How much larger than it is a video would show a picture."""
    shown = _shown(width, height, frame)
    return shown.place[0] / shown.part[0]


def credit_room(frame: Frame) -> int:
    """How tall a credit may be. It stands right under the safe area, at whose lower end captions are. An app writes there
    under an upright video, so in such a one the credit stands at the upper end."""
    if is_upright(frame.width, frame.height):
        return round(_CREDIT * frame.height)
    return frame.height - 2 - _credit_top(frame)


def beside_credit(frame: Frame) -> tuple[int, int]:
    """From which row of a clip to which, both even, nothing of its credit stands, nor of the band behind it."""
    if is_upright(frame.width, frame.height):
        return 2 * -(-(_credit_top(frame) + credit_room(frame) + _BAND_EDGE) // 2), frame.height
    return 0, 2 * ((_credit_top(frame) - _BAND_EDGE) // 2)


def _credit_top(frame: Frame) -> int:
    area = safe_area(frame.width, frame.height)
    return area.top if is_upright(frame.width, frame.height) else area.bottom + round(_GAP * frame.height)


async def moving_picture(
    media: Media, picture: Path, credit: Path, frame: Frame, seconds: float, out: Path, *, outward: bool = False
) -> None:
    """Make the clip. `credit` is lettering of the frame's size, as the lettering tool makes it."""
    shown = _shown(*await picture_size(media, picture), frame)
    left, first, right, last = await drawn_box(media, credit, out.parent)
    area, credit_top = safe_area(frame.width, frame.height), _credit_top(frame)
    if not is_upright(frame.width, frame.height) or (area.left <= left and right <= area.right):
        wide, high, at = right - left, last - first, left
    else:  # it reaches to where an app has something of its own
        scale = min(1.0, (area.right - area.left) / (right - left))
        wide, high = int((right - left) * scale), max(1, int((last - first) * scale))
        at = (area.left + area.right - wide) // 2
    if high > credit_room(frame):
        raise EditFailed("The credit of the picture is too long for its place.")
    frames = max(1, round(seconds * frame.fps))
    front = f"crop={shown.part[0]}:{shown.part[1]},{_pushed(shown.place, frames, seconds, frame.fps, outward)}"
    if shown.place == (frame.width, frame.height):
        scene = f"[0:V:0]{front}[scene]"
    else:
        # The copy is blurred while it is small, which takes a fraction of the time and looks the same.
        small = Frame(2 * round(frame.width / 32), 2 * round(frame.height / 32))
        fills = f"crop='min(iw,ih*{frame.width}/{frame.height})':'min(ih,iw*{frame.height}/{frame.width})'"
        across, top = (frame.width - shown.place[0]) // 2, _top(shown.place[1], frame)
        scene = (
            f"[0:V:0]split[one][two];[one]{front}[front];[two]{fills},{_sized(small.width, small.height, 'area')},"
            f"gblur=sigma={0.05 * small.width:.2f},lutyuv=y=16+(val-16)*0.42,"
            f"scale={frame.width}:{frame.height}:flags=bicubic,{_held(frames, frame.fps)}[behind];"
            f"[behind][front]overlay={across}:{top}:format=yuv444[scene]"
        )
    band = f"drawbox=x=0:y={credit_top - _BAND_EDGE}:w=iw:h={high + 2 * _BAND_EDGE}:c=black@{_BAND}:t=fill"
    graph = (
        f"{scene};[scene]{band}[banded];[1:V:0]format=rgba,crop={right - left}:{last - first}:{left}:{first},"
        f"scale={wide}:{high}:flags=lanczos[credit];"
        f"[banded][credit]overlay={at}:{credit_top}:format=yuv444,format=yuv420p,{HD_COLOURS}"
    )
    save = ["-frames:v", str(frames), "-r", str(frame.fps), *_ENCODE, "-map_metadata", "-1", "-movflags", "+faststart"]
    hard = 60 + 6 * seconds
    await media.run([*opened(picture), *opened(credit), "-filter_complex", graph, *save, out], hard_seconds=hard)


def _shown(width: int, height: int, frame: Frame) -> _Shown:
    shape = frame.width / frame.height
    part = _largest(width, height, shape)
    if part[0] * part[1] >= _FILLS_FROM * width * height and frame.width <= MOST_ENLARGED * part[0]:
        return _Shown(part, (frame.width, frame.height))
    shape = min(_WIDEST, max(1 / _WIDEST, width / height))
    across, down = _largest(frame.width, frame.height, shape)
    return _Shown(_largest(width, height, shape), (2 * (across // 2), 2 * (down // 2)))


def _largest(width: int, height: int, shape: float) -> tuple[int, int]:
    """The largest part of a picture that is `shape` times as wide as it is high."""
    return min(width, round(height * shape)), min(height, round(width / shape))


def _top(height: int, frame: Frame) -> int:
    """Where a whole picture begins: in the middle, but in a tall video above the captions where it can be."""
    middle = (frame.height - height) // 2
    if not is_upright(frame.width, frame.height):
        return middle
    area = safe_area(frame.width, frame.height)
    top, bottom = area.top, area.bottom
    captions = bottom - round(_CAPTIONS * min(frame.width, frame.height))
    return max(min(middle, (top + captions - height) // 2, captions - 4 - height), min(middle, top // 2))


def _pushed(place: tuple[int, int], frames: int, seconds: float, fps: int, outward: bool) -> str:
    """The filters that make the picture grow in its place, or shrink with `outward`.

    `perspective` places it between the pixels. `zoompan` and `crop` only move by whole ones, which trembles.
    """
    push = min(_MOST_PUSH, _PUSH_A_SECOND * seconds)
    # As large as the picture is when it is nearest, so that it is sharp there too.
    width, height = (2 * round(side * (1 + push) / 2) for side in place)
    done = f"on/{frames}"
    edge = f"{push / (1 + push) / 2:.6f}*{f'(1-{done})' if outward else done}"
    corners = [f"{left}{edge}*W:{top}{edge}*H".split(":") for top in ("", "H-") for left in ("", "W-")]
    corner = ":".join(f"x{at}='{x}':y{at}='{y}'" for at, (x, y) in enumerate(corners))
    return (
        f"{_sized(width, height, 'lanczos')},{_held(frames, fps)},"
        f"perspective={corner}:interpolation=cubic:sense=source:eval=frame,"
        f"scale={place[0]}:{place[1]}:flags=bicubic"
    )


def _held(frames: int, fps: int) -> str:
    """One picture shown for so many."""
    return f"loop=loop={frames}:size=1,setpts=N/{fps}/TB"


def _sized(width: int, height: int, by: str) -> str:
    # All of the colour is kept while the picture is moved, since less of it would move in larger steps.
    return f"scale={width}:{height}:flags={by}:out_color_matrix=bt709:out_range=tv,format=yuv444p,{HD_COLOURS}"
