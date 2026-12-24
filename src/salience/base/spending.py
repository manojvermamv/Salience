"""Whose yes may spend money: only a person's.

Everything that decides about paying asks here: the create gate, whether an earlier yes covers a new plan, and the
start of the run that pays. So another source that a person controls has to be added in one place only.
"""

from __future__ import annotations

from collections.abc import Mapping

from salience.base.contracts import Approval, ApproverKind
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


def may_spend(approval: Approval) -> bool:
    """Whether this is a yes that money may be spent on. What the automated reviewer or a rule let through is none."""
    return approval.gate == "create" and approval.status == "approved" and checked_by_person(approval.decided_by)


def waits_for_money(most: int) -> str:
    return f"Waiting for a person to allow the video to be made, because it costs money: at most {dollars(most)}."


def nobody_allowed(most: int) -> str:
    return (
        f"No person has allowed this video to cost up to {dollars(most)}, so nothing was started. "
        "Resume the cycle to be asked."
    )
