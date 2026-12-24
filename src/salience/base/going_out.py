"""Whose yes may let a post leave this computer: only a person's, in every mode.

What is on another service can be seen, copied and kept there, so nothing goes there on the word of the automated
reviewer or of a rule. The owner's own page on this machine is different: it goes on as the goal's mode says.

Everything that decides about this asks here: the publish gate, and the step that posts, right before anything is
planned. So another source that a person controls has to be added in one place only.
"""

from __future__ import annotations

from salience.base.contracts import Approval, ApproverKind
from salience.base.payloads import PostSubject, Subject, is_about_posts
from salience.intelligence.claims import checked_by_person

ONLY_A_PERSON = "Only a person can allow what goes outside this computer."


def outside(subject: PostSubject) -> list[str]:
    """The names of the places that are not on this computer. One that does not say so counts as one."""
    return [post["name"] for post in subject["posts"] if post.get("outside") is not False]


def who_is_asked(approver: ApproverKind, subject: PostSubject) -> ApproverKind:
    """Who answers the publish gate, whatever the goal's mode says of posts that stay on this computer."""
    return "person" if outside(subject) else approver


def is_enough(approval: Approval, approver: ApproverKind) -> bool:
    """Whether this is a yes that its posts may be sent on, when the goal's mode asks `approver`."""
    subject = approval.subject
    if approval.gate != "publish" or approval.status != "approved" or not is_about_posts(subject):
        return False
    return who_is_asked(approver, subject) == "auto" or checked_by_person(approval.decided_by)


def waits_for_a_person(subject: Subject) -> str | None:
    """Why a person is waited for, when it is because of where the posts go; None when it is not."""
    names = outside(subject) if is_about_posts(subject) else []
    if not names:
        return None
    return f"Waiting for a person to allow posting to {listed(names)}, because that goes outside this computer."


def listed(names: list[str]) -> str:
    *others, last = names
    return f"{', '.join(others)} and {last}" if others else last
