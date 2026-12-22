"""A workbench for tests of the maker: a store in memory, a clock that a test moves, and no waiting."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path

import support.studio_writing  # noqa: F401  (stands in for a module that is not joined yet)
from salience.studio.bench import Bench, Step, Waits
from salience.studio.contracts import Tool
from salience.studio.edit.ffmpeg import Media
from salience.studio.files import StudioFiles
from salience.studio.production import Production
from salience.studio.pulse import Pulse
from salience.studio.router import InMemoryRests, Router, ToolRests
from salience.studio.store import InMemoryStudioStore, StudioStore
from salience.studio.toolbox import Toolbox
from salience.studio.writing import ScriptClaim
from support.studio_worlds import Clock

NO_WAITS = Waits(look_first=0.001, look_at_most=0.005, start_again=(0.0, 0.0, 0.0), busy=(0.0,))


class GivenClaims:
    def __init__(self, *claims: ScriptClaim) -> None:
        self.claims = claims

    async def of(self, video: Production) -> tuple[ScriptClaim, ...]:
        return self.claims


def drops_reserve(said: str, stated: str) -> bool:
    """A small stand-in for the real rule: it knows accusing and expecting."""
    return any(word in said.casefold() and word not in stated.casefold() for word in ("accuse", "expects"))


def media() -> Media:
    where = shutil.which
    return Media(Path(where("ffmpeg") or "/missing"), Path(where("ffprobe") or "/missing"))


def bench(
    folder: Path,
    tools: Sequence[Tool],
    *,
    store: StudioStore | None = None,
    clock: Clock | None = None,
    claims: Sequence[ScriptClaim] = (),
    rests: ToolRests | None = None,
    waits: Waits = NO_WAITS,
) -> Bench:
    clock = clock or Clock()
    toolbox = Toolbox(tools)
    rests = rests or InMemoryRests(clock)
    return Bench(
        store=store or InMemoryStudioStore(clock=clock),
        files=StudioFiles(folder / "files", disk_usage=lambda _: (10**12, 0, 10**12)),
        toolbox=toolbox,
        router=Router(toolbox, rests, clock),
        rests=rests,
        media=media(),
        claims=GivenClaims(*claims),
        folder=folder / "work",
        clock=clock,
        waits=waits,
        drops_reserve=drops_reserve,
    )


def step(on: Bench, video: Production, run_job_id: str | None = "run", pulse: Pulse | None = None) -> Step:
    return Step(on, video.production_id, pulse or Pulse(), run_job_id)


