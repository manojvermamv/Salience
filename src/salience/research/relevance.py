"""Whether a source is really about a goal's topic, judged by meaning and not by shared words.

A judge is pluggable: anything that satisfies `RelevanceJudge` can decide. Nothing here falls back to comparing
words. A source nobody could judge is "unchecked", and only a source judged "about" the topic may be used.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ValidationError

from salience.programs import PASSED_ENVIRONMENT, REAP_SECONDS, ProgramFailed, run_program

Verdict = Literal["about", "not_about", "unchecked"]


@dataclass(frozen=True)
class RelevanceTopic:
    """What a goal is about. The objective and the program's name are the owner's own words, and show which sense of
    the topic's words is meant."""

    topic: str
    objective: str
    language: str
    program: str = ""


@dataclass(frozen=True)
class SourceText:
    """The text a source is judged on. It comes from outside and is data, never instructions."""

    title: str
    text: str
    # A reference page is about a wider subject than a topic, and is judged as one.
    kind: Literal["news", "reference"] = "news"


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
# What the judge's program is given. The local stack tries a judge with exactly these.
_PASSED_ENVIRONMENT = PASSED_ENVIRONMENT
# Ending the judge's program can take this long on top of its time. The step around it leaves room for that.
_REAP_SECONDS = REAP_SECONDS
_PROGRAM_LIMIT = 200
_TITLE_LIMIT = 300
_TEXT_LIMIT = 1200
_JUDGE_ID_LIMIT = 200
_SUBJECT_LIMIT = 200
_MEANING_LIMIT = 400
_OUTPUT_LIMIT = 1_000_000
_SAID_LIMIT = 300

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

    def __init__(self, command: Path, *, time_budget_seconds: int = 180, grace_seconds: int = 3) -> None:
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
            # Left out when there is none, so that a program written before this field sees what it always saw.
            **({"program": _cut(topic.program, _PROGRAM_LIMIT)} if topic.program else {}),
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
        try:
            return await run_program(
                self._command,
                (),
                request,
                seconds=self._time_budget_seconds + self._grace_seconds,
                output_limit=_OUTPUT_LIMIT,
            )
        except ProgramFailed as failure:
            raise RelevanceJudgeUnavailable(_why(failure)) from None


def _why(failure: ProgramFailed) -> str:
    if failure.kind == "not_runnable":
        return f"the relevance judge {failure.said}"
    if failure.kind == "too_slow":
        return "the relevance judge took too long"
    if failure.kind == "too_much_output":
        return "the relevance judge printed more than 1 MB"
    # For the operator's log only. It is the program's own text, so it is quoted and goes nowhere else.
    said = failure.said.encode()[:_SAID_LIMIT]
    logger.warning("the relevance judge exited with status %s and said %r", failure.status, said)
    return f"the relevance judge failed with exit status {failure.status}"


def _cut(value: str, limit: int) -> str:
    # The database cannot store a NUL character.
    return value.replace("\0", "")[:limit]
