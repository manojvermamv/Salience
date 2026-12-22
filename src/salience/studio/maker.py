"""The maker: turns a brief with checked claims into a finished, checked video, one step at a time.

Every step can be repeated. It finds all that it needs in the store, does only what is not done yet, and raises Held
with a sentence when somebody has to change something first.
"""

from __future__ import annotations

from typing import Any

from salience.studio import finish, inspect, music, price, script, shoot, voices
from salience.studio.bench import Bench, Step
from salience.studio.clips import judge_clip
from salience.studio.money import spent_micros
from salience.studio.production import MUSIC, Production, Render, Take
from salience.studio.pulse import Pulse
from salience.studio.stops import Stopped, follow_up, stop
from salience.studio.takes import Judge


class Maker:
    """Keep one for as long as the worker runs."""

    def __init__(self, bench: Bench) -> None:
        self.bench = bench

    def step(self, production_id: str, pulse: Pulse | None = None, run_job_id: str | None = None) -> Step:
        return Step(self.bench, production_id, pulse or Pulse(), run_job_id)

    # --- Before the go-ahead

    async def write(self, step: Step) -> Production:
        return await script.write(step)

    async def price(self, step: Step) -> dict[str, Any]:
        return await price.price(step)

    # --- After it

    async def speak(self, step: Step) -> Production:
        await finish.clear_old_cuts(step)
        return await voices.speak(step)

    async def shots_to_make(self, step: Step) -> tuple[str, ...]:
        return await shoot.shots_to_make(step)

    async def shoot(self, step: Step, shot_id: str) -> Take:
        return await shoot.shoot(step, shot_id)

    async def find_music(self, step: Step) -> bool:
        return await music.find_music(step)

    async def edit(self, step: Step) -> Render:
        return await finish.edit(step)

    async def inspect(self, step: Step) -> Render:
        return await inspect.inspect(step)

    # --- At the end, however it came

    async def stop(self, step: Step) -> tuple[Stopped, ...]:
        """Cancel whatever still runs for the video, and say what became of each."""
        video = await step.video()
        return tuple([await stop(step, video, take) for take in await step.takes() if take.unfinished])

    async def follow_up(self, step: Step) -> bool:
        """Look once at every job that a stop could not end, and settle those that have ended. Whether any goes on."""
        video = await step.video()
        open_takes = [take for take in await step.takes() if take.unfinished and take.state != "unknown"]
        return any([await follow_up(step, video, take, _judge_of(take)) for take in open_takes])

    async def spent_micros(self, step: Step) -> int:
        return spent_micros(await step.takes())


def _judge_of(take: Take) -> Judge:
    if take.part == MUSIC:
        return music.judge_tune
    return voices.judge_line if take.part.startswith("line:") else judge_clip

