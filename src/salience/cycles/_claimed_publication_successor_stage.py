"""Record authorized fixture staging evidence for an exact held predecessor."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from salience.cycles._production_recovery_closure import ProductionClaimedPublicationClosureTrust
from salience.cycles._production_recovery_contracts import RecoveryEventConflict, _require_aware, _require_uuid
from salience.cycles._production_recovery_work import ProductionRecoveryWorkRepository
from salience.fixtures.publication_send_barrier import (
    FixturePublicationNoEffectReceipt,
    FixturePublicationSend,
    verify_fixture_publication_no_effect,
)


_STAGE_SCHEMA = "salience.p1-claimed-publication-successor-stage.v1"
_CLOSURE_SCHEMA = "salience.p1-claimed-publication-closure.v1"


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorStageCommand:
    """Stage the exact fixture closure bound to the original held workflow run."""

    work_id: UUID
    command_id: UUID
    closure_id: UUID
    workflow_namespace: str
    workflow_id: str
    run_id: str
    case_revision: int
    workspace_stop_revision: int
    goal_stop_revision: int
    hold_deadline: datetime

    def __post_init__(self) -> None:
        for field in ("work_id", "command_id", "closure_id"):
            _require_uuid(getattr(self, field), field)
        for field in ("workflow_namespace", "workflow_id", "run_id"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"exact fixture {field} required")
        for field in ("case_revision", "workspace_stop_revision", "goal_stop_revision"):
            value = getattr(self, field)
            if type(value) is not int or value < 1:
                raise ValueError(f"positive {field} required")
        object.__setattr__(self, "hold_deadline", _require_aware(self.hold_deadline, "fixture hold deadline"))


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorStageAuthorization:
    """Current stage and route decisions for the exact fixture command."""

    command: ProductionClaimedPublicationSuccessorStageCommand
    decision_id: UUID
    route_decision_id: UUID
    expires_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.command, ProductionClaimedPublicationSuccessorStageCommand):
            raise ValueError("exact claimed publication successor stage command required")
        _require_uuid(self.decision_id, "successor stage decision ID")
        _require_uuid(self.route_decision_id, "successor stage route decision ID")
        object.__setattr__(self, "expires_at", _require_aware(self.expires_at, "successor stage authority expiry"))


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorStageReceipt:
    """Retained staging evidence for the original publication liability."""

    command: ProductionClaimedPublicationSuccessorStageCommand
    workspace_id: UUID
    case_id: UUID
    operation_id: UUID
    permit_id: UUID
    claim_id: UUID
    decision_id: UUID
    route_decision_id: UUID
    expires_at: datetime
    recorded_at: datetime


def _verify_source(
    source: object,
    command: ProductionClaimedPublicationSuccessorStageCommand,
    trust: ProductionClaimedPublicationClosureTrust,
) -> None:
    scope = trust.scope
    expected_source = {
        "work_id": str(command.work_id),
        "environment_id": str(scope.environment_id),
        "workflow_namespace": command.workflow_namespace,
        "workflow_id": command.workflow_id,
        "run_id": command.run_id,
        "case_revision": command.case_revision,
        "workspace_stop_revision": command.workspace_stop_revision,
        "goal_stop_revision": command.goal_stop_revision,
    }
    if (
        not isinstance(source, dict)
        or command.workflow_namespace != scope.namespace
        or any(source.get(key) != value for key, value in expected_source.items())
        or datetime.fromisoformat(source["hold_deadline"]) != command.hold_deadline
    ):
        raise PermissionError("stage command does not match the exact held fixture publication")

    closure = source.get("closure")
    expected_closure = {
        "schema_version": _CLOSURE_SCHEMA,
        "closure_id": str(command.closure_id),
        "environment_id": str(scope.environment_id),
        "namespace": scope.namespace,
        "barrier_id": str(scope.barrier_id),
        "signer_sha256": sha256(trust.public_key.public_bytes_raw()).hexdigest(),
    }
    source_fields = (
        "work_id", "workspace_id", "case_id", "case_revision", "operation_id", "permit_id",
        "claim_id", "generation", "request_fingerprint",
    )
    if (
        not isinstance(closure, dict)
        or any(closure.get(key) != value for key, value in expected_closure.items())
        or any(closure.get(key) != source[key] for key in source_fields)
    ):
        raise PermissionError("retained closure does not match the configured fixture trust and original claim")

    send = FixturePublicationSend(
        operation_id=UUID(source["operation_id"]), request_sha256=source["request_fingerprint"],
        provider_id=source["provider_id"], account_id=source["account_id"], original_key=source["original_key"],
        permit_id=UUID(source["permit_id"]), claim_id=UUID(source["claim_id"]), generation=source["generation"],
    )
    verify_fixture_publication_no_effect(
        FixturePublicationNoEffectReceipt(scope, send, command.closure_id, bytes.fromhex(closure["signature_hex"])),
        scope=scope, expected_send=send, public_key=trust.public_key,
    )


def stage_claimed_publication_successor(
    repository: ProductionRecoveryWorkRepository,
    authority: object,
    trust: ProductionClaimedPublicationClosureTrust | None,
    command: ProductionClaimedPublicationSuccessorStageCommand,
) -> ProductionClaimedPublicationSuccessorStageReceipt:
    if not isinstance(command, ProductionClaimedPublicationSuccessorStageCommand):
        raise ValueError("typed claimed publication successor stage command required")
    if not isinstance(trust, ProductionClaimedPublicationClosureTrust):
        raise PermissionError("configured fixture trust required for claimed publication successor staging")
    authorize = getattr(authority, "authorize_claimed_publication_successor_stage", None)
    if not callable(authorize):
        raise PermissionError("current claimed publication successor stage authorization required")

    try:
        with repository._connect() as connection:
            source = connection.execute(
                "SELECT public.v4_read_claimed_publication_successor_source_v1(%s) AS source",
                (command.work_id,),
            ).fetchone()["source"]
    except psycopg.errors.InsufficientPrivilege as error:
        raise PermissionError(error.diag.message_primary) from error
    _verify_source(source, command, trust)

    decision = authorize(command)
    if (
        not isinstance(decision, ProductionClaimedPublicationSuccessorStageAuthorization)
        or decision.command != command
        or decision.expires_at <= repository._now()
    ):
        raise PermissionError("current claimed publication successor stage authorization must match the exact command")
    evidence = {
        "command_id": str(command.command_id),
        "closure_id": str(command.closure_id),
        "workflow_namespace": command.workflow_namespace,
        "workflow_id": command.workflow_id,
        "run_id": command.run_id,
        "case_revision": command.case_revision,
        "workspace_stop_revision": command.workspace_stop_revision,
        "goal_stop_revision": command.goal_stop_revision,
        "hold_deadline": command.hold_deadline.isoformat(),
        "decision_id": str(decision.decision_id),
        "route_decision_id": str(decision.route_decision_id),
        "expires_at": decision.expires_at.isoformat(),
    }
    lineage_fields = ("work_id", "workspace_id", "case_id", "operation_id", "permit_id", "claim_id")
    expected = evidence | {key: source[key] for key in lineage_fields} | {"schema_version": _STAGE_SCHEMA}
    try:
        with repository._connect() as connection:
            result = connection.execute(
                "SELECT public.v4_stage_claimed_publication_successor_v1(%s,%s) AS result",
                (command.work_id, Jsonb(evidence)),
            ).fetchone()["result"]
            if (
                not isinstance(result, dict)
                or any(result.get(key) != value for key, value in expected.items()
                       if key not in ("hold_deadline", "expires_at"))
                or datetime.fromisoformat(result["hold_deadline"]) != command.hold_deadline
                or datetime.fromisoformat(result["expires_at"]) != decision.expires_at
            ):
                raise RecoveryEventConflict("successor stage receipt does not match the exact authorized command")
            recorded_at = _require_aware(datetime.fromisoformat(result["recorded_at"]), "stage recorded time")
            if recorded_at >= min(command.hold_deadline, decision.expires_at):
                raise RecoveryEventConflict("successor stage receipt was recorded after its deadline")
            return ProductionClaimedPublicationSuccessorStageReceipt(
                command=command,
                workspace_id=UUID(result["workspace_id"]),
                case_id=UUID(result["case_id"]),
                operation_id=UUID(result["operation_id"]),
                permit_id=UUID(result["permit_id"]),
                claim_id=UUID(result["claim_id"]),
                decision_id=decision.decision_id,
                route_decision_id=decision.route_decision_id,
                expires_at=decision.expires_at,
                recorded_at=recorded_at,
            )
    except psycopg.errors.InsufficientPrivilege as error:
        raise PermissionError(error.diag.message_primary) from error
    except psycopg.errors.UniqueViolation as error:
        raise RecoveryEventConflict(error.diag.message_primary) from error
