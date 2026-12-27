"""What the research activities make of what they found: findings and articles as sources, the standing of a claim, and
what was read, as it is kept for a person to look at."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from salience.intelligence.repository import IntelligenceRepository
from salience.intelligence.video_intent import VideoIntent
from salience.research.contracts import FetchedSource
from salience.research.proving import FoundSource, Proven
from salience.workflows.persistence import CanonicalRun


def merge_claim_status(stored: str, computed: str) -> str:
    """A person's rejection is final; then a contradiction from either side wins; otherwise a
    verification from either side holds."""
    if "rejected" in (stored, computed):
        return "rejected"
    if "contradicted" in (stored, computed):
        return "contradicted"
    if "verified" in (stored, computed):
        return "verified"
    return "unverified"


async def reconcile_claim_status(
    repository: IntelligenceRepository, claim_id: str, computed: str, computed_confidence: float
) -> tuple[str, float]:
    """Merge a freshly computed claim status into the stored row (see merge_claim_status)."""
    stored, confidence = await repository.claim_status(claim_id)
    merged = merge_claim_status(stored, computed)
    if merged == "rejected":
        # Only a person's decision stores a rejection. Recomputation never writes over one.
        return "rejected", confidence
    if merged == "contradicted":
        if (stored, confidence) != ("contradicted", 0.0):
            await repository.update_claim_status(claim_id, "contradicted", 0.0)
        return "contradicted", 0.0
    if merged == "verified" and computed == "verified" and stored == "unverified":
        await repository.update_claim_status(claim_id, "verified", computed_confidence)
        return "verified", computed_confidence
    return merged, confidence


def _enough_claims(seconds: int | None) -> int:
    """A video tells about one claim in 10 seconds, and some of them will not do. Without a length the most there can be."""
    return 12 if seconds is None else min(12, 3 + -(-seconds // 10))


def _video_intent(payload: dict[str, Any]) -> VideoIntent | None:
    intent = payload.get("video_intent")
    return VideoIntent.model_validate(intent) if intent is not None else None


def _own_topic(payload: dict[str, Any]) -> str:
    """What the brief is about. The opportunity is named after a source's headline, which nobody checked, so a run on
    judged sources takes the goal's own topic. The offline source has no headlines."""
    return str(payload["niche"] if payload.get("research_relevance") else payload["selected_opportunity"]["topic"])


def _found_source(observation: dict[str, Any]) -> FoundSource:
    """A source about the topic as the feed gave it, to read its article."""
    summary, published_at = observation["content"].get("summary"), observation.get("published_at")
    return FoundSource(
        address=observation["canonical_url"],
        title=observation.get("title") or "",
        feed_text=summary if isinstance(summary, str) else "",
        published_at=datetime.fromisoformat(published_at) if published_at else None,
    )


def _reading(proven: Proven, *, from_pages: bool) -> dict[str, Any]:
    """What was read of the articles about the topic, and what was not and why, for a person to look at."""
    states = Counter(article.state for article in proven.articles)
    return {
        "has_judge": True,
        "from_pages": from_pages,
        **{state: states[state] for state in ("read", "headline_only", "not_read")},
        "reasons": dict(Counter(article.reason for article in proven.articles if article.reason)),
        "articles": [
            {
                "title": article.title,
                "publisher": article.publisher,
                "address": article.address,
                "state": article.state,
                "reason": article.reason,
            }
            for article in proven.articles
        ],
        "copies": proven.copies,
        "not_considered": proven.not_considered,
        "not_judged": proven.not_judged,
        "already_turned_down": proven.already_turned_down,
        "not_compared": proven.not_compared,
        "partly_compared": sum(claim.partly_compared for claim in proven.claims),
    }


def _source_from_finding(finding: dict[str, Any], niche: str) -> FetchedSource:
    content = dict(finding["content"])
    source_uri = str(finding["source_uri"])
    provenance = dict(finding.get("provenance", {}))
    published_at = provenance.pop("published_at", None)
    raw_payload = json.dumps(content, sort_keys=True).encode()
    features = {
        name: value for name, value in dict(content.get("features", {})).items()
        if isinstance(value, int | float) and not isinstance(value, bool)
    }
    if provenance.get("source_kind") == "fixture":
        features = {
            "freshness": 0.8, "velocity": 0.4, "niche_relevance": 0.8,
            "audience_relevance": 0.7, "saturation": 0.2, "novelty": 0.4,
            "confidence": 0.6, "risk": 0.1, **features,
        }
    return FetchedSource(
        source_id=str(provenance.get("source_id", "fixture_research")),
        source_version=str(provenance.get("source_version", "1.0.0")),
        source_type=str(provenance.get("connector", "fixture")),
        resource_identity=str(finding.get("source_identity") or source_uri),
        canonical_url=source_uri,
        raw_identity=str(finding.get("source_identity") or source_uri),
        raw_hash=hashlib.sha256(raw_payload).hexdigest(),
        fetched_at=datetime.fromisoformat(finding["fetched_at"]) if finding.get("fetched_at") else datetime.now(UTC),
        published_at=datetime.fromisoformat(published_at) if published_at else None,
        title=str(content.get("title") or f"{niche} audience research"),
        content=content,
        raw_payload=raw_payload,
        features=features,
        rate_limit={},
        trust_level="untrusted_external",
        provenance={
            "source_uri": source_uri,
            "agent_result": "ResearchResult@v1",
            **provenance,
        },
    )


def _source_from_observation(observation: dict[str, Any]) -> FetchedSource:
    raw_payload = json.dumps(observation["content"], sort_keys=True).encode()
    return FetchedSource(
        source_id=observation["source_id"],
        source_version="1.0.0",
        source_type="canonical",
        resource_identity=observation["resource_identity"],
        canonical_url=observation["canonical_url"],
        raw_identity=observation["resource_identity"],
        raw_hash=observation["raw_hash"],
        fetched_at=datetime.now(UTC),
        published_at=None,
        title=observation.get("title"),
        content=observation["content"],
        raw_payload=raw_payload,
        features=observation["features"],
        rate_limit={},
        trust_level="untrusted_external",
        provenance={},
    )


def _stage_run_id(run: CanonicalRun, stage: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"salience:intelligence:{run.job_id}:{stage}"))


def _hash(value: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
