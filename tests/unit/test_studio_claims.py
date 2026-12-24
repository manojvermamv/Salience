"""Which claims a video may say, and when it has to say whose they are."""

from __future__ import annotations

from typing import Any

import pytest

from salience.studio.bench import Held
from salience.studio.claims import StoredClaims
from support.studio_productions import intent, production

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


@pytest.mark.parametrize(
    ("language", "by", "when"),
    [("en", "a press release on acme.example", "March 2025"), ("de", "", "März 2025")],
)
async def test_who_said_it_and_when_is_worked_out_anew_in_the_videos_language(
    language: str, by: str, when: str
) -> None:
    """What was noted when the claim was found can be another goal's language, or out of date by now."""
    source = {"publisher": "acme.example"}
    proof = {"said_by": "ein alter Name", "said_when": "marzo de 2020", "published_at": "2025-03-04T09:00:00+00:00"}
    briefs = Briefs(
        claim("a", label="one_source", is_release=True, sources=[source], **proof),
        claim("b", label="confirmed", quote="The plant is open.", **proof),
        claim("c", label="one_source", said_by="CIO", said_when="March 2025"),
    )
    release, confirmed, undated = await StoredClaims(briefs).of(production(intent=intent(language=language)))
    assert release.said_when == when and (release.said_by == by or language != "en")
    assert "acme.example" in release.said_by and (confirmed.said_by, confirmed.said_when) == ("", when)
    assert (undated.said_by, undated.said_when) == ("CIO", "")  # nobody knows its date


async def test_a_claim_that_no_line_can_hold_is_left_out() -> None:
    briefs = Briefs(claim("a", text="long " * 130), claim("b"))
    assert [one.claim_id for one in await StoredClaims(briefs).of(production())] == ["b"]


async def test_a_brief_of_another_program_holds_the_video() -> None:
    with pytest.raises(Held, match="is not in its program any more"):
        await StoredClaims(Briefs()).of(production(brief_id="another"))


@pytest.mark.parametrize(
    "proof",
    [
        {"label": "not_checked", "said_by": "Weld News", "published_at": "2025-03-04T09:00:00+00:00"},
        {
            "label": "one_source",
            "said_by": "Weld News",
            "published_at": "2025-03-04T09:00:00+00:00",
            "partly_compared": True,
        },
        {"label": "one_source", "said_by": "Weld News", "published_at": None},
    ],
)
async def test_a_claim_that_was_not_fully_checked_is_told_only_when_a_person_kept_it(proof: dict[str, Any]) -> None:
    """A later cycle can mark a claim so after the brief was written."""
    for keeper, told in ((None, 0), ("automated-approver", 0), ("owner", 1), ("reviewer:7", 1)):
        one = claim("a", **proof)
        one["provenance"]["reviewed_by"] = keeper
        assert len(await StoredClaims(Briefs(one)).of(production())) == told


async def test_a_claim_that_nobody_compared_is_known_as_such() -> None:
    alone, checked = claim("a", label="not_checked", said_by="Weld News"), claim("b", label="confirmed")
    alone["provenance"]["reviewed_by"] = "owner"
    found = await StoredClaims(Briefs(alone, checked)).of(production())
    assert [one.is_compared for one in found] == [False, True]
