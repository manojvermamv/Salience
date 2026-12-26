"""The headline and the captions as pictures, and whether they are really there in the finished file."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import batched
from pathlib import Path
from typing import Literal

from salience.studio.bench import Step, Trouble
from salience.studio.contracts import Check, GraphicWords, Place, TitleCard, TitlesOrder
from salience.studio.edit.captions import Cue, CueWord
from salience.studio.edit.editlist import Frame, Lettering
from salience.studio.edit.ffmpeg import EditFailed, Media
from salience.studio.edit.measure import pictures
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.production import Production, captions_of
from salience.studio.safe import is_upright, safe_area
from salience.studio.search import shortened

DRAWN = "lettering_is_drawn"  # the name of the check
_HEADLINE_MS = 2500
# How much larger short captions are than the usual ones: 88 pixels of 1080 as in stage/titles.js, instead of 0.056.
_POP = 88 / 1080 / 0.056
_FLICKER_MS = 300  # lettering that is there for so short a time only seems to blink
_CARDS_AT_ONCE = 100
_WIDTH = 270  # of the small pictures in which lettering is looked for
# How much a picture may change, of 255, when its lettering is laid over it once more. With the Mac's captions over five
# kinds of pictures 6 to 27 were measured where it was there, and 84 and more where it was missing or another one.
_MOST_CHANGE = 50.0
MOST_COVERED = 0.9  # a card that covers all of the picture is no lettering


@dataclass(frozen=True)
class Shown:
    """One piece of lettering, and its words: in a caption each with the time at which it is said."""

    text: str
    piece: Lettering
    role: Literal["caption", "headline"] = "caption"
    words: tuple[CueWord, ...] = ()
    place: Place | None = None  # where it stands when that is not the usual place


@dataclass(frozen=True)
class Graphic:
    """A stretch of the video in which a graphic is seen, and what stands on it."""

    shot_id: str
    start_ms: int
    end_ms: int
    words: GraphicWords


def not_said_twice(captions: Sequence[Cue], graphics: Sequence[Graphic]) -> tuple[Cue, ...]:
    """The captions without those over a graphic on which the same words stand already. A caption that runs over a cut
    keeps its part beside the graphic, unless that would only flicker."""
    left = list(captions)
    for graphic in graphics:
        there = _plain(f"{graphic.words.source} {graphic.words.text}")
        kept: list[Cue] = []
        for cue in left:
            is_over = cue.start_ms < graphic.end_ms and graphic.start_ms < cue.end_ms
            if not is_over or f" {_plain(cue.text)} " not in f" {there} ":
                kept.append(cue)
                continue
            parts = (replace(cue, end_ms=graphic.start_ms), replace(cue, start_ms=graphic.end_ms))
            kept += [part for part in parts if part.end_ms - part.start_ms >= _FLICKER_MS]
        left = kept
    return tuple(left)


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


async def letter(
    step: Step,
    video: Production,
    captions: Sequence[Cue],
    frame: Frame,
    folder: Path,
    graphics: Sequence[Graphic] = (),
) -> tuple[Shown, ...]:
    """The headline and every caption as a picture. One in which nothing is drawn is refused. A graphic says itself what
    it is about, so no headline stands over one, and no caption that would repeat it."""
    shown: list[tuple[TitleCard, int, int, tuple[CueWord, ...]]] = [
        (TitleCard(text=cue.text, role="caption"), cue.start_ms, cue.end_ms, cue.words)
        for cue in not_said_twice(captions, graphics)
    ]
    end = min(_HEADLINE_MS, video.intent.duration_seconds * 1000, *(graphic.start_ms for graphic in graphics))
    if video.headline and end >= _FLICKER_MS:
        shown.insert(0, (TitleCard(text=video.headline, role="headline"), 0, end, ()))
    cards = list(dict.fromkeys(card for card, *_ in shown))
    made: dict[TitleCard, Path] = {}
    # A lettering tool knows one size of captions. So short ones are lettered for a larger picture, and stand in this one
    # as large as they come.
    large = _POP if captions_of(video) == "pop" else 1.0
    sizes = {card: large if card.role == "caption" else 1.0 for card in cards}
    same = [[card for card in cards if sizes[card] == size] for size in dict.fromkeys(sizes.values())]
    for some in (tuple(one) for few in same for one in batched(few, _CARDS_AT_ONCE)):
        await step.pulse.doing("Lettering the captions.")
        width, height = (2 * round(side * sizes[some[0]] / 2) for side in (frame.width, frame.height))
        order = TitlesOrder(cards=some, width=width, height=height)
        job = await step.ask(order, video.settings, folder)
        if len(job.files) != len(some):
            raise Trouble("The tool that letters captions did not make every one of them.")
        made |= {card: file.path for card, file in zip(some, job.files, strict=True)}
    for card, path in made.items():
        if not 0 < await _covered(step.media, path, folder) < MOST_COVERED:
            raise Trouble(f"The tool that letters captions drew nothing for “{shortened(card.text, 100)}”.")
        made[card] = await _in_the_safe_area(step.media, path, frame, folder, card.role, sizes[card])
    roles: dict[TitleCard, Literal["caption", "headline"]]
    roles = {card: "headline" if card.role == "headline" else "caption" for card in cards}
    return tuple(
        Shown(card.text, Lettering(made[card], start, end, role=roles[card]), roles[card], words)
        for card, start, end, words in shown
    )


async def drawn_box(media: Media, card: Path, folder: Path) -> tuple[int, int, int, int]:
    """The first column and row of a card on which something is drawn, and the ones after the last."""
    # In two steps, since the tails of a few letters are too little of a row to be seen in its average.
    seen = "lut=y='if(gt(val,{}),255,0)',scale={}:flags=area"
    ends = []
    for few, one in (("32:ih", "1:ih"), ("iw:32", "iw:1")):  # one byte for each row, and then for each column
        graph = f"[0:V:0]format=rgba,alphaextract,format=gray,{seen.format(12, few)},{seen.format(1, one)},format=gray"
        drawn = await grey(media, opened(card), graph, folder)
        first, last = len(drawn) - len(drawn.lstrip(b"\0")), len(drawn.rstrip(b"\0"))
        if first >= last:
            raise EditFailed("A piece of lettering has nothing on it.")
        ends.append((first, last))
    (top, bottom), (left, right) = ends
    return left, top, right, bottom


async def _in_the_safe_area(
    media: Media, card: Path, frame: Frame, folder: Path, role: str, larger: float
) -> Path:
    """The card with its text where no app covers it, and only as much smaller as that needs. A tool that knows of no
    buttons, as the Mac's own, letters up to the margins. What stands right already stays as it is. `larger` is how many
    times as large as the frame the card is."""
    if larger == 1 and not is_upright(frame.width, frame.height):
        return card
    area = safe_area(frame.width, frame.height)
    left, top, right, bottom = await drawn_box(media, card, folder)
    # Captions stand beside the buttons of an app. A headline ends above these, where there is more room.
    is_low = role == "caption"
    end, floor = (area.low_right, area.bottom) if is_low else (area.right, area.low)
    if larger == 1 and area.left <= left and right <= end and area.top <= top and bottom <= floor:
        return card
    scale = min(1.0, (end - area.left) / (right - left), (floor - area.top) / (bottom - top))
    width, height = max(1, int((right - left) * scale)), max(1, int((bottom - top) * scale))
    x = min(max(area.left, (area.left + end - width) // 2), end - width)
    # A caption keeps its lower end, on which one after the other stands, and all else its middle.
    y = round(bottom / larger) - height if is_low else round((top + bottom) / larger - height) // 2
    y = min(max(area.top, y), floor - height)
    out = card.with_name(f"safe-{card.name}")
    look = (
        f"format=rgba,crop={right - left}:{bottom - top}:{left}:{top},scale={width}:{height}:flags=lanczos,"
        f"pad={frame.width}:{frame.height}:{x}:{y}:color=black@0,format=rgba"
    )
    await media.run([*opened(card), "-vf", look, "-frames:v", "1", "-f", "image2", "-update", "1", out], hard_seconds=60)
    return out


async def _covered(media: Media, card: Path, folder: Path) -> float:
    """The share of a card on which something is drawn."""
    drawn = await grey(media, opened(card), f"[0:V:0]{_ALPHA}", folder)
    return sum(drawn) / 255 / max(1, len(drawn))


async def drawn_in(step: Step, path: Path, shown: Sequence[Shown], folder: Path) -> Check:
    """Whether each piece of lettering is in the finished file in the middle of its time."""
    missing = []
    for number, one in enumerate(shown):
        moment = (one.piece.start_ms + one.piece.end_ms) / 2000
        (picture,) = await pictures(step.media, path, [moment], folder / f"lettered-{number}")
        if await _change(step.media, picture, one.piece.picture, folder) > _MOST_CHANGE:
            missing.append(f"“{shortened(one.text, 80)}” at {moment:.1f} seconds")
        step.pulse.moved()
    if missing:
        says = f"This lettering is not in the picture when it should be: {', '.join(missing)}."
    elif not shown:
        says = "No lettering lies over the pictures, since the graphics show the words themselves."
    else:
        says = f"Lettering was measured in the picture in the middle of its time, for each of {len(shown)} pieces."
    status = "fail" if missing else "pass"
    return Check.model_validate({"name": DRAWN, "status": status, "says": cut_to_a_sentence(says), "by": "ffmpeg"})


_ALPHA = f"format=rgba,alphaextract,scale={_WIDTH}:-2:flags=area,format=gray"


async def _change(media: Media, picture: Path, card: Path, folder: Path) -> float:
    """How much a picture changes where a card is drawn, when the card is laid over it once more, from 0 to 255."""
    size = f"scale={_WIDTH}:-2:flags=area"
    graph = (
        f"[0:V:0]{size},format=gbrp,split[there][under];[1:V:0]format=rgba,{size},split[card][mask];"
        "[under][card]overlay=format=gbrp,format=gbrp[laid];"
        "[laid][there]blend=all_mode=difference,format=gray[differs];"
        "[mask]alphaextract,format=gray[covers];[differs][covers]vstack"
    )
    both = await grey(media, [*opened(picture), *opened(card)], graph, folder)
    half = len(both) // 2
    return 255 * sum(both[:half]) / max(1, sum(both[half:]))


def opened(picture: Path) -> list[str | Path]:
    """A picture as an input that can lead FFmpeg to no other file and no address."""
    return ["-protocol_whitelist", "file", "-f", "image2", "-pattern_type", "none", "-i", picture]


async def grey(media: Media, inputs: Sequence[str | Path], graph: str, folder: Path) -> bytes:
    """The one picture that a graph makes, as a byte for each point."""
    out = folder / "grey.raw"
    save = ["-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo"]
    await media.run([*inputs, "-filter_complex", graph, *save, out], hard_seconds=60)
    return out.read_bytes()
