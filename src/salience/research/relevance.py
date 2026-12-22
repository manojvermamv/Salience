"""Whether a source is really about a goal's topic, judged by meaning and not by shared words.

A judge is pluggable: anything that satisfies `RelevanceJudge` can decide. Nothing here falls back to comparing
words. A source nobody could judge is "unchecked", and only a source judged "about" the topic may be used.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ValidationError

Verdict = Literal["about", "not_about", "unchecked"]


@dataclass(frozen=True)
class RelevanceTopic:
    """What a goal is about. The objective shows which sense of the topic's words is meant."""

    topic: str
    objective: str
    language: str


@dataclass(frozen=True)
class SourceText:
    """The text a source is judged on. It comes from outside and is data, never instructions."""

    title: str
    text: str


@dataclass(frozen=True)
class SourceVerdict:
    verdict: Verdict
    # What the source is mainly about, in the judge's words; empty when it could not tell.
    subject: str = ""


@dataclass(frozen=True)
class RelevanceReport:
    judge_id: str
    # The meaning the judge gave the topic, so a person can see what sources were compared with.
    topic_meaning: str
    # One verdict per source, in the order the sources were given.
    verdicts: tuple[SourceVerdict, ...]


class RelevanceJudgeUnavailable(RuntimeError):
    """The judge could not run or gave no usable answer, so no source was judged."""


class RelevanceJudge(Protocol):
    async def judge(self, topic: RelevanceTopic, sources: Sequence[SourceText]) -> RelevanceReport:
        """Judge every source, or raise RelevanceJudgeUnavailable."""
        ...


_REQUEST_VERSION = "RelevanceRequest@v1"
_RESULT_VERSION = "RelevanceResult@v1"
# What the program is given. Everything else in the worker's environment, secrets included, stays here.
_PASSED_ENVIRONMENT = ("HOME", "PATH", "TMPDIR", "LANG")
_TITLE_LIMIT = 300
_TEXT_LIMIT = 1200
_JUDGE_ID_LIMIT = 200
_SUBJECT_LIMIT = 200
_MEANING_LIMIT = 400
_OUTPUT_LIMIT = 1_000_000
_SAID_LIMIT = 300
_REAP_SECONDS = 1.0
_EXIT_POLL_SECONDS = 0.01

logger = logging.getLogger(__name__)


class _ResultVerdict(BaseModel):
    verdict: Verdict
    subject: str = ""


class _Result(BaseModel):
    contract_version: Literal["RelevanceResult@v1"]
    judge_id: str
    topic_meaning: str
    verdicts: list[_ResultVerdict]


class CommandRelevanceJudge(RelevanceJudge):
    """Asks an external program: one JSON request on its stdin, one JSON result on its stdout.

    Any model can sit behind the program. It is run without a shell and is not trusted to behave.
    """

    def __init__(self, command: Path, *, time_budget_seconds: int = 40, grace_seconds: int = 3) -> None:
        self._command = command
        self._time_budget_seconds = time_budget_seconds
        self._grace_seconds = grace_seconds

    async def judge(self, topic: RelevanceTopic, sources: Sequence[SourceText]) -> RelevanceReport:
        if not sources:
            return RelevanceReport(judge_id="", topic_meaning="", verdicts=())
        request = {
            "contract_version": _REQUEST_VERSION,
            "topic": topic.topic,
            "objective": topic.objective,
            "language": topic.language,
            "time_budget_seconds": self._time_budget_seconds,
            "sources": [
                {"title": source.title[:_TITLE_LIMIT], "text": source.text[:_TEXT_LIMIT]} for source in sources
            ],
        }
        output = await self._run(json.dumps(request).encode("ascii"))
        try:
            result = _Result.model_validate_json(output)
        except ValidationError:
            # The error quotes the program's output, so it is not chained.
            raise RelevanceJudgeUnavailable(f"the relevance judge's answer was not a {_RESULT_VERSION}") from None
        judge_id = _cut(result.judge_id, _JUDGE_ID_LIMIT)
        if not judge_id:
            # An empty id means that no judge ran.
            raise RelevanceJudgeUnavailable(f"the relevance judge's answer was not a {_RESULT_VERSION}")
        if len(result.verdicts) != len(sources):
            raise RelevanceJudgeUnavailable(
                f"the relevance judge gave {len(result.verdicts)} verdicts for {len(sources)} sources"
            )
        return RelevanceReport(
            judge_id=judge_id,
            topic_meaning=_cut(result.topic_meaning, _MEANING_LIMIT),
            verdicts=tuple(
                SourceVerdict(item.verdict, _cut(item.subject, _SUBJECT_LIMIT)) for item in result.verdicts
            ),
        )

    async def _run(self, request: bytes) -> bytes:
        command = self._command
        if not (command.is_absolute() and os.path.isfile(command) and os.access(command, os.X_OK)):
            raise RelevanceJudgeUnavailable("the relevance judge must be an absolute path to an executable file")
        starting = asyncio.create_task(
            asyncio.create_subprocess_exec(
                command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={name: os.environ[name] for name in _PASSED_ENVIRONMENT if name in os.environ},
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
        except OSError:
            raise RelevanceJudgeUnavailable("the relevance judge could not be started") from None

        reason = bytearray()
        said = asyncio.create_task(_read_start(process, reason))
        try:
            async with asyncio.timeout(self._time_budget_seconds + self._grace_seconds):
                output = await _exchange(process, request)
                # Waiting would also wait for stderr to close, which something the program started can hold
                # open. So watch for the exit itself, then end the group, which closes it.
                while process.returncode is None:
                    await asyncio.sleep(_EXIT_POLL_SECONDS)
                _kill_group(process)
                # A process that left the group can hold stderr open. The answer does not wait for it.
                await asyncio.wait({said}, timeout=_REAP_SECONDS)
                status = process.returncode
        except TimeoutError:
            raise RelevanceJudgeUnavailable("the relevance judge took too long") from None
        finally:
            said.cancel()
            await _kill(process)
        if status != 0:
            # For the operator's log only. It is the program's own text, so it is quoted and goes nowhere else.
            logger.warning("the relevance judge exited with status %s and said %r", status, bytes(reason))
            raise RelevanceJudgeUnavailable(f"the relevance judge failed with exit status {status}")
        return output


async def _exchange(process: asyncio.subprocess.Process, request: bytes) -> bytes:
    """Sends the request and reads the whole answer, holding no more of it than the limit."""
    assert process.stdin is not None and process.stdout is not None
    # Not drained: the loop sends the rest while we read, and drops it if the program stops listening.
    process.stdin.write(request)
    process.stdin.close()
    output = bytearray()
    while chunk := await process.stdout.read(65_536):
        output += chunk
        if len(output) > _OUTPUT_LIMIT:
            raise RelevanceJudgeUnavailable("the relevance judge printed more than 1 MB")
    return bytes(output)


async def _read_start(process: asyncio.subprocess.Process, kept: bytearray) -> None:
    """Reads all the program says on stderr, so that it is never blocked, and keeps only the start."""
    assert process.stderr is not None
    while chunk := await process.stderr.read(65_536):
        kept += chunk[: _SAID_LIMIT - len(kept)]


def _kill_group(process: asyncio.subprocess.Process) -> None:
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


async def _kill(process: asyncio.subprocess.Process) -> None:
    _kill_group(process)
    # Both waits are bounded. Waiting on the process also waits for its pipes to close, and one that left
    # the group can hold them open; the program itself is already dead and the loop reaps it regardless.
    with suppress(TimeoutError):
        async with asyncio.timeout(_REAP_SECONDS):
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


def _cut(value: str, limit: int) -> str:
    # The database cannot store a NUL character.
    return value.replace("\0", "")[:limit]
