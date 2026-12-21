"""Read-only verification for workspace-scoped production rollback starts."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import TYPE_CHECKING, Any, Mapping
from uuid import UUID

import psycopg

from salience.db.base_only_migrations import BASE_ONLY_PARENTS, frozen_head_for

if TYPE_CHECKING:
    from salience.cycles.production_routing import RouteLeaseAuthority
    from salience.workflows.temporal_readback import TemporalWorkerReadback


ROLLBACK_VERIFIER_ABI_V2 = "salience.p1-recovery-rollback-verifier.v2"
ROLLBACK_INVENTORY_SCHEMA_V2 = "salience.p1-recovery-rollback-inventory.v2"
ROLLBACK_MIGRATION_HEAD_V2 = "0051_p1_recovery_rollback_v2"
ROLLBACK_VERIFIER_ABI_V3 = "salience.p1-recovery-rollback-verifier.v3"
ROLLBACK_INVENTORY_SCHEMA_V3 = "salience.p1-recovery-rollback-inventory.v3"
ROLLBACK_MIGRATION_HEAD_V3 = "0053_p1_recovery_rollback_v3"
ROLLBACK_VERIFIER_ABI_V4 = "salience.p1-recovery-rollback-verifier.v4"
ROLLBACK_INVENTORY_SCHEMA_V4 = "salience.p1-recovery-rollback-inventory.v4"
ROLLBACK_MIGRATION_HEAD_V4 = "0055_p1_recovery_open_rollback_v4"
ROLLBACK_VERIFIER_ABI_V5 = "salience.p1-recovery-rollback-verifier.v5"
ROLLBACK_INVENTORY_SCHEMA_V5 = "salience.p1-recovery-rollback-inventory.v5"
ROLLBACK_MIGRATION_HEAD_V5 = "0058_p1_preclaim_rollback_v5"
ROLLBACK_VERIFIER_ABI_V6 = "salience.p1-recovery-rollback-verifier.v6"
ROLLBACK_INVENTORY_SCHEMA_V6 = "salience.p1-recovery-rollback-inventory.v6"
ROLLBACK_MIGRATION_HEAD_V6 = "0059_p1_claimed_reserved_opening"
ROLLBACK_VERIFIER_ABI_V7 = "salience.p1-recovery-rollback-verifier.v7"
ROLLBACK_INVENTORY_SCHEMA_V7 = "salience.p1-recovery-rollback-inventory.v7"
ROLLBACK_MIGRATION_HEAD_V7 = "0060_p1_claimed_reissue_fence"
ROLLBACK_VERIFIER_ABI_V8 = "salience.p1-recovery-rollback-verifier.v8"
ROLLBACK_INVENTORY_SCHEMA_V8 = "salience.p1-recovery-rollback-inventory.v8"
ROLLBACK_MIGRATION_HEAD_V8 = "0061_p1_claimed_closure_evidence"
ROLLBACK_VERIFIER_ABI_V9 = "salience.p1-recovery-rollback-verifier.v9"
ROLLBACK_INVENTORY_SCHEMA_V9 = "salience.p1-recovery-rollback-inventory.v9"
ROLLBACK_MIGRATION_HEAD_V9 = "0062_p1_claimed_successor_stage"
ROLLBACK_VERIFIER_ABI_V10 = "salience.p1-recovery-rollback-verifier.v10"
ROLLBACK_INVENTORY_SCHEMA_V10 = "salience.p1-recovery-rollback-inventory.v10"
ROLLBACK_MIGRATION_HEAD_V10 = "0063_p1_claimed_successor_issue"
ROLLBACK_VERIFIER_ABI_V11 = "salience.p1-recovery-rollback-verifier.v11"
ROLLBACK_INVENTORY_SCHEMA_V11 = "salience.p1-recovery-rollback-inventory.v11"
ROLLBACK_MIGRATION_HEAD_V11 = "0064_p1_claimed_successor_claim"
ROLLBACK_VERIFIER_ABI_V12 = "salience.p1-recovery-rollback-verifier.v12"
ROLLBACK_INVENTORY_SCHEMA_V12 = "salience.p1-recovery-rollback-inventory.v12"
ROLLBACK_MIGRATION_HEAD_V12 = "0065_p1_claimed_successor_send"
ROLLBACK_VERIFIER_ABI_V13 = "salience.p1-recovery-rollback-verifier.v13"
ROLLBACK_INVENTORY_SCHEMA_V13 = "salience.p1-recovery-rollback-inventory.v13"
ROLLBACK_MIGRATION_HEAD_V13 = "0066_avatar_inventory"
ROLLBACK_VERIFIER_ABI_V14 = "salience.p1-recovery-rollback-verifier.v14"
ROLLBACK_INVENTORY_SCHEMA_V14 = "salience.p1-recovery-rollback-inventory.v14"
ROLLBACK_MIGRATION_HEAD_V14 = "0067_base_contract"
_CLAIMED_CLOSURE_SCHEMA = "salience.p1-claimed-publication-closure.v1"
_CLAIMED_CLOSURES = "claimed_publication_closures"
_CLAIMED_CLOSURE_UUID_KEYS = frozenset({
    "work_id", "workspace_id", "case_id", "operation_id", "permit_id", "claim_id",
    "environment_id", "barrier_id", "closure_id", "policy_decision_id", "route_decision_id",
})
_CLAIMED_CLOSURE_KEYS = _CLAIMED_CLOSURE_UUID_KEYS | {
    "schema_version", "generation", "case_revision", "request_fingerprint", "namespace", "signer_sha256",
    "signature_hex", "recorded_at", "authority_expires_at",
}
_REASON_KEYS = ("expired_permit_receipt", "published_during_cancel")
_INVENTORY_ARRAYS = {
    "source_identities": "source_identities",
    "enrollments": "v4_production_intent_enrollments",
    "recovery_work": "v4_production_recovery_work",
    "recovery_events": "v4_production_recovery_events",
    "fixture_holds": "v4_legacy_publication_recovery_holds",
    "production_permits": "v4_production_effect_permits",
    "production_claims": "v4_production_effect_permit_claims",
    "production_current_pointers": "v4_production_current_dispatch",
    "schedule_inventories": "v4_production_schedule_inventories",
    "schedule_members": "v4_production_schedule_inventory_members",
    "schedule_pages": "v4_production_schedule_inventory_pages",
    "schedule_bindings": "v4_production_schedule_source_bindings",
    "schedule_approvals": "schedule_binding_approvals",
    "production_liabilities": "production_liabilities",
    "route_claims": "route_claims",
    "blockers": None,
}
_INVENTORY_KEYS = frozenset(
    {
        "schema_version",
        "migration_head",
        "workspace_id",
        "complete",
        "relation_counts",
        *_INVENTORY_ARRAYS,
        "reason_counts",
    }
)
_RELATION_COUNT_KEYS = frozenset(
    relation for relation in _INVENTORY_ARRAYS.values() if relation is not None
)
_CASE_OPENING_KEYS = frozenset({
    "schema_version", "command_id", "case_id", "work_id", "alert_event_id", "workspace_id", "goal_id",
    "intent_id", "cycle_id", "context_id", "operation_id", "actor_id", "action", "resulting_revision",
    "state", "kind", "failure_class", "eligibility_revision", "generation", "request_fingerprint",
    "permit_id", "claim_id", "external_effect_id", "evidence_state", "request", "authorization",
})
_CASE_OPENING_REQUEST_KEYS = frozenset({
    "workspace_id", "actor_id", "intent_id", "cycle_id", "context_id", "operation_id",
    "eligibility_revision", "generation", "request_fingerprint", "deadline", "idempotency_key",
})
_CASE_OPENING_AUTHORIZATION_KEYS = frozenset({
    "policy_decision_id", "policy_version_id", "policy_document_hash", "stage_decision_id", "route_decision_id",
    "route_id", "slot_id", "fencing_epoch", "workspace_stop_revision", "goal_stop_revision", "actor_revision",
    "expires_at", "recipient_profile_revision", "retry_policy_revision", "alert_policy_sha256",
})


_PRECLAIM_OPENING_KEYS = _CASE_OPENING_KEYS | {
    "opening_kind", "approval_request_id", "publication_request_id", "publication_plan_id",
    "publication_attempt_id", "job_id", "workflow_id", "workflow_run_id",
    "provider_idempotency_key", "budget_reservation_id",
}


class RecoveryRollbackVerificationError(RuntimeError):
    """The complete workspace, route, or Temporal readback cannot be trusted."""


@dataclass(frozen=True, slots=True)
class RecoveryRollbackRouteClaimV2:
    route_id: UUID
    slot_id: UUID
    owner_id: UUID
    fencing_epoch: int
    route_manifest_sha256: str
    artifact_lock_sha256: str


@dataclass(frozen=True, slots=True)
class RecoveryRollbackTemporalReadbackV2:
    route_id: UUID
    slot_id: UUID
    owner_id: UUID
    fencing_epoch: int
    route_manifest_sha256: str
    artifact_lock_sha256: str
    temporal_endpoint_id: str
    namespace: str
    task_queue: str
    registered_workflow_types: tuple[str, ...]
    registered_activity_types: tuple[str, ...]
    poller_count: int
    active_task_count: int
    complete: bool


@dataclass(frozen=True, slots=True)
class RecoveryRollbackInventoryV2:
    workspace_id: UUID
    migration_head: str
    digest: str
    inventory: Mapping[str, Any]
    route_claims: tuple[RecoveryRollbackRouteClaimV2, ...]
    fixture_liabilities: tuple[Mapping[str, Any], ...]
    temporal_readbacks: tuple[RecoveryRollbackTemporalReadbackV2, ...] = ()
    readback_digest: str | None = None

    @property
    def reason_counts(self) -> Mapping[str, Mapping[str, int]]:
        return self.inventory["reason_counts"]


def _canonical_bytes(value: object) -> bytes:
    return (
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def _uuid(value: object, field: str) -> UUID:
    if not isinstance(value, str):
        raise RecoveryRollbackVerificationError(f"inventory {field} UUID is missing")
    try:
        parsed = UUID(value)
    except (TypeError, ValueError, AttributeError) as error:
        raise RecoveryRollbackVerificationError(
            f"inventory {field} UUID is malformed"
        ) from error
    if str(parsed) != value:
        raise RecoveryRollbackVerificationError(
            f"inventory {field} UUID is not canonical"
        )
    return parsed


def _digest(value: object, field: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise RecoveryRollbackVerificationError(
            f"inventory {field} must be lowercase SHA-256"
        )
    return value


def validate_recovery_rollback_inventory_v2(
    inventory: object, *, workspace_id: UUID
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    """Validate the exact SQL envelope before treating any empty set as complete."""
    if not isinstance(inventory, dict) or set(inventory) != _INVENTORY_KEYS:
        raise RecoveryRollbackVerificationError(
            "rollback inventory envelope is incomplete or contains unknown fields"
        )
    if (
        inventory["schema_version"] != ROLLBACK_INVENTORY_SCHEMA_V2
        or inventory["migration_head"] != ROLLBACK_MIGRATION_HEAD_V2
        or inventory["workspace_id"] != str(workspace_id)
        or inventory["complete"] is not True
    ):
        raise RecoveryRollbackVerificationError(
            "rollback inventory scope, schema, or migration head does not match"
        )

    relation_counts = inventory["relation_counts"]
    if not isinstance(relation_counts, dict) or set(relation_counts) != _RELATION_COUNT_KEYS:
        raise RecoveryRollbackVerificationError(
            "rollback inventory relation counts are incomplete"
        )
    for array_name, relation_name in _INVENTORY_ARRAYS.items():
        value = inventory[array_name]
        if not isinstance(value, list):
            raise RecoveryRollbackVerificationError(
                f"rollback inventory relation {array_name} is unavailable"
            )
        if relation_name is not None:
            observed = relation_counts.get(relation_name)
            if type(observed) is not int or observed < 0 or observed != len(value):
                raise RecoveryRollbackVerificationError(
                    f"rollback inventory relation {relation_name} is partial"
                )

    reasons = inventory["reason_counts"]
    if not isinstance(reasons, dict) or set(reasons) != set(_REASON_KEYS):
        raise RecoveryRollbackVerificationError(
            "rollback inventory must query both hold reasons"
        )
    for reason in _REASON_KEYS:
        counts = reasons[reason]
        if not isinstance(counts, dict) or set(counts) != {
            "production_work",
            "fixture_holds",
        }:
            raise RecoveryRollbackVerificationError(
                f"rollback inventory count is incomplete for {reason}"
            )
        if any(type(counts[key]) is not int or counts[key] < 0 for key in counts):
            raise RecoveryRollbackVerificationError(
                f"rollback inventory count is invalid for {reason}"
            )
    if not isinstance(inventory["blockers"], list):
        raise RecoveryRollbackVerificationError("rollback blocker set is unavailable")
    if inventory["blockers"]:
        raise RecoveryRollbackVerificationError(
            "rollback inventory contains unresolved blockers: "
                + json.dumps(inventory["blockers"], sort_keys=True, default=str)
        )

    source_identity_key = []
    for row in inventory["source_identities"]:
        if not isinstance(row, dict) or not {
            "source_kind",
            "source_id",
            "source_revision",
            "workspace_id",
        } <= set(row):
            raise RecoveryRollbackVerificationError(
                "rollback source identity is incomplete"
            )
        if row["workspace_id"] != str(workspace_id):
            raise RecoveryRollbackVerificationError(
                "rollback source identity is outside workspace scope"
            )
        source_id = _uuid(row["source_id"], "source identity source_id")
        revision = row["source_revision"]
        if type(revision) is not int or revision < 1:
            raise RecoveryRollbackVerificationError(
                "rollback source identity revision is invalid"
            )
        if not isinstance(row["source_kind"], str) or not row["source_kind"]:
            raise RecoveryRollbackVerificationError(
                "rollback source identity kind is invalid"
            )
        source_identity_key.append(
            (row["source_kind"], str(source_id), revision)
        )
    if source_identity_key != sorted(source_identity_key):
        raise RecoveryRollbackVerificationError(
            "rollback source identities are not deterministically ordered"
        )

    claims: dict[tuple[UUID, UUID], RecoveryRollbackRouteClaimV2] = {}
    for row in inventory["route_claims"]:
        if not isinstance(row, dict) or set(row) != {
            "source_kind",
            "workspace_id",
            "route_id",
            "slot_id",
            "owner_id",
            "fencing_epoch",
            "route_manifest_sha256",
            "artifact_lock_sha256",
        }:
            raise RecoveryRollbackVerificationError("route claim row is incomplete")
        if row["workspace_id"] != str(workspace_id) or not isinstance(
            row["source_kind"], str
        ):
            raise RecoveryRollbackVerificationError("route claim is outside workspace scope")
        epoch = row["fencing_epoch"]
        if type(epoch) is not int or epoch < 1:
            raise RecoveryRollbackVerificationError("route claim fencing epoch is invalid")
        claim = RecoveryRollbackRouteClaimV2(
            route_id=_uuid(row["route_id"], "route_id"),
            slot_id=_uuid(row["slot_id"], "slot_id"),
            owner_id=_uuid(row["owner_id"], "owner_id"),
            fencing_epoch=epoch,
            route_manifest_sha256=_digest(
                row["route_manifest_sha256"], "route_manifest_sha256"
            ),
            artifact_lock_sha256=_digest(
                row["artifact_lock_sha256"], "artifact_lock_sha256"
            ),
        )
        key = (claim.route_id, claim.slot_id)
        prior = claims.get(key)
        if prior is not None and prior != claim:
            raise RecoveryRollbackVerificationError(
                "workspace route claims disagree for the same route slot"
            )
        claims[key] = claim
    return tuple(claims[key] for key in sorted(claims, key=lambda key: (str(key[0]), str(key[1]))))


def read_p1_recovery_rollback_inventory_v2(
    database_url: str, *, workspace_id: UUID
) -> RecoveryRollbackInventoryV2:
    """Read and validate the exact workspace inventory in one read-only snapshot."""
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V2,
        "SELECT public.v4_p1_recovery_rollback_inventory_v2(%s)",
        validate_recovery_rollback_inventory_v2,
    )


def validate_recovery_rollback_inventory_v3(
    inventory: object, *, workspace_id: UUID
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    if (
        not isinstance(inventory, dict)
        or set(inventory) != _INVENTORY_KEYS | {"case_lineage"}
        or inventory["schema_version"] != ROLLBACK_INVENTORY_SCHEMA_V3
        or inventory["migration_head"] != ROLLBACK_MIGRATION_HEAD_V3
    ):
        raise RecoveryRollbackVerificationError("rollback v3 inventory envelope is incomplete")
    lineage = inventory["case_lineage"]
    counts = inventory["relation_counts"]
    if (
        not isinstance(lineage, list)
        or not isinstance(counts, dict)
        or type(counts.get("production_case_lineage")) is not int
        or counts["production_case_lineage"] != len(lineage)
    ):
        raise RecoveryRollbackVerificationError("rollback case lineage inventory is partial")
    common = {key: inventory[key] for key in _INVENTORY_KEYS}
    common["schema_version"] = ROLLBACK_INVENTORY_SCHEMA_V2
    common["migration_head"] = ROLLBACK_MIGRATION_HEAD_V2
    common["relation_counts"] = {key: value for key, value in counts.items() if key != "production_case_lineage"}
    routes = validate_recovery_rollback_inventory_v2(common, workspace_id=workspace_id)
    case_work = {
        item["work_id"]: item
        for item in inventory["recovery_work"]
        if isinstance(item, dict) and item.get("source_discriminant") == "cycle_case"
    }
    seen = set()
    for record in lineage:
        if not isinstance(record, dict) or set(record) != {
            "work_id", "case_id", "source_revision", "current_revision", "current_state",
            "command_receipts", "archive",
        }:
            raise RecoveryRollbackVerificationError("rollback case lineage record is incomplete")
        work_id = str(_uuid(record["work_id"], "case lineage work_id"))
        work = case_work.get(work_id)
        if (
            work is None or work_id in seen
            or record["case_id"] != work["source_id"]
            or work["workspace_id"] != str(workspace_id)
            or type(record["source_revision"]) is not int
            or record["source_revision"] != work["source_revision"]
            or type(record["current_revision"]) is not int
            or record["current_revision"] < record["source_revision"]
            or not isinstance(record["command_receipts"], list)
            or len(record["command_receipts"]) != record["current_revision"] - record["source_revision"]
        ):
            raise RecoveryRollbackVerificationError("rollback case lineage differs from the workspace source")
        seen.add(work_id)
    if seen != case_work.keys():
        raise RecoveryRollbackVerificationError("rollback case lineage omits a bound source")
    return routes


def read_p1_recovery_rollback_inventory_v3(
    database_url: str, *, workspace_id: UUID
) -> RecoveryRollbackInventoryV2:
    """Read workspace inventory including authenticated case command lineage."""
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V3,
        "SELECT public.v4_p1_recovery_rollback_inventory_v3(%s)",
        validate_recovery_rollback_inventory_v3,
    )


def validate_recovery_rollback_inventory_v4(
    inventory: object, *, workspace_id: UUID
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    if (
        not isinstance(inventory, dict)
        or set(inventory) != _INVENTORY_KEYS | {"case_lineage", "opening_receipts"}
        or inventory["schema_version"] != ROLLBACK_INVENTORY_SCHEMA_V4
        or inventory["migration_head"] != ROLLBACK_MIGRATION_HEAD_V4
    ):
        raise RecoveryRollbackVerificationError("rollback v4 inventory envelope is incomplete")
    receipts = inventory["opening_receipts"]
    counts = inventory["relation_counts"]
    if (
        not isinstance(receipts, list) or not isinstance(counts, dict)
        or type(counts.get("production_case_opening_receipts")) is not int
        or counts["production_case_opening_receipts"] != len(receipts)
    ):
        raise RecoveryRollbackVerificationError("rollback case opening inventory is partial")
    common = {key: value for key, value in inventory.items() if key != "opening_receipts"}
    common["schema_version"] = ROLLBACK_INVENTORY_SCHEMA_V3
    common["migration_head"] = ROLLBACK_MIGRATION_HEAD_V3
    common["relation_counts"] = {
        key: value for key, value in counts.items() if key != "production_case_opening_receipts"
    }
    routes = validate_recovery_rollback_inventory_v3(common, workspace_id=workspace_id)
    permits = {row["permit_id"]: row for row in inventory["production_permits"]}
    claims = {row["claim_id"]: row for row in inventory["production_claims"]}
    events = {row["event_id"]: row for row in inventory["recovery_events"]}
    expected = {}
    for work in inventory["recovery_work"]:
        if not isinstance(work, dict) or "opening_command_id" not in work:
            raise RecoveryRollbackVerificationError("rollback work omits opening provenance")
        if work["opening_command_id"] is not None:
            _uuid(work["opening_command_id"], "opening command_id")
            expected[work["work_id"]] = work
    for receipt in receipts:
        if (not isinstance(receipt, dict) or receipt.keys() != _CASE_OPENING_KEYS
                or not isinstance(receipt["work_id"], str)):
            raise RecoveryRollbackVerificationError("rollback case opening receipt is incomplete")
        work = expected.pop(receipt["work_id"], None)
        if (
            work is None or work["source_discriminant"] != "cycle_case"
            or receipt["command_id"] != work["opening_command_id"]
            or receipt["case_id"] != work["source_id"]
            or receipt["workspace_id"] != str(workspace_id)
            or receipt["actor_id"] != work["owner_id"]
            or receipt["failure_class"] != work["reason"]
            or any(receipt[key] != work[key] for key in (
                "goal_id", "intent_id", "cycle_id", "context_id", "operation_id", "state",
                "eligibility_revision", "request_fingerprint",
            ))
            or receipt["schema_version"] != "salience.p1-production-recovery-case-opening.v1"
            or receipt["action"] != "open" or receipt["kind"] != "reconciliation"
            or type(receipt["resulting_revision"]) is not int or receipt["resulting_revision"] != 1
            or type(receipt["generation"]) is not int or receipt["generation"] < 1
            or receipt["evidence_state"] not in ("submitting", "unknown")
            or not isinstance(receipt["request"], dict) or not isinstance(receipt["authorization"], dict)
        ):
            raise RecoveryRollbackVerificationError("rollback case opening receipt differs from its source")
        for key in ("permit_id", "claim_id", "external_effect_id", "alert_event_id"):
            _uuid(receipt[key], f"opening {key}")
        request, decision = receipt["request"], receipt["authorization"]
        permit = permits.get(receipt["permit_id"], {})
        claim = claims.get(receipt["claim_id"], {})
        alert = events.get(receipt["alert_event_id"], {})
        material_keys = ("operation_id", "generation")
        if (
            request.keys() != _CASE_OPENING_REQUEST_KEYS
            or decision.keys() != _CASE_OPENING_AUTHORIZATION_KEYS
            or any(request[key] != receipt[key] for key in _CASE_OPENING_REQUEST_KEYS & _CASE_OPENING_KEYS)
            or any(permit.get(key) != receipt[key] or claim.get(key) != receipt[key] for key in material_keys)
            or claim.get("permit_id") != receipt["permit_id"]
            or permit.get("request_snapshot", {}).get("external_effect_id") != receipt["external_effect_id"]
            or alert.get("event_kind") != "alert_intent" or alert.get("work_id") != receipt["work_id"]
            or alert.get("policy_decision_id") != decision["policy_decision_id"]
        ):
            raise RecoveryRollbackVerificationError("rollback case opening authority or linked evidence differs")
    if expected:
        raise RecoveryRollbackVerificationError("rollback case opening inventory omits a bound source")
    return routes


def read_p1_recovery_rollback_inventory_v4(
    database_url: str, *, workspace_id: UUID
) -> RecoveryRollbackInventoryV2:
    """Read workspace inventory including canonical case-opening provenance."""
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V4,
        "SELECT public.v4_p1_recovery_rollback_inventory_v4(%s)",
        validate_recovery_rollback_inventory_v4,
    )


def validate_recovery_rollback_inventory_v5(
    inventory: object, *, workspace_id: UUID,
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    if (
        not isinstance(inventory, dict)
        or set(inventory) != _INVENTORY_KEYS | {"case_lineage", "opening_receipts", "preclaim_lineage"}
        or inventory["schema_version"] != ROLLBACK_INVENTORY_SCHEMA_V5
        or inventory["migration_head"] != ROLLBACK_MIGRATION_HEAD_V5
    ):
        raise RecoveryRollbackVerificationError("rollback v5 inventory envelope is incomplete")
    lineage = inventory["preclaim_lineage"]
    counts = inventory["relation_counts"]
    if (
        not isinstance(lineage, list) or not isinstance(counts, dict)
        or type(counts.get("production_preclaim_lineage")) is not int
        or counts["production_preclaim_lineage"] != len(lineage)
    ):
        raise RecoveryRollbackVerificationError("rollback preclaim inventory is incomplete")
    def indexed(relation: str, id_field: str) -> dict:
        indexed_rows = {}
        rows = inventory[relation]
        if not isinstance(rows, list):
            raise RecoveryRollbackVerificationError(f"rollback {relation} is unavailable")
        for row in rows:
            if not isinstance(row, dict):
                raise RecoveryRollbackVerificationError(f"rollback {relation} contains an incomplete row")
            identity = str(_uuid(row.get(id_field), id_field))
            if identity in indexed_rows:
                raise RecoveryRollbackVerificationError(f"rollback {relation} contains a duplicate row")
            indexed_rows[identity] = row
        return indexed_rows

    work_rows = indexed("recovery_work", "work_id")
    events = indexed("recovery_events", "event_id")
    permits = indexed("production_permits", "permit_id")
    pointers = indexed("production_current_pointers", "operation_id")
    claims = indexed("production_claims", "claim_id")
    claimed_permits = {row.get("permit_id") for row in claims.values() if isinstance(row.get("permit_id"), str)}
    accepted_work = set()
    accepted_proofs = set()
    for item in lineage:
        if not isinstance(item, dict) or set(item) != {"opening", "renewal"}:
            raise RecoveryRollbackVerificationError("rollback preclaim lineage is incomplete")
        opening = item["opening"]
        if not isinstance(opening, dict) or opening.keys() != _PRECLAIM_OPENING_KEYS:
            raise RecoveryRollbackVerificationError("rollback preclaim opening is incomplete")
        work_id = str(_uuid(opening["work_id"], "preclaim work ID"))
        work = work_rows.get(work_id, {})
        original_id = str(_uuid(opening["permit_id"], "preclaim predecessor permit"))
        original = permits.get(original_id, {})
        operation = str(_uuid(opening["operation_id"], "preclaim operation ID"))
        pointer = pointers.get(operation, {})
        alert = events.get(str(_uuid(opening["alert_event_id"], "preclaim alert ID")), {})
        request = opening["request"]
        decision = opening["authorization"]
        original_snapshot = original.get("request_snapshot")
        if (
            work_id in accepted_work or opening["workspace_id"] != str(workspace_id)
            or opening["schema_version"] != "salience.p1-production-preclaim-case-opening.v1"
            or opening.get("opening_kind") != "expired_unclaimed_permit"
            or opening["command_id"] != work.get("opening_command_id")
            or opening["case_id"] != work.get("source_id") or opening["claim_id"] is not None
            or opening["actor_id"] != work.get("owner_id")
            or opening["failure_class"] != work.get("reason")
            or any(opening[key] != work.get(key) for key in (
                "goal_id", "intent_id", "cycle_id", "context_id", "operation_id", "state",
                "eligibility_revision", "request_fingerprint",
            ))
            or opening["action"] != "open" or opening["kind"] != "manual_review"
            or opening["state"] != "awaiting_review" or opening["evidence_state"] != "planned"
            or type(opening["generation"]) is not int or opening["generation"] != 1
            or type(opening["resulting_revision"]) is not int or opening["resulting_revision"] != 1
            or opening["operation_id"] != original.get("operation_id")
            or original.get("generation") != 1 or original_id in claimed_permits
            or not isinstance(original_snapshot, dict)
            or any(opening[key] != original_snapshot.get(key) for key in (
                "publication_request_id", "publication_plan_id", "publication_attempt_id",
                "external_effect_id", "job_id", "workflow_id", "workflow_run_id", "budget_reservation_id",
            ))
            or original.get("approval_request_id") != opening["approval_request_id"]
            or pointer.get("idempotency_key") != opening["provider_idempotency_key"]
            or alert.get("work_id") != work_id or alert.get("event_kind") != "alert_intent"
            or not isinstance(request, dict)
            or request.keys() != _CASE_OPENING_REQUEST_KEYS | {"opening_kind", "permit_id"}
            or any(request[key] != opening[key] for key in request.keys() & opening.keys())
            or not isinstance(decision, dict) or decision.keys() != _CASE_OPENING_AUTHORIZATION_KEYS
            or alert.get("policy_decision_id") != decision["policy_decision_id"]
        ):
            raise RecoveryRollbackVerificationError("rollback preclaim opening differs from its source")
        accepted_work.add(work_id)
        renewal = item["renewal"]
        if renewal is None:
            if pointer.get("current_permit_id") != original_id or pointer.get("generation") != 1:
                raise RecoveryRollbackVerificationError("rollback preclaim inventory omits a renewal proof")
            continue
        if not isinstance(renewal, dict):
            raise RecoveryRollbackVerificationError("rollback preclaim renewal is incomplete")
        proof_id = str(_uuid(renewal.get("event_id"), "preclaim proof ID"))
        payload = renewal.get("payload")
        if (
            proof_id in accepted_proofs or renewal != events.get(proof_id)
            or renewal.get("event_kind") != "preclaim_permit_resume" or renewal.get("work_id") != work_id
            or not isinstance(payload, dict) or payload.get("predecessor_permit_id") != original_id
            or payload.get("opening_command_id") != opening["command_id"]
            or payload.get("schema_version") != "salience.p1-preclaim-permit-resume.v1"
            or payload.get("operation_id") != operation or payload.get("work_id") != work_id
            or payload.get("approval_request_id") != opening["approval_request_id"]
        ):
            raise RecoveryRollbackVerificationError("rollback preclaim renewal differs from its source")
        accepted_proofs.add(proof_id)
        successor_id = str(_uuid(payload.get("successor_permit_id"), "preclaim successor permit"))
        successor = permits.get(successor_id, {})
        if (
            successor.get("generation") != 2 or successor.get("operation_id") != operation
            or successor.get("recovery_command_id") != proof_id
            or successor.get("approval_request_id") != opening["approval_request_id"]
            or successor.get("route_fence_decision_id") != payload.get("route_decision_id")
            or pointer.get("generation") != 2 or pointer.get("current_permit_id") != successor_id
        ):
            raise RecoveryRollbackVerificationError("rollback preclaim successor differs from its proof")
    if accepted_proofs != {key for key, row in events.items() if row.get("event_kind") == "preclaim_permit_resume"}:
        raise RecoveryRollbackVerificationError("rollback preclaim lineage omits a renewal proof")
    legacy = {key: value for key, value in inventory.items() if key != "preclaim_lineage"}
    legacy["schema_version"] = ROLLBACK_INVENTORY_SCHEMA_V4
    legacy["migration_head"] = ROLLBACK_MIGRATION_HEAD_V4
    legacy["relation_counts"] = {key: value for key, value in counts.items() if key != "production_preclaim_lineage"}
    legacy["recovery_work"] = [
        row | {"opening_command_id": None} if isinstance(row, dict) and row.get("work_id") in accepted_work else row
        for row in inventory["recovery_work"]
    ]
    return validate_recovery_rollback_inventory_v4(legacy, workspace_id=workspace_id)


def read_p1_recovery_rollback_inventory_v5(
    database_url: str, *, workspace_id: UUID,
) -> RecoveryRollbackInventoryV2:
    """Read workspace inventory including approved preclaim permit recovery."""
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V5,
        "SELECT public.v4_p1_recovery_rollback_inventory_v5(%s)",
        validate_recovery_rollback_inventory_v5,
    )


def validate_recovery_rollback_inventory_v6(
    inventory: object, *, workspace_id: UUID,
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    if (
        not isinstance(inventory, dict)
        or inventory.get("schema_version") != ROLLBACK_INVENTORY_SCHEMA_V6
        or inventory.get("migration_head") != ROLLBACK_MIGRATION_HEAD_V6
    ):
        raise RecoveryRollbackVerificationError("rollback v6 inventory envelope is incomplete")
    return validate_recovery_rollback_inventory_v5(
        inventory | {"schema_version": ROLLBACK_INVENTORY_SCHEMA_V5, "migration_head": ROLLBACK_MIGRATION_HEAD_V5},
        workspace_id=workspace_id,
    )


def read_p1_recovery_rollback_inventory_v6(
    database_url: str, *, workspace_id: UUID,
) -> RecoveryRollbackInventoryV2:
    """Read claimed and preclaim opening evidence at the exact reserved-plan revision."""
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V6,
        "SELECT public.v4_p1_recovery_rollback_inventory_v6(%s)",
        validate_recovery_rollback_inventory_v6,
    )


def validate_recovery_rollback_inventory_v7(
    inventory: object, *, workspace_id: UUID,
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    if (
        not isinstance(inventory, dict)
        or inventory.get("schema_version") != ROLLBACK_INVENTORY_SCHEMA_V7
        or inventory.get("migration_head") != ROLLBACK_MIGRATION_HEAD_V7
    ):
        raise RecoveryRollbackVerificationError("rollback v7 inventory envelope is incomplete")
    return validate_recovery_rollback_inventory_v6(
        inventory | {"schema_version": ROLLBACK_INVENTORY_SCHEMA_V6, "migration_head": ROLLBACK_MIGRATION_HEAD_V6},
        workspace_id=workspace_id,
    )


def read_p1_recovery_rollback_inventory_v7(
    database_url: str, *, workspace_id: UUID,
) -> RecoveryRollbackInventoryV2:
    """Read the exact inventory including unqualified claimed successor evidence."""
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V7,
        "SELECT public.v4_p1_recovery_rollback_inventory_v7(%s)",
        validate_recovery_rollback_inventory_v7,
    )


def validate_recovery_rollback_inventory_v8(
    inventory: object, *, workspace_id: UUID,
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    if (
        not isinstance(inventory, dict)
        or inventory.get("schema_version") != ROLLBACK_INVENTORY_SCHEMA_V8
        or inventory.get("migration_head") != ROLLBACK_MIGRATION_HEAD_V8
    ):
        raise RecoveryRollbackVerificationError("rollback v8 inventory envelope is incomplete")
    closures = inventory.get(_CLAIMED_CLOSURES)
    counts = inventory.get("relation_counts")
    if (
        not isinstance(closures, list) or not isinstance(counts, dict)
        or type(counts.get(_CLAIMED_CLOSURES)) is not int
        or counts[_CLAIMED_CLOSURES] != len(closures)
    ):
        raise RecoveryRollbackVerificationError("rollback claimed closure inventory is incomplete")
    legacy = {key: value for key, value in inventory.items() if key != _CLAIMED_CLOSURES}
    legacy["schema_version"] = ROLLBACK_INVENTORY_SCHEMA_V7
    legacy["migration_head"] = ROLLBACK_MIGRATION_HEAD_V7
    legacy["relation_counts"] = {key: value for key, value in counts.items() if key != _CLAIMED_CLOSURES}
    routes = validate_recovery_rollback_inventory_v7(legacy, workspace_id=workspace_id)
    openings = {row["work_id"]: row for row in inventory["opening_receipts"]}
    permits = {row["permit_id"]: row for row in inventory["production_permits"]}
    seen_claims = set()
    seen_closures = set()
    for closure in closures:
        if not isinstance(closure, dict) or closure.keys() != _CLAIMED_CLOSURE_KEYS:
            raise RecoveryRollbackVerificationError("rollback claimed closure receipt is incomplete")
        for key in _CLAIMED_CLOSURE_UUID_KEYS:
            _uuid(closure[key], f"claimed closure {key}")
        for key in ("request_fingerprint", "signer_sha256"):
            _digest(closure[key], f"claimed closure {key}")
        signature = closure["signature_hex"]
        if not isinstance(signature, str) or len(signature) != 128:
            raise RecoveryRollbackVerificationError("rollback claimed closure signature is malformed")
        _digest(signature[:64], "claimed closure signature encoding")
        _digest(signature[64:], "claimed closure signature encoding")
        try:
            recorded = datetime.fromisoformat(closure["recorded_at"])
            expiry = datetime.fromisoformat(closure["authority_expires_at"])
        except (TypeError, ValueError) as error:
            raise RecoveryRollbackVerificationError("rollback claimed closure times are malformed") from error
        namespace = closure["namespace"]
        claim = closure["claim_id"]
        opening = openings.get(closure["work_id"], {})
        if (
            closure["schema_version"] != _CLAIMED_CLOSURE_SCHEMA
            or closure["workspace_id"] != str(workspace_id)
            or type(closure["generation"]) is not int or closure["generation"] != 1
            or type(closure["case_revision"]) is not int
            or closure["case_revision"] != opening.get("resulting_revision")
            or not isinstance(namespace, str) or not 1 <= len(namespace) <= 512 or not namespace.isprintable()
            or recorded.utcoffset() is None or expiry.utcoffset() is None or recorded >= expiry
            or claim in seen_claims
            or closure["environment_id"] != permits.get(closure["permit_id"], {}).get("environment_id")
            or any(closure[key] != opening.get(key) for key in (
                "case_id", "operation_id", "permit_id", "claim_id", "generation", "request_fingerprint",
            ))
        ):
            raise RecoveryRollbackVerificationError("rollback claimed closure differs from its source")
        proof_identity = (closure["environment_id"], namespace, closure["barrier_id"], closure["closure_id"])
        if proof_identity in seen_closures:
            raise RecoveryRollbackVerificationError("rollback claimed closure identity is duplicated")
        seen_claims.add(claim)
        seen_closures.add(proof_identity)
    return routes


def read_p1_recovery_rollback_inventory_v8(
    database_url: str, *, workspace_id: UUID,
) -> RecoveryRollbackInventoryV2:
    """Read protected claimed closure evidence and its canonical lineage."""
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V8,
        "SELECT public.v4_p1_recovery_rollback_inventory_v8(%s)",
        validate_recovery_rollback_inventory_v8,
    )


def validate_recovery_rollback_inventory_v9(
    inventory: object, *, workspace_id: UUID,
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    relation = "claimed_successor_stages"
    if (
        not isinstance(inventory, dict)
        or inventory.get("schema_version") != ROLLBACK_INVENTORY_SCHEMA_V9
        or inventory.get("migration_head") != ROLLBACK_MIGRATION_HEAD_V9
    ):
        raise RecoveryRollbackVerificationError("rollback v9 inventory envelope is incomplete")
    stages, counts = inventory.get(relation), inventory.get("relation_counts")
    if (
        not isinstance(stages, list) or not isinstance(counts, dict)
        or type(counts.get(relation)) is not int or counts[relation] != len(stages)
    ):
        raise RecoveryRollbackVerificationError("rollback claimed successor stage inventory is incomplete")
    legacy = {key: value for key, value in inventory.items() if key != relation}
    legacy["schema_version"] = ROLLBACK_INVENTORY_SCHEMA_V8
    legacy["migration_head"] = ROLLBACK_MIGRATION_HEAD_V8
    legacy["relation_counts"] = {key: value for key, value in counts.items() if key != relation}
    routes = validate_recovery_rollback_inventory_v8(legacy, workspace_id=workspace_id)

    receipts = {row["work_id"]: row for row in inventory["claimed_publication_closures"]}
    permits = {row["permit_id"]: row for row in inventory["production_permits"]}
    uuid_keys = {
        "work_id", "workspace_id", "case_id", "operation_id", "permit_id", "claim_id",
        "command_id", "closure_id", "decision_id", "route_decision_id",
    }
    revision_keys = {"case_revision", "workspace_stop_revision", "goal_stop_revision"}
    seen_work, seen_commands = set(), set()
    for stage in stages:
        if not isinstance(stage, dict) or stage.keys() != uuid_keys | revision_keys | {
            "schema_version", "workflow_namespace", "workflow_id", "run_id", "hold_deadline",
            "expires_at", "recorded_at",
        }:
            raise RecoveryRollbackVerificationError("rollback claimed successor stage is incomplete")
        for key in uuid_keys:
            _uuid(stage[key], f"claimed successor stage {key}")
        try:
            times = [datetime.fromisoformat(stage[key]) for key in ("recorded_at", "expires_at", "hold_deadline")]
            if any(value.utcoffset() is None for value in times) or not times[0] < times[1] <= times[2]:
                raise ValueError("invalid stage time bounds")
        except (TypeError, ValueError) as error:
            raise RecoveryRollbackVerificationError("rollback claimed successor stage times are invalid") from error
        receipt = receipts.get(stage["work_id"], {})
        snapshot = permits.get(stage["permit_id"], {}).get("request_snapshot", {})
        if (
            stage["schema_version"] != "salience.p1-claimed-publication-successor-stage.v1"
            or stage["work_id"] in seen_work or stage["command_id"] in seen_commands
            or any(type(stage[key]) is not int or stage[key] < 1 for key in revision_keys)
            or any(stage[key] != receipt.get(key) for key in (
                "workspace_id", "case_id", "operation_id", "permit_id", "claim_id", "closure_id", "case_revision",
            ))
            or stage["workflow_namespace"] != receipt.get("namespace")
            or not isinstance(snapshot, dict)
            or stage["workflow_id"] != snapshot.get("workflow_id")
            or stage["run_id"] != snapshot.get("workflow_run_id")
        ):
            raise RecoveryRollbackVerificationError("rollback claimed successor stage differs from its source")
        seen_work.add(stage["work_id"])
        seen_commands.add(stage["command_id"])
    return routes


def read_p1_recovery_rollback_inventory_v9(
    database_url: str, *, workspace_id: UUID,
) -> RecoveryRollbackInventoryV2:
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V9,
        "SELECT public.v4_p1_recovery_rollback_inventory_v9(%s)",
        validate_recovery_rollback_inventory_v9,
    )


def validate_recovery_rollback_inventory_v10(
    inventory: object, *, workspace_id: UUID,
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    return _validate_successor_issue_inventory(inventory, workspace_id=workspace_id, claimed_permits={})


def _validate_successor_issue_inventory(
    inventory: object, *, workspace_id: UUID, claimed_permits: Mapping[str, str],
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    relation = "claimed_successor_issues"
    if (
        not isinstance(inventory, dict)
        or inventory.get("schema_version") != ROLLBACK_INVENTORY_SCHEMA_V10
        or inventory.get("migration_head") != ROLLBACK_MIGRATION_HEAD_V10
    ):
        raise RecoveryRollbackVerificationError("rollback v10 inventory envelope is incomplete")
    issues, counts = inventory.get(relation), inventory.get("relation_counts")
    if (
        not isinstance(issues, list) or not isinstance(counts, dict)
        or type(counts.get(relation)) is not int or counts[relation] != len(issues)
    ):
        raise RecoveryRollbackVerificationError("rollback claimed successor issue inventory is incomplete")
    legacy = {key: value for key, value in inventory.items() if key != relation}
    legacy["schema_version"] = ROLLBACK_INVENTORY_SCHEMA_V9
    legacy["migration_head"] = ROLLBACK_MIGRATION_HEAD_V9
    legacy["relation_counts"] = {key: value for key, value in counts.items() if key != relation}
    routes = validate_recovery_rollback_inventory_v9(legacy, workspace_id=workspace_id)

    stages = {row["command_id"]: row for row in inventory["claimed_successor_stages"]}
    permits = {row["permit_id"]: row for row in inventory["production_permits"]}
    pointers = {row["operation_id"]: row for row in inventory["production_current_pointers"]}
    lineage_keys = {
        "work_id", "workspace_id", "case_id", "operation_id", "permit_id", "claim_id", "closure_id",
        "case_revision", "workspace_stop_revision", "goal_stop_revision", "workflow_namespace",
        "workflow_id", "run_id",
    }
    ids = {"command_id", "stage_command_id", "decision_id", "route_decision_id", "successor_permit_id"}
    time_keys = ("recorded_at", "permit_expires_at", "expires_at", "hold_deadline")
    seen_stages, seen_successors = set(), set()
    for issue in issues:
        if not isinstance(issue, dict) or issue.keys() != lineage_keys | ids | set(time_keys) | {
            "schema_version", "generation",
        }:
            raise RecoveryRollbackVerificationError("rollback claimed successor issue is incomplete")
        for key in ids:
            _uuid(issue[key], f"claimed successor issue {key}")
        stage = stages.get(issue["stage_command_id"], {})
        successor = permits.get(issue["successor_permit_id"], {})
        pointer = pointers.get(stage.get("operation_id"), {})
        try:
            recorded, permit_expiry, expiry, hold = [datetime.fromisoformat(issue[key]) for key in time_keys]
            if (
                any(value.utcoffset() is None for value in (recorded, permit_expiry, expiry, hold))
                or not recorded < permit_expiry <= expiry
                or hold != datetime.fromisoformat(stage["hold_deadline"])
                or not permit_expiry <= min(hold, datetime.fromisoformat(stage["expires_at"]))
                or datetime.fromisoformat(successor["expires_at"]) != permit_expiry
            ):
                raise ValueError("invalid issue time bounds")
        except (KeyError, TypeError, ValueError) as error:
            raise RecoveryRollbackVerificationError("rollback claimed successor issue times are invalid") from error
        if (
            issue["schema_version"] != "salience.p1-claimed-publication-successor-issue.v1"
            or type(issue["generation"]) is not int or issue["generation"] != 2
            or any(issue[key] != stage.get(key) for key in lineage_keys)
            or issue["stage_command_id"] in seen_stages or issue["successor_permit_id"] in seen_successors
            or successor.get("generation") != 2 or successor.get("operation_id") != stage.get("operation_id")
            or successor.get("route_fence_decision_id") != issue["route_decision_id"]
            or pointer.get("generation") != 2 or pointer.get("current_permit_id") != issue["successor_permit_id"]
            or pointer.get("current_claim_id") != claimed_permits.get(issue["successor_permit_id"])
        ):
            raise RecoveryRollbackVerificationError("rollback claimed successor issue differs from its source")
        seen_stages.add(issue["stage_command_id"])
        seen_successors.add(issue["successor_permit_id"])
    return routes


def read_p1_recovery_rollback_inventory_v10(
    database_url: str, *, workspace_id: UUID,
) -> RecoveryRollbackInventoryV2:
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V10,
        "SELECT public.v4_p1_recovery_rollback_inventory_v10(%s)",
        validate_recovery_rollback_inventory_v10,
    )


def validate_recovery_rollback_inventory_v11(
    inventory: object, *, workspace_id: UUID,
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    relation = "claimed_successor_claims"
    if (
        not isinstance(inventory, dict)
        or inventory.get("schema_version") != ROLLBACK_INVENTORY_SCHEMA_V11
        or inventory.get("migration_head") != ROLLBACK_MIGRATION_HEAD_V11
    ):
        raise RecoveryRollbackVerificationError("rollback v11 inventory envelope is incomplete")
    receipts, counts = inventory.get(relation), inventory.get("relation_counts")
    if (
        not isinstance(receipts, list) or not isinstance(counts, dict)
        or type(counts.get(relation)) is not int or counts[relation] != len(receipts)
    ):
        raise RecoveryRollbackVerificationError("rollback successor claim inventory is incomplete")
    legacy = {key: value for key, value in inventory.items() if key != relation}
    legacy["schema_version"] = ROLLBACK_INVENTORY_SCHEMA_V10
    legacy["migration_head"] = ROLLBACK_MIGRATION_HEAD_V10
    legacy["relation_counts"] = {key: value for key, value in counts.items() if key != relation}

    ids = {"command_id", "issue_command_id", "decision_id", "route_decision_id", "successor_claim_id", "run_attestation_id"}
    lineage = {
        "work_id", "workspace_id", "case_id", "operation_id", "permit_id", "claim_id", "successor_permit_id",
        "generation", "case_revision", "workspace_stop_revision", "goal_stop_revision",
        "workflow_namespace", "workflow_id", "run_id",
    }
    claimed_permits = {}
    seen_commands = set()
    seen_claims = set()
    for receipt in receipts:
        if not isinstance(receipt, dict) or receipt.keys() != ids | lineage | {
            "schema_version", "recorded_at", "expires_at", "hold_deadline", "run_attested_at",
        }:
            raise RecoveryRollbackVerificationError("rollback successor claim receipt is incomplete")
        for key in ids | {"work_id", "workspace_id", "case_id", "operation_id", "permit_id", "claim_id", "successor_permit_id"}:
            _uuid(receipt[key], f"successor claim {key}")
        permit = receipt["successor_permit_id"]
        if (
            permit in claimed_permits or receipt["command_id"] in seen_commands
            or receipt["successor_claim_id"] in seen_claims
            or receipt["schema_version"] != "salience.p1-claimed-publication-successor-claim.v1"
        ):
            raise RecoveryRollbackVerificationError("rollback successor claim receipt is invalid")
        claimed_permits[permit] = receipt["successor_claim_id"]
        seen_commands.add(receipt["command_id"])
        seen_claims.add(receipt["successor_claim_id"])
    routes = _validate_successor_issue_inventory(legacy, workspace_id=workspace_id, claimed_permits=claimed_permits)
    issues = {issue["command_id"]: issue for issue in inventory["claimed_successor_issues"]}
    claims = {claim["claim_id"]: claim for claim in inventory["production_claims"]}
    work_items = {work["work_id"]: work for work in inventory["recovery_work"]}
    schema = "salience.p1-claimed-publication-successor-claim.v1"
    kind = "claimed_publication_successor_claim"
    events = {
        event["event_id"]: event for event in inventory["recovery_events"]
        if event.get("event_kind") == kind
        or isinstance(event.get("payload"), dict) and event["payload"].get("schema_version") == schema
    }
    if events.keys() != seen_commands:
        raise RecoveryRollbackVerificationError("rollback successor claim event inventory is incomplete")
    for receipt in receipts:
        issue = issues.get(receipt["issue_command_id"], {})
        claim = claims.get(receipt["successor_claim_id"], {})
        work = work_items.get(receipt["work_id"], {})
        event = events[receipt["command_id"]]
        event_key = f"claimed-publication-successor-claim:{receipt['operation_id']}"
        # The database hashes the flat receipt in PostgreSQL jsonb text order.
        receipt_bytes = json.dumps({
            key: receipt[key] for key in sorted(receipt, key=lambda key: (len(key), key))
        }, ensure_ascii=False).encode()
        expected_proof = {
            key: receipt[key] for key in (
                "operation_id", "work_id", "case_id", "command_id", "route_decision_id",
                "workspace_stop_revision", "goal_stop_revision",
            )
        } | {
            "schema_version": schema, "event_key": event_key, "source_id": receipt["case_id"],
            "request_fingerprint": work.get("request_fingerprint"), "policy_decision_id": receipt["decision_id"],
            "evidence_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        }
        authority_ids = {receipt[key] for key in ("command_id", "decision_id", "route_decision_id", "run_attestation_id")}
        if (
            any(receipt[key] != issue.get(key) for key in lineage)
            or len(authority_ids) != 4
            or any(issue.get(key) in authority_ids for key in ("command_id", "decision_id", "route_decision_id"))
            or claim.get("permit_id") != receipt["successor_permit_id"]
            or claim.get("operation_id") != receipt["operation_id"]
            or claim.get("generation") != 2 or claim.get("route_fence_decision_id") != receipt["route_decision_id"]
            or event.get("work_id") != receipt["work_id"] or event.get("event_kind") != kind
            or event.get("event_key") != event_key or event.get("payload") != expected_proof
            or event.get("actor_id") != work.get("owner_id") or event.get("policy_decision_id") != receipt["decision_id"]
        ):
            raise RecoveryRollbackVerificationError("rollback successor claim receipt differs from its source")
        try:
            recorded, expires, hold, issued, permit_expiry, claimed, issued_hold, attested, occurred, created = (
                datetime.fromisoformat(value) for value in (
                    receipt["recorded_at"], receipt["expires_at"], receipt["hold_deadline"],
                    issue["recorded_at"], issue["permit_expires_at"], claim["claimed_at"], issue["hold_deadline"],
                    receipt["run_attested_at"], event["occurred_at"], event["created_at"],
                )
            )
            if (
                any(value.utcoffset() is None for value in (
                    recorded, expires, hold, issued, permit_expiry, claimed, issued_hold, attested, occurred, created,
                ))
                or not issued <= attested <= recorded == claimed == occurred == created < expires <= min(permit_expiry, hold)
                or recorded - attested > timedelta(seconds=10)
                or hold != issued_hold
            ):
                raise ValueError("invalid claim time bounds")
        except (KeyError, ValueError, TypeError) as error:
            raise RecoveryRollbackVerificationError("rollback successor claim times are invalid") from error
    return routes


def read_p1_recovery_rollback_inventory_v11(
    database_url: str, *, workspace_id: UUID,
) -> RecoveryRollbackInventoryV2:
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V11,
        "SELECT public.v4_p1_recovery_rollback_inventory_v11(%s)",
        validate_recovery_rollback_inventory_v11,
    )


def validate_recovery_rollback_inventory_v12(
    inventory: object, *, workspace_id: UUID,
) -> tuple[RecoveryRollbackRouteClaimV2, ...]:
    sends = "claimed_successor_sends"
    cancellations = "claimed_successor_send_cancellations"
    if (
        not isinstance(inventory, dict)
        or inventory.get("schema_version") != ROLLBACK_INVENTORY_SCHEMA_V12
        or inventory.get("migration_head") != ROLLBACK_MIGRATION_HEAD_V12
    ):
        raise RecoveryRollbackVerificationError("rollback v12 inventory envelope is incomplete")
    counts = inventory.get("relation_counts")
    for relation in (sends, cancellations):
        if (
            not isinstance(inventory.get(relation), list) or not isinstance(counts, dict)
            or type(counts.get(relation)) is not int or counts[relation] != len(inventory[relation])
        ):
            raise RecoveryRollbackVerificationError("rollback fixture send inventory is incomplete")
    previous = {key: value for key, value in inventory.items() if key not in {sends, cancellations}}
    previous["schema_version"] = ROLLBACK_INVENTORY_SCHEMA_V11
    previous["migration_head"] = ROLLBACK_MIGRATION_HEAD_V11
    previous["relation_counts"] = {key: value for key, value in counts.items() if key not in {sends, cancellations}}
    routes = validate_recovery_rollback_inventory_v11(previous, workspace_id=workspace_id)

    claims = {receipt["command_id"]: receipt for receipt in previous["claimed_successor_claims"]}
    common_keys = {"schema_version", "claim_command_id", "recorded_at"}
    decision_keys = {"decision_id", "route_decision_id"}
    recorded_sends = {}
    seen_authority = set()
    seen_cancellations = set()
    for relation, schema, keys in (
        (sends, "salience.p1-claimed-publication-successor-send.v1", common_keys | decision_keys | {"expires_at"}),
        (cancellations, "salience.p1-claimed-publication-successor-send-cancellation.v1", common_keys),
    ):
        for receipt in inventory[relation]:
            if not isinstance(receipt, dict) or receipt.keys() != keys or receipt["schema_version"] != schema:
                raise RecoveryRollbackVerificationError("rollback fixture send receipt is incomplete")
            claim_id = str(_uuid(receipt["claim_command_id"], "fixture send claim command ID"))
            claim = claims.get(claim_id)
            if claim is None:
                raise RecoveryRollbackVerificationError("rollback fixture send lacks its exact claim")
            try:
                recorded = datetime.fromisoformat(receipt["recorded_at"])
                if recorded.utcoffset() is None or recorded < datetime.fromisoformat(claim["recorded_at"]):
                    raise ValueError("receipt predates claim")
                if relation == cancellations:
                    if claim_id in seen_cancellations or recorded < recorded_sends.get(claim_id, recorded):
                        raise ValueError("invalid fixture cancellation order")
                    seen_cancellations.add(claim_id)
                    continue

                expires = datetime.fromisoformat(receipt["expires_at"])
                if expires.utcoffset() is None or not recorded < expires <= datetime.fromisoformat(claim["expires_at"]):
                    raise ValueError("invalid fixture send expiry")
            except (TypeError, ValueError) as error:
                raise RecoveryRollbackVerificationError("rollback fixture send times are invalid") from error
            auth = {str(_uuid(receipt[key], f"fixture send {key}")) for key in decision_keys}
            if (
                claim_id in recorded_sends or len(auth) != 2 or auth & seen_authority
                or auth & {claim[key] for key in ("command_id", "decision_id", "route_decision_id", "run_attestation_id")}
            ):
                raise RecoveryRollbackVerificationError("rollback fixture send authority differs from its claim")
            seen_authority.update(auth)
            recorded_sends[claim_id] = recorded
    return routes


def read_p1_recovery_rollback_inventory_v12(
    database_url: str, *, workspace_id: UUID,
) -> RecoveryRollbackInventoryV2:
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V12,
        "SELECT public.v4_p1_recovery_rollback_inventory_v12(%s)",
        validate_recovery_rollback_inventory_v12,
    )


def read_p1_recovery_rollback_inventory_v13(
    database_url: str, *, workspace_id: UUID,
) -> RecoveryRollbackInventoryV2:
    # 0066 adds avatar evidence only. Keep the publication SQL and all of its
    # v12 lineage checks intact. Bind the verified payload to the actual 0066
    # head from the same read-only snapshot before hashing the receipt.
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V13,
        "SELECT public.v4_p1_recovery_rollback_inventory_v12(%s)",
        validate_recovery_rollback_inventory_v12,
    )


def read_p1_recovery_rollback_inventory_v14(
    database_url: str, *, workspace_id: UUID,
) -> RecoveryRollbackInventoryV2:
    # 0067 adds base contract tables only; they carry no publication
    # liabilities. Keep the publication SQL and its v12 lineage checks intact
    # and bind the verified payload to the actual 0067 head, as v13 does.
    return _read_workspace_inventory(
        database_url, workspace_id, ROLLBACK_MIGRATION_HEAD_V14,
        "SELECT public.v4_p1_recovery_rollback_inventory_v12(%s)",
        validate_recovery_rollback_inventory_v12,
    )


def _read_workspace_inventory(
    database_url: str, workspace_id: UUID, migration: str, query: str, validate,
) -> RecoveryRollbackInventoryV2:
    if not isinstance(database_url, str) or not database_url.strip():
        raise RecoveryRollbackVerificationError("rollback database URL is unavailable")
    if not isinstance(workspace_id, UUID):
        raise RecoveryRollbackVerificationError("rollback workspace UUID is required")
    try:
        with psycopg.connect(database_url, connect_timeout=3) as connection:
            connection.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            )
            connection.execute("SET LOCAL statement_timeout='10s'")
            # The nested inventory functions can otherwise spend the readback budget compiling queries.
            connection.execute("SET LOCAL jit=off")
            connection.execute("SET LOCAL join_collapse_limit=1")
            connection.execute("SET LOCAL from_collapse_limit=1")
            heads = connection.execute(
                "SELECT version_num FROM public.alembic_version"
            ).fetchall()
            # A head reached from 0067 through base-only migrations is read as 0067 (v14).
            if (
                len(heads) != 1
                or not isinstance(heads[0][0], str)
                or frozen_head_for(heads[0][0], BASE_ONLY_PARENTS) != migration
            ):
                raise RecoveryRollbackVerificationError(
                    f"database does not have the exact {migration} migration head"
                )
            row = connection.execute(query, (workspace_id,)).fetchone()
            if row is None or not isinstance(row[0], dict):
                raise RecoveryRollbackVerificationError(
                    "workspace inventory query returned no complete envelope"
                )
            raw_inventory = row[0]
            route_claims = validate(raw_inventory, workspace_id=workspace_id)
            if migration == ROLLBACK_MIGRATION_HEAD_V13:
                raw_inventory = raw_inventory | {
                    "schema_version": ROLLBACK_INVENTORY_SCHEMA_V13,
                    "migration_head": migration,
                }
            elif migration == ROLLBACK_MIGRATION_HEAD_V14:
                raw_inventory = raw_inventory | {
                    "schema_version": ROLLBACK_INVENTORY_SCHEMA_V14,
                    "migration_head": migration,
                }
            from salience.cycles.p1_recovery_rollback_fixtures import (
                read_fixture_liabilities,
            )

            fixture_liabilities = read_fixture_liabilities(
                connection, workspace_id, raw_inventory
            )
    except RecoveryRollbackVerificationError:
        raise
    except Exception as error:
        raise RecoveryRollbackVerificationError(
            "workspace rollback inventory is unavailable or incomplete"
        ) from error

    digest_material = {
        "inventory": raw_inventory,
        "fixture_liabilities": list(fixture_liabilities),
    }
    digest = hashlib.sha256(_canonical_bytes(digest_material)).hexdigest()
    return RecoveryRollbackInventoryV2(
        workspace_id=workspace_id,
        migration_head=raw_inventory["migration_head"],
        digest=digest,
        inventory=raw_inventory,
        route_claims=route_claims,
        fixture_liabilities=fixture_liabilities,
    )


def _verify_route_claims(
    route_claims: tuple[RecoveryRollbackRouteClaimV2, ...], route_authority
) -> None:
    from salience.cycles.production_routing import (
        ROUTE_FENCE_AUTHORITY_VERSION,
        RouteLease,
        RouteSlotReadback,
    )

    if getattr(route_authority, "protocol_version", None) != ROUTE_FENCE_AUTHORITY_VERSION:
        raise RecoveryRollbackVerificationError("route authority version is unknown")
    reader = getattr(route_authority, "read_slot", None)
    if not callable(reader):
        raise RecoveryRollbackVerificationError("route authority readback is unavailable")
    if not route_claims:
        raise RecoveryRollbackVerificationError("workspace has no production route claim")

    now = datetime.now(timezone.utc)
    for claim in route_claims:
        try:
            readback = reader(claim.route_id, claim.slot_id)
        except Exception as error:
            raise RecoveryRollbackVerificationError(
                "route authority readback is unavailable"
            ) from error
        if (
            not isinstance(readback, RouteSlotReadback)
            or not readback.available
            or readback.state != "leased"
            or readback.lease is None
            or not isinstance(readback.lease, RouteLease)
            or readback.route_id != claim.route_id
            or readback.slot_id != claim.slot_id
            or readback.fencing_epoch != claim.fencing_epoch
        ):
            raise RecoveryRollbackVerificationError(
                "route claim is unknown, stale, unavailable, or not currently leased"
            )
        lease = readback.lease
        if (
            lease.route_id != claim.route_id
            or lease.slot_id != claim.slot_id
            or lease.owner_id != claim.owner_id
            or lease.fencing_epoch != claim.fencing_epoch
            or lease.route_manifest_sha256 != claim.route_manifest_sha256
            or lease.artifact_lock_sha256 != claim.artifact_lock_sha256
            or lease.expires_at <= now
        ):
            raise RecoveryRollbackVerificationError(
                "current route lease does not match the complete workspace claim"
            )


def _verify_temporal_readbacks(
    route_claims: tuple[RecoveryRollbackRouteClaimV2, ...], temporal_readback
) -> tuple[RecoveryRollbackTemporalReadbackV2, ...]:
    from salience.cycles.production_routing import (
        PRODUCTION_ACTIVITY_ALLOWLIST,
        PRODUCTION_WORKFLOW_ALLOWLIST,
    )
    from salience.workflows.temporal_readback import WorkerReadback

    reader = getattr(temporal_readback, "read_worker", None)
    if not callable(reader):
        raise RecoveryRollbackVerificationError("Temporal worker readback is unavailable")
    now = datetime.now(timezone.utc)
    observed_targets: dict[UUID, tuple[str, str, str]] = {}
    evidence: list[RecoveryRollbackTemporalReadbackV2] = []
    for claim in route_claims:
        try:
            readback = reader(claim.route_id, claim.slot_id)
        except Exception as error:
            raise RecoveryRollbackVerificationError(
                "Temporal worker readback is unavailable"
            ) from error
        if not isinstance(readback, WorkerReadback):
            raise RecoveryRollbackVerificationError(
                "Temporal worker readback has an unknown ABI"
            )
        observed_age = now - readback.observed_at
        target = (
            readback.temporal_endpoint_id,
            readback.namespace,
            readback.task_queue,
        )
        if (
            not readback.complete
            or readback.route_id != claim.route_id
            or readback.slot_id != claim.slot_id
            or readback.owner_id != claim.owner_id
            or readback.fencing_epoch != claim.fencing_epoch
            or readback.route_manifest_sha256 != claim.route_manifest_sha256
            or readback.artifact_lock_sha256 != claim.artifact_lock_sha256
            or readback.registered_workflow_types
            != frozenset(PRODUCTION_WORKFLOW_ALLOWLIST)
            or readback.registered_activity_types
            != frozenset(PRODUCTION_ACTIVITY_ALLOWLIST)
            or readback.poller_count != 0
            or readback.active_task_count != 0
            or observed_age > timedelta(seconds=60)
            or observed_age < -timedelta(seconds=5)
            or not all(isinstance(value, str) and value.strip() for value in target)
            or target[2].startswith("salience-v4-local-legacy-")
        ):
            raise RecoveryRollbackVerificationError(
                "Temporal registration or drain readback is incomplete, stale, or mismatched"
            )
        prior_target = observed_targets.setdefault(claim.route_id, target)
        if prior_target != target:
            raise RecoveryRollbackVerificationError(
                "Temporal readbacks disagree about one production route target"
            )
        evidence.append(
            RecoveryRollbackTemporalReadbackV2(
                route_id=readback.route_id,
                slot_id=readback.slot_id,
                owner_id=readback.owner_id,
                fencing_epoch=readback.fencing_epoch,
                route_manifest_sha256=readback.route_manifest_sha256,
                artifact_lock_sha256=readback.artifact_lock_sha256,
                temporal_endpoint_id=readback.temporal_endpoint_id,
                namespace=readback.namespace,
                task_queue=readback.task_queue,
                registered_workflow_types=tuple(
                    sorted(readback.registered_workflow_types)
                ),
                registered_activity_types=tuple(
                    sorted(readback.registered_activity_types)
                ),
                poller_count=readback.poller_count,
                active_task_count=readback.active_task_count,
                complete=readback.complete,
            )
        )
    return tuple(sorted(evidence, key=lambda item: (str(item.route_id), str(item.slot_id))))


def verify_p1_recovery_rollback_v2(
    database_url: str,
    *,
    workspace_id: UUID,
    route_authority: RouteLeaseAuthority,
    temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    """Require complete DB, route, and drained Temporal evidence for one scope."""
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v2(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v3(
    database_url: str,
    *,
    workspace_id: UUID,
    route_authority: RouteLeaseAuthority,
    temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    """Require complete DB, lineage, route, and drained Temporal evidence."""
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v3(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v4(
    database_url: str,
    *,
    workspace_id: UUID,
    route_authority: RouteLeaseAuthority,
    temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    """Require complete workspace, case-opening, route, and Temporal evidence."""
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v4(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v5(
    database_url: str, *, workspace_id: UUID,
    route_authority: RouteLeaseAuthority, temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    """Require complete workspace, preclaim renewal, route, and Temporal evidence."""
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v5(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v6(
    database_url: str, *, workspace_id: UUID,
    route_authority: RouteLeaseAuthority, temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    """Require exact reserved-plan, preclaim, route, and Temporal readbacks."""
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v6(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v7(
    database_url: str, *, workspace_id: UUID,
    route_authority: RouteLeaseAuthority, temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    """Require exact claimed finality, route, and Temporal rollback readbacks."""
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v7(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v8(
    database_url: str, *, workspace_id: UUID,
    route_authority: RouteLeaseAuthority, temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    """Require protected closure lineage and exact route and Temporal readbacks."""
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v8(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v9(
    database_url: str, *, workspace_id: UUID,
    route_authority: RouteLeaseAuthority, temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v9(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v10(
    database_url: str, *, workspace_id: UUID,
    route_authority: RouteLeaseAuthority, temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v10(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v11(
    database_url: str, *, workspace_id: UUID,
    route_authority: RouteLeaseAuthority, temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v11(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v12(
    database_url: str, *, workspace_id: UUID,
    route_authority: RouteLeaseAuthority, temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v12(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v13(
    database_url: str, *, workspace_id: UUID,
    route_authority: RouteLeaseAuthority, temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v13(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def verify_p1_recovery_rollback_v14(
    database_url: str, *, workspace_id: UUID,
    route_authority: RouteLeaseAuthority, temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    return _verify_workspace_readbacks(
        read_p1_recovery_rollback_inventory_v14(database_url, workspace_id=workspace_id),
        route_authority, temporal_readback,
    )


def _verify_workspace_readbacks(
    inventory: RecoveryRollbackInventoryV2,
    route_authority: RouteLeaseAuthority,
    temporal_readback: TemporalWorkerReadback,
) -> RecoveryRollbackInventoryV2:
    _verify_route_claims(inventory.route_claims, route_authority)
    temporal_evidence = _verify_temporal_readbacks(
        inventory.route_claims, temporal_readback
    )
    readback_material = {
        "route_claims": [
            {
                "route_id": str(claim.route_id),
                "slot_id": str(claim.slot_id),
                "owner_id": str(claim.owner_id),
                "fencing_epoch": claim.fencing_epoch,
                "route_manifest_sha256": claim.route_manifest_sha256,
                "artifact_lock_sha256": claim.artifact_lock_sha256,
            }
            for claim in sorted(
                inventory.route_claims,
                key=lambda item: (str(item.route_id), str(item.slot_id)),
            )
        ],
        "temporal_readbacks": [
            {
                "route_id": str(item.route_id),
                "slot_id": str(item.slot_id),
                "owner_id": str(item.owner_id),
                "fencing_epoch": item.fencing_epoch,
                "route_manifest_sha256": item.route_manifest_sha256,
                "artifact_lock_sha256": item.artifact_lock_sha256,
                "temporal_endpoint_id": item.temporal_endpoint_id,
                "namespace": item.namespace,
                "task_queue": item.task_queue,
                "registered_workflow_types": list(item.registered_workflow_types),
                "registered_activity_types": list(item.registered_activity_types),
                "poller_count": item.poller_count,
                "active_task_count": item.active_task_count,
                "complete": item.complete,
            }
            for item in temporal_evidence
        ],
    }
    readback_digest = hashlib.sha256(_canonical_bytes(readback_material)).hexdigest()
    return replace(
        inventory,
        temporal_readbacks=temporal_evidence,
        readback_digest=readback_digest,
    )
