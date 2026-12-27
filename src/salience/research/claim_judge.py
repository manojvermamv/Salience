"""Which sentences of an article state a fact, and whether other passages bear one out.

A judge is pluggable: anything that satisfies `ClaimJudge` can decide. It only points at a numbered sentence or a
passage, so no words of its own can end up in a claim. Nothing here falls back to comparing words: a passage that
nobody could judge is "unchecked", which is not support.

Two rules of words stand around it, whatever judge decides. A sentence without a name is not offered as a claim, but the
rule cannot tell whether a first word such as "Shares" is a name, or whether the name says who acts. So the judge must
refuse sentences about nobody too. And a passage is no support when its words only allege, fear, plan or pass on what the
claim states as a fact. The rule misses wordings that are not on its lists.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, StrictInt, ValidationError

from salience.programs import ProgramFailed, run_program
from salience.research.naming import names_someone
from salience.research.relevance import RelevanceTopic
from salience.research.reserve import drops_reserve
from salience.research.steering import steers_the_reader

ClaimVerdict = Literal["supports", "contradicts", "neither", "unchecked"]
# Whether a statement says that somebody did wrong. Only "no" clears it.
BlameAnswer = Literal["yes", "no", "unsure"]


@dataclass(frozen=True)
class Picked:
    # Empty when there was nothing to show, so no judge ran.
    judge_id: str
    # Which sentences to use, counted from 1, at most 3. None is a usable answer.
    numbers: tuple[int, ...]


@dataclass(frozen=True)
class Compared:
    # Empty when there was nothing that could be shown, so no judge ran.
    judge_id: str
    # One verdict per passage, in the order the passages were given. Judges miss contradictions, so that there is none
    # does not prove that the sources agree.
    verdicts: tuple[ClaimVerdict, ...]


class ClaimJudgeUnavailable(RuntimeError):
    """The judge could not run or gave no usable answer, so nothing was judged."""


class ClaimJudge(Protocol):
    async def pick(self, topic: RelevanceTopic, sentences: Sequence[str], *, reference: bool = False) -> Picked:
        """Point at up to 3 sentences that state a fact about the topic, or raise ClaimJudgeUnavailable.

        `reference` says that they are from a reference page, where a fact names its subject and not somebody.
        """
        ...

    async def compare(self, claim: str, passages: Sequence[str]) -> Compared:
        """Say what each passage does to the claim, or raise ClaimJudgeUnavailable."""
        ...

    async def blame(self, statement: str, language: str) -> BlameAnswer:
        """Say whether the statement blames somebody, or raise ClaimJudgeUnavailable.

        A language that the judge cannot read is "unsure".
        """
        ...


_REQUEST_VERSION = "ClaimRequest@v1"
_RESULT_VERSION = "ClaimResult@v1"
_MOST_PICKED = 3
# A claim is one of these sentences, so both have the same limit.
_SENTENCE_LIMIT = 600
_PASSAGE_LIMIT = 1200
_JUDGE_ID_LIMIT = 200
_OUTPUT_LIMIT = 1_000_000
_SAID_LIMIT = 300
# The program is told its budget and stops by itself. This is what it may take on top to say what it has.
_GRACE_SECONDS = 3

logger = logging.getLogger(__name__)


class _Result(BaseModel):
    contract_version: Literal["ClaimResult@v1"]
    judge_id: str


class _PickResult(_Result):
    numbers: list[StrictInt]


class _CompareResult(_Result):
    verdicts: list[ClaimVerdict]


class _BlameResult(_Result):
    answer: BlameAnswer


class CommandClaimJudge(ClaimJudge):
    """Asks an external program: one JSON request on its stdin, one JSON result on its stdout.

    Any model can sit behind the program. It is run without a shell and is not trusted to behave.
    """

    def __init__(
        self, command: Path, *, pick_seconds: int = 30, compare_seconds: int = 40, blame_seconds: int = 20
    ) -> None:
        self._command = command
        self._pick_seconds = pick_seconds
        self._compare_seconds = compare_seconds
        self._blame_seconds = blame_seconds

    async def pick(self, topic: RelevanceTopic, sentences: Sequence[str], *, reference: bool = False) -> Picked:
        # Only what can be a claim is offered: it names someone, and is short enough to be compared later. This program
        # has one rule for every page, so from a reference page it will seldom take anything.
        offered = [
            number
            for number, sentence in enumerate(sentences, 1)
            if len(sentence) <= _SENTENCE_LIMIT and names_someone(sentence, sentences, topic.language)
        ]
        if not offered:
            return Picked(judge_id="", numbers=())
        result, judge_id = await self._ask(
            _PickResult,
            "pick",
            self._pick_seconds,
            {
                "topic": _whole(topic.topic),
                "objective": _whole(topic.objective),
                "language": topic.language,
                "sentences": [_whole(sentences[number - 1]) for number in offered],
            },
        )
        if any(not 1 <= place <= len(offered) for place in result.numbers):
            raise ClaimJudgeUnavailable("the claim judge gave a number that no sentence has")
        if len(result.numbers) > _MOST_PICKED or len(set(result.numbers)) < len(result.numbers):
            raise ClaimJudgeUnavailable(f"the claim judge must pick at most {_MOST_PICKED} different sentences")
        return Picked(judge_id=judge_id, numbers=tuple(offered[place - 1] for place in result.numbers))

    async def compare(self, claim: str, passages: Sequence[str]) -> Compared:
        verdicts: list[ClaimVerdict] = ["unchecked"] * len(passages)
        # Cut short, a claim or a passage could seem to say the opposite of what it says, so neither is ever cut.
        fits = [place for place, passage in enumerate(passages) if len(passage) <= _PASSAGE_LIMIT]
        if not fits or len(claim) > _SENTENCE_LIMIT:
            return Compared(judge_id="", verdicts=tuple(verdicts))
        result, judge_id = await self._ask(
            _CompareResult,
            "compare",
            self._compare_seconds,
            {"claim": _whole(claim), "passages": [_whole(passages[place]) for place in fits]},
        )
        if len(result.verdicts) != len(fits):
            raise ClaimJudgeUnavailable(
                f"the claim judge gave {len(result.verdicts)} verdicts for {len(fits)} passages"
            )
        for place, verdict in zip(fits, result.verdicts, strict=True):
            is_reserved = verdict == "supports" and drops_reserve(passages[place], claim)
            verdicts[place] = "neither" if is_reserved else verdict
        return Compared(judge_id=judge_id, verdicts=tuple(verdicts))

    async def blame(self, statement: str, language: str) -> BlameAnswer:
        # Cut short, it could leave out whom it blames. One that speaks to its reader could talk the judge into a no.
        if not statement.strip() or len(statement) > _SENTENCE_LIMIT or steers_the_reader(statement):
            return "unsure"
        result, _ = await self._ask(
            _BlameResult, "blame", self._blame_seconds, {"statement": _whole(statement), "language": language}
        )
        return result.answer

    async def _ask[Answer: _Result](
        self, kind: type[Answer], task: str, seconds: int, question: dict[str, object]
    ) -> tuple[Answer, str]:
        """The program's answer and the judge's name, fit to be stored."""
        request = {"contract_version": _REQUEST_VERSION, "task": task, "time_budget_seconds": seconds, **question}
        output = await _run(self._command, json.dumps(request).encode("ascii"), seconds)
        try:
            result = kind.model_validate_json(output)
        except ValidationError:
            # The error quotes the program's output, so it is not chained.
            raise ClaimJudgeUnavailable(f"the claim judge's answer was not a {_RESULT_VERSION}") from None
        # On one line and without codes, since it is stored and shown.
        printable = "".join(letter if letter.isprintable() else " " for letter in result.judge_id)
        judge_id = " ".join(printable.split())[:_JUDGE_ID_LIMIT]
        if not judge_id:
            # An empty id means that no judge ran.
            raise ClaimJudgeUnavailable(f"the claim judge's answer was not a {_RESULT_VERSION}")
        return result, judge_id


def _whole(text: str) -> str:
    """The text with half characters replaced, since a program may refuse a request that holds one."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


async def _run(command: Path, request: bytes, seconds: int) -> bytes:
    try:
        return await run_program(command, (), request, seconds=seconds + _GRACE_SECONDS, output_limit=_OUTPUT_LIMIT)
    except ProgramFailed as failure:
        raise ClaimJudgeUnavailable(_why(failure)) from None


def _why(failure: ProgramFailed) -> str:
    if failure.kind == "not_runnable":
        return f"the claim judge {failure.said}"
    if failure.kind == "too_slow":
        return "the claim judge took too long"
    if failure.kind == "too_much_output":
        return "the claim judge printed more than 1 MB"
    # For the operator's log only. It is the program's own text, so it is quoted and goes nowhere else.
    logger.warning("the claim judge exited with status %s and said %r", failure.status, failure.said[:_SAID_LIMIT])
    return f"the claim judge failed with exit status {failure.status}"
