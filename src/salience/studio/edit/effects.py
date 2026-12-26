"""The effects of a full sound: a soft whoosh where the picture itself moves, and a small pop when a headline comes in.

Each has a cause that is seen, and there are few of them. FFmpeg makes them out of noise and a tone, so nothing is fetched
and nobody has a right to them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from salience.studio.edit.editlist import EditList, Join

Kind = Literal["whoosh", "pop"]
# The joins in which something crosses the picture. A crossfade and a dip are quiet by themselves, and a cut is no movement.
_HEARD: frozenset[Join] = frozenset({"slide", "wipe", "zoom"})
_APART_SECONDS = 1.2  # closer ones run into each other: see section 4 of docs/research/2026-12-26-voices-and-sound.md
MOST_WHOOSHES = 6  # one for every ten seconds of a minute; more of them are a habit and no longer an accent
# After so long the letters of a headline that comes in are half there, whichever way they come: see `stage/moving.js`.
_HEADLINE_SEEN_SECONDS = 0.05


@dataclass(frozen=True)
class Effect:
    """`at` is the second of the video on which its loudest point lies, since that is what the ear takes for its moment."""

    kind: Kind
    at: float


@dataclass(frozen=True)
class Made:
    """How FFmpeg makes an effect: `peak` seconds after its beginning it is loudest, and the 50 thousandths of a second
    around that are `loudness` LUFS loud, measured as voices are."""

    source: str
    peak: float
    loudness: float


MADE: dict[Kind, Made] = {
    # Noise without its lowest and its sharpest tones, which swells for about as long as half a join and dies away a little
    # slower. Of the first 60 seeds, 3 has its loudest point nearest to where the swelling ends: within 3 milliseconds.
    "whoosh": Made(
        "anoisesrc=c=pink:r=48000:a=0.5:d=0.57:seed=3,highpass=f=300,lowpass=f=3500,"
        "afade=t=in:d=0.22:curve=cub,afade=t=out:st=0.22:d=0.35:curve=cub",
        peak=0.22,
        loudness=-26.3,
    ),
    # A tone that falls within a few hundredths of a second from 840 to 420 a second, as a drop does.
    "pop": Made(
        "aevalsrc='0.4*sin(2*PI*(420*t+5*(1-exp(-t/0.012))))*min(1,t/0.004)*exp(-t/0.022)':s=48000:d=0.15",
        peak=0.005,
        loudness=-19.2,
    ),
}


def cue_sheet(edit: EditList, changes: Sequence[tuple[Join, float]]) -> tuple[Effect, ...]:
    """Every effect of a video. `changes` are the joins as they came out, each with the middle of its movement in seconds:
    one that had to become a plain cut is a cut here. Another kind of event is one more line."""
    whooshes = [Effect("whoosh", at) for join, at in changes if join in _HEARD]
    pops = [Effect("pop", at + _HEADLINE_SEEN_SECONDS) for at in _headlines(edit)]
    return (*_few(whooshes), *pops)


def _headlines(edit: EditList) -> list[float]:
    """When a headline that moves comes in. One that goes on in another place after a cut came in before."""
    moving = [one for one in edit.lettering if one.role == "headline" and one.clip is not None]
    ends = {one.end_ms for one in moving}
    return [one.start_ms / 1000 for one in moving if one.start_ms not in ends]


def _few(effects: Sequence[Effect]) -> list[Effect]:
    kept: list[Effect] = []
    for effect in sorted(effects, key=lambda one: one.at):
        if not kept or effect.at - kept[-1].at >= _APART_SECONDS:
            kept.append(effect)
    if len(kept) <= MOST_WHOOSHES:
        return kept
    # Spread over all of the video, with the first and the last of them.
    return [kept[round(number * (len(kept) - 1) / (MOST_WHOOSHES - 1))] for number in range(MOST_WHOOSHES)]
