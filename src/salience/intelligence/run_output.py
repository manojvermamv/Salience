"""What a research run says in its output, read strictly: what cannot be read counts as not said."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, ValidationError, model_validator

# A research run recorded before runs listed their claim ids cannot give a checked brief.
PRE_UPDATE_RESEARCH = "Its research ran before an update; end it and start a new one."


def research_claim_ids(output: Mapping[str, object]) -> list[str] | None:
    """The claim ids a research run's output lists; None when it lists none (a run recorded before the update).

    An empty list is a run that proposed no claims. Anything other than a list of strings counts as unlisted, so
    the evidence gate and the brief step, which both read the list here, never disagree about a run.
    """
    listed = output.get("claim_ids")
    if not isinstance(listed, list) or not all(isinstance(claim_id, str) for claim_id in listed):
        return None
    return list(listed)


# The research plan statuses a video research run records (set by salience.agents.intelligence).
_RESEARCH_PLAN_STATUSES = frozenset({"topic_only", "no_findings", "findings_unreviewed"})


def research_plan_status(output: Mapping[str, object]) -> str | None:
    """The research plan status a video research run's output records; None when it records none.

    A standard run and a run recorded before runs carried the status have none. Anything other than a known
    status counts as none, so the base falls back to its plain sentence instead of guessing.
    """
    status = output.get("research_plan_status")
    return status if isinstance(status, str) and status in _RESEARCH_PLAN_STATUSES else None


class LeftOutSource(BaseModel):
    """A source research did not use. Its title and subject are outside text, never put in a summary."""

    model_config = ConfigDict(frozen=True, strict=True)

    title: str
    source_uri: str
    verdict: Literal["not_about", "unchecked"]
    subject: str


class ResearchRelevance(BaseModel):
    """Which of a research run's sources were about its topic (`research_relevance` in the run's output)."""

    model_config = ConfigDict(frozen=True, strict=True)

    outcome: Literal["kept", "none_about_topic", "undecided", "no_judge", "check_unavailable", "no_text"]
    judge_id: str
    topic_meaning: str
    # Every source that needed checking: the sum of the four counts below.
    found: NonNegativeInt
    about: NonNegativeInt
    not_about: NonNegativeInt
    unchecked: NonNegativeInt
    # Beyond the most that are judged in one run, so never looked at.
    not_considered: NonNegativeInt
    # A JSON list, so not strictly a tuple; its entries are still read strictly.
    left_out: Annotated[tuple[LeftOutSource, ...], Field(strict=False)]

    @model_validator(mode="after")
    def _counts_agree(self) -> Self:
        """The base says these counts to a person, so they must agree with one another and the outcome."""
        if self.about:
            fits = self.outcome == "kept"
        elif self.not_about:
            fits = self.outcome == "none_about_topic"
        else:
            fits = self.outcome in ("undecided", "no_judge", "check_unavailable", "no_text") and self.unchecked > 0
        if not fits or self.found != self.about + self.not_about + self.unchecked + self.not_considered:
            raise ValueError("the counts do not agree")
        return self


def research_relevance(output: Mapping[str, object]) -> ResearchRelevance | None:
    """Which sources a research run's output says were about its topic; None when it does not say.

    A run on the offline source, whose findings have no text, and one recorded before sources were checked have
    none. A malformed record counts as none too, so the base never says something it cannot read.
    """
    try:
        return ResearchRelevance.model_validate(output.get("research_relevance"))
    except ValidationError:
        return None


class ArticleRead(BaseModel):
    """An article about the topic, and why it was not read when it was not. Its title and publisher are outside text."""

    model_config = ConfigDict(frozen=True, strict=True)

    title: str
    publisher: str
    address: str
    state: Literal["read", "headline_only", "not_read"]
    reason: str


class ResearchReading(BaseModel):
    """What a research run read of the articles about its topic, and what came of it (`research_reading` in the run's
    output)."""

    model_config = ConfigDict(frozen=True, strict=True)

    # Without a claim judge nothing is read, and claims are the feed's own excerpts.
    has_judge: bool
    # False when reading articles is turned off, so only the feeds' own texts counted.
    from_pages: bool
    read: NonNegativeInt
    headline_only: NonNegativeInt
    not_read: NonNegativeInt
    # How many articles were not read for each reason.
    reasons: dict[str, NonNegativeInt]
    articles: Annotated[tuple[ArticleRead, ...], Field(strict=False)]
    # Of those read, how many only repeat another or go back to the same origin.
    copies: NonNegativeInt
    # Beyond the most that are read in one run.
    not_considered: NonNegativeInt
    # Read, but not searched for claims: the judge could not, or there was no time.
    not_judged: NonNegativeInt
    # Claims beyond the most that are compared in one run, so left out.
    not_compared: NonNegativeInt = 0
    # Claims to which another article says something close that got no verdict.
    partly_compared: NonNegativeInt = 0
    already_turned_down: NonNegativeInt
    # The run's claims by how well other sources bear them out.
    confirmed: NonNegativeInt
    one_source: NonNegativeInt
    disputed: NonNegativeInt
    not_checked: NonNegativeInt

    @model_validator(mode="after")
    def _counts_agree(self) -> Self:
        """The base says these counts to a person, so they must agree with one another."""
        states = [article.state for article in self.articles]
        listed = (states.count("read"), states.count("headline_only"), states.count("not_read"))
        if (
            listed != (self.read, self.headline_only, self.not_read)
            or sum(self.reasons.values()) != self.headline_only + self.not_read
            or (self.copies and self.copies >= self.read)
            or self.not_judged > self.read
        ):
            raise ValueError("the counts do not agree")
        return self


def research_reading(output: Mapping[str, object]) -> ResearchReading | None:
    """What a research run's output says it read of the articles about its topic; None when it does not say, or when
    that cannot be read."""
    try:
        return ResearchReading.model_validate(output.get("research_reading"))
    except ValidationError:
        return None
