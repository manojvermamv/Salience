"""Issue an unclaimed successor for an authenticated held fixture execution."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from salience.cycles._claimed_publication_successor_stage import (
    _STAGE_SCHEMA,
    _verify_source,
    ProductionClaimedPublicationSuccessorStageCommand,
    ProductionClaimedPublicationSuccessorStageReceipt,
)
from salience.cycles._production_recovery_closure import ProductionClaimedPublicationClosureTrust
from salience.cycles._production_recovery_contracts import RecoveryEventConflict, _require_aware, _require_uuid
from salience.cycles._production_recovery_work import ProductionRecoveryWorkRepository


_ISSUE_SCHEMA = "salience.p1-claimed-publication-successor-issue.v1"
_LINEAGE = ("work_id", "workspace_id", "case_id", "operation_id", "permit_id", "claim_id")


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorIssueCommand:
    """Issue against a specific retained stage for the original fixture execution."""

    command_id: UUID
    stage: ProductionClaimedPublicationSuccessorStageReceipt

    def __post_init__(self) -> None:
        _require_uuid(self.command_id, "successor issue command ID")
        if not isinstance(self.stage, ProductionClaimedPublicationSuccessorStageReceipt) or not isinstance(
            self.stage.command, ProductionClaimedPublicationSuccessorStageCommand,
        ):
            raise ValueError("typed claimed publication successor stage receipt required")
        for field in _LINEAGE[1:] + ("decision_id", "route_decision_id"):
            _require_uuid(getattr(self.stage, field), f"stage {field}")
        _require_aware(self.stage.recorded_at, "stage recorded time")
        _require_aware(self.stage.expires_at, "stage authorization expiry")


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorIssueAuthorization:
    """Current issue and route decisions scoped to the exact fixture command."""

    command: ProductionClaimedPublicationSuccessorIssueCommand
    decision_id: UUID
    route_decision_id: UUID
    expires_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.command, ProductionClaimedPublicationSuccessorIssueCommand):
            raise ValueError("typed claimed publication successor issue command required")
        _require_uuid(self.decision_id, "successor issue decision ID")
        _require_uuid(self.route_decision_id, "successor issue route decision ID")
        object.__setattr__(self, "expires_at", _require_aware(self.expires_at, "successor issue authority expiry"))


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorIssueFixture:
    """Local trusted check of the exact staged workflow execution's current status."""

    authenticate_execution: Callable[[ProductionClaimedPublicationSuccessorIssueCommand], bool]

    def __post_init__(self) -> None:
        if not callable(self.authenticate_execution):
            raise ValueError("fixture workflow execution authenticator required")


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorIssueReceipt:
    """Retained issuance receipt for an unclaimed generation-two permit."""

    command: ProductionClaimedPublicationSuccessorIssueCommand
    decision_id: UUID
    route_decision_id: UUID
    expires_at: datetime
    successor_permit_id: UUID
    generation: int
    permit_expires_at: datetime
    recorded_at: datetime


def _time_matches(value: object, expected: datetime) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value) == expected
    except ValueError:
        return False


def _verify_stage(
    source: dict,
    stage: ProductionClaimedPublicationSuccessorStageReceipt,
    binding: dict,
) -> None:
    retained = source.get("stage")
    expected = binding | {
        "schema_version": _STAGE_SCHEMA,
        "command_id": str(stage.command.command_id),
        "decision_id": str(stage.decision_id),
        "route_decision_id": str(stage.route_decision_id),
        "work_id": str(stage.command.work_id),
        **{field: str(getattr(stage, field)) for field in _LINEAGE[1:]},
    }
    if (
        not isinstance(retained, dict)
        or any(retained.get(field) != value for field, value in expected.items())
        or any(source.get(field) != expected[field] for field in _LINEAGE)
        or not _time_matches(retained.get("hold_deadline"), stage.command.hold_deadline)
        or not _time_matches(retained.get("expires_at"), stage.expires_at)
        or not _time_matches(retained.get("recorded_at"), stage.recorded_at)
    ):
        raise PermissionError("issue command does not match the exact retained fixture stage")


def _parse_issue_receipt(
    result: object,
    decision: ProductionClaimedPublicationSuccessorIssueAuthorization,
    evidence: dict,
    source: dict,
) -> ProductionClaimedPublicationSuccessorIssueReceipt:
    command = decision.command
    expected = {field: value for field, value in evidence.items() if field not in ("hold_deadline", "expires_at")}
    expected.update({field: source[field] for field in _LINEAGE})
    expected.update(schema_version=_ISSUE_SCHEMA, generation=2)
    try:
        if (
            not isinstance(result, dict)
            or any(result.get(field) != value for field, value in expected.items())
            or type(result["generation"]) is not int
            or not _time_matches(result.get("hold_deadline"), command.stage.command.hold_deadline)
            or not _time_matches(result.get("expires_at"), decision.expires_at)
        ):
            raise ValueError
        permit_id = UUID(result["successor_permit_id"])
        recorded_at = _require_aware(datetime.fromisoformat(result["recorded_at"]), "issue recorded time")
        permit_expires_at = _require_aware(datetime.fromisoformat(result["permit_expires_at"]), "successor permit expiry")
        if permit_id == command.stage.permit_id or not (
            command.stage.recorded_at <= recorded_at < permit_expires_at
            <= min(decision.expires_at, command.stage.expires_at, command.stage.command.hold_deadline)
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise RecoveryEventConflict("successor issue receipt does not match the exact authorized command") from error
    return ProductionClaimedPublicationSuccessorIssueReceipt(
        command, decision.decision_id, decision.route_decision_id, decision.expires_at,
        permit_id, result["generation"], permit_expires_at, recorded_at,
    )


def issue_claimed_publication_successor(
    repository: ProductionRecoveryWorkRepository,
    authority: object,
    trust: ProductionClaimedPublicationClosureTrust | None,
    fixture: ProductionClaimedPublicationSuccessorIssueFixture | None,
    command: ProductionClaimedPublicationSuccessorIssueCommand,
) -> ProductionClaimedPublicationSuccessorIssueReceipt:
    if not isinstance(command, ProductionClaimedPublicationSuccessorIssueCommand):
        raise ValueError("typed claimed publication successor issue command required")
    if not isinstance(trust, ProductionClaimedPublicationClosureTrust) or not isinstance(
        fixture, ProductionClaimedPublicationSuccessorIssueFixture,
    ):
        raise PermissionError("configured fixture trust and execution authenticator required for successor issuance")
    authorize = getattr(authority, "authorize_claimed_publication_successor_issue", None)
    if not callable(authorize):
        raise PermissionError("current claimed publication successor issue authorization required")

    stage = command.stage
    original = stage.command
    binding = {
        "closure_id": str(original.closure_id),
        "workflow_namespace": original.workflow_namespace,
        "workflow_id": original.workflow_id,
        "run_id": original.run_id,
        "case_revision": original.case_revision,
        "workspace_stop_revision": original.workspace_stop_revision,
        "goal_stop_revision": original.goal_stop_revision,
    }
    try:
        with repository._connect() as connection:
            source = connection.execute(
                "SELECT public.v4_read_claimed_publication_successor_issue_source_v1(%s) AS source",
                (original.work_id,),
            ).fetchone()["source"]
        _verify_source(source, original, trust)
        _verify_stage(source, stage, binding)

        decision = authorize(command)
        prior_ids = {original.command_id, stage.decision_id, stage.route_decision_id}
        if (
            not isinstance(decision, ProductionClaimedPublicationSuccessorIssueAuthorization)
            or decision.command != command
            or decision.expires_at <= repository._now()
        ):
            raise PermissionError("current claimed publication successor issue authorization must match the exact command")
        issue_ids = {command.command_id, decision.decision_id, decision.route_decision_id}
        if len(issue_ids) != 3 or issue_ids & prior_ids:
            raise PermissionError("fresh and distinct claimed publication successor issue identifiers required")
        if fixture.authenticate_execution(command) is not True:
            raise PermissionError("successor issuance requires the authenticated original running fixture execution")

        evidence = binding | {
            "command_id": str(command.command_id),
            "stage_command_id": str(original.command_id),
            "hold_deadline": original.hold_deadline.isoformat(),
            "decision_id": str(decision.decision_id),
            "route_decision_id": str(decision.route_decision_id),
            "expires_at": decision.expires_at.isoformat(),
        }
        with repository._connect() as connection:
            result = connection.execute(
                "SELECT public.v4_issue_claimed_publication_successor_v1(%s,%s) AS result",
                (original.work_id, Jsonb(evidence)),
            ).fetchone()["result"]
            return _parse_issue_receipt(result, decision, evidence, source)
    except psycopg.errors.InsufficientPrivilege as error:
        raise PermissionError(error.diag.message_primary) from error
    except (psycopg.errors.InvalidParameterValue, psycopg.errors.UniqueViolation) as error:
        raise RecoveryEventConflict(error.diag.message_primary) from error
