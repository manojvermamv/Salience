"""Runs a program that is not trusted to behave: no shell, no worker settings, and an end to its time and output.

Whatever way a run ends, the program is gone afterwards with everything it started, except what moved itself out of
its process group.
"""

from __future__ import annotations

import asyncio
import os
import signal
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from types import MappingProxyType
from typing import Literal

FailureKind = Literal["not_runnable", "too_slow", "too_much_output", "exit_status"]

# What every program is given. Everything else in the worker's environment, secrets included, stays here.
PASSED_ENVIRONMENT = ("HOME", "PATH", "TMPDIR", "LANG")
_NOTHING_EXTRA: Mapping[str, str] = MappingProxyType({})
_SAID_LIMIT = 2_000
# The most that a run waits for a finished program's stderr to close, and for an ended program to be gone.
REAP_SECONDS = 1.0
_EXIT_POLL_SECONDS = 0.01
_MESSAGES: Mapping[FailureKind, str] = {
    "not_runnable": "the program could not be run",
    "too_slow": "the program took too long",
    "too_much_output": "the program printed too much",
    "exit_status": "the program ended with an error",
}


class ProgramFailed(RuntimeError):
    """A program gave no usable output.

    `said` is the start of what it wrote on stderr, or why it could not be run. It is the program's own text: quote
    it, and put it nowhere but in the operator's log. So `str()` leaves it out.
    """

    def __init__(self, kind: FailureKind, said: str, *, status: int | None = None) -> None:
        super().__init__(_MESSAGES[kind])
        self.kind = kind
        self.said = said
        self.status = status  # only for `exit_status`


async def run_program(
    command: Path,
    arguments: Sequence[str],
    request: bytes,
    *,
    seconds: float,
    extra_environment: Mapping[str, str] = _NOTHING_EXTRA,
    output_limit: int = 1_000_000,
) -> bytes:
    """Gives `request` to the program on stdin and returns what it printed, or raises ProgramFailed."""
    if not (command.is_absolute() and os.path.isfile(command) and os.access(command, os.X_OK)):
        raise ProgramFailed("not_runnable", "must be an absolute path to an executable file")
    passed = {name: os.environ[name] for name in PASSED_ENVIRONMENT if name in os.environ}
    starting = asyncio.create_task(
        asyncio.create_subprocess_exec(
            command,
            *arguments,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=passed | dict(extra_environment),
            # Its own process group, so that whatever it starts can be killed with it.
            start_new_session=True,
        )
    )
    try:
        process = await asyncio.shield(starting)
    except asyncio.CancelledError:
        # Cancelled here, asyncio would kill the program alone and then wait for its children to let go.
        await _kill_when_started(starting)
        raise
    except (OSError, ValueError):
        # A ValueError is an argument or variable that no program can be given, such as one with a NUL in it.
        raise ProgramFailed("not_runnable", "could not be started") from None

    said = bytearray()
    listening = asyncio.create_task(_read_start(process, said))
    try:
        async with asyncio.timeout(seconds):
            output = await _exchange(process, request, output_limit)
            # Waiting would also wait for stderr to close, which something the program started can hold
            # open. So watch for the exit itself, then end the group, which closes it.
            while process.returncode is None:
                await asyncio.sleep(_EXIT_POLL_SECONDS)
            _kill_group(process)
            # A process that left the group can hold stderr open. The answer does not wait for it.
            await asyncio.wait({listening}, timeout=REAP_SECONDS)
            status = process.returncode
    except TimeoutError:
        raise ProgramFailed("too_slow", _text(said)) from None
    finally:
        listening.cancel()
        await _kill(process)
    if status != 0:
        raise ProgramFailed("exit_status", _text(said), status=status)
    return output


async def _exchange(process: asyncio.subprocess.Process, request: bytes, output_limit: int) -> bytes:
    """Sends the request and reads the whole answer, holding no more of it than the limit."""
    assert process.stdin is not None and process.stdout is not None
    # Not drained: the loop sends the rest while we read, and drops it if the program stops listening.
    process.stdin.write(request)
    process.stdin.close()
    output = bytearray()
    while chunk := await process.stdout.read(65_536):
        output += chunk
        if len(output) > output_limit:
            raise ProgramFailed("too_much_output", "")
    return bytes(output)


async def _read_start(process: asyncio.subprocess.Process, kept: bytearray) -> None:
    """Reads all the program says on stderr, so that it is never blocked, and keeps only the start."""
    assert process.stderr is not None
    while chunk := await process.stderr.read(65_536):
        kept += chunk[: _SAID_LIMIT - len(kept)]


def _text(said: bytearray) -> str:
    return said.decode("utf-8", "backslashreplace")


def _kill_group(process: asyncio.subprocess.Process) -> None:
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


async def _kill(process: asyncio.subprocess.Process) -> None:
    _kill_group(process)
    # Both waits are bounded. Waiting on the process also waits for its pipes to close, and one that left
    # the group can hold them open; the program itself is already dead and the loop reaps it regardless.
    with suppress(TimeoutError):
        async with asyncio.timeout(REAP_SECONDS):
            while process.returncode is None:
                await asyncio.sleep(_EXIT_POLL_SECONDS)
            # Again, for a child that was being started while the first signal was sent.
            _kill_group(process)
            await process.wait()


async def _kill_when_started(starting: asyncio.Task[asyncio.subprocess.Process]) -> None:
    # asyncio.wait, unlike awaiting the task, does not pass a further cancellation on to it.
    while not starting.done():
        with suppress(asyncio.CancelledError):
            await asyncio.wait({starting})
    if starting.exception() is None:
        await _kill(starting.result())
