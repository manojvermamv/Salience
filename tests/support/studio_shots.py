"""A video of three shots, the clips for them, and a workbench with stand-in tools that make them."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from salience.studio.bench import Step
from salience.studio.eyes import LOOKED_AT_BY
from salience.studio.production import Shot, Take, VideoSettings
from support.studio_bench import bench, step
from support.studio_clips import H264, ffmpeg
from support.studio_productions import production
from support.studio_standins import Eye, Footage, Writer


def make_clips(folder: Path) -> dict[str, Path]:
    small = "s=854x480:r=30"
    made = {
        **{name: (f"testsrc2={small}:d=5,hue=h={hue}", 5) for name, hue in (("red", 0), ("green", 90), ("blue", 200))},
        "long": (f"testsrc2={small}:d=16", 16),
        "short": (f"testsrc2={small}:d=2", 2),
        "still": (f"testsrc2={small}:d=5,trim=end_frame=1,loop=150:1", 5),
    }
    for name, (source, seconds) in made.items():
        ffmpeg("-f", "lavfi", "-i", source, "-t", seconds, *H264, folder / f"{name}.mp4")
    # Two scenes of 5 seconds.
    two = f"color=navy:{small}:d=5[a];testsrc2={small}:d=5[b];[a][b]concat=n=2"
    ffmpeg("-f", "lavfi", "-i", two, *H264, folder / "two.mp4")
    return {path.stem: path for path in folder.glob("*.mp4")}


class World:
    """Three shots of 4 seconds with nothing said over them."""

    def __init__(self, folder: Path, footage: Sequence[Footage], *more: Any) -> None:
        self.eye, self.writer = Eye(), Writer()
        self.footage = footage[0]
        self.bench = bench(folder, [*footage, self.eye, self.writer, *more])

    async def begin(self, limit: int | None = None, **changes: Any) -> Step:
        shots = tuple(
            Shot(shot_id=name, wanted=f"A {name} thing", search=(f"{name} thing",), seconds=4) for name in "abc"
        )
        # The clips have the video's shape, so nothing of their pictures is cropped off.
        settings = VideoSettings(music="none", aspect="16:9")
        fields: dict[str, Any] = {"shots": shots, "lines": (), "music": None, "settings": settings}
        if limit is not None:
            self.bench.store.money.limits["budget"] = limit  # type: ignore[attr-defined]
            fields["budget_id"] = "budget"
        return step(self.bench, await self.bench.store.create(production(**fields | changes)))


def names(take: Take) -> dict[str, str]:
    """What was found out about its clip. Which eye it was is no finding about that."""
    return {check.name: check.status for check in take.checks if check.name != LOOKED_AT_BY}


def item(take: Take) -> str:
    assert take.source is not None
    return take.source.item


def shown_by(take: Take) -> list[tuple[float, float]]:
    return [(piece.start_seconds, piece.start_seconds + piece.seconds) for piece in take.stretches]
