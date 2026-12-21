import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from salience.base.payloads import CycleData, Detail, Subject
from salience.intelligence.video_intent import VideoIntent

Mode = Literal["research_only", "draft", "approval", "sandbox_publish", "autonomous"]
Gate = Literal["evidence", "create", "publish"]
Stage = Literal["research", "evidence_gate", "brief", "create_gate", "creative", "publish_gate", "publication"]
STAGES: tuple[Stage, ...] = (
    "research",
    "evidence_gate",
    "brief",
    "create_gate",
    "creative",
    "publish_gate",
    "publication",
)
CycleState = Literal["running", "waiting", "completed", "ended_at_ceiling", "held", "rejected", "stopped", "failed"]
TERMINAL_STATES = frozenset({"completed", "ended_at_ceiling", "rejected", "stopped", "failed"})
ApproverKind = Literal["person", "auto"]
ApprovalStatus = Literal["pending", "approved", "rejected", "expired", "cancelled"]


def _uuid_string(value: str | None) -> str | None:
    """Ids stay typed str, but must parse as a UUID (stored in canonical form) so a bad one is a 422."""
    if value is None:
        return value
    try:
        return str(UUID(value))
    except (TypeError, ValueError):
        raise ValueError("must be a UUID") from None


class PublishTarget(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    publisher_account_id: str
    budget_id: str
    platform: str = "fixture"
    destination: str = "fixture://account"
    locale: str = "en"
    territory: str = "global"
    visibility: str = "private"
    capability_profile_version: int = 1
    sandbox: bool = True

    _ids_are_uuids = field_validator("publisher_account_id", "budget_id")(_uuid_string)


class GoalSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    workspace_id: str
    content_program_id: str
    niche: str = Field(min_length=1, max_length=500)
    mode: Mode = "draft"
    overrides: dict[Gate, Literal["person"]] = {}
    max_cycle_spend_micros: int = Field(default=0, ge=0)
    creative_budget_id: str | None = None
    approval_ttl_seconds: int = Field(default=86400, ge=60, le=2592000)
    target_profile_key: str = "fixture-short"
    target_profile_version: int = 1
    publish: PublishTarget | None = None
    max_cycles: int | None = Field(default=None, ge=1)
    video_intent: VideoIntent | None = None

    _ids_are_uuids = field_validator("workspace_id", "content_program_id", "creative_budget_id")(_uuid_string)

    @model_validator(mode="after")
    def spend_needs_budget(self) -> Self:
        if self.max_cycle_spend_micros > 0 and not self.creative_budget_id:
            raise ValueError("a creative budget is required when spending is allowed")
        return self


@dataclass(frozen=True)
class Actor:
    kind: Literal["owner", "reviewer", "rule", "ai"]
    name: str = ""

    @property
    def label(self) -> str:
        return self.kind if self.kind == "owner" else f"{self.kind}:{self.name}"

    @property
    def is_person(self) -> bool:
        return self.kind in ("owner", "reviewer")


@dataclass(frozen=True)
class Goal:
    goal_id: str
    spec: GoalSpec
    stopped: bool
    revision: int


@dataclass(frozen=True)
class Cycle:
    cycle_id: str
    goal_id: str
    state: CycleState
    stage: Stage
    data: CycleData
    revision: int
    pending_approval_id: str | None = None


@dataclass(frozen=True)
class Event:
    cycle_id: str
    seq: int
    at: datetime
    kind: str
    summary: str
    detail: Detail


@dataclass(frozen=True)
class Approval:
    approval_id: str
    workspace_id: str
    cycle_id: str
    gate: Gate
    status: ApprovalStatus
    approver_kind: ApproverKind
    subject: Subject
    subject_sha256: str
    summary: str
    expires_at: datetime
    decided_by: str | None = None
    decided_at: datetime | None = None
    reason: str | None = None


def subject_digest(subject: Mapping[str, object]) -> str:
    return hashlib.sha256(json.dumps(subject, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
