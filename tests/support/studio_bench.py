"""A workbench for tests of the maker: a store in memory, a clock that a test moves, and no waiting."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

from salience.studio.bench import Bench, Step, Waits
from salience.studio.contracts import Tool
from salience.studio.edit.ffmpeg import Media
from salience.studio.files import StudioFiles
from salience.studio.own_words import BriefClaim, brief_claim
from salience.studio.production import Production
from salience.studio.pulse import Pulse
from salience.studio.router import InMemoryRests, Router, ToolRests
from salience.studio.slides import SlideDrawer
from salience.studio.store import InMemoryStudioStore, StudioStore
from salience.studio.toolbox import Toolbox
from salience.studio.writing import ScriptClaim
from support.studio_worlds import Clock

NO_WAITS = Waits(
    look_first=0.001,
    look_at_most=0.005,
    no_answer=0.1,
    start_again=(0.0, 0.0, 0.0),
    busy=(0.0,),
    busy_here=(0.0,) * 6,
    file=(0.0, 0.01, 0.02, 0.05),
)


class GivenClaims:
    def __init__(self, *claims: ScriptClaim) -> None:
        self.claims = claims

    async def of(self, video: Production) -> tuple[BriefClaim, ...]:
        """As the real ones come, with what each holds back."""
        language = video.intent.language
        return tuple(
            one if isinstance(one, BriefClaim) else brief_claim(one.claim_id, one.text, language, said_by=one.said_by)
            for one in self.claims
        )


    async def under(self, video: Production) -> dict[str, dict[str, Any]]:
        """All of them stand."""
        return {
            one.claim_id: {"id": one.claim_id, "text": one.text, "verification_status": "verified", "provenance": {}}
            for one in self.claims
        }


def media() -> Media:
    where = shutil.which
    return Media(Path(where("ffmpeg") or "/missing"), Path(where("ffprobe") or "/missing"))


def bench(
    folder: Path,
    tools: Sequence[Tool],
    *,
    store: StudioStore | None = None,
    clock: Callable[[], datetime] | None = None,
    claims: Sequence[ScriptClaim] = (),
    rests: ToolRests | None = None,
    waits: Waits = NO_WAITS,
    given: GivenClaims | None = None,
    slides: SlideDrawer | None = None,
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
        claims=given or GivenClaims(*claims),
        folder=folder / "work",
        clock=clock,
        waits=waits,
        slides=slides,
    )


def step(on: Bench, video: Production, run_job_id: str | None = "run", pulse: Pulse | None = None) -> Step:
    return Step(on, video.production_id, pulse or Pulse(), run_job_id)


