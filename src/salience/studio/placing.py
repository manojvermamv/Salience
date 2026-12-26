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

from salience.studio.contracts import Place
from salience.studio.edit.editlist import EditList, Frame
from salience.studio.edit.ffmpeg import EditFailed, Media
from salience.studio.edit.measure import facts
from salience.studio.edit.shots import whole_size
from salience.studio.lettering import Shown, grey, opened

_SMALLEST = 0.6  # text that would have to be smaller than this share of itself stays where it was
_READABLE = 0.7  # as large as this it is kept when the picture is made smaller for it
_SMALLEST_PICTURE = 0.7  # of the size at which it just fits
_FLICKER_SECONDS = 0.3  # a text that stands so shortly in another place only seems to jump
_GAP = 0.012  # between text and picture, as a share of the frame's shorter side


@dataclass(frozen=True)
class Layout:
    """All in the frame's own pixels, from the top."""

    top: int  # where the picture begins
    bottom: int  # and where it ends
    share: float  # how large it is, of the size at which it just fits
    scale: float  # of the headline
    captions: float  # and of the captions
    headline_bottom: int
    caption_top: int


def layout_for(
    frame: Frame, picture: tuple[int, int], headline: int, caption: int, *, captions_at_most: float = 1.0
) -> Layout | None:
    """Where a picture that would have this size stands, with a headline above it and captions below it, each as tall
    as given. It moves no further from the middle than they need, and is made smaller only where the text would become
    too small beside it. None when even that does not help."""
    top, bottom = safe_lines(frame)
    top, bottom = top + 1, bottom - 1  # the picture begins at an even line, and has an even height
    gap, text = round(_GAP * min(frame.width, frame.height)), headline + caption
    room = bottom - top - gap * ((headline > 0) + (caption > 0))
    share = 1.0
    if not text:
        return None
    if room - picture[1] < _SMALLEST * text:
        share = max(_SMALLEST_PICTURE, min(1.0, (room - _READABLE * text) / picture[1]))
    height = 2 * round(picture[1] * share / 2)
    scale = min(1.0, (room - height) / text)
    if scale < _SMALLEST:
        return None
    highest = top + (headline * scale + gap if headline else 0)
    captions = min(scale, captions_at_most)
    lowest = bottom - height - (caption * captions + gap if caption else 0)
    at = 2 * round(min(max(highest, (frame.height - height) / 2), lowest) / 2)
    return Layout(at, at + height, share, scale, captions, at - gap, at + height + gap)


def safe_lines(frame: Frame) -> tuple[int, int]:
    """From where to where no phone app covers the picture with its own buttons and text. The lettering tool keeps to
    the same."""
    above, below = (0.14, 0.35) if frame.height / frame.width > 1.6 else (0.05, 0.05)
    return round(frame.height * above), round(frame.height * (1 - below))


async def drawn_rows(media: Media, card: Path, folder: Path) -> tuple[int, int]:
    """The first row of a card on which something is drawn, and the one after the last."""
    # In two steps, since the tails of a few letters are too little of a row to be seen in its average.
    seen = "lut=y='if(gt(val,{}),255,0)',scale={}:ih:flags=area"
    rows = f"[0:V:0]format=rgba,alphaextract,format=gray,{seen.format(12, 32)},{seen.format(1, 1)},format=gray"
    drawn = await grey(media, opened(card), rows, folder)  # one byte for each row
    first, last = len(drawn) - len(drawn.lstrip(b"\0")), len(drawn.rstrip(b"\0"))
    if first >= last:
        raise EditFailed("A piece of lettering has nothing on it.")
    return first, last


@dataclass(frozen=True)
class _Stage:
    """What a cut shows behind a text: from which picture of the video to which, how text is placed over it, and where
    its sharp picture lies when that does not fill the frame."""

    first: int
    end: int
    layout: Layout | None
    sharp: tuple[int, int] | None


async def arranged(
    media: Media, edit: EditList, shown: Sequence[Shown], folder: Path
) -> tuple[EditList, tuple[Shown, ...]]:
    """The edit with its lettering, in which text and whole pictures stand beside each other. A text that runs over a
    cut between two places is shown as two pieces, so that it moves at the cut and never within a shot."""
    ends = list(accumulate(shot.frames for shot in edit.shots))
    spans = list(zip([0, *ends], ends, strict=False))

    def over(one: Shown, spots: Sequence[tuple[int, int]]) -> bool:
        first, end = edit.shown(one.piece)
        return any(begin < end and first < stop for begin, stop in spots)

    whole = [span for shot, span in zip(edit.shots, spans, strict=True) if shot.framing == "whole"]
    rows = {
        one.piece.picture: await drawn_rows(media, one.piece.picture, folder) for one in shown if over(one, whole)
    }

    def tallest(role: str, spots: Sequence[tuple[int, int]]) -> int:
        cards = [one.piece.picture for one in shown if one.role == role and over(one, spots)]
        return max((rows[card][1] - rows[card][0] for card in cards), default=0)

    captions = tallest("caption", whole)
    sizes = {
        at: whole_size(await facts(media, shot.clip), edit.frame)
        for at, shot in enumerate(edit.shots)
        if shot.framing == "whole"
    }

    def place(at: int, captions_at_most: float = 1.0) -> Layout | None:
        # The headline takes room only while its shot is seen. The cuts of one shot keep one place for the picture.
        same = [spans[other] for other in sizes if edit.number_of(other) == edit.number_of(at)]
        return layout_for(edit.frame, sizes[at], tallest("headline", same), captions, captions_at_most=captions_at_most)

    places = [(place(at), spans[at]) for at in sizes]
    # Captions that change their size from shot to shot look restless, so the smallest size that one shot needs is that
    # of all, as long as it can be read.
    needed = [one.captions for one, span in places if one and tallest("caption", [span])]
    size_of_all = max(_READABLE, min(needed, default=1.0))
    stages, shots = [], []
    for at, (shot, span) in enumerate(zip(edit.shots, spans, strict=True)):
        if shot.framing != "whole":
            stages.append(_Stage(*span, None, None))
            shots.append(shot)
            continue
        size, layout = sizes[at], place(at, size_of_all)
        middle = (edit.frame.height - size[1]) // 2
        stages.append(_Stage(*span, layout, (layout.top, layout.bottom) if layout else (middle, middle + size[1])))
        shots.append(replace(shot, top=layout.top, share=layout.share) if layout else shot)

    placed: list[Shown] = []
    moved: dict[tuple[Path, Layout], Path] = {}
    for one in shown:
        first, end = edit.shown(one.piece)
        under = [
            replace(stage, first=max(first, stage.first), end=min(end, stage.end))
            for stage in stages
            if stage.first < end and first < stage.end
        ]
        card = one.piece.picture
        parts = _without_flicker(one.role, rows.get(card), under, _FLICKER_SECONDS * edit.frame.fps)
        if len(parts) == 1 and parts[0] == (first, end, None) or not parts:
            placed.append(one)
            continue
        for begin, stop, layout in parts:
            picture, spot = card, None
            if layout is not None:
                top, bottom = _stands(one.role, rows[card], layout)
                spot = Place(top=top, bottom=bottom, size=_scale(one.role, layout))
                if (card, layout) not in moved:
                    out = folder / f"moved-{len(moved)}.png"
                    moved[card, layout] = await _moved(media, card, rows[card], one.role, layout, edit.frame, out)
                picture = moved[card, layout]
            begins = one.piece.start_ms if begin == first else round(begin * 1000 / edit.frame.fps)
            stops = one.piece.end_ms if stop == end else round(stop * 1000 / edit.frame.fps)
            placed.append(replace(one, piece=replace(one.piece, picture=picture, start_ms=begins, end_ms=stops), place=spot))
    lettering = tuple(one.piece for one in placed)
    return replace(edit, shots=tuple(shots), lettering=lettering), tuple(placed)


def _without_flicker(
    role: str, rows: tuple[int, int] | None, under: Sequence[_Stage], shortest: float
) -> list[tuple[int, int, Layout | None]]:
    """From when to when a text stands in which place. Where it would stand in another place for only a moment, it
    keeps the one that it has on the other side of the cut, or is not shown when it would lie on the picture there."""
    parts = [list(some) for _, some in groupby(under, key=lambda stage: stage.layout)]
    for at, beside in ((-1, -2), (0, 1)):
        if len(parts) < 2 or parts[at][-1].end - parts[at][0].first >= shortest:
            continue
        layout = parts[beside][0].layout
        short = parts.pop(at)
        top, bottom = _stands(role, rows, layout)
        if all(one.sharp is None or bottom <= one.sharp[0] or one.sharp[1] <= top for one in short):
            kept = [replace(one, layout=layout) for one in short]
            parts[at] = [*parts[at], *kept] if at else [*kept, *parts[at]]
    return [(some[0].first, some[-1].end, some[0].layout) for some in parts]


def _scale(role: str, layout: Layout) -> float:
    return layout.scale if role == "headline" else layout.captions


def _stands(role: str, rows: tuple[int, int] | None, layout: Layout | None) -> tuple[int, int]:
    """From which line of the frame to which a text stands in a place."""
    first, last = rows or (0, 0)
    if layout is None:
        return first, last
    height = max(1, int((last - first) * _scale(role, layout)))
    top = layout.headline_bottom - height if role == "headline" else layout.caption_top
    return top, top + height


async def _moved(
    media: Media, card: Path, rows: tuple[int, int], role: str, layout: Layout, frame: Frame, out: Path
) -> Path:
    first, last = rows
    top, bottom = _stands(role, rows, layout)
    width, height = round(frame.width * _scale(role, layout)), bottom - top
    look = (
        f"format=rgba,crop={frame.width}:{last - first}:0:{first},scale={width}:{height}:flags=lanczos,"
        f"pad={frame.width}:{frame.height}:{(frame.width - width) // 2}:{top}:color=black@0,format=rgba"
    )
    still = ["-frames:v", "1", "-f", "image2", "-update", "1"]
    await media.run([*opened(card), "-vf", look, *still, out], hard_seconds=60)
    return out
