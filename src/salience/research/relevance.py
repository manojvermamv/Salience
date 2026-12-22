"""Whether a source is really about a goal's topic, judged by meaning and not by shared words.

A judge is pluggable: anything that satisfies `RelevanceJudge` can decide. Nothing here falls back to comparing
words. A source nobody could judge is "unchecked", and only a source judged "about" the topic may be used.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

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
    """The judge could not run at all, so no source was judged."""


class RelevanceJudge(Protocol):
    async def judge(self, topic: RelevanceTopic, sources: Sequence[SourceText]) -> RelevanceReport:
        """Judge every source, or raise RelevanceJudgeUnavailable."""
        ...
