from datetime import UTC, datetime
import os
from uuid import uuid4

import psycopg
import pytest

from salience.intelligence.contracts import (
    ClaimInput,
    ContentBriefInput,
    FetchInput,
    OpportunityInput,
    PackageEvaluationInput,
    PackageInput,
    SignalInput,
    SourceInput,
)
from salience.intelligence.repository import IntelligenceRepository
from salience.workflows.intelligence_sources import reconcile_claim_status
from salience.workflows.persistence import CanonicalJobStore


@pytest.mark.asyncio
async def test_intelligence_repository_is_idempotent_and_preserves_brief_lineage() -> None:
    store = CanonicalJobStore(os.environ["TEST_DATABASE_URL"])
    workspace = await store.create_workspace(
        slug=f"intelligence-{uuid4().hex}", display_name="Intelligence repository"
    )
    program = await store.create_content_program(
        workspace_id=workspace.workspace_id,
        slug="loop",
        name="Loop",
        niche="Urban gardening",
    )
    repository = IntelligenceRepository(os.environ["TEST_DATABASE_URL"])
    source_id = await repository.record_source(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        source=SourceInput(
            source_key="rss-gardens",
            version="v1",
            connector="rss_atom",
            trust_level="untrusted_external",
            configuration={"url": "https://feeds.example/gardens.xml"},
        ),
        trace_id="trace-source",
    )
    fetch_input = FetchInput(
        source_id=source_id,
        resource_identity="guid-42",
        window_key="2026-09-12",
        request_fingerprint="fetch-fingerprint",
        canonical_url="https://feeds.example/gardens/42",
        raw_hash="a" * 64,
    )
    first_fetch_id = await repository.record_fetch(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        fetch=fetch_input,
        trace_id="trace-fetch",
    )
    second_fetch_id = await repository.record_fetch(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        fetch=fetch_input,
        trace_id="trace-fetch",
    )
    fetched_at = datetime(2026, 9, 12, 3, tzinfo=UTC)
    evidence_id = await repository.record_evidence(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        source_id=source_id,
        fetch_id=first_fetch_id,
        source_uri="https://feeds.example/gardens/42",
        content={"title": "Garden trends"},
        content_hash="a" * 64,
        idempotency_key="evidence-42",
        trace_id="trace-evidence",
        source_identity=fetch_input.resource_identity,
        fetched_at=fetched_at,
    )
    with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as connection:
        assert connection.execute(
            "SELECT source_identity, fetched_at FROM research_evidence WHERE id = %s",
            (evidence_id,),
        ).fetchone() == (fetch_input.resource_identity, fetched_at)
    signal_id = await repository.record_signal(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        signal=SignalInput(
            fingerprint="garden-trends",
            topic="Garden trends",
            features={"freshness": 0.8, "confidence": 0.7},
            availability={"present": ["freshness", "confidence"], "missing": []},
        ),
        trace_id="trace-signal",
    )
    await repository.link_signal_support(
        signal_id=signal_id,
        evidence_id=evidence_id,
        fetch_id=first_fetch_id,
        source_id=source_id,
        trace_id="trace-support",
    )
    opportunity_id = await repository.record_opportunity(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        opportunity=OpportunityInput(
            fingerprint="garden-trends-opportunity",
            topic="Garden trends",
            score=72.5,
            signal_ids=[signal_id],
            explanation="Fresh, source-grounded garden interest",
        ),
        trace_id="trace-opportunity",
    )
    package_id = await repository.record_package(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        opportunity_id=opportunity_id,
        package=PackageInput(
            diversity_fingerprint="practical-garden-checklist",
            content={"audience": "urban gardeners", "hook": "A quick seasonal check"},
        ),
        trace_id="trace-package",
    )
    await repository.record_evaluation(
        package_id=package_id,
        evaluation=PackageEvaluationInput(
            evaluation_key="deterministic-v1", score=81, reason="evidence available"
        ),
        trace_id="trace-evaluation",
    )
    claim_id = await repository.record_claim(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        claim=ClaimInput(
            fingerprint="garden-claim", text="Gardeners seek seasonal checklists"
        ),
        trace_id="trace-claim",
    )
    await repository.link_claim_evidence(
        claim_id=claim_id,
        evidence_id=evidence_id,
        relation="supporting",
        trace_id="trace-claim-link",
    )
    brief_id = await repository.record_content_brief(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        brief=ContentBriefInput(
            brief_key="garden-trends-v1",
            version=1,
            opportunity_id=opportunity_id,
            package_id=package_id,
            claim_ids=[claim_id],
            content={"topic": "Garden trends", "recommended_next_action": "phase_7_review"},
        ),
        trace_id="trace-brief",
    )

    assert first_fetch_id == second_fetch_id
    assert await repository.lineage_for_brief(brief_id) == {
        "source_ids": [source_id],
        "fetch_ids": [first_fetch_id],
        "signal_ids": [signal_id],
        "opportunity_id": opportunity_id,
        "package_id": package_id,
        "claim_ids": [claim_id],
    }


@pytest.mark.asyncio
async def test_claim_status_reports_stored_verification_after_reproposal() -> None:
    store = CanonicalJobStore(os.environ["TEST_DATABASE_URL"])
    workspace = await store.create_workspace(
        slug=f"claim-status-{uuid4().hex}", display_name="Claim status"
    )
    program = await store.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="Gardening"
    )
    repository = IntelligenceRepository(os.environ["TEST_DATABASE_URL"])
    claim = ClaimInput(fingerprint="status-claim", text="A claim", confidence=0.8)
    claim_id = await repository.record_claim(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        claim=claim,
        trace_id="trace-status-1",
    )
    with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as connection:
        connection.execute(
            "UPDATE claims SET verification_status = 'verified' WHERE id = %s", (claim_id,)
        )
    again = await repository.record_claim(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        claim=claim,
        trace_id="trace-status-2",
    )
    assert again == claim_id
    assert await repository.claim_status(claim_id) == ("verified", 0.8)


async def _claim_in_new_program(label: str, status: str = "unverified", confidence: float = 0.5):
    store = CanonicalJobStore(os.environ["TEST_DATABASE_URL"])
    workspace = await store.create_workspace(slug=f"{label}-{uuid4().hex}", display_name=label)
    program = await store.create_content_program(
        workspace_id=workspace.workspace_id, slug="loop", name="Loop", niche="Gardening"
    )
    repository = IntelligenceRepository(os.environ["TEST_DATABASE_URL"])
    claim_id = await repository.record_claim(
        workspace_id=workspace.workspace_id,
        program_id=program.content_program_id,
        claim=ClaimInput(fingerprint="merge-claim", text="A claim", verification_status=status, confidence=confidence),
        trace_id="trace-merge",
    )
    return repository, claim_id


@pytest.mark.asyncio
async def test_recomputed_contradiction_wins_over_stored_verified() -> None:
    repository, claim_id = await _claim_in_new_program("merge-contradicted", "verified", 0.8)
    assert await reconcile_claim_status(repository, claim_id, "contradicted", 0.0) == ("contradicted", 0.0)
    assert await repository.claim_status(claim_id) == ("contradicted", 0.0)


@pytest.mark.asyncio
async def test_computed_verified_promotes_stored_unverified() -> None:
    repository, claim_id = await _claim_in_new_program("merge-verified")
    assert await reconcile_claim_status(repository, claim_id, "verified", 0.8) == ("verified", 0.8)
    assert await repository.claim_status(claim_id) == ("verified", 0.8)


@pytest.mark.asyncio
async def test_stored_verified_survives_an_unverified_recomputation() -> None:
    repository, claim_id = await _claim_in_new_program("merge-kept", "verified", 0.8)
    assert await reconcile_claim_status(repository, claim_id, "unverified", 0.5) == ("verified", 0.8)
    assert await repository.claim_status(claim_id) == ("verified", 0.8)


@pytest.mark.asyncio
async def test_claim_status_of_a_missing_claim_is_a_key_error() -> None:
    repository = IntelligenceRepository(os.environ["TEST_DATABASE_URL"])
    missing = str(uuid4())
    with pytest.raises(KeyError) as raised:
        await repository.claim_status(missing)
    assert raised.value.args == (missing,)


@pytest.mark.asyncio
@pytest.mark.parametrize("computed,confidence", [("verified", 0.8), ("unverified", 0.5)])
async def test_stored_contradiction_sticks(computed, confidence) -> None:
    repository, claim_id = await _claim_in_new_program("merge-sticks", "contradicted", 0.0)
    assert await reconcile_claim_status(repository, claim_id, computed, confidence) == ("contradicted", 0.0)
    assert await repository.claim_status(claim_id) == ("contradicted", 0.0)


@pytest.mark.asyncio
async def test_update_to_verified_never_overwrites_a_contradiction() -> None:
    repository, claim_id = await _claim_in_new_program("merge-guard", "contradicted", 0.0)
    await repository.update_claim_status(claim_id, "verified", 0.8)
    assert await repository.claim_status(claim_id) == ("contradicted", 0.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("status,confidence", [("verified", 0.8), ("contradicted", 0.0), ("unverified", 0.5)])
async def test_update_never_overwrites_a_rejection(status, confidence) -> None:
    repository, claim_id = await _claim_in_new_program("reject-guard", "rejected", 0.4)
    await repository.update_claim_status(claim_id, status, confidence)
    assert await repository.claim_status(claim_id) == ("rejected", 0.4)


@pytest.mark.asyncio
async def test_rejected_claim_survives_recomputed_verification_in_postgres() -> None:
    repository, claim_id = await _claim_in_new_program("reject-sticks", "rejected", 0.4)
    assert await reconcile_claim_status(repository, claim_id, "verified", 0.9) == ("rejected", 0.4)
    assert await repository.claim_status(claim_id) == ("rejected", 0.4)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["rejected", "verified", "contradicted", "unverified"])
async def test_only_a_rejected_claim_was_turned_down(status: str) -> None:
    repository, claim_id = await _claim_in_new_program("turned-down", status)
    with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as connection:
        program_id, = connection.execute(
            "SELECT content_program_id::text FROM claims WHERE id = %s", (claim_id,)
        ).fetchone()

    turned_down = repository.claim_turned_down
    assert await turned_down(program_id=program_id, fingerprint="merge-claim") is (status == "rejected")
    assert await turned_down(program_id=program_id, fingerprint="another-claim") is False
    # Another program's claims are not this one's.
    assert await turned_down(program_id=str(uuid4()), fingerprint="merge-claim") is False
