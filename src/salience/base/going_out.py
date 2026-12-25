"""Whose yes may let a post leave this computer: only a person's, in every mode, given now or ahead of time.

Words that somebody ordered are asked about wherever they go: nothing has checked whether they are true. Words that were
written here from checked claims are asked about as a video is.

What is on another service can be seen, copied and kept there, so nothing goes there on the word of the automated
reviewer or of a rule. The owner's own page on this machine is different: it goes on as the goal's mode says.

Everything that decides about this asks here: the publish gate, the step that plans the posts, and the ledger in the very
step that begins a send. What the owner allowed ahead of time counts only while that permission still covers the posts,
so it is given here as it is at this moment (`Ahead`).
"""

from __future__ import annotations

from salience.base.contracts import Approval, ApproverKind, GoalSpec
from salience.base.payloads import PostSubject, Subject, is_about_posts, nobody_checked
from salience.base.permissions import BY_PERMISSION, Ahead
from salience.base.policy import approver_for
from salience.intelligence.claims import checked_by_person
from salience.posting.ledger import Row

ONLY_A_PERSON = "Only a person can allow what goes outside this computer."


def outside(subject: PostSubject) -> list[str]:
    """The names of the places that are not on this computer. One that does not say so counts as one."""
    return [post["name"] for post in subject["posts"] if post.get("outside") is not False]


def who_is_asked(approver: ApproverKind, subject: PostSubject) -> ApproverKind:
    """Who answers the publish gate, whatever the goal's mode says of posts that stay on this computer."""
    return "person" if outside(subject) or nobody_checked(subject) else approver


def is_enough(approval: Approval, approver: ApproverKind, ahead: Ahead | None = None) -> bool:
    """Whether this is a yes that its posts may be sent on, when the goal's mode asks `approver`."""
    subject = approval.subject
    if approval.gate != "publish" or approval.status != "approved" or not is_about_posts(subject):
        return False
    if approval.decided_by == BY_PERMISSION:
        # Whatever the goal's mode asks: this yes is no better than what it rests on.
        return ahead is not None and not nobody_checked(subject) and ahead.covers("publish", 0, places_of(subject))
    return who_is_asked(approver, subject) == "auto" or checked_by_person(approval.decided_by)


def places_of(subject: PostSubject) -> list[str]:
    return [post["place_id"] for post in subject["posts"]]


def not_in_this_mode(spec: GoalSpec, subject: PostSubject) -> str | None:
    """Why the goal's mode allows none of this, whoever says yes; None when it does."""
    if spec.mode == "sandbox_publish" and outside(subject):
        return "Sandbox mode posts only to places on this computer."
    return None


def allowed(spec: GoalSpec, approval: Approval | None, ahead: Ahead | None = None) -> PostSubject | None:
    """The posts that a yes allows, as the goal is set now; None when it allows none any more."""
    approver = approver_for(spec.mode, "publish", spec.overrides)
    if approval is None or approver is None or not is_enough(approval, approver, ahead):
        return None
    subject = approval.subject
    if not is_about_posts(subject) or not_in_this_mode(spec, subject) is not None:
        return None
    return subject


def allows(spec: GoalSpec, approval: Approval | None, row: Row, ahead: Ahead | None = None) -> bool:
    """Whether that yes covers this very post: its place, its account and every word and file of it."""
    subject = allowed(spec, approval, ahead)
    mine = (row.place_id, row.account, row.post_sha256)
    return subject is not None and any(
        (post["place_id"], post["account"], post["post_sha256"]) == mine for post in subject["posts"]
    )


def waits_for_a_person(subject: Subject) -> str | None:
    """Why a person is waited for, when it is because of where the posts go; None when it is not."""
    names = outside(subject) if is_about_posts(subject) else []
    if not names:
        return None
    return f"Waiting for a person to allow posting to {listed(names)}, because that goes outside this computer."


def listed(names: list[str]) -> str:
    *others, last = names
    return f"{', '.join(others)} and {last}" if others else last
