"""Build a format-neutral shot plan from an immutable structured brief."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from salience.intelligence.video_intent import VideoIntent


ReviewRequirement = Literal[
    "action_coverage", "subject_motion", "no_still_fallback", "continuity",
    "audio_and_language", "rights",
]


class PlannedShot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    sequence: int
    start_ms: int
    end_ms: int
    required_actions: tuple[str, ...]


class VideoProductionPlan(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    contract_version: Literal["VideoProductionPlan@v1"] = "VideoProductionPlan@v1"
    brief_id: str
    brief_version: int
    target_profile_key: str
    target_profile_version: int
    video_intent: VideoIntent
    shots: tuple[PlannedShot, ...]
    review_requirements: tuple[ReviewRequirement, ...]
    render_status: Literal["not_run"] = "not_run"
    review_status: Literal["not_run"] = "not_run"


def build_video_production_plan(
    *, brief_id: str, brief_version: int, target_profile_key: str, target_profile_version: int,
    intent: VideoIntent,
) -> VideoProductionPlan:
    action_groups = tuple((action,) for action in intent.required_actions) or ((),)
    duration_ms = intent.duration_seconds * 1000
    shots = tuple(
        PlannedShot(
            sequence=index + 1,
            start_ms=index * duration_ms // len(action_groups),
            end_ms=(index + 1) * duration_ms // len(action_groups),
            required_actions=actions,
        )
        for index, actions in enumerate(action_groups)
    )
    checks: list[ReviewRequirement] = ["continuity", "audio_and_language", "rights"]
    if intent.required_actions:
        checks.append("action_coverage")
    if intent.requires_subject_motion:
        checks.append("subject_motion")
    if not intent.allow_still_fallback:
        checks.append("no_still_fallback")
    return VideoProductionPlan(
        brief_id=brief_id, brief_version=brief_version, target_profile_key=target_profile_key,
        target_profile_version=target_profile_version, video_intent=intent, shots=shots,
        review_requirements=tuple(checks),
    )


def validate_video_production_plan(plan: VideoProductionPlan) -> None:
    expected = build_video_production_plan(
        brief_id=plan.brief_id, brief_version=plan.brief_version,
        target_profile_key=plan.target_profile_key, target_profile_version=plan.target_profile_version,
        intent=plan.video_intent,
    )
    if expected != plan:
        raise ValueError("invalid production plan for the specified video intent")
