"""Where text stands in a video whose picture does not fill the frame.

A picture that is shown whole leaves a dark band above it and one below. The headline stands in the one above and the
captions in the one below, so that no text hides anything of the picture. Lettering comes as pictures of the whole
frame, whichever tool made it. So what is drawn on them is measured, and moved.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import accumulate, groupby
from pathlib import Path

from salience.studio.edit.editlist import CutShot, EditList, Frame, Lettering
from salience.studio.edit.ffmpeg import EditFailed, Media
from salience.studio.edit.measure import facts
from salience.studio.edit.shots import whole_size
from salience.studio.lettering import Shown, grey, opened

_SMALLEST = 0.6  # text that would have to be smaller than this share of itself stays where it was
_GAP = 0.012  # between text and picture, as a share of the frame's shorter side


@dataclass(frozen=True)
class Layout:
    """All in the frame's own pixels, from the top."""

    top: int  # where the picture begins
    scale: float  # of all text
    headline_bottom: int
    caption_top: int


def layout_for(frame: Frame, picture: tuple[int, int], headline: int, caption: int) -> Layout | None:
    """Where a picture of this size stands with a headline above it and captions below it, each as tall as given. It
    moves no further from the middle than they need. None when there is no room for them beside it."""
    width, height = picture
    top, bottom = _safe(frame)
    top, bottom = top + 1, bottom - 1  # the picture begins at an even line
    gap = round(_GAP * min(frame.width, frame.height))
    room = bottom - top - height - gap * ((headline > 0) + (caption > 0))
    text = headline + caption
    if width < frame.width or not text or room < _SMALLEST * text:
        return None
    scale = min(1.0, room / text)
    highest = top + (headline * scale + gap if headline else 0)
    lowest = bottom - height - (caption * scale + gap if caption else 0)
    at = 2 * round(min(max(highest, (frame.height - height) / 2), lowest) / 2)
    return Layout(at, scale, at - gap, at + height + gap)


def _safe(frame: Frame) -> tuple[int, int]:
    """From where to where no phone app covers the picture with its own buttons and text. The lettering tool keeps to
    the same."""
    above, below = (0.14, 0.35) if frame.height / frame.width > 1.6 else (0.05, 0.05)
    return round(frame.height * above), round(frame.height * (1 - below))


async def drawn_rows(media: Media, card: Path, folder: Path) -> tuple[int, int]:
    """The first row of a card on which something is drawn, and the one after the last."""
    rows = "[0:V:0]format=rgba,alphaextract,format=gray,lut=y='if(gt(val,12),255,0)',scale=1:ih:flags=area,format=gray"
    drawn = await grey(media, opened(card), rows, folder)  # one byte for each row
    first, last = len(drawn) - len(drawn.lstrip(b"\0")), len(drawn.rstrip(b"\0"))
    if first >= last:
        raise EditFailed("A piece of lettering has nothing on it.")
    return first, last


async def arranged(
    media: Media, edit: EditList, shown: Sequence[Shown], folder: Path
) -> tuple[EditList, tuple[Shown, ...]]:
    """The edit with its lettering, in which text and whole pictures stand beside each other. A text that runs over a
    cut between two kinds of framing is shown as two pieces, so that it moves at the cut and never within a shot."""
    ends = list(accumulate(shot.frames for shot in edit.shots))
    spans = list(zip([0, *ends], ends, strict=False))
    is_whole = [shot.framing == "whole" for shot in edit.shots]

    def is_over_a_whole_one(one: Shown) -> bool:
        first, end = edit.shown(one.piece)
        return any(whole and begin < end and first < stop for whole, (begin, stop) in zip(is_whole, spans, strict=True))

    rows = {
        one.piece.picture: await drawn_rows(media, one.piece.picture, folder)
        for one in shown
        if is_over_a_whole_one(one)
    }

    def tallest(is_headline: bool) -> int:
        mine = [one.piece.picture for one in shown if (one.role == "headline") == is_headline]
        return max((rows[card][1] - rows[card][0] for card in mine if card in rows), default=0)

    layouts = [
        await _layout_of(media, shot, edit.frame, tallest(True), tallest(False)) if whole else None
        for shot, whole in zip(edit.shots, is_whole, strict=True)
    ]
    shots = tuple(
        replace(shot, top=layout.top) if layout else shot for shot, layout in zip(edit.shots, layouts, strict=True)
    )
    placed: list[Shown] = []
    moved: dict[tuple[Path, Layout], Path] = {}
    for one in shown:
        first, end = edit.shown(one.piece)
        parts = [
            (max(first, begin), min(end, stop), layout)
            for layout, (begin, stop) in zip(layouts, spans, strict=True)
            if begin < end and first < stop
        ]
        together = [(layout, list(some)) for layout, some in groupby(parts, key=lambda part: part[2])]
        if len(together) < 2 and (not together or together[0][0] is None):
            placed.append(one)
            continue
        for number, (layout, some) in enumerate(together):
            card = one.piece.picture
            if layout is not None:
                if (card, layout) not in moved:
                    out = folder / f"moved-{len(moved)}.png"
                    moved[card, layout] = await _moved(media, card, rows[card], one.role, layout, edit.frame, out)
                card = moved[card, layout]
            begins = one.piece.start_ms if not number else round(some[0][0] * 1000 / edit.frame.fps)
            stops = one.piece.end_ms if number == len(together) - 1 else round(some[-1][1] * 1000 / edit.frame.fps)
            placed.append(replace(one, piece=Lettering(card, begins, stops)))
    return replace(edit, shots=shots, lettering=tuple(one.piece for one in placed)), tuple(placed)


async def _layout_of(media: Media, shot: CutShot, frame: Frame, headline: int, caption: int) -> Layout | None:
    return layout_for(frame, whole_size((await facts(media, shot.clip)), frame), headline, caption)


async def _moved(
    media: Media, card: Path, rows: tuple[int, int], role: str, layout: Layout, frame: Frame, out: Path
) -> Path:
    first, last = rows
    width, height = round(frame.width * layout.scale), max(1, int((last - first) * layout.scale))
    top = layout.headline_bottom - height if role == "headline" else layout.caption_top
    look = (
        f"format=rgba,crop={frame.width}:{last - first}:0:{first},scale={width}:{height}:flags=lanczos,"
        f"pad={frame.width}:{frame.height}:{(frame.width - width) // 2}:{top}:color=black@0,format=rgba"
    )
    await media.run([*opened(card), "-vf", look, "-frames:v", "1", "-f", "image2", "-update", "1", out], hard_seconds=60)
    return out
