"""Whose yes may spend money: only a person's, given now or ahead of time.

Everything that decides about paying asks here: the create gate, whether an earlier yes covers a new plan, and the
start of the run that pays. What the owner allowed ahead of time counts only while that permission still covers it, so
it is given here as it is at this moment (`Ahead`).
"""

from __future__ import annotations

from collections.abc import Mapping

from salience.base.contracts import Approval, ApproverKind
from salience.base.permissions import BY_PERMISSION, Ahead
from salience.base.timetable import dollars
from salience.intelligence.claims import checked_by_person

ONLY_A_PERSON = "Only a person can allow what costs money."


def most_micros(plan: Mapping[str, object]) -> int:
    """The most that a plan, or the request that shows it, can cost. Other requests have no plan, and cost nothing."""
    most = plan.get("most_micros", 0)
    if not isinstance(most, int) or most < 0:
        raise ValueError("a plan says what it can cost")
    return most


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


def waits_for_money(most: int) -> str:
    return f"Waiting for a person to allow the video to be made, because it costs money: at most {dollars(most)}."


def nobody_allowed(most: int) -> str:
    return (
        f"No person has allowed this video to cost up to {dollars(most)}, so nothing was started. "
        "Resume the cycle to be asked."
    )
