"""The headline and the captions as pictures, and whether they are really there in the finished file."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from salience.studio.bench import Step, Trouble
from salience.studio.contracts import Check, GraphicWords, Place, TitleCard, TitlesOrder
from salience.studio.edit.captions import Cue, CueWord
from salience.studio.edit.editlist import Frame, Lettering
from salience.studio.edit.ffmpeg import Media
from salience.studio.edit.measure import pictures
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.production import Production
from salience.studio.search import shortened

DRAWN = "lettering_is_drawn"  # the name of the check
_HEADLINE_MS = 2500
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
    for at in range(0, len(cards), _CARDS_AT_ONCE):
        await step.pulse.doing("Lettering the captions.")
        some = tuple(cards[at : at + _CARDS_AT_ONCE])
        order = TitlesOrder(cards=some, width=frame.width, height=frame.height)
        job = await step.ask(order, video.settings, folder)
        if len(job.files) != len(some):
            raise Trouble("The tool that letters captions did not make every one of them.")
        made |= {card: file.path for card, file in zip(some, job.files, strict=True)}
    for card, path in made.items():
        if not 0 < await _covered(step.media, path, folder) < MOST_COVERED:
            raise Trouble(f"The tool that letters captions drew nothing for “{shortened(card.text, 100)}”.")
    roles: dict[TitleCard, Literal["caption", "headline"]]
    roles = {card: "headline" if card.role == "headline" else "caption" for card in cards}
    return tuple(
        Shown(card.text, Lettering(made[card], start, end, role=roles[card]), roles[card], words)
        for card, start, end, words in shown
    )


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
