"""Claim/evidence linkage that never promotes unverified external text to fact."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any

from salience.intelligence.contracts import ClaimInput


@dataclass(frozen=True)
class ClaimEvidence:
    evidence_id: str
    relation: str
    verification_status: str
    source_trust: str

    def __post_init__(self) -> None:
        if self.relation not in {"supporting", "contradicting"}:
            raise ValueError("claim evidence relation must be supporting or contradicting")


@dataclass(frozen=True)
class ClaimVerification:
    claim: ClaimInput
    links: tuple[tuple[str, str], ...]


class ClaimVerifier:
    def link(self, claim: ClaimInput, evidence: list[ClaimEvidence]) -> ClaimVerification:
        has_contradiction = any(item.relation == "contradicting" for item in evidence)
        has_verified_support = any(
            item.relation == "supporting" and item.verification_status == "verified"
            for item in evidence
        )
        if has_contradiction:
            status = "contradicted"
            confidence = 0.0
        elif has_verified_support:
            status = "verified"
            confidence = 0.8
        else:
            status = "unverified"
            confidence = 0.5
        return ClaimVerification(
            claim=ClaimInput(
                fingerprint=claim.fingerprint,
                text=claim.text,
                verification_status=status,
                confidence=confidence,
                provenance={
                    **claim.provenance,
                    "evidence_relations": [
                        {"evidence_id": item.evidence_id, "relation": item.relation}
                        for item in evidence
                    ],
                },
            ),
            links=tuple((item.evidence_id, item.relation) for item in evidence),
        )


def propose_excerpt_claims(
    observations: list[dict[str, Any]], evidence_ids: set[str],
) -> list[ClaimVerification]:
    """Draft candidates from exact bounded excerpts of the selected evidence."""
    excerpts_by_text: dict[str, list[dict[str, str]]] = {}
    for observation in observations:
        evidence_id = observation["evidence_id"]
        if evidence_id not in evidence_ids:
            continue
        excerpt = observation["content"].get("summary")
        if not isinstance(excerpt, str) or len(excerpt) > 600:
            continue
        text = " ".join(excerpt.split())
        if not text:
            continue
        source = {"evidence_id": evidence_id, "field": "summary", "text": excerpt}
        excerpts = excerpts_by_text.setdefault(text, [])
        if source not in excerpts:
            excerpts.append(source)

    proposals = []
    for text, excerpts in excerpts_by_text.items():
        source_ids = sorted({excerpt["evidence_id"] for excerpt in excerpts})
        fingerprint = hashlib.sha256(
            json.dumps(["excerpt-claim-v1", text, source_ids]).encode()
        ).hexdigest()
        proposals.append(ClaimVerifier().link(
            ClaimInput(fingerprint=fingerprint, text=text, provenance={"source_excerpts": excerpts}),
            [ClaimEvidence(source_id, "supporting", "unverified", "untrusted_external") for source_id in source_ids],
        ))
    return proposals
