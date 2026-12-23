"""Which claims a video may say, and when it has to say whose they are."""

from __future__ import annotations

from typing import Any

import pytest

from salience.studio.bench import Held
from salience.studio.claims import StoredClaims
from support.studio_productions import production

pytestmark = pytest.mark.asyncio


class Briefs:
    def __init__(self, *claims: dict[str, Any]) -> None:
        self.claims = claims
        self.asked: list[dict[str, Any]] = []

    async def exact_content_brief(self, **where: Any) -> dict[str, Any]:
        self.asked.append(where)
        if where["brief_id"] != production().brief_id:
            raise KeyError("content brief is outside the requested workspace/program")
        return {"claim_ids": [claim["id"] for claim in self.claims]}

    async def claims_by_ids(self, **where: Any) -> list[dict[str, Any]]:
        self.asked.append(where)
        return list(reversed(self.claims))


def claim(name: str, *, status: str = "verified", text: str = "", **proof: Any) -> dict[str, Any]:
    provenance = {"proof": proof} if proof else {}
    return {"id": name, "text": text or f"Fact {name}.", "verification_status": status, "provenance": provenance}


async def test_checked_claims_come_in_the_briefs_order() -> None:
    briefs = Briefs(claim("a"), claim("b", status="rejected"), claim("c"), claim("d", status="unverified"))
    video = production()
    assert [one.claim_id for one in await StoredClaims(briefs).of(video)] == ["a", "c"]
    # Both questions stay inside the video's own workspace and program.
    where = {"workspace_id": video.workspace_id, "program_id": video.content_program_id}
    assert all(asked.items() >= where.items() for asked in briefs.asked)


@pytest.mark.parametrize(
    ("proof", "said_by"),
    [
        ({"label": "one_source", "said_by": " Weld  News "}, "Weld News"),
        ({"label": "disputed", "said_by": "Weld News"}, "Weld News"),
        ({"label": "confirmed", "said_by": "Weld News"}, ""),
        ({"label": "one_source", "said_by": None}, ""),
        ({}, ""),
    ],
)
async def test_only_a_confirmed_claim_is_told_without_its_source(proof: dict[str, Any], said_by: str) -> None:
    (found,) = await StoredClaims(Briefs(claim("a", **proof))).of(production())
    assert found.said_by == said_by


@pytest.mark.parametrize(
    ("text", "proof", "holds_back", "is_disputed"),
    [
        ("The arm welds 40 doors.", {"label": "confirmed"}, False, False),
        ("Acme plans to close the plant in Leeds.", {"label": "confirmed"}, True, False),
        ("The mayor took bribes from two builders.", {"label": "confirmed"}, True, False),  # told as a plain fact
        ("The arm welds 40 doors.", {"label": "disputed", "said_by": "Weld News"}, True, True),
        ("Acme dumped waste from its plant into the river.", {"label": "confirmed", "blames": True}, True, False),
        ("Acme dumped waste from its plant into the river.", {"label": "confirmed", "blames": None}, False, False),
    ],
)
async def test_what_a_claim_holds_back_comes_with_it(
    text: str, proof: dict[str, Any], holds_back: bool, is_disputed: bool
) -> None:
    (found,) = await StoredClaims(Briefs(claim("a", text=text, **proof))).of(production())
    assert (found.holds_back, found.is_disputed) == (holds_back, is_disputed)


async def test_the_month_of_an_old_claim_comes_with_it_also_when_it_is_confirmed() -> None:
    briefs = Briefs(claim("a", label="confirmed", said_when=" March  2025 "), claim("b", label="confirmed"))
    assert [one.said_when for one in await StoredClaims(briefs).of(production())] == ["March 2025", ""]


async def test_a_claim_that_no_line_can_hold_is_left_out() -> None:
    briefs = Briefs(claim("a", text="long " * 130), claim("b"))
    assert [one.claim_id for one in await StoredClaims(briefs).of(production())] == ["b"]


async def test_a_brief_of_another_program_holds_the_video() -> None:
    with pytest.raises(Held, match="is not in its program any more"):
        await StoredClaims(Briefs()).of(production(brief_id="another"))
