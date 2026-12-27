"""Immutable Phase 6 content-brief assembly; no script text is generated here."""

from __future__ import annotations

import hashlib
import json
from typing import Iterable

from salience.intelligence.claims import claim_source
from salience.intelligence.contracts import ClaimInput, ContentBriefInput, OpportunityInput, PackageInput


from salience.intelligence.video_intent import VideoIntent


class ContentBriefAssembler:
    def create(
        self,
        *,
        program_id: str,
        opportunity_id: str,
        opportunity: OpportunityInput,
        package_id: str,
        package: PackageInput,
        strategy_version_id: str | None,
        claims: Iterable[ClaimInput | tuple[str, ClaimInput]],
        video_intent: VideoIntent | None = None,
        research_plan: dict[str, object] | None = None,
    ) -> ContentBriefInput:
        verified_claim_ids: list[str] = []
        required_claims: list[str] = []
        prohibited_claims: list[str] = []
        claim_review_queue: list[dict[str, object]] = []
        supported_claims: list[dict[str, str]] = []
        language = video_intent.language if video_intent else "en"
        for item in claims:
            claim_id, claim = item if isinstance(item, tuple) else (item.fingerprint, item)
            if claim.verification_status == "verified":
                verified_claim_ids.append(claim_id)
                required_claims.append(claim.text)
                if source := claim_source(claim.provenance, language):
                    supported_claims.append({"id": claim_id, "text": claim.text, **source})
            else:
                prohibited_claims.append(claim.text)
                shown: dict[str, object] = {
                    key: claim.provenance[key] for key in ("source_excerpts", "proof") if key in claim.provenance
                }
                if shown:
                    claim_review_queue.append({
                        "claim_id": claim_id,
                        "claim_text": claim.text,
                        "status": claim.verification_status,
                        **shown,
                    })
        base_key = hashlib.sha256(
            f"{program_id}:{opportunity_id}:{package_id}".encode()
        ).hexdigest()[:32]
        brief_key = base_key
        if verified_claim_ids:
            required = ",".join(sorted(verified_claim_ids))
            if supported_claims:
                # Later research can find that more or fewer sources say a claim. Who has to be named changes with that,
                # and a recorded brief never does.
                said = json.dumps(sorted(supported_claims, key=lambda claim: claim["id"]), sort_keys=True)
                required = f"{required}:{hashlib.sha256(said.encode()).hexdigest()}"
            brief_key = hashlib.sha256(
                f"{program_id}:{opportunity_id}:{package_id}:{required}".encode()
            ).hexdigest()[:32]
        return ContentBriefInput(
            brief_key=brief_key,
            version=1,
            opportunity_id=opportunity_id,
            package_id=package_id,
            strategy_version_id=strategy_version_id,
            claim_ids=verified_claim_ids,
            content={
                "contract_version": "ContentBrief@v1",
                **({"video_intent": video_intent.model_dump(mode="json")} if video_intent else {}),
                **({"research_plan": research_plan} if research_plan is not None else {}),
                "topic": opportunity.topic,
                "opportunity_explanation": opportunity.explanation,
                "audience": package.content["target_audience"],
                "intent": package.content["audience_problem_or_desire"],
                "promise": package.content["promise"],
                "format": package.content["format"],
                "creative_direction": package.content["opening_visual_concept"],
                "strategic_package": package.content,
                "required_claims": required_claims,
                **({"supported_claims": supported_claims} if supported_claims else {}),
                "prohibited_claims": prohibited_claims,
                **({"claim_review_queue": claim_review_queue} if video_intent else {}),
                "source_references": opportunity.signal_ids,
                "known_risks": opportunity.risks + list(package.content["risk_notes"]),
                "open_research_questions": [
                    "Confirm any external factual claim before scripting.",
                ],
                "recommended_next_action": "phase_7_review",
            },
            provenance={
                "assembler": "content-brief-v1",
                "program_id": program_id,
                "package_fingerprint": package.diversity_fingerprint,
                **({"supersedes_brief_key": base_key} if verified_claim_ids else {}),
            },
        )
