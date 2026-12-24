"""Whose yes may spend money: only a person's, given now or ahead of time.

Everything that decides about paying asks here: the create gate, whether an earlier yes covers a new plan, and the
start of the run that pays. What the owner allowed ahead of time counts only while that permission still covers it, so
it is given here as it is at this moment (`Ahead`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from salience.base.contracts import Approval, ApproverKind
from salience.base.permissions import BY_PERMISSION, Ahead
from salience.base.timetable import dollars
from salience.intelligence.claims import checked_by_person

ONLY_A_PERSON = "Only a person can allow what costs money."


def most_micros(plan: Mapping[str, object]) -> int:
    """The most that a plan, or the request that shows it, can cost.

    The older creative step has no plan. When it is no dry run it can cost all that its cycle may spend, since nothing
    else is known before it is done. Every other request costs nothing.
    """
    is_real = plan.get("dry_run") is False
    ceiling = plan.get("cycle_limit_micros", plan.get("max_cycle_spend_micros", 0)) if is_real else 0
    most = plan.get("most_micros", ceiling)
    if not isinstance(most, int) or most < 0:
        raise ValueError("a plan says what it can cost")
    return most


def can_cost(request: Mapping[str, Any]) -> bool:
    """Whether a yes to this can come to cost something: now, or later by a paid tool that may step in."""
    parts = [*request.get("lines", ()), *request.get("shots", ()), request.get("music") or {}]
    steps_in = any(one["price_micros"] for part in parts for one in part.get("may_step_in", ()))
    return steps_in or most_micros(request) > 0


def who_is_asked(approver: ApproverKind, most: int) -> ApproverKind:
    """Who answers the create gate, whatever the goal's mode says of plans that cost nothing."""
    return "person" if most > 0 else approver


def for_the_cycle(request: Mapping[str, object]) -> int:
    """The most that a cycle has cost when all of this plan was made, with what its video cost before."""
    spent = request.get("spent_micros", 0)
    if not isinstance(spent, int) or spent < 0:
        raise ValueError("a plan says what was spent before it")
    return spent + most_micros(request)


def may_spend(approval: Approval, ahead: Ahead | None = None) -> bool:
    """Whether this is a yes that money may be spent on. What the automated reviewer or a rule let through is none."""
    if approval.gate != "create" or approval.status != "approved":
        return False
    if checked_by_person(approval.decided_by):
        return True
    if approval.decided_by != BY_PERMISSION or ahead is None:
        return False
    return ahead.covers("create", for_the_cycle(approval.subject))


def yes_that_counts(requests: Sequence[Approval], terms: int, ahead: Ahead | None = None) -> Approval | None:
    """The yes that a cycle may pay on now, of all its requests, oldest first; None when it has to ask.

    Only the newest request at the create gate can be one. So a yes ends with any request after it, however that ended:
    turned down, expired, withdrawn or still open. A person's yes also ends when the goal's `terms` are others than when
    it was given: its mode, another setting, or what is allowed ahead of time was changed, even if it was changed back, or it was stopped.
    What was allowed ahead of time is looked at as it is now instead.
    """
    newest = next((one for one in reversed(requests) if one.gate == "create"), None)
    if newest is None or not may_spend(newest, ahead):
        return None
    if newest.decided_by != BY_PERMISSION and newest.terms != terms:
        return None
    return newest


def waits_for_money(most: int) -> str:
    return f"Waiting for a person to allow the video to be made, because it costs money: at most {dollars(most)}."


def nobody_allowed(most: int) -> str:
    return (
        f"No person has allowed this video to cost up to {dollars(most)}, so nothing was started. "
        "Resume the cycle to be asked."
    )
