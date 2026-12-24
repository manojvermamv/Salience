"""Why a step cannot go on, and what happens next.

The cause decides: what passes is tried again a few times, what has to be set up is told once, what only the owner can
settle is asked once, and what gave nothing to work with ends the cycle.

There are two kinds of trying again, and the caller must not mix them up:

- After a code that `cause_of` calls `passing`, the step is done anew: a new run, once the one before has ended.
- After an outage of the database or of Temporal, only a look failed. The hold is `passing` with the same waits, but
  the caller makes it itself, at any stage, and keeps everything: the stage, the state it goes back to, the run's id
  and key, and the open request with its answer. Anything else could pay for a run twice, or ask a question again that
  was answered meanwhile. An outage has no code here, so that it cannot be taken for the first kind.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from salience.base.contracts import Cause, Stage
from salience.base.timetable import in_utc

WAITS = (60, 600, 3600)  # seconds before each try
LONGEST_WAIT = 6 * 3600  # however long a service asks for


@dataclass(frozen=True)
class Hold:
    cause: Cause
    sentence: str  # what went wrong, for a person
    answers: tuple[str, ...] = ()  # what the owner can choose from
    part: str | None = None  # what has to be set up, such as `claim_judge` or `place:youtube`
    wait_seconds: float | None = None  # how long the service asked to be left alone


def next_try(hold: Hold, tries: int, now: datetime) -> datetime | None:
    """When the step is tried again, after `tries` automatic tries. None: not by itself, or not any more."""
    if hold.cause != "passing" or not 0 <= tries < len(WAITS):
        return None
    # In this order, a wait that is not a number changes nothing.
    wait = max(WAITS[tries], min(hold.wait_seconds or 0, LONGEST_WAIT))
    return in_utc(now) + timedelta(seconds=wait)


def is_due(retry_at: datetime, now: datetime) -> bool:
    """Whether a stored time of `next_try` has come. One further ahead than the longest wait is from a wrong clock."""
    ahead = in_utc(retry_at) - in_utc(now)
    return not timedelta() < ahead <= timedelta(seconds=LONGEST_WAIT)


def trying_again(at: datetime, tries: int, time_zone: str) -> str:
    """The line in the timeline while a try is waited for. `tries` counts that one, so the first is 1."""
    if not 1 <= tries <= len(WAITS):
        raise ValueError(f"An automatic try is number 1 to {len(WAITS)}.")
    # Without a zone of the goal's own this is UTC, which is not what a clock on the wall shows.
    named = " UTC" if time_zone == "UTC" else ""
    return f"Trying again at {in_utc(at).astimezone(ZoneInfo(time_zone)):%H:%M}{named} ({tries} of {len(WAITS)})."


def gave_up(hold: Hold, took: timedelta = timedelta()) -> Hold:
    """The question for the owner after the last try. A hold that was never tried again stays as it is.

    `took` is the time since the first failure. It is longer than the usual waits when a service asked for more, or the
    computer slept.
    """
    if hold.cause != "passing":
        return hold
    # Never less than the waits, whatever a clock that was set back says.
    minutes = int(max(took.total_seconds(), sum(WAITS)) // 60)
    time = f"{minutes} minutes" if minutes < 120 else f"{minutes // 60} hours"
    sentence = f"{hold.sentence} Tried {len(WAITS)} times in {time}."
    return replace(hold, cause="needs_owner", sentence=sentence, wait_seconds=None)


# What a run or a step gives as its reason, for each stage at which it can be given. `passing` here allows a new run of
# the stage, so it is only for what is free to repeat and has no request open. A code that is not here needs the owner.
# So a new one is never tried again until somebody has thought about what that would repeat.
_CAUSES: Mapping[Stage, Mapping[str, Cause]] = {
    "research": {
        "feeds_unreachable": "passing",
        "feeds_not_usable": "needs_setup",
        "feeds_empty": "nothing_to_do",
        # How checking the sources ended.
        "check_unavailable": "passing",
        "no_judge": "needs_setup",
        "none_about_topic": "nothing_to_do",
        "undecided": "nothing_to_do",
        "no_text": "nothing_to_do",
        "research_none_about_topic": "nothing_to_do",
        "video_research_no_findings": "nothing_to_do",
        "video_research_no_opportunities": "nothing_to_do",
        "video_research_no_supporting_observations": "nothing_to_do",
        "no_opportunities": "nothing_to_do",
        # A failed run gives words instead of a code. These two are about the worker, not about what it found.
        "it took too long": "passing",
        "its worker stopped responding": "passing",
        "run_overdue": "passing",
    },
    # The research is over by now. What it lacked is not found by asking for its claims again, so nothing here waits
    # for a judge or a feed.
    "evidence_gate": {
        "none_about_topic": "nothing_to_do",
        "undecided": "nothing_to_do",
        "no_text": "nothing_to_do",
        "no_findings": "nothing_to_do",
        "findings_unreviewed": "nothing_to_do",
        "no_claims": "nothing_to_do",
        "claims_turned_down": "nothing_to_do",
        "claims_contradicted": "nothing_to_do",
        "claims_turned_down_or_contradicted": "nothing_to_do",
    },
    "brief": {"no_verified_claims": "nothing_to_do"},
    "create_gate": {},
    # Asked before a request is opened, and nothing was sent yet, so asking the places again is free.
    "publish_gate": {
        "place_busy": "passing",
        "place_not_ready": "needs_setup",
    },
    # Each try of these is a new run that may cost money or a second post, so a code alone never repeats one.
    "creative": {},
    "publication": {},
}


def cause_of(stage: Stage, code: str | None) -> Cause:
    """The cause of what a run or a step gave as its reason. Not for outages: see the top of this file."""
    return _CAUSES.get(stage, {}).get(code or "", "needs_owner")
