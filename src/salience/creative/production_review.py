"""Verify the integrity and completeness of a recorded video review."""

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from salience.creative.production_plan import ReviewRequirement, VideoProductionPlan, build_video_production_plan


class ReviewCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    status: Literal["pass", "fail"]
    evidence: str = Field(min_length=1, max_length=2000)


class VideoReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_version: Literal["VideoReview@v1"]
    plan_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    asset_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    checks: dict[ReviewRequirement, ReviewCheck]


def plan_digest(plan: VideoProductionPlan) -> str:
    serialized = json.dumps(plan.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode()).hexdigest()


def verify_video_review(
    plan: VideoProductionPlan, asset: Path, review_payload: dict[str, object],
) -> dict[str, object]:
    expected = build_video_production_plan(
        brief_id=plan.brief_id, brief_version=plan.brief_version,
        target_profile_key=plan.target_profile_key, target_profile_version=plan.target_profile_version,
        intent=plan.video_intent,
    )
    if expected != plan:
        raise ValueError("invalid production plan for the specified video intent")
    review = VideoReview.model_validate(review_payload)
    if review.plan_sha256 != plan_digest(plan):
        raise ValueError("review plan digest does not match")
    with asset.open("rb") as handle:
        asset_sha256 = hashlib.file_digest(handle, "sha256").hexdigest()
    if review.asset_sha256 != asset_sha256:
        raise ValueError("review asset digest does not match")
    missing = [name for name in plan.review_requirements if name not in review.checks]
    failed = [name for name, check in review.checks.items() if check.status == "fail"]
    return {
        "status": "failed" if failed else "incomplete" if missing else "complete",
        "plan_sha256": review.plan_sha256,
        "asset_sha256": asset_sha256,
        "missing_checks": missing,
        "failed_checks": failed,
    }
