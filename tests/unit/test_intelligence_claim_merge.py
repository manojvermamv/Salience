"""A claim a person rejected stays rejected whatever the pipeline recomputes."""

from __future__ import annotations

import pytest

from salience.workflows.intelligence_sources import merge_claim_status, reconcile_claim_status


class _FakeClaimRepository:
    def __init__(self, status: str, confidence: float) -> None:
        self.status = status
        self.confidence = confidence
        self.writes: list[tuple[str, str, float]] = []

    async def claim_status(self, claim_id: str) -> tuple[str, float]:
        return self.status, self.confidence

    async def update_claim_status(self, claim_id: str, status: str, confidence: float) -> None:
        self.writes.append((claim_id, status, confidence))


@pytest.mark.parametrize(
    "stored,computed",
    [("rejected", "verified"), ("verified", "rejected"), ("rejected", "contradicted"), ("contradicted", "rejected")],
)
def test_rejection_wins_the_merge(stored: str, computed: str) -> None:
    assert merge_claim_status(stored, computed) == "rejected"


def test_existing_merge_rules_are_unchanged() -> None:
    assert merge_claim_status("verified", "contradicted") == "contradicted"
    assert merge_claim_status("unverified", "verified") == "verified"
    assert merge_claim_status("unverified", "unverified") == "unverified"


@pytest.mark.asyncio
async def test_rejected_claim_survives_recomputed_verification() -> None:
    repository = _FakeClaimRepository("rejected", 0.4)

    assert await reconcile_claim_status(repository, "claim-1", "verified", 0.9) == ("rejected", 0.4)

    assert repository.writes == []


@pytest.mark.asyncio
@pytest.mark.parametrize("computed,confidence", [("contradicted", 0.0), ("unverified", 0.5)])
async def test_rejected_claim_is_never_rewritten(computed: str, confidence: float) -> None:
    repository = _FakeClaimRepository("rejected", 0.4)

    assert await reconcile_claim_status(repository, "claim-1", computed, confidence) == ("rejected", 0.4)

    assert repository.writes == []
