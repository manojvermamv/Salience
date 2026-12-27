"""What came out otherwise than the plan had it: another tool, a higher cost, or a source that turned us away."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from salience.shared.wording import dollars
from salience.studio.approval import Approval, Planned
from salience.studio.contracts import Check
from salience.studio.jobs import cut_to_a_sentence, part_name
from salience.studio.production import Production, Take


def as_planned(video: Production, used: Mapping[str, Take], approval: Approval | None) -> list[Check]:
    """One finding that all is as it was planned, or one for each part that another tool made or that cost more. None
    without a plan that somebody said yes to.

    A free tool in place of another free one is told and is no fault: a free tool that finds nothing hands on to the
    next, which is what their order is for. Nobody said yes to a price there."""
    if approval is None or not approval.parts:
        return []
    differing = [
        told
        for part, take in used.items()
        if (planned := approval.parts.get(part)) is not None
        and (told := _otherwise(part_name(video, part), take, planned)) is not None
    ]
    if not differing:
        return [_finding("made_as_planned", True, "Every part was made by the tool that the plan had for it.")]
    return [_finding("made_as_planned", is_fine, says) for is_fine, says in differing]


def _otherwise(name: str, take: Take, planned: Planned) -> tuple[bool, str] | None:
    """Whether it is fine all the same, and what to say of it. None when the part is as planned."""
    if take.take_id == planned.kept_take_id:
        return None
    cost = take.charged_micros or 0
    more = cost - planned.price_micros
    if take.tool_name == planned.tool:
        if more <= 0:
            return None
        return False, f"{name} cost {dollars(cost)}, which is {dollars(more)} more than was planned."
    if cost == 0 and planned.price_micros == 0:
        says = f"{name} was made by {take.tool_name} and not by {planned.tool}. Both cost nothing."
        return True, f"{says} {take.instead_of or ''}".strip()
    difference = f"{dollars(abs(more))} {'more' if more > 0 else 'less'}" if more else "the same"
    says = (
        f"{name} was made by {take.tool_name} for {dollars(cost)} and not by {planned.tool} for "
        f"{dollars(planned.price_micros)}, so it cost {difference}."
    )
    return False, f"{says} {take.instead_of or ''}".strip()


def all_answered(names: Iterable[str]) -> list[Check]:
    """A finding for each source that was put behind the others, by its name."""
    return [
        _finding(
            "every_source_answered",
            False,
            f"{name} asked twice in a row to come back later, so the other sources went first from then on.",
        )
        for name in names
    ]


def _finding(name: str, good: bool, says: str) -> Check:
    return Check(name=name, status="pass" if good else "fail", says=cut_to_a_sentence(says), by="studio")
