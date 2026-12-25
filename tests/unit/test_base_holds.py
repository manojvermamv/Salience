"""Why a step cannot go on, and when it is tried again by itself."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from salience.base.contracts import STAGES, Stage
from salience.base.holds import LONGEST_WAIT, WAITS, Cause, Hold, cause_of, gave_up, is_due, next_try, trying_again
from salience.base.research_words import NO_FINDINGS_REASON
from salience.base.steps.making import VIDEO_INTENT_PRODUCTION_UNAVAILABLE
from salience.workflows.intelligence import STOPPED_RESPONDING, TOOK_TOO_LONG, relevance_refusal
from salience.workflows.publication import _PUBLIC_DENIAL_REASONS

NOW = datetime(2026, 12, 23, 13, 20, tzinfo=UTC)
FEEDS = Hold("passing", "The feeds could not be reached.")


def waits(hold: Hold) -> list[float | None]:
    """The seconds before each try, from the first to the one that is not made any more."""
    times = [next_try(hold, tries, NOW) for tries in range(4)]
    return [None if at is None else (at - NOW).total_seconds() for at in times]


# --- When it is tried again


def test_a_passing_hold_is_tried_after_1_10_and_60_minutes_and_then_no_more() -> None:
    assert WAITS == (60, 600, 3600)
    assert waits(FEEDS) == [60, 600, 3600, None]
    assert next_try(FEEDS, 40, NOW) is None


@pytest.mark.parametrize("cause", ["needs_setup", "needs_owner", "nothing_to_do"])
def test_no_other_hold_is_tried_after_a_time(cause: Cause) -> None:
    assert waits(Hold(cause, "It cannot go on.", wait_seconds=5)) == [None] * 4


@pytest.mark.parametrize(
    ("asked", "expected"),
    [
        (900, [900, 900, 3600]),  # only where it is longer than the wait of that try
        (5, [60, 600, 3600]),
        (6 * 3600, [6 * 3600] * 3),
        (7 * 24 * 3600, [6 * 3600] * 3),  # never longer than 6 hours
        (math.inf, [6 * 3600] * 3),
        (math.nan, [60, 600, 3600]),
        (-60, [60, 600, 3600]),
    ],
)
def test_a_service_that_says_how_long_is_waited_for(asked: float, expected: list[float]) -> None:
    assert waits(Hold("passing", "The service is busy.", wait_seconds=asked)) == [*expected, None]


def test_a_wait_is_real_time_also_when_the_clocks_change() -> None:
    before = datetime(2026, 3, 29, 1, 30, tzinfo=ZoneInfo("Europe/Berlin"))  # half an hour before the gap
    at = next_try(FEEDS, 2, before)
    assert at is not None
    assert at.astimezone(UTC) - before.astimezone(UTC) == timedelta(hours=1)


def test_a_time_without_a_zone_is_refused() -> None:
    with pytest.raises(ValueError, match="time zone"):
        next_try(FEEDS, 0, datetime(2026, 12, 23, 13, 20))


def test_a_try_is_due_at_its_time_and_when_only_a_wrong_clock_can_have_set_it() -> None:
    longest = timedelta(seconds=LONGEST_WAIT)
    assert is_due(NOW, NOW)
    assert not is_due(NOW + timedelta(seconds=1), NOW)
    assert not is_due(NOW + longest, NOW)
    assert is_due(NOW + longest + timedelta(seconds=1), NOW)


# --- What a person reads


def test_the_next_try_is_told_in_the_goals_own_time() -> None:
    at = datetime(2026, 12, 23, 13, 20, tzinfo=UTC)
    assert trying_again(at, 2, "Europe/Berlin") == "Trying again at 14:20 (2 of 3)."
    assert trying_again(at, 3, "Asia/Kolkata") == "Trying again at 18:50 (3 of 3)."


@pytest.mark.parametrize("tries", [0, 4])
def test_a_try_that_there_is_not_is_never_told(tries: int) -> None:
    with pytest.raises(ValueError, match="1 to 3"):
        trying_again(NOW, tries, "UTC")


def test_what_did_not_pass_becomes_a_question_with_what_was_tried() -> None:
    hold = Hold("passing", FEEDS.sentence, answers=("Try once more", "End it"), wait_seconds=30)
    assert gave_up(hold) == Hold(
        "needs_owner",
        "The feeds could not be reached. Tried 3 times in 71 minutes.",
        answers=("Try once more", "End it"),
    )


@pytest.mark.parametrize(
    ("took", "words"),
    [
        (timedelta(minutes=71, seconds=40), "71 minutes"),
        (timedelta(minutes=119), "119 minutes"),
        (timedelta(hours=2), "2 hours"),
        (timedelta(hours=9, minutes=40), "9 hours"),  # the computer slept through the night
        (timedelta(days=3), "72 hours"),
        (timedelta(minutes=-5), "71 minutes"),  # the clock was set back, but the waits were made
    ],
)
def test_the_time_it_really_took_is_told_when_it_is_known(took: timedelta, words: str) -> None:
    assert gave_up(FEEDS, took).sentence == f"The feeds could not be reached. Tried 3 times in {words}."


@pytest.mark.parametrize("cause", ["needs_setup", "needs_owner", "nothing_to_do"])
def test_nothing_is_said_to_have_been_tried_that_was_not(cause: Cause) -> None:
    hold = Hold(cause, "It cannot go on.")
    assert gave_up(hold) is hold


# --- Causes


@pytest.mark.parametrize(
    ("stage", "code", "cause"),
    [
        ("research", "feeds_unreachable", "passing"),
        ("research", "check_unavailable", "passing"),
        ("research", TOOK_TOO_LONG, "passing"),
        ("research", STOPPED_RESPONDING, "passing"),
        ("research", "run_overdue", "passing"),
        ("publish_gate", "place_busy", "passing"),
        ("research", "no_judge", "needs_setup"),
        ("research", "feeds_not_usable", "needs_setup"),
        ("publish_gate", "place_not_ready", "needs_setup"),
        ("research", relevance_refusal("none_about_topic"), "nothing_to_do"),
        ("research", "none_about_topic", "nothing_to_do"),
        ("research", "undecided", "nothing_to_do"),
        ("research", "no_text", "nothing_to_do"),
        ("research", NO_FINDINGS_REASON, "nothing_to_do"),
        ("research", "video_research_no_opportunities", "nothing_to_do"),
        ("research", "video_research_no_supporting_observations", "nothing_to_do"),
        ("research", "no_opportunities", "nothing_to_do"),
        ("research", "feeds_empty", "nothing_to_do"),
        ("evidence_gate", "none_about_topic", "nothing_to_do"),
        ("evidence_gate", "undecided", "nothing_to_do"),
        ("evidence_gate", "no_text", "nothing_to_do"),
        ("evidence_gate", "no_findings", "nothing_to_do"),
        ("evidence_gate", "findings_unreviewed", "nothing_to_do"),
        ("evidence_gate", "no_claims", "nothing_to_do"),
        ("evidence_gate", "claims_turned_down", "nothing_to_do"),
        ("evidence_gate", "claims_contradicted", "nothing_to_do"),
        ("evidence_gate", "claims_turned_down_or_contradicted", "nothing_to_do"),
        ("brief", "no_verified_claims", "nothing_to_do"),
    ],
)
def test_the_cause_of_what_is_known(stage: Stage, code: str, cause: Cause) -> None:
    assert cause_of(stage, code) == cause


@pytest.mark.parametrize(
    ("stage", "code"),
    [
        # It is not said which of four things kept the sources from being checked.
        ("research", relevance_refusal("undecided")),
        ("research", "run_not_found"),
        # The research is over, so asking again at this step finds what it found before.
        ("evidence_gate", "no_judge"),
        ("evidence_gate", "check_unavailable"),
        ("evidence_gate", "topic_only"),
        ("evidence_gate", "research_too_old"),
        ("evidence_gate", "claims_missing"),
        ("evidence_gate", "request_expired"),
        ("create_gate", "request_expired"),
        ("create_gate", "budget_used_up"),
        ("create_gate", "budget_set_aside"),
        ("create_gate", "budget_unavailable"),
        ("publish_gate", "request_expired"),
        ("publish_gate", "post_does_not_fit"),
    ],
)
def test_what_only_the_owner_can_settle(stage: Stage, code: str) -> None:
    assert cause_of(stage, code) == "needs_owner"


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("code", [None, "", "internal_error", "service_unreachable", "never_heard_of", "Passing"])
def test_what_is_not_known_is_for_the_owner(stage: Stage, code: str | None) -> None:
    assert cause_of(stage, code) == "needs_owner"


@pytest.mark.parametrize("stage", ["creative", "publication"])
def test_a_step_that_may_spend_or_post_is_never_tried_again_by_itself(stage: Stage) -> None:
    """Whatever the code, also one that passes elsewhere: each try there is a new run, or a second post."""
    codes = [
        TOOK_TOO_LONG,
        STOPPED_RESPONDING,
        "run_overdue",
        "service_unreachable",
        "check_unavailable",
        "feeds_unreachable",
        "place_busy",
        "no_judge",
        VIDEO_INTENT_PRODUCTION_UNAVAILABLE,
        "budget_exceeded",
        "cost_infrastructure_unavailable",
        "post_unknown",
        "post_refused",
        "publication_authorization_denied",
        *_PUBLIC_DENIAL_REASONS,
        ",".join(sorted(_PUBLIC_DENIAL_REASONS)),
    ]
    assert {cause_of(stage, code) for code in codes} == {"needs_owner"}


def test_a_step_that_is_added_later_is_for_the_owner_too() -> None:
    assert cause_of("poster", "service_unreachable") == "needs_owner"  # type: ignore[arg-type]
