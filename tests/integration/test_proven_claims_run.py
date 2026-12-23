"""Proven claims on PostgreSQL and Temporal: what is stored of them, and whole cycles that read articles."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import psycopg
import pytest

from salience.base.postgres import PostgresEvidence
from salience.intelligence.claims import claim_fingerprint
from salience.intelligence.contracts import (
    ClaimInput,
    ContentBriefInput,
    FetchInput,
    OpportunityInput,
    PackageInput,
    SourceInput,
)
from salience.intelligence.repository import IntelligenceRepository
from salience.workflows.persistence import CanonicalJobStore

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
PLANT = "Acme opened a chip plant in Ghent on Monday."


class Program:
    """A program of its own, with what a research run stores in it."""

    def __init__(self, workspace_id: str, program_id: str) -> None:
        self.ids = {"workspace_id": workspace_id, "program_id": program_id}
        self.repository = IntelligenceRepository(DATABASE_URL)
        self.evidence = PostgresEvidence(DATABASE_URL)

    @classmethod
    async def new(cls) -> Program:
        store = CanonicalJobStore(DATABASE_URL)
        workspace = await store.create_workspace(slug=f"proven-{uuid4().hex}", display_name="Proven claims")
        program = await store.create_content_program(
            workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="Edge AI"
        )
        return cls(workspace.workspace_id, program.content_program_id)

    async def article(self, name: str) -> str:
        """An evidence record; returns its id."""
        source_id = await self.repository.record_source(
            **self.ids, source=SourceInput("rss", "1", "rss_atom", "untrusted_external", {}), trace_id="t"
        )
        fetch = FetchInput(source_id, name, "2026-12-23", "fp", f"https://{name}.example/", "a" * 64)
        return await self.repository.record_evidence(
            **self.ids,
            source_id=source_id,
            fetch_id=await self.repository.record_fetch(**self.ids, fetch=fetch, trace_id="t"),
            source_uri=f"https://{name}.example/",
            content={"text": PLANT},
            content_hash="a" * 64,
            idempotency_key=name,
            trace_id="t",
            published_at=datetime(2026, 12, 21, 9, tzinfo=UTC),
        )

    async def claim(self, label: str, *links: tuple[str, str], text: str = PLANT) -> str:
        """A run's claim with its proof and what it links; returns its id."""
        proof = {
            "label": label, "quote": text, "said_by": "The Verge", "published_at": "2026-12-21T09:00:00+00:00",
            "address": "https://verge.example/", "sources": [], "judge_id": "j",
        }
        relations = [{"evidence_id": evidence_id, "relation": relation} for evidence_id, relation in links]
        provenance = {"proof": proof, "evidence_relations": relations}
        claim_id = await self.repository.record_claim(
            **self.ids, claim=ClaimInput(claim_fingerprint(text), text, provenance=provenance), trace_id="t"
        )
        for evidence_id, relation in links:
            await self.repository.link_claim_evidence(
                claim_id=claim_id, evidence_id=evidence_id, relation=relation, trace_id="t"
            )
        await self.repository.record_proof(claim_id, provenance)
        return claim_id

    async def read(self, *claim_ids: str) -> list[Any]:
        return list(await self.evidence.claims_for(self.ids["workspace_id"], self.ids["program_id"], claim_ids))


def _one(statement: str, *values: Any) -> Any:
    with psycopg.connect(DATABASE_URL) as connection:
        row = connection.execute(statement, values).fetchone()
    assert row is not None
    return row[0]


@pytest.mark.asyncio
async def test_an_article_keeps_when_it_was_published() -> None:
    program = await Program.new()
    evidence_id = await program.article("verge")
    assert _one("SELECT published_at FROM research_evidence WHERE id = %s", evidence_id) == datetime(
        2026, 12, 21, 9, tzinfo=UTC
    )


@pytest.mark.asyncio
async def test_a_claim_met_again_shows_what_the_latest_research_found() -> None:
    program = await Program.new()
    first, second, third = [await program.article(name) for name in ("verge", "verge-again", "wired")]
    claim_id = await program.claim("one_source", (first, "supporting"))
    workspace_id, program_id = program.ids["workspace_id"], program.ids["program_id"]
    await program.evidence.verify_claims(workspace_id, program_id, [claim_id], "owner")
    # The next cycle reads the same article again, and one that says the same.
    assert await program.claim("confirmed", (second, "supporting"), (third, "supporting")) == claim_id

    (claim,) = await program.read(claim_id)
    assert claim == {
        "claim_id": claim_id,
        "text": PLANT,
        "verification_status": "verified",
        "reviewed_by": "owner",
        # Two sources say it now. The first article is not a third one.
        "supporting": 2,
        "contradicting": 0,
        "label": "confirmed",
        "quote": PLANT,
        "said_by": "The Verge",
        "published": "2026-12-21T09:00:00+00:00",
        "address": "https://verge.example/",
        "compared": True,
    }


@pytest.mark.asyncio
async def test_what_a_person_turned_down_is_known_by_its_words() -> None:
    program, other = await Program.new(), await Program.new()
    kept = await program.claim("one_source", (await program.article("verge"), "supporting"))
    # An excerpt from before claims had a proof.
    old = await program.repository.record_claim(**program.ids, claim=ClaimInput("old", "An excerpt."), trace_id="t")
    elsewhere = await other.repository.record_claim(**other.ids, claim=ClaimInput("x", "Elsewhere."), trace_id="t")
    assert await program.repository.turned_down_texts(program.ids["program_id"]) == []
    await program.evidence.reject_claims(program.ids["workspace_id"], program.ids["program_id"], [old])
    await other.evidence.reject_claims(other.ids["workspace_id"], other.ids["program_id"], [elsewhere])

    assert await program.repository.turned_down_texts(program.ids["program_id"]) == ["An excerpt."]
    assert [claim["verification_status"] for claim in await program.read(kept, old)] == ["unverified", "rejected"]


@pytest.mark.asyncio
async def test_the_video_maker_gets_who_says_each_claim() -> None:
    program = await Program.new()
    article = await program.article("verge")
    said = await program.claim("one_source", (article, "supporting"))
    confirmed = await program.claim("confirmed", (article, "supporting"), text="Birch sold cameras to farms.")
    old = await program.repository.record_claim(**program.ids, claim=ClaimInput("old", "An excerpt."), trace_id="t")
    await program.repository.link_claim_evidence(
        claim_id=old, evidence_id=article, relation="supporting", trace_id="t"
    )
    ids = [said, confirmed, old]
    await program.evidence.verify_claims(program.ids["workspace_id"], program.ids["program_id"], ids, "owner")
    opportunity_id = await program.repository.record_opportunity(
        **program.ids, opportunity=OpportunityInput("o", "Chips", 1, [], "e"), trace_id="t"
    )
    package_id = await program.repository.record_package(
        **program.ids, opportunity_id=opportunity_id, package=PackageInput("d", {}), trace_id="t"
    )
    brief_id = await program.repository.record_content_brief(
        **program.ids, brief=ContentBriefInput("k", 1, opportunity_id, package_id, ids, {}), trace_id="t"
    )

    brief = await program.repository.exact_content_brief(brief_id=brief_id, **program.ids)
    sources = {claim.pop("id"): claim for claim in brief["supported_claims"]}
    assert sources[said] == {
        "text": PLANT,
        "evidence_ids": [article],
        "said_by": "The Verge",
        "label": "one_source",
        "address": "https://verge.example/",
    }
    assert (sources[confirmed]["said_by"], sources[confirmed]["label"]) == ("", "confirmed")
    assert sources[old] == {"text": "An excerpt.", "evidence_ids": [article]}
