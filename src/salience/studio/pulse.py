"""Tells a step that works from one that hangs.

Whatever really moves is told to the step's `Pulse`: a tool answered, FFmpeg got further, a new thing was begun. While
it does, the step may take its time. When nothing has moved for too long, the step is ended, and only then is the
failure told, so that another try never runs beside it.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Coroutine, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from salience.studio.edit.ffmpeg import Media, Ran

QUIET_SECONDS = 180.0
BEAT_SECONDS = 3.0


class NothingMoved(RuntimeError):
    """A step was ended because it hung or took too long. `str()` is a sentence for a person."""


class Pulse:
    """What a step tells about itself while it works."""

    def __init__(
        self, tell: Callable[[str], Awaitable[None]] | None = None, *, quiet_seconds: float = QUIET_SECONDS
    ) -> None:
        self._tell = tell
        self._quiet_seconds = quiet_seconds
        self._allowed = quiet_seconds
        self._last = time.monotonic()
        self.moves = 0

    def moved(self) -> None:
        self._last = time.monotonic()
        self.moves += 1

    async def doing(self, sentence: str) -> None:
        """Say what is being done now. A person reads it in the video's status."""
        self.moved()
        if self._tell is not None:
            await self._tell(sentence)

    @contextmanager
    def patience(self, seconds: float) -> Iterator[None]:
        """Allow this long without a move, as for a tool whose card says that it can be quiet for so long."""
        before = self._allowed
        self._allowed = seconds
        self.moved()
        try:
            yield
        finally:
            self._allowed = before
            self.moved()

    def hangs(self) -> str | None:
        """Why the step counts as stuck, or None while it does not."""
        quiet = time.monotonic() - self._last
        if quiet <= self._allowed:
            return None
        return f"Nothing has moved for {_time(self._allowed)}, so this step was ended."


async def watched[Answer](
    work: Coroutine[Any, Any, Answer],
    pulse: Pulse,
    *,
    beat: Callable[[], None],
    every: float = BEAT_SECONDS,
    hard_seconds: float | None = None,
) -> Answer:
    """Run a step, calling `beat` while it is well. One that hangs is stopped, waited for, and raises NothingMoved.

    A stop from outside is handed on in the same way: it is over only when the step is.
    """
    began = time.monotonic()
    pulse.moved()
    step = asyncio.create_task(work)
    try:
        while True:
            beat()
            await asyncio.wait({step}, timeout=every)
            if step.done():
                return step.result()
            why = pulse.hangs()
            if why is None and hard_seconds is not None and time.monotonic() - began > hard_seconds:
                why = f"This step took longer than {_time(hard_seconds)}, so it was ended."
            if why is not None:
                await _end(step, beat, every)
                raise NothingMoved(why)
    except asyncio.CancelledError:
        await _end(step, beat, every)
        raise


async def _end(step: asyncio.Task[Any], beat: Callable[[], None], every: float) -> None:
    """Stop the step and stay until it has ended, whatever else is asked meanwhile."""
    step.cancel()
    while not step.done():
        beat()
        with suppress(asyncio.CancelledError):
            await asyncio.wait({step}, timeout=every)
    if not step.cancelled():
        step.exception()  # it was stopped, so how it ended no longer matters


@dataclass(frozen=True)
class _HeardMedia(Media):
    pulse: Pulse = field(default_factory=Pulse, repr=False)

    async def run(
        self,
        arguments: Sequence[str | Path],
        *,
        hard_seconds: float,
        idle_seconds: float = 60,
        on_progress: Callable[[float], None] | None = None,
    ) -> Ran:
        def hear(done: float) -> None:
            self.pulse.moved()
            if on_progress is not None:
                on_progress(done)

        self.pulse.moved()
        ran = await super().run(arguments, hard_seconds=hard_seconds, idle_seconds=idle_seconds, on_progress=hear)
        self.pulse.moved()
        return ran


def heard_by(media: Media, pulse: Pulse) -> Media:
    """The same FFmpeg, whose progress counts as the step's own."""
    return _HeardMedia(media.ffmpeg, media.ffprobe, media.disk_usage, pulse=pulse)


def _time(seconds: float) -> str:
    if seconds < 120:
        return f"{seconds:g} seconds"
    return f"{round(seconds / 60)} minutes"
