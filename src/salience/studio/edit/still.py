"""The picture that stands for a video before it plays: a clear moment of its first shot, while the headline shows.

It is found by measuring alone. Only the start of the file is looked at, so it takes a moment and not minutes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path

from salience.studio.edit.ffmpeg import Media, reading
from salience.studio.edit.measure import change, cuts, dissolves, pictures, small_pictures, track

HEADLINE_SECONDS = 2.5  # how long the studio's headline shows, from the first picture on
_MORE_SECONDS = 1.5  # looked at beyond that, so that a dissolve is seen whole
_EACH_SECOND = 10  # moments that are compared
_AWAY = 0.2  # seconds that are kept from every change of scene, and from the first picture
_COMES, _LEAVES = 0.6, 0.35  # seconds in which a headline that moves is not all there
_SIDE = 160  # of the small greys in which detail is counted
_DARK = bytes(level <= 25 for level in range(256))
_MOST_DARK = 0.85  # a black picture is not all dark when a headline stands on it
_WIDEST = 1280  # a place may take no picture of more than 2 MB


async def still_of(media: Media, video: Path, folder: Path, *, until: float) -> Path | None:
    """The picture as a JPEG in `folder`, from before `until` in seconds. None when no moment there is fit to be shown."""
    folder.mkdir(parents=True, exist_ok=True)
    start = folder / "start.mp4"
    until = min(until, HEADLINE_SECONDS)
    length = f"{until + _MORE_SECONDS:.3f}"
    await media.run([*reading(video), "-map", "0:V:0", "-t", length, "-c", "copy", start], hard_seconds=60)
    changes = await cuts(media, start)
    slow = await dissolves(media, start)
    clip = await track(media, start)
    small = f"scale={_SIDE}:{_SIDE}:flags=area,format=gray"
    _, greys = await small_pictures(
        media, reading(start), f"fps={_EACH_SECOND}", 60, small=small, size=_SIDE * _SIDE
    )
    # A video that begins black changes its scene when the first shot comes.
    begins_at = next((at / _EACH_SECOND for at, grey in enumerate(greys) if not _is_dark(grey)), until)
    until = min([until, *(moment for moment in changes if moment > begins_at)])
    moments = [
        at / _EACH_SECOND
        for at in range(len(greys))
        if _AWAY <= at / _EACH_SECOND <= min(until, clip.facts.seconds) - _AWAY
        and not any(begins - _AWAY < at / _EACH_SECOND < ends + _AWAY for begins, ends in slow)
    ]
    # What comes after a dissolve is another shot. Only when nothing is left before it, it was movement in this one.
    first = min((begins for begins, _ in slow), default=until)
    moments = [moment for moment in moments if moment < first] or moments
    moments = [moment for moment in moments if _COMES <= moment <= HEADLINE_SECONDS - _LEAVES] or moments
    best = await asyncio.to_thread(_clearest, moments, greys)
    if best is None:
        return None
    (made,) = await pictures(media, start, [best], folder, width=min(_WIDEST, clip.facts.width))
    return made


def _is_dark(grey: bytes) -> bool:
    return sum(grey.translate(_DARK)) >= _MOST_DARK * len(grey)


def _clearest(moments: Sequence[float], greys: Sequence[bytes]) -> float | None:
    """The moment with the most detail, as blur and movement take detail away. None when all are black."""
    detail = {}
    for moment in moments:
        grey = greys[round(moment * _EACH_SECOND)]
        if not _is_dark(grey):
            detail[moment] = change(grey[1:], grey[:-1]) + change(grey[_SIDE:], grey[:-_SIDE])
    return max(detail, key=lambda moment: detail[moment], default=None)
