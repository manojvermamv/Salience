"""What came out otherwise than the plan had it: another tool, a higher cost, or a source that turned us away."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from salience.studio.approval import Approval, Planned
from salience.studio.contracts import Check
from salience.studio.jobs import cut_to_a_sentence, part_name
from salience.studio.production import Production, Take
from salience.studio.router import _dollars


def as_planned(video: Production, used: Mapping[str, Take], approval: Approval | None) -> list[Check]:
    """One finding that all is as it was planned, or one for each part that another tool made or that cost more. None
    without a plan that somebody said yes to."""
    if approval is None or not approval.parts:
        return []
    differing = [
        says
        for part, take in used.items()
        if (planned := approval.parts.get(part)) is not None
        and (says := _otherwise(part_name(video, part), take, planned)) is not None
    ]
    if not differing:
        return [_finding("made_as_planned", True, "Every part was made by the tool that the plan had for it.")]
    return [_finding("made_as_planned", False, says) for says in differing]


def _otherwise(name: str, take: Take, planned: Planned) -> str | None:
    if take.take_id == planned.kept_take_id:
        return None
    cost = take.charged_micros or 0
    more = cost - planned.price_micros
    if take.tool_name == planned.tool:
        if more <= 0:
            return None
        return f"{name} cost {_dollars(cost)}, which is {_dollars(more)} more than was planned."
    difference = f"{_dollars(abs(more))} {'more' if more > 0 else 'less'}" if more else "the same"
    says = (
        f"{name} was made by {take.tool_name} for {_dollars(cost)} and not by {planned.tool} for "
        f"{_dollars(planned.price_micros)}, so it cost {difference}."
    )
    return f"{says} {take.instead_of or ''}".strip()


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
