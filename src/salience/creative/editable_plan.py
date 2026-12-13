"""Accept a provider-neutral production plan from a human or a planning model."""

from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import re
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from salience.creative.production_plan import PlannedShot, VideoProductionPlan, build_video_production_plan
from salience.intelligence.video_intent import Action, VideoIntent
from salience.models.contracts import ModelGateway, ModelRequest
from salience.models.gateway import ModelOutputInvalidError


ProductionFormat = Literal["full", "short", "shot", "audio"]
_MAX_SHOTS = 30
_MAX_TIMED_ENTRIES = 4000
_INVALID_CAPTION_TEXT = re.compile(r"[<>\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r|\n[ \t]*\n")
_PlanIdentifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]


class EditableScene(BaseModel):
    """A named, contiguous group of shots within the same production."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    id: _PlanIdentifier
    name: str = Field(min_length=1, max_length=120)


class EditableShot(PlannedShot):
    """A timed visual slot with instructions independent of the worker."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    sequence: int = Field(strict=True, ge=1, le=_MAX_SHOTS)
    start_ms: int = Field(strict=True, ge=0)
    end_ms: int = Field(strict=True, gt=0)
    required_actions: tuple[Action, ...] = Field(default=(), max_length=30)
    visual_instructions: str = Field(min_length=1, max_length=3000)
    scene_id: _PlanIdentifier | None = None
    motion_instructions: str | None = Field(default=None, min_length=1, max_length=3000)
    asset_ids: tuple[_PlanIdentifier, ...] = Field(default=(), max_length=30)


class TimedText(BaseModel):
    """A spoken line or caption cue in production time."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    start_ms: int = Field(strict=True, ge=0)
    end_ms: int = Field(strict=True, gt=0)
    text: str = Field(min_length=1, max_length=1000)


class TextOverlay(TimedText):
    """Plain on-screen text with absolute timing and an optional shot constraint."""

    text: str = Field(min_length=1, max_length=240)
    kind: Literal["title", "lower_third", "label", "disclaimer"]
    position: Literal["top", "center", "bottom"]
    shot_sequence: int | None = Field(default=None, strict=True, ge=1, le=_MAX_SHOTS)


class ShotTransition(BaseModel):
    """An edit at the boundary between two adjacent shots."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    from_shot: int = Field(strict=True, ge=1, le=_MAX_SHOTS)
    to_shot: int = Field(strict=True, ge=1, le=_MAX_SHOTS)
    kind: Literal["cut", "crossfade", "dip_to_black"]
    duration_ms: int = Field(strict=True, ge=0)


class AssetRequirement(BaseModel):
    """A creative description of an input without a locator or rights decision."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    id: _PlanIdentifier
    kind: Literal["image", "video", "audio"]
    description: str = Field(min_length=1, max_length=1000)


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
    scenes: tuple[EditableScene, ...] = Field(default=(), max_length=_MAX_SHOTS)
    text_overlays: tuple[TextOverlay, ...] = Field(default=(), max_length=120)
    transitions: tuple[ShotTransition, ...] = Field(default=(), max_length=_MAX_SHOTS - 1)
    asset_requirements: tuple[AssetRequirement, ...] = Field(default=(), max_length=60)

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
        self._validate_composition(duration)
        return self

    def _validate_composition(self, duration: int) -> None:
        if self.format == "audio" and (
            self.scenes or self.text_overlays or self.transitions
            or any(asset.kind != "audio" for asset in self.asset_requirements)
        ):
            raise ValueError("audio output cannot include visual composition or visual asset requirements")

        scene_ids = {scene.id for scene in self.scenes}
        if len(scene_ids) != len(self.scenes):
            raise ValueError("scene IDs must be unique")
        asset_ids = {asset.id for asset in self.asset_requirements}
        if len(asset_ids) != len(self.asset_requirements):
            raise ValueError("asset requirement IDs must be unique")
        for shot in self.shots:
            if (scene_ids or shot.scene_id is not None) and shot.scene_id not in scene_ids:
                raise ValueError("each shot must reference a declared scene when scenes are used")
            references = set(shot.asset_ids)
            if len(references) != len(shot.asset_ids):
                raise ValueError("shot asset references must be unique")
            if not references <= asset_ids:
                raise ValueError("shot references an unknown asset requirement")
        if scene_ids:
            groups = tuple(scene_id for scene_id, _ in groupby(shot.scene_id for shot in self.shots))
            if len(set(groups)) != len(groups):
                raise ValueError("each scene must contain contiguous shots")
            if set(groups) != scene_ids:
                raise ValueError("every declared scene must contain a shot")

        shots = {shot.sequence: shot for shot in self.shots}
        for overlay in self.text_overlays:
            if not overlay.start_ms < overlay.end_ms <= duration:
                raise ValueError("text overlay timing must be positive and within the intent duration")
            if _INVALID_CAPTION_TEXT.search(overlay.text):
                raise ValueError("text overlays must contain plain text")
            if overlay.shot_sequence is not None:
                shot = shots.get(overlay.shot_sequence)
                if shot is None:
                    raise ValueError("text overlay references an unknown shot")
                if not shot.start_ms <= overlay.start_ms < overlay.end_ms <= shot.end_ms:
                    raise ValueError("text overlay must be within the referenced shot")

        boundaries: set[int] = set()
        for transition in self.transitions:
            if transition.to_shot != transition.from_shot + 1 or transition.to_shot not in shots:
                raise ValueError("transition must connect existing adjacent shots in order")
            if transition.from_shot in boundaries:
                raise ValueError("transition boundaries must be unique")
            boundaries.add(transition.from_shot)
            if transition.kind == "cut" and transition.duration_ms != 0:
                raise ValueError("a cut must have zero duration")
            if transition.kind != "cut" and transition.duration_ms == 0:
                raise ValueError("a transition effect requires a positive duration")
            outgoing = shots[transition.from_shot]
            incoming = shots[transition.to_shot]
            if transition.duration_ms > min(outgoing.end_ms - outgoing.start_ms, incoming.end_ms - incoming.start_ms):
                raise ValueError("transition duration must fit within both adjacent shots")

    @property
    def required_composition_features(self) -> tuple[str, ...]:
        """Identify requirements beyond ordinary shot concatenation."""
        return tuple(name for name, required in (
            ("text_overlays", bool(self.text_overlays)),
            ("transitions", any(transition.kind != "cut" for transition in self.transitions)),
            ("asset_requirements", bool(self.asset_requirements)),
        ) if required)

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
