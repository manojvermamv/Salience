"""The first picture of a finished video. It stands for the video wherever nobody has started it, so there has to be
something to see in it at once.

It is measured first, which costs nothing. Only of one that is neither clearly sharp nor clearly without anything the eye
is asked, once.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from salience.studio.accepting import FIRST_PICTURE
from salience.studio.bench import Held, Step, Trouble
from salience.studio.contracts import Check
from salience.studio.edit.editlist import CutShot, Frame
from salience.studio.edit.ffmpeg import Media
from salience.studio.edit.measure import SMALL, is_black, pictures
from salience.studio.edit.shots import cut_shot
from salience.studio.eyes import PLAIN, NoMoreLooks, look_at
from salience.studio.finish import cuts_folder
from salience.studio.lettering import grey, opened
from salience.studio.production import Production

Opening = Literal["black", "empty", "blurred", "doubtful", "clear"]

# How sharp a picture is: by how much of 255 a point differs from the one beside or under it, at 270 points across, where
# only one in a thousand differs by more. In 137 photographs and drawings that come with macOS it was 16 and more, but
# for one drawn gradient with 11. Blurred as the copy behind a picture that is shown whole, all of them had 1 to 3. A test
# pattern, whose colours are stronger than any photograph's, has 6 then, and so is for the eye.
_WIDTH = 270
_BLURRED, _SHARP = 4, 12
_ONE_IN = 1000

_ASKED = (
    "Something that can be recognised at once: a person, an animal, a thing, a place, an event or large words, and not "
    "only an empty or blurred ground"
)
_BEGINS: dict[Opening, str] = {
    "black": "a black picture",
    "empty": "a picture of one colour with nothing in it",
    "blurred": "nothing but a blurred ground",
}


async def what_is_in(media: Media, clip: Path, moment: float, folder: Path) -> tuple[Opening, Path]:
    """What can be seen in one picture of a clip, as it was measured, and the picture itself."""
    (picture,) = await pictures(media, clip, [moment], folder / "first-picture")
    small = await grey(media, opened(picture), f"[0:V:0]scale={SMALL}:{SMALL}:flags=area,format=gray", folder)
    if is_black(small):
        return "black", picture
    levels = sorted(small)
    edge = len(levels) // 50  # a speck does not count
    points = await grey(media, opened(picture), f"[0:V:0]scale={_WIDTH}:-2:flags=area,format=gray", folder)
    sharp = _sharpness(points)
    if sharp >= _SHARP:
        return "clear", picture
    if levels[-1 - edge] - levels[edge] < PLAIN:
        return "empty", picture
    return "blurred" if sharp <= _BLURRED else "doubtful", picture


def _sharpness(points: bytes) -> int:
    below = points[_WIDTH:]
    steps = sorted(
        max(abs(one - beside), abs(one - under))
        for at, (one, beside, under) in enumerate(zip(points, points[1:], below))
        if (at + 1) % _WIDTH  # the last one of a row has none beside it
    )
    return steps[-1 - len(steps) // _ONE_IN]


async def first_picture_check(
    step: Step, video: Production, path: Path, first: CutShot, frame: Frame, folder: Path
) -> Check:
    """Whether a finished video begins with something to see. Its lettering is left out, since that only comes up then: so
    the first shot is looked at as it was cut, and of the file itself only whether it begins black."""
    began, _ = await what_is_in(step.media, path, 0.0, folder / "whole")
    made = await cut_shot(step.media, first, frame, cuts_folder(step))
    opening, picture = await what_is_in(step.media, made.path, (made.skip + made.before) / frame.fps, folder)
    opening = "black" if began == "black" else opening
    if opening == "clear":
        return _finding("pass", "The video begins with a picture in which something is to be seen.", "ffmpeg")
    if opening != "doubtful":
        return _finding("fail", _wrong(_BEGINS[opening]), "ffmpeg")
    try:
        seen = (await look_at(step, video, picture, _ASKED, folder)).seen
    except (Held, Trouble, NoMoreLooks):
        seen = None  # this alone holds no video up
    if seen is None or not seen.judged:
        return _finding(
            "not_checked", "The first picture of the video is not sharp, and it could not be told what is to be seen in it.", "eye"
        )
    if seen.matches:
        return _finding("pass", "The first picture of the video is not sharp, but something is to be seen in it.", "eye")
    return _finding("fail", _wrong("a picture in which nothing can be recognised at once"), "eye")


def _wrong(begins: str) -> str:
    return (
        f"The video begins with {begins}, and that is the first thing anybody sees of it. "
        "Have its first shot made again, or let another shot come first."
    )


def _finding(status: Literal["pass", "fail", "not_checked"], says: str, by: str) -> Check:
    return Check(name=FIRST_PICTURE, status=status, says=says, by=by)
