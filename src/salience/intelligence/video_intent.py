"""Operator-supplied production requirements shared across intelligence stages."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from salience.research.contracts import VideoResearchRequest
from salience.told import Refused


Action = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class VideoIntent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    contract_version: Literal["VideoIntent@v1"] = "VideoIntent@v1"
    objective: str = Field(min_length=1, max_length=3000)
    visual_style: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    audience: str = Field(min_length=1, max_length=240)
    language: str = Field(pattern=r"^[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8}){0,5}$")
    region: str = Field(pattern=r"^[A-Z]{2}$")
    duration_seconds: int = Field(strict=True, gt=0, le=21600)
    required_actions: tuple[Action, ...] = Field(max_length=30)
    requires_subject_motion: bool = Field(strict=True)
    allow_still_fallback: bool = Field(strict=True)

    @model_validator(mode="after")
    def require_consistent_motion(self) -> "VideoIntent":
        if self.requires_subject_motion and self.allow_still_fallback:
            raise Refused("required subject motion cannot fall back to still images")
        return self


    @staticmethod
    def validate_research_topic(topic: str) -> None:
        if not topic.strip() or len(topic) > 160:
            raise Refused("structured video requests require a research topic of 1–160 characters")


def research_plan(topic: str, intent: VideoIntent) -> VideoResearchRequest:
    return VideoResearchRequest(
        topic=topic,
        audience=intent.audience,
        language=intent.language,
        region=intent.region,
        questions=(
            f"Which factual claims about {topic} need verification for {intent.audience}?",
            "Which sources provide direct evidence, and where do they disagree?",
        ),
    )
