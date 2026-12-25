"""A studio with a stand-in for every ability, and a brief for a video of 12 seconds with two actions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from salience.studio.contracts import Tool
from salience.studio.maker import Maker
from salience.studio.production import Production, VideoSettings
from salience.studio.writing import ScriptClaim
from support.studio_clips import H264, ffmpeg
from support.studio_productions import production
from support.studio_standins import Ear, Eye, Footage, Titles, Tunes, Voice, Writer

CLAIMS = (
    ScriptClaim(claim_id="c1", text="The arm learned to weld in 40 hours."),
    ScriptClaim(claim_id="c2", text="The plant in Leeds uses twelve arms.", said_by="Weld News"),
)
SCRIPT = {
    "headline": "Robots that weld",
    "lines": [
        {"text": "This arm learned to weld in 40 hours.", "claims": [1], "shot": 1},
        {"text": "The plant in Leeds uses twelve arms.", "claims": [2], "shot": 2},
    ],
    "shots": [
        {"action": 1, "wanted": "A robot arm welds a car door", "search": ["robot welding"]},
        {"action": 2, "wanted": "A person checks the weld", "search": ["weld inspection"]},
    ],
}
HEARD = "this arm learned to weld in forty hours according to well news the plant in leeds uses 12 arms"


def moving_clips(folder: Path, names: str = "red green blue") -> list[Path]:
    """Clips of 10 seconds in which something always moves, each in a colour of its own."""
    made = []
    for number, name in enumerate(names.split()):
        path = folder / f"{name}.mp4"
        source = f"testsrc2=s=854x480:r=30:d=10,hue=h={number * 80}"
        ffmpeg("-f", "lavfi", "-i", source, *H264, path)
        made.append(path)
    return made


class Studio:
    def __init__(self, clips: list[Path]) -> None:
        self.writer, self.voice, self.footage = Writer(SCRIPT), Voice(), Footage(clips)
        self.tunes, self.eye, self.ear, self.titles = Tunes(), Eye(), Ear(), Titles()
        self.ear.hears = HEARD
        self.more: list[Tool] = []  # tools beside those that every studio has

    @property
    def tools(self) -> list[Tool]:
        return [self.writer, self.voice, self.footage, self.tunes, self.eye, self.ear, self.titles, *self.more]


def wanted(**changes: Any) -> Production:
    """The video as the base orders it: with no lines and no shots yet."""
    empty: dict[str, Any] = {"lines": (), "shots": (), "music": None, "headline": "", "settings": VideoSettings()}
    return production(**empty | changes)


async def make_all(maker: Maker, production_id: str) -> None:
    """Every step after the go-ahead, one after the other."""
    step = maker.step(production_id, run_job_id="run")
    await maker.speak(step)
    for shot_id in await maker.shots_to_make(step):
        await maker.shoot(step, shot_id)
    await maker.find_music(step)
    await maker.edit(step)
    await maker.inspect(step)
