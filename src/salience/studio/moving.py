"""The captions and the headline as a tool moves them, in the place of the lettering that stands still.

The still lettering is there first. It says where each text has room, and stays wherever a tool cannot do its part, so
a video never waits for this and never fails because of it.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import Literal

from salience.studio.bench import Held, Step, Trouble
from salience.studio.contracts import MotionOrder, MovingText, MovingWord
from salience.studio.edit.editlist import EditList
from salience.studio.edit.ffmpeg import EditFailed, Media, reading
from salience.studio.edit.master import see_through
from salience.studio.edit.measure import facts
from salience.studio.jobs import cut_to_a_sentence
from salience.studio.lettering import MOST_COVERED, Shown
from salience.studio.production import Production, captions_of
from salience.studio.search import shortened

Role = Literal["caption", "headline"]
# How a note begins that tells of lettering that was to move and does not.
STAYS = {
    "words": "The captions show whole lines, and do not light the word that is spoken.",
    "pop": "The captions show a few words at a time, and do not light the one that is spoken.",
    "headline": "The headline stands still.",
}
HEADLINE_LOOKS: tuple[Literal["rise", "slide", "grow"], ...] = ("rise", "slide", "grow")
_WIDTH = 270  # of the small pictures in which it is measured where something is drawn
_SEEN = 60  # of 255: as solid as this a point counts as drawn
_BESIDE_ITS_PLACE = 0.02  # of the picture's height: so far a text may reach beyond the place that it was given


async def in_motion(
    step: Step, video: Production, edit: EditList, shown: Sequence[Shown], folder: Path
) -> tuple[EditList, tuple[Shown, ...], tuple[str, ...]]:
    """The edit with the lettering that the video wants to move, and a note for each kind that has to stand still."""
    captions = captions_of(video)
    wanted: list[Role] = ["caption"] if captions != "lines" else []
    wanted += ["headline"] if video.settings.titles == "moving" else []
    notes = []
    for role in wanted:
        if not any(one.role == role for one in shown):
            continue
        await step.pulse.doing("Moving the captions." if role == "caption" else "Moving the headline.")
        try:
            shown = await _moved(step, video, edit, shown, role, folder)
        except (Held, Trouble, EditFailed) as why:
            notes.append(cut_to_a_sentence(f"{STAYS[captions if role == 'caption' else role]} {why}"))
    return replace(edit, lettering=tuple(one.piece for one in shown)), tuple(shown), tuple(notes)


def look_of(video: Production, role: Role) -> Literal["lit", "pop", "rise", "slide", "grow"]:
    """The way in which a headline comes is another one from video to video, and always the same for one."""
    if role == "caption":
        return "pop" if captions_of(video) == "pop" else "lit"
    return HEADLINE_LOOKS[int(sha256(video.production_id.encode()).hexdigest(), 16) % len(HEADLINE_LOOKS)]


async def _moved(
    step: Step, video: Production, edit: EditList, shown: Sequence[Shown], role: Role, folder: Path
) -> list[Shown]:
    frame, frames = edit.frame, edit.frames
    ends = round(frames * 1000 / frame.fps)
    texts = {at: text for at, one in enumerate(shown) if one.role == role and (text := _text(one, ends)) is not None}
    if not texts:
        return list(shown)
    order = MotionOrder(
        role=role, texts=tuple(texts.values()), width=frame.width, height=frame.height,
        seconds=frames / frame.fps, fps=frame.fps, look=look_of(video, role),
    )  # fmt: skip
    job = await step.ask(order, video.settings, folder, is_patient=False)
    if len(job.files) != 1:
        raise Trouble("The tool that moves lettering did not make one clip.")
    clip = await _taken_over(step.media, job.files[0].path, edit, folder / f"moving-{role}.nut")
    middles = [min(frames - 1, int((one.start_ms + one.end_ms) * frame.fps / 2000)) for one in texts.values()]
    stills = await _stills(step.media, clip, edit, middles, folder, role)
    for text, still in zip(texts.values(), stills, strict=True):
        _look_at(text, still, frame.height)
    moved = list(shown)
    for at, still in zip(texts, stills, strict=True):
        moved[at] = replace(shown[at], piece=replace(shown[at].piece, picture=still.picture, clip=clip, role=role))
    return moved


def _text(one: Shown, ends: int) -> MovingText | None:
    """None for one that comes after the video has ended."""
    start, end = one.piece.start_ms, min(one.piece.end_ms, ends)
    if start >= end:
        return None
    words = tuple(MovingWord(text=word.text, start_ms=word.start_ms, end_ms=word.end_ms) for word in one.words)
    return MovingText(text=one.text, start_ms=start, end_ms=end, words=words, place=one.place)


async def _taken_over(media: Media, made: Path, edit: EditList, out: Path) -> Path:
    """The clip as the last pass wants it. This also reads all of it, so a broken one is found here."""
    about, frame = await facts(media, made), edit.frame
    if (about.width, about.height) != (frame.width, frame.height):
        raise EditFailed("The tool that moves lettering made a clip of another size.")
    seconds = edit.frames / frame.fps
    look, save = see_through(frame.fps)
    await media.run(
        ["-xerror", *reading(made), "-map", "0:V:0", "-t", f"{seconds:.6f}", *look, *save, out],
        hard_seconds=120 + 10 * seconds,
    )
    return out


@dataclass(frozen=True)
class _Still:
    """One picture of the clip, and how much of it is drawn on, and from which share of its height to which."""

    picture: Path
    covered: float
    top: float
    bottom: float


async def _stills(
    media: Media, clip: Path, edit: EditList, numbers: Sequence[int], folder: Path, role: Role
) -> list[_Still]:
    """The pictures of the clip with these numbers, which grow."""
    wanted = "+".join(f"eq(n,{number})" for number in dict.fromkeys(numbers))
    graph = (
        f"[0:V:0]fps={edit.frame.fps}:start_time=0,tpad=stop_mode=clone:stop={edit.frames},select='{wanted}',split[a][b];"
        "[a]scale=in_color_matrix=bt709:in_range=tv,format=rgba[whole];"
        f"[b]format=rgba,alphaextract,scale={_WIDTH}:-2:flags=area,format=gray[solid]"
    )
    passed = ["-fps_mode", "passthrough"]
    # In a place with a plain name, because FFmpeg reads a "%d" in a folder's name as a sign to it.
    with tempfile.TemporaryDirectory(prefix="stills-") as made_in:
        pictures, solid = Path(made_in), Path(made_in) / "solid.raw"
        first = ["-map", "[whole]", *passed, "-f", "image2", str(pictures / "%05d.png")]
        second = ["-map", "[solid]", *passed, "-pix_fmt", "gray", "-f", "rawvideo"]
        await media.run(
            ["-xerror", "-i", clip, "-filter_complex", graph, *first, *second, solid],
            hard_seconds=120 + 10 * edit.frames / edit.frame.fps,
        )
        files, greys = sorted(pictures.glob("*.png")), solid.read_bytes()
        different = list(dict.fromkeys(numbers))
        if len(files) != len(different) or len(greys) % (len(files) * _WIDTH):
            raise EditFailed("The clip with the moving lettering is not whole.")
        size = len(greys) // len(files)
        found = {}
        for at, (number, file) in enumerate(zip(different, files, strict=True)):
            kept = folder / f"moving-{role}-{number}.png"
            shutil.move(file, kept)
            found[number] = _measured(kept, greys[at * size : (at + 1) * size])
    return [found[number] for number in numbers]


def _measured(picture: Path, solid: bytes) -> _Still:
    rows = [max(solid[at : at + _WIDTH]) > _SEEN for at in range(0, len(solid), _WIDTH)]
    drawn = [at for at, is_drawn in enumerate(rows) if is_drawn] or [0]
    return _Still(picture, sum(solid) / 255 / len(solid), drawn[0] / len(rows), (drawn[-1] + 1) / len(rows))


def _look_at(text: MovingText, still: _Still, height: int) -> None:
    """Raise EditFailed when a text is not to be seen in the middle of its time, or hides what it should not."""
    says = shortened(" ".join(text.text.split()), 100)
    if not still.covered:
        raise EditFailed(f"The tool that moves lettering drew nothing for “{says}”.")
    if still.covered >= MOST_COVERED:
        raise EditFailed("The tool that moves lettering made a clip that hides the video.")
    if text.place is not None:
        top, bottom = text.place.top / height - _BESIDE_ITS_PLACE, text.place.bottom / height + _BESIDE_ITS_PLACE
        if still.top < top or still.bottom > bottom:
            raise EditFailed(f"The tool that moves lettering put “{says}” over the picture, and not beside it.")
