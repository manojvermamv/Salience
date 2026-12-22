"""Runs FFmpeg so that it cannot hang unseen, run on without a limit, or leave half a file that looks finished."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path
from secrets import token_hex

# How many threads one part of FFmpeg may use. Other work shares the machine.
THREADS = 4
# What a file from outside may be. Without this, a "clip" that is really a list could make FFmpeg open other files.
_KINDS = "mov,mp4,matroska,webm,ogg,avi,mpegts,mpeg,mp3,wav,flac,aac,aiff,caf"
# What the program is given. Everything else in the worker's environment, secrets included, stays here.
_PASSED_ENVIRONMENT = ("HOME", "PATH", "TMPDIR", "LANG")
_FREE_BYTES = 200_000_000  # never fill the disk further than this
_SAID_LIMIT = 8_000_000
_ANSWER_LIMIT = 32_000_000
_LOGGED = 600
_REAP_SECONDS = 1.0
# Starts a program with an alarm that ends it even when this process is no longer there to do so. The alarm stays set
# when the program takes the place of the few lines that set it.
_WITH_ALARM = """
import os, signal, sys
signal.alarm(int(sys.argv[1]))
try:
    os.execv(sys.argv[2], sys.argv[2:])
except OSError:
    sys.exit(126)
"""
_NOT_STARTED = 126
_ALARM_ROOM_SECONDS = 10  # so that this process, while it lives, always comes first
_EXIT_POLL_SECONDS = 0.01

logger = logging.getLogger(__name__)


class MediaMissing(RuntimeError):
    """FFmpeg is not installed. `str()` is a sentence for a person."""


class EditFailed(RuntimeError):
    """A step of the edit did not work, and left no file. `str()` is a sentence for a person."""


class FileRefused(EditFailed):
    """FFmpeg started but could not work with what it was given, so the fault is likely the file's."""


class NothingMade(FileRefused):
    """FFmpeg ended well, but there was nothing to write."""


@dataclass(frozen=True)
class Ran:
    """What one run of FFmpeg did: pictures and seconds of the result, and all it said, line by line."""

    frames: int
    seconds: float
    said: tuple[str, ...]


@dataclass(frozen=True)
class Media:
    ffmpeg: Path
    ffprobe: Path
    disk_usage: Callable[[Path], tuple[int, int, int]] = field(default=shutil.disk_usage, repr=False)

    async def run(
        self,
        arguments: Sequence[str | Path],
        *,
        hard_seconds: float,
        idle_seconds: float = 60,
        on_progress: Callable[[float], None] | None = None,
    ) -> Ran:
        """Run FFmpeg once. `on_progress` hears how many seconds of the result are done, each time that grows.

        Every `Path` in `arguments` is a file, whatever its name looks like. A `Path` in the last place is the file
        to make: it gets its name only when FFmpeg has finished it.
        """
        *given, last = arguments
        if not isinstance(last, Path):
            return await self._run(arguments, hard_seconds, idle_seconds, on_progress)
        self.require_space(last.parent)
        part = last.with_name(f".part-{token_hex(8)}{last.suffix}")
        try:
            ran = await self._run([*given, part], hard_seconds, idle_seconds, on_progress)
            if not part.is_file() or part.stat().st_size == 0:
                raise NothingMade("FFmpeg ended well but made no file.")
            part.replace(last)
            return ran
        finally:
            part.unlink(missing_ok=True)

    async def probe(self, arguments: Sequence[str | Path], *, hard_seconds: float = 60) -> bytes:
        """What FFprobe prints about a file."""

        async def answer(process: asyncio.subprocess.Process) -> bytes:
            return _whole(await _read(process.stdout, _ANSWER_LIMIT), _ANSWER_LIMIT)

        printed, _ = await _run_program(self.ffprobe, ["-hide_banner", "-v", "error", *arguments], hard_seconds, answer)
        return printed

    def require_space(self, folder: Path, needed_bytes: int = 0) -> None:
        """Refuse to start what would fill the disk."""
        free, needed = self.disk_usage(folder)[2], needed_bytes + _FREE_BYTES
        if free < needed:
            raise EditFailed(
                f"The disk is nearly full: {free / 1e9:.2g} GB is free and {needed / 1e9:.2g} GB is needed."
            )

    async def _run(
        self,
        arguments: Sequence[str | Path],
        hard_seconds: float,
        idle_seconds: float,
        on_progress: Callable[[float], None] | None,
    ) -> Ran:
        async def follow(process: asyncio.subprocess.Process) -> tuple[int, float]:
            try:
                async with asyncio.timeout(idle_seconds) as idle:
                    return await _follow(process, idle, idle_seconds, on_progress)
            except TimeoutError:
                if not idle.expired():
                    raise
                raise FileRefused(
                    f"FFmpeg made no progress for {idle_seconds:g} seconds, so it was stopped."
                ) from None

        always = "-hide_banner -nostdin -nostats -v info -progress pipe:1 -stats_period 0.5 -y".split()
        threads = "-filter_threads 2 -filter_complex_threads 2".split()
        (frames, seconds), said = await _run_program(self.ffmpeg, [*always, *threads, *arguments], hard_seconds, follow)
        return Ran(frames, seconds, tuple(said.splitlines()))


def find_media(environment: Mapping[str, str]) -> Media:
    """FFmpeg and FFprobe: the ones that STUDIO_FFMPEG and STUDIO_FFPROBE name, or the first on the path."""

    def find(label: str, name: str, setting: str) -> Path:
        chosen = environment.get(setting)
        # An empty path would make `which` look in the worker's own.
        found = shutil.which(chosen or name, path=environment.get("PATH") or os.devnull)
        if found is not None:
            return Path(found)
        if chosen:
            raise MediaMissing(f"{setting} does not name a program that can be run.")
        raise MediaMissing(f"{label} was not found. Install it, or set {setting} to where it is.")

    return Media(find("FFmpeg", "ffmpeg", "STUDIO_FFMPEG"), find("FFprobe", "ffprobe", "STUDIO_FFPROBE"))


def reading(path: Path) -> list[str | Path]:
    """The arguments that open a clip or a sound from outside. It can lead FFmpeg to no other file and no address."""
    return ["-protocol_whitelist", "file", "-format_whitelist", _KINDS, "-threads", str(THREADS), "-i", path]


async def _run_program[Answer](
    program: Path,
    arguments: Sequence[str | Path],
    hard_seconds: float,
    follow: Callable[[asyncio.subprocess.Process], Awaitable[Answer]],
) -> tuple[Answer, str]:
    """Run a program to its end, and give back what `follow` made of its output and what it said on stderr."""
    starting = asyncio.create_task(
        asyncio.create_subprocess_exec(
            *(sys.executable, "-IS", "-c", _WITH_ALARM, str(ceil(hard_seconds + _ALARM_ROOM_SECONDS)), program),
            # "file:" keeps a name that starts with a dash, or has a colon, from meaning anything else.
            *(f"file:{item}" if isinstance(item, Path) else item for item in arguments),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={name: os.environ[name] for name in _PASSED_ENVIRONMENT if name in os.environ},
            # Its own process group, so that whatever it starts can be ended with it.
            start_new_session=True,
        )
    )
    try:
        process = await asyncio.shield(starting)
    except asyncio.CancelledError:
        # Cancelled here, asyncio would end the program alone and leave what it started.
        await _end_when_started(starting)
        raise
    except OSError:
        raise EditFailed("FFmpeg could not be started.") from None

    listening = asyncio.create_task(_read(process.stderr, _SAID_LIMIT))
    try:
        async with asyncio.timeout(hard_seconds) as hard:
            answer = await follow(process)
            said = _whole(await listening, _SAID_LIMIT).decode("utf-8", "replace")
            while process.returncode is None:
                await asyncio.sleep(_EXIT_POLL_SECONDS)
    except TimeoutError:
        if not hard.expired():
            raise
        raise FileRefused(
            f"FFmpeg took longer than the {hard_seconds:g} seconds it was given, so it was stopped."
        ) from None
    finally:
        listening.cancel()
        await _end(process)
    if process.returncode == _NOT_STARTED:
        raise EditFailed("FFmpeg could not be started.")
    if process.returncode != 0:
        # The program's own words are for the operator's log only.
        logger.warning("%s exited with status %s and said %r", program.name, process.returncode, said[-_LOGGED:])
        if "No space left on device" in said:
            raise EditFailed("The disk is full, so the file could not be finished.")
        raise FileRefused("FFmpeg could not finish this step.")
    return answer, said


async def _follow(
    process: asyncio.subprocess.Process,
    idle: asyncio.Timeout,
    idle_seconds: float,
    on_progress: Callable[[float], None] | None,
) -> tuple[int, float]:
    """Read FFmpeg's progress until it ends, putting the idle limit off each time that something moved.

    A stuck FFmpeg goes on reporting, so a report alone is no sign of life: one of these numbers has to grow.
    """
    assert process.stdout is not None
    most = {"frame": 0, "out_time_us": 0, "total_size": 0}
    moved = False
    while line := await process.stdout.readline():
        name, _, value = line.decode("ascii", "replace").strip().partition("=")
        if name in most:
            with suppress(ValueError):  # "N/A" until there is something to count
                if int(value) > most[name]:
                    most[name] = int(value)
                    moved = True
        elif name == "progress" and moved:
            moved = False
            idle.reschedule(asyncio.get_running_loop().time() + idle_seconds)
            if on_progress is not None:
                on_progress(most["out_time_us"] / 1e6)
    return most["frame"], most["out_time_us"] / 1e6


async def _read(stream: asyncio.StreamReader | None, limit: int) -> bytes:
    """Read all there is, so that the program is never blocked, and keep at most one byte more than `limit`."""
    assert stream is not None
    kept = bytearray()
    while chunk := await stream.read(65_536):
        kept += chunk[: limit + 1 - len(kept)]
    return bytes(kept)


def _whole(said: bytes, limit: int) -> bytes:
    if len(said) > limit:
        # What was cut off could be the one line that matters.
        raise FileRefused("FFmpeg said too much about this file to be followed, so it was not used.")
    return said


def _end_group(process: asyncio.subprocess.Process) -> None:
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


async def _end(process: asyncio.subprocess.Process) -> None:
    _end_group(process)
    # Bounded: waiting also waits for the pipes to close, and something that left the group can hold them open.
    with suppress(TimeoutError):
        async with asyncio.timeout(_REAP_SECONDS):
            while process.returncode is None:
                await asyncio.sleep(_EXIT_POLL_SECONDS)
            # Again, for a child that was being started while the first signal was sent.
            _end_group(process)
            await process.wait()


async def _end_when_started(starting: asyncio.Task[asyncio.subprocess.Process]) -> None:
    # asyncio.wait, unlike awaiting the task, does not pass a further cancellation on to it.
    while not starting.done():
        with suppress(asyncio.CancelledError):
            await asyncio.wait({starting})
    if starting.exception() is None:
        await _end(starting.result())
