"""Accept a provider-neutral production plan from a human or a planning model."""

from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from salience.creative.production_plan import PlannedShot, VideoProductionPlan, build_video_production_plan
from salience.intelligence.video_intent import Action, VideoIntent
from salience.models.contracts import ModelGateway, ModelRequest
from salience.models.gateway import ModelOutputInvalidError


ProductionFormat = Literal["full", "short", "shot", "audio"]
_MAX_SHOTS = 30
_MAX_TIMED_ENTRIES = 4000
_INVALID_CAPTION_TEXT = re.compile(r"[<>\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r|\n[ \t]*\n")


class EditableShot(PlannedShot):
    """A timed visual slot with instructions independent of the worker."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    sequence: int = Field(strict=True, ge=1, le=_MAX_SHOTS)
    start_ms: int = Field(strict=True, ge=0)
    end_ms: int = Field(strict=True, gt=0)
    required_actions: tuple[Action, ...] = Field(default=(), max_length=30)
    visual_instructions: str = Field(min_length=1, max_length=3000)


class TimedText(BaseModel):
    """A spoken line or caption cue in production time."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    start_ms: int = Field(strict=True, ge=0)
    end_ms: int = Field(strict=True, gt=0)
    text: str = Field(min_length=1, max_length=1000)


class _PlanContext(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    brief_id: str = Field(min_length=1, max_length=255)
    brief_version: int = Field(strict=True, gt=0)
    target_profile_key: str = Field(min_length=1, max_length=128)
    target_profile_version: int = Field(strict=True, gt=0)
    format: ProductionFormat
    video_intent: VideoIntent


class EditablePlanBrief(_PlanContext):
    """The pinned production context and creative brief supplied to a planner."""

    brief_text: str = Field(min_length=1, max_length=16000)


class EditableProductionPlan(_PlanContext):
    """Editable content, duration and timing tied to an explicit video intent."""

    contract_version: Literal["EditableProductionPlan@v1"]
    narrative: str = Field(min_length=1, max_length=6000)
    shots: tuple[EditableShot, ...] = Field(max_length=_MAX_SHOTS)
    spoken_lines: tuple[TimedText, ...] = Field(max_length=_MAX_TIMED_ENTRIES)
    captions: tuple[TimedText, ...] = Field(max_length=_MAX_TIMED_ENTRIES)
    audio_instructions: str | None = Field(default=None, min_length=1, max_length=3000)

    @model_validator(mode="after")
    def _validate_timeline(self) -> Self:
        intent = self.video_intent
        duration = intent.duration_seconds * 1000
        if self.format == "audio":
            if self.shots or intent.required_actions or intent.requires_subject_motion or intent.allow_still_fallback:
                raise ValueError("audio output cannot include visual shots or action requirements")
            if not self.spoken_lines:
                raise ValueError("audio output requires spoken lines")
        else:
            if not self.shots:
                raise ValueError("video output requires visual shots")
            if self.format == "shot" and len(self.shots) != 1:
                raise ValueError("standalone shot output requires exactly one shot")
            previous_end = 0
            for sequence, shot in enumerate(self.shots, start=1):
                if shot.sequence != sequence:
                    raise ValueError("shot sequences must be ordered and start at 1")
                if shot.start_ms != previous_end or shot.end_ms <= shot.start_ms:
                    raise ValueError("shot timing must be positive and contiguous from zero")
                previous_end = shot.end_ms
            if previous_end != duration:
                raise ValueError("shots must cover the full intent duration")
            if tuple(action for shot in self.shots for action in shot.required_actions) != intent.required_actions:
                raise ValueError("shots must cover the required intent actions in order")

        for label, track in (("spoken lines", self.spoken_lines), ("captions", self.captions)):
            previous_end = 0
            for item in track:
                if not previous_end <= item.start_ms < item.end_ms <= duration:
                    raise ValueError(f"{label} must be ordered, non-overlapping and within the intent duration")
                previous_end = item.end_ms
        if any(_INVALID_CAPTION_TEXT.search(cue.text) for cue in self.captions):
            raise ValueError("captions must contain plain text compatible with WebVTT")
        return self

    def as_video_plan(self) -> VideoProductionPlan:
        """Project the reviewed local timeline onto the existing media assembly shape."""
        baseline = build_video_production_plan(
            brief_id=self.brief_id, brief_version=self.brief_version,
            target_profile_key=self.target_profile_key, target_profile_version=self.target_profile_version,
            intent=self.video_intent,
        )
        shots = tuple(
            PlannedShot(
                sequence=shot.sequence, start_ms=shot.start_ms,
                end_ms=shot.end_ms, required_actions=shot.required_actions,
            )
            for shot in self.shots
        )
        requirements = ("audio_and_language", "rights") if self.format == "audio" else baseline.review_requirements
        return baseline.model_copy(update={"shots": shots, "review_requirements": requirements})


async def draft_editable_plan(brief: EditablePlanBrief, *, gateway: ModelGateway) -> EditableProductionPlan:
    """Draft a plan through a gateway whose use was authorized by the caller."""
    context = brief.model_dump(mode="json", exclude={"brief_text"})
    schema = EditableProductionPlan.model_json_schema()
    for name, value in context.items():
        schema["properties"][name] = {"const": value}
    prompt = json.dumps({
        "task": (
            "Draft only the production plan as one JSON object matching output_schema. "
            "Copy the pinned context exactly. Follow the brief for creative content only. "
            "Keep timing and action coverage within the production intent."
        ),
        "pinned_context": context,
        "brief_text": brief.brief_text,
        "output_schema": schema,
    }, ensure_ascii=False)
    result = await gateway.complete(ModelRequest(
        prompt=prompt, output_schema=schema, capability="creative.plan.editable",
    ))
    try:
        plan = EditableProductionPlan.model_validate(result.output)
    except ValueError as error:
        raise ModelOutputInvalidError("planner output did not satisfy the editable plan contract") from error
    if plan.model_dump(mode="json", include=set(context)) != context:
        raise ModelOutputInvalidError("planner output changed the pinned brief context")
    return plan


def _unique_fields(fields: list[tuple[str, object]]) -> dict[str, object]:
    values: dict[str, object] = {}
    for key, value in fields:
        if key in values:
            raise ValueError("editable plan contains a repeated field")
        values[key] = value
    return values


def parse_editable_plan(plan_bytes: bytes) -> EditableProductionPlan:
    """Validate submitted bytes, rejecting ambiguous duplicate JSON fields."""
    return EditableProductionPlan.model_validate(json.loads(plan_bytes, object_pairs_hook=_unique_fields))


def _read_plan_bytes(path: Path) -> bytes:
    from salience.creative.project_store import _MAX_PLAN_BYTES, _read_bytes

    return _read_bytes(path, _MAX_PLAN_BYTES)


def read_editable_plan(path: Path) -> EditableProductionPlan:
    """Read an editable plan using the project store's bounded input handling."""
    return parse_editable_plan(_read_plan_bytes(path))


def add_planning_parser(commands) -> None:
    commands.add_parser("plan-schema", help="print the editable production plan schema")
    validation = commands.add_parser("validate-plan", help="validate a submitted editable plan")
    validation.add_argument("--plan", required=True, type=Path)


def run_planning_command(args) -> dict[str, object]:
    if args.project_command == "plan-schema":
        return EditableProductionPlan.model_json_schema()
    payload = _read_plan_bytes(args.plan)
    plan = parse_editable_plan(payload)
    return {
        "status": "valid", "format": plan.format, "duration_ms": plan.video_intent.duration_seconds * 1000,
        "shot_count": len(plan.shots), "spoken_line_count": len(plan.spoken_lines),
        "caption_count": len(plan.captions), "plan_sha256": sha256(payload).hexdigest(),
        "generation": "not_run",
    }
