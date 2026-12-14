"""Claim an issued successor for an authenticated held fixture execution."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from salience.cycles._claimed_publication_successor_issue import (
    _ISSUE_SCHEMA,
    _LINEAGE,
    _time_matches,
    _verify_stage,
    ProductionClaimedPublicationSuccessorIssueCommand,
    ProductionClaimedPublicationSuccessorIssueReceipt,
)
from salience.cycles._claimed_publication_successor_stage import _verify_source
from salience.cycles._production_recovery_closure import ProductionClaimedPublicationClosureTrust
from salience.cycles._production_recovery_contracts import RecoveryEventConflict, _require_aware, _require_uuid
from salience.cycles._production_recovery_work import ProductionRecoveryWorkRepository


_CLAIM_SCHEMA = "salience.p1-claimed-publication-successor-claim.v1"
_ATTESTATION_MAX_AGE = timedelta(seconds=10)


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorClaimCommand:
    """Claim the exact issued generation-two permit for its original fixture run."""

    command_id: UUID
    issue: ProductionClaimedPublicationSuccessorIssueReceipt

    def __post_init__(self) -> None:
        _require_uuid(self.command_id, "successor claim command ID")
        if not isinstance(self.issue, ProductionClaimedPublicationSuccessorIssueReceipt) or not isinstance(
            self.issue.command, ProductionClaimedPublicationSuccessorIssueCommand,
        ):
            raise ValueError("typed claimed publication successor issue receipt required")
        for field in ("decision_id", "route_decision_id", "successor_permit_id"):
            _require_uuid(getattr(self.issue, field), f"issue {field}")
        for field in ("expires_at", "permit_expires_at", "recorded_at"):
            _require_aware(getattr(self.issue, field), f"issue {field}")
        if type(self.issue.generation) is not int or self.issue.generation != 2:
            raise ValueError("generation-two successor issue receipt required")


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorClaimAuthorization:
    """Current policy and route decisions scoped to the exact claim command."""

    command: ProductionClaimedPublicationSuccessorClaimCommand
    decision_id: UUID
    route_decision_id: UUID
    expires_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.command, ProductionClaimedPublicationSuccessorClaimCommand):
            raise ValueError("typed claimed publication successor claim command required")
        _require_uuid(self.decision_id, "successor claim decision ID")
        _require_uuid(self.route_decision_id, "successor claim route decision ID")
        object.__setattr__(self, "expires_at", _require_aware(self.expires_at, "successor claim authority expiry"))


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorClaimRunAttestation:
    """A trusted fixture observation of an exact running workflow execution."""

    command: ProductionClaimedPublicationSuccessorClaimCommand
    attestation_id: UUID
    workflow_namespace: str
    workflow_id: str
    run_id: str
    observed_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.command, ProductionClaimedPublicationSuccessorClaimCommand):
            raise ValueError("typed claimed publication successor claim command required")
        _require_uuid(self.attestation_id, "fixture run attestation ID")
        for field in ("workflow_namespace", "workflow_id", "run_id"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"exact fixture attestation {field} required")
        object.__setattr__(self, "observed_at", _require_aware(self.observed_at, "fixture run observation time"))


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorClaimFixture:
    """Trusted local observer for the exact fixture workflow execution."""

    attest_running_execution: Callable[
        [ProductionClaimedPublicationSuccessorClaimCommand],
        ProductionClaimedPublicationSuccessorClaimRunAttestation | None,
    ]

    def __post_init__(self) -> None:
        if not callable(self.attest_running_execution):
            raise ValueError("fixture running workflow attestor required")


@dataclass(frozen=True, slots=True)
class ProductionClaimedPublicationSuccessorClaimReceipt:
    """Historical evidence of the generation-two claim for the exact fixture."""

    command: ProductionClaimedPublicationSuccessorClaimCommand
    decision_id: UUID
    route_decision_id: UUID
    expires_at: datetime
    run_attestation_id: UUID
    run_attested_at: datetime
    successor_claim_id: UUID
    recorded_at: datetime


def _verify_issue(
    source: dict,
    issue: ProductionClaimedPublicationSuccessorIssueReceipt,
    binding: dict,
) -> None:
    retained = source.get("issue")
    expected = binding | {
        "schema_version": _ISSUE_SCHEMA,
        "command_id": str(issue.command.command_id),
        "stage_command_id": str(issue.command.stage.command.command_id),
        "decision_id": str(issue.decision_id),
        "route_decision_id": str(issue.route_decision_id),
        "successor_permit_id": str(issue.successor_permit_id),
        "generation": issue.generation,
        **{field: source[field] for field in _LINEAGE},
    }
    if (
        not isinstance(retained, dict)
        or any(retained.get(field) != value for field, value in expected.items())
        or not _time_matches(retained.get("hold_deadline"), issue.command.stage.command.hold_deadline)
        or not _time_matches(retained.get("expires_at"), issue.expires_at)
        or not _time_matches(retained.get("permit_expires_at"), issue.permit_expires_at)
        or not _time_matches(retained.get("recorded_at"), issue.recorded_at)
    ):
        raise PermissionError("claim command does not match the exact retained fixture issue")


def _read_claim_source(
    repository: ProductionRecoveryWorkRepository,
    trust: ProductionClaimedPublicationClosureTrust,
    issue: ProductionClaimedPublicationSuccessorIssueReceipt,
    binding: dict,
) -> dict:
    stage = issue.command.stage
    original = stage.command
    with repository._connect() as connection:
        source = connection.execute(
            "SELECT public.v4_read_claimed_publication_successor_claim_source_v1(%s) AS source",
            (original.work_id,),
        ).fetchone()["source"]
    prior_binding = binding | {"closure_id": str(original.closure_id)}
    _verify_source(source, original, trust)
    _verify_stage(source, stage, prior_binding)
    _verify_issue(source, issue, prior_binding)
    return source


def _parse_claim_receipt(
    result: object,
    command: ProductionClaimedPublicationSuccessorClaimCommand,
    binding: dict,
    source: dict,
    evidence: dict | None = None,
) -> ProductionClaimedPublicationSuccessorClaimReceipt:
    issue = command.issue
    original = issue.command.stage.command
    expected = binding | {
        "schema_version": _CLAIM_SCHEMA,
        "command_id": str(command.command_id),
        "issue_command_id": str(issue.command.command_id),
        "successor_permit_id": str(issue.successor_permit_id),
        "generation": issue.generation,
        **{field: source[field] for field in _LINEAGE},
    }
    try:
        if (
            not isinstance(result, dict)
            or any(result.get(field) != value for field, value in expected.items())
            or type(result["generation"]) is not int
            or not _time_matches(result.get("hold_deadline"), original.hold_deadline)
        ):
            raise ValueError
        decision_id = UUID(result["decision_id"])
        route_decision_id = UUID(result["route_decision_id"])
        attestation_id = UUID(result["run_attestation_id"])
        successor_claim_id = UUID(result["successor_claim_id"])
        expires_at = _require_aware(datetime.fromisoformat(result["expires_at"]), "claim authorization expiry")
        attested_at = _require_aware(datetime.fromisoformat(result["run_attested_at"]), "fixture run observation time")
        recorded_at = _require_aware(datetime.fromisoformat(result["recorded_at"]), "claim recorded time")
        if (
            successor_claim_id == issue.command.stage.claim_id
            or not issue.recorded_at <= attested_at <= recorded_at < min(expires_at, issue.permit_expires_at)
            or recorded_at - attested_at > _ATTESTATION_MAX_AGE
            or evidence is not None and (
                any(result[field] != evidence[field] for field in ("decision_id", "route_decision_id", "run_attestation_id"))
                or not _time_matches(result.get("expires_at"), datetime.fromisoformat(evidence["expires_at"]))
                or not _time_matches(result.get("run_attested_at"), datetime.fromisoformat(evidence["run_attested_at"]))
            )
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise RecoveryEventConflict("successor claim receipt does not match the exact fixture command") from error
    return ProductionClaimedPublicationSuccessorClaimReceipt(
        command, decision_id, route_decision_id, expires_at, attestation_id, attested_at, successor_claim_id, recorded_at,
    )


def claim_claimed_publication_successor(
    repository: ProductionRecoveryWorkRepository,
    authority: object,
    trust: ProductionClaimedPublicationClosureTrust | None,
    fixture: ProductionClaimedPublicationSuccessorClaimFixture | None,
    command: ProductionClaimedPublicationSuccessorClaimCommand,
) -> ProductionClaimedPublicationSuccessorClaimReceipt:
    if not isinstance(command, ProductionClaimedPublicationSuccessorClaimCommand):
        raise ValueError("typed claimed publication successor claim command required")
    if not isinstance(trust, ProductionClaimedPublicationClosureTrust) or not isinstance(
        fixture, ProductionClaimedPublicationSuccessorClaimFixture,
    ):
        raise PermissionError("configured fixture trust and running execution attestor required for successor claim")

    issue = command.issue
    stage = issue.command.stage
    original = stage.command
    binding = {
        field: getattr(original, field)
        for field in ("workflow_namespace", "workflow_id", "run_id", "case_revision", "workspace_stop_revision",
                      "goal_stop_revision")
    }
    try:
        source = _read_claim_source(repository, trust, issue, binding)
        if source["claim"] is not None:
            return _parse_claim_receipt(source["claim"], command, binding, source)

        authorize = getattr(authority, "authorize_claimed_publication_successor_claim", None)
        if not callable(authorize):
            raise PermissionError("current claimed publication successor claim authorization required")
        decision = authorize(command)
        if (
            not isinstance(decision, ProductionClaimedPublicationSuccessorClaimAuthorization)
            or decision.command != command
            or decision.expires_at <= repository._now()
        ):
            raise PermissionError("current claimed publication successor claim authorization must match the exact command")

        attestation = fixture.attest_running_execution(command)
        now = repository._now()
        if (
            not isinstance(attestation, ProductionClaimedPublicationSuccessorClaimRunAttestation)
            or attestation.command != command
            or any(getattr(attestation, field) != binding[field] for field in ("workflow_namespace", "workflow_id", "run_id"))
            or not issue.recorded_at <= attestation.observed_at <= now
            or now - attestation.observed_at > _ATTESTATION_MAX_AGE
            or now >= min(decision.expires_at, issue.permit_expires_at)
        ):
            raise PermissionError("successor claim requires an attestation of the exact running fixture execution")
        evidence_ids = {command.command_id, decision.decision_id, decision.route_decision_id, attestation.attestation_id}
        prior_ids = {
            original.command_id, stage.decision_id, stage.route_decision_id, issue.command.command_id,
            issue.decision_id, issue.route_decision_id,
        }
        if len(evidence_ids) != 4 or evidence_ids & prior_ids:
            raise PermissionError("fresh and distinct claimed publication successor claim identifiers required")

        evidence = binding | {
            "command_id": str(command.command_id),
            "issue_command_id": str(issue.command.command_id),
            "successor_permit_id": str(issue.successor_permit_id),
            "hold_deadline": original.hold_deadline.isoformat(),
            "decision_id": str(decision.decision_id),
            "route_decision_id": str(decision.route_decision_id),
            "expires_at": decision.expires_at.isoformat(),
            "run_attestation_id": str(attestation.attestation_id),
            "run_attested_at": attestation.observed_at.isoformat(),
        }
        try:
            with repository._connect() as connection:
                result = connection.execute(
                    "SELECT public.v4_claim_claimed_publication_successor_v1(%s,%s) AS result",
                    (original.work_id, Jsonb(evidence)),
                ).fetchone()["result"]
                return _parse_claim_receipt(result, command, binding, source, evidence)
        except psycopg.errors.InvalidParameterValue:
            # A racing claim can commit the same typed command with its own fresh decisions.
            source = _read_claim_source(repository, trust, issue, binding)
            if source["claim"] is None:
                raise
            return _parse_claim_receipt(source["claim"], command, binding, source)
    except psycopg.errors.InsufficientPrivilege as error:
        raise PermissionError(error.diag.message_primary) from error
    except (psycopg.errors.InvalidParameterValue, psycopg.errors.UniqueViolation) as error:
        raise RecoveryEventConflict(error.diag.message_primary) from error
