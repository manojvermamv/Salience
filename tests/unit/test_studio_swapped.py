"""What the finished video tells about parts that came out otherwise than the plan had them."""

from __future__ import annotations

from typing import Any

from salience.studio.approval import Approval, Planned
from salience.studio.production import Take
from salience.studio.swapped import all_answered, as_planned
from support.studio_productions import option, production, take

CENT = 10_000


def told(planned: Planned, **made: Any) -> list[tuple[str, str]]:
    video = production()
    fields = {"tool_name": "Dear maker", "charged_micros": 40 * CENT, "option": option(40 * CENT)} | made
    used: dict[str, Take] = {"shot:arm": take(video, "shot:arm", "a" * 64, **fields)}
    return [(one.status, one.says) for one in as_planned(video, used, Approval(0, {"shot:arm": planned}))]


SHOT = "Shot 1 (A robot arm welds a car door)"


def test_another_tool_is_named_with_the_difference_and_why() -> None:
    planned = Planned("Paid maker", 10 * CENT)
    assert told(planned, instead_of="Paid maker: It cannot be reached.") == [
        (
            "fail",
            f"{SHOT} was made by Dear maker for $0.40 and not by Paid maker for $0.10, so it cost $0.30 more. "
            "Paid maker: It cannot be reached.",
        )
    ]
    assert told(planned, charged_micros=5 * CENT)[0][1].endswith("so it cost $0.05 less.")
    assert told(planned, charged_micros=10 * CENT)[0][1].endswith("so it cost the same.")


def test_the_same_tool_is_only_told_when_it_took_more() -> None:
    good = [("pass", "Every part was made by the tool that the plan had for it.")]
    assert told(Planned("Dear maker", 40 * CENT)) == told(Planned("Dear maker", 50 * CENT)) == good
    more = told(Planned("Dear maker", 30 * CENT))
    assert more == [("fail", f"{SHOT} cost $0.40, which is $0.10 more than was planned.")]


def test_without_a_plan_nothing_is_said_of_one() -> None:
    assert as_planned(production(), {}, None) == as_planned(production(), {}, Approval()) == []


def test_a_source_that_was_put_off_is_named() -> None:
    (one,) = all_answered(["Wikimedia Commons"])
    assert (one.name, one.status) == ("every_source_answered", "fail")
    assert one.says == (
        "Wikimedia Commons asked twice in a row to come back later, so the other sources went first from then on."
    )
    assert all_answered([]) == []
