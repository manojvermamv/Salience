"""Settle an exact synthetic successor acceptance in the caller's PostgreSQL transaction."""

import hashlib
import json
from uuid import UUID

import psycopg
from psycopg.rows import tuple_row

from salience.governance.cost_repository import CostReservationRepository, CostSettlementStatus
from salience.observability.tracing import TraceContext
from salience.publication.repository import PublicationRepository
from salience.workflows.persistence import CanonicalJobStore, CanonicalRun


def settle_claimed_publication_successor(
    connection: psycopg.Connection,
    *,
    source: dict,
    acceptance_id: UUID,
    reconciled: bool,
) -> dict:
    """Persist acceptance already verified against the durable fixture provider."""
    snapshot = source["request_snapshot"]
    dispatch = source["dispatch"]
    claim = source["claim"]
    original_key = source["original_key"]
    if (
        not isinstance(acceptance_id, UUID)
        or not dispatch
        or dispatch["claim_command_id"] != claim["command_id"]
        or snapshot["generation"] != 2
        or snapshot["operation_id"] != source["operation_id"]
        or snapshot["workspace_id"] != source["workspace_id"]
        or snapshot["idempotency_key"] != original_key
        or snapshot["workflow_id"] != claim["workflow_id"]
        or snapshot["workflow_run_id"] != claim["run_id"]
        or snapshot.get("remote_receipt_id") is not None
    ):
        raise PermissionError("exact successor send and fixture acceptance required")

    params = snapshot | {
        "original_key": original_key,
        "effect_key": original_key + ":publish",
        "remote_id": str(acceptance_id),
        "acceptance_hash": hashlib.sha256(json.dumps(
            {
                "acceptance_id": str(acceptance_id),
                "operation_id": source["operation_id"],
                "idempotency_key": original_key,
                "claim_command_id": claim["command_id"],
                "decision_id": dispatch["decision_id"],
                "route_decision_id": dispatch["route_decision_id"],
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()).hexdigest(),
    }
    with connection.transaction(), connection.cursor(row_factory=tuple_row) as cursor:
        return _settle_in_transaction(cursor, params, reconciled)


def _settle_in_transaction(cursor: psycopg.Cursor, params: dict, reconciled: bool) -> dict:
    # The recovery reader holds the work lock. Fail fast on other row locks
    # because ordinary publication and accounting paths can hold them separately.
    row = cursor.execute(
        """
        SELECT job.id, job.workspace_id, job.content_program_id, job.workflow_run_id,
               job.trace_id, job.span_id, job.state, job.output_payload, job.finished_at,
               effect.status, effect.provider_reference, effect.completed_at,
               plan.state, plan.actual_cost_micros, reservation.status, reservation.reserved_amount
        FROM public.publication_requests request
        JOIN public.publication_plans plan ON plan.publication_request_id=request.id
        JOIN public.publication_attempts attempt ON attempt.publication_plan_id=plan.id
        JOIN public.external_effects effect ON effect.id=plan.external_effect_id
        JOIN public.jobs job ON job.id=effect.job_id
        JOIN public.budget_reservations reservation ON reservation.id=plan.budget_reservation_id
        JOIN public.budgets budget ON budget.id=reservation.budget_id
        WHERE request.id=%(publication_request_id)s AND request.workspace_id=%(workspace_id)s
          AND request.content_program_id=%(program_id)s AND request.publisher_account_id=%(account_id)s
          AND request.publisher_id=%(provider_id)s AND request.request_key=%(original_key)s
          AND request.state IN ('planned', 'authorized')
          AND plan.id=%(publication_plan_id)s AND plan.publisher_id=request.publisher_id
          AND attempt.id=%(publication_attempt_id)s
          AND attempt.idempotency_key=%(original_key)s || ':attempt:' || attempt.attempt_number
          AND attempt.state IN ('planned', 'authorized', 'submitting', 'unknown')
          AND effect.id=%(external_effect_id)s AND effect.workspace_id=request.workspace_id
          AND effect.effect_type='publication' AND effect.idempotency_key=%(effect_key)s
          AND effect.attempted_at IS NOT NULL
          AND job.id=%(job_id)s AND job.workspace_id=request.workspace_id
          AND job.content_program_id=request.content_program_id AND job.job_type='publication'
          AND job.workflow_run_id=%(workflow_run_id)s AND job.input_payload->>'workflow_id'=%(workflow_id)s
          AND reservation.id=%(budget_reservation_id)s AND reservation.external_effect_id=effect.id
          AND reservation.job_id=job.id AND reservation.reservation_key=effect.idempotency_key
          AND budget.id=%(budget_id)s AND budget.workspace_id=request.workspace_id
          AND budget.content_program_id=request.content_program_id
          AND budget.scope='publisher_account:' || request.publisher_account_id::text
          AND NOT EXISTS (SELECT 1 FROM public.publication_plans other
                          WHERE (other.publication_request_id=request.id AND other.version>plan.version)
                             OR (other.budget_reservation_id=reservation.id AND other.id<>plan.id))
          AND NOT EXISTS (SELECT 1 FROM public.publication_attempts newer
                          WHERE newer.publication_plan_id=plan.id AND newer.attempt_number>attempt.attempt_number)
          AND NOT EXISTS (SELECT 1 FROM public.publications WHERE publication_request_id=request.id)
          AND NOT EXISTS (SELECT 1 FROM public.publisher_webhook_receipts WHERE publication_attempt_id=attempt.id)
          AND NOT EXISTS (SELECT 1 FROM public.creative_job_effects WHERE budget_reservation_id=reservation.id)
          AND NOT EXISTS (SELECT 1 FROM public.v4_allocation_reservations WHERE reservation_id=reservation.id)
        FOR UPDATE OF request, plan, attempt, effect, job, reservation, budget NOWAIT
        """,
        params,
    ).fetchone()
    if row is None:
        raise PermissionError("successor acceptance does not match original publication and funding")
    (
        job_id, workspace_id, program_id, run_id, trace_id, span_id, job_state, existing_output, finished_at,
        effect_state, provider_reference, completed_at, plan_state, actual_cost, reservation_state, reserved_amount,
    ) = row

    receipt = cursor.execute(
        """
        SELECT id::text, publisher_id, remote_id, state, remote_url, safe_metadata_hash
        FROM public.remote_publication_receipts WHERE publication_attempt_id=%(publication_attempt_id)s
        """,
        params,
    ).fetchone()
    status_events = cursor.execute(
        """
        SELECT state, source, safe_payload_hash
        FROM public.publication_status_events
        WHERE publication_attempt_id=%(publication_attempt_id)s
          AND state NOT IN ('planned', 'authorized', 'submitting', 'unknown')
        """,
        params,
    ).fetchall()
    checkpoints = cursor.execute(
        """
        SELECT checkpoint_payload FROM public.job_checkpoints
        WHERE job_id=%(job_id)s AND state='publication.accepted'
        """,
        params,
    ).fetchall()
    cost_evidence = cursor.execute(
        """
        SELECT job_id::text, actual_amount, usage, provider_reference, provider_name
        FROM public.cost_ledger_entries
        WHERE budget_reservation_id=%(budget_reservation_id)s
          AND (actual_amount IS NOT NULL OR provider_reference IS NOT NULL OR provider_name IS NOT NULL
               OR usage->>'kind'='settlement')
        """,
        params,
    ).fetchall()

    if job_state == "succeeded":
        if (
            not finished_at
            or effect_state != "completed"
            or provider_reference != params["remote_id"]
            or not completed_at
            or plan_state != "settled"
            or actual_cost != 0
            or reservation_state != "settled"
            or receipt is None
            or receipt[1:] != (
                params["provider_id"], params["remote_id"], "accepted", None, params["acceptance_hash"],
            )
            or status_events != [("accepted", "submission", params["acceptance_hash"])]
            or checkpoints != [({"checkpoint": "publication.accepted"},)]
            or cost_evidence != [(
                params["job_id"], 0, {"kind": "settlement", "status": "settled", "actual_micros": 0}, None, None,
            )]
        ):
            raise PermissionError("canonical successor acceptance conflicts with its original settlement")
        output = _output(params, receipt[0])
        if existing_output != output:
            raise PermissionError("canonical successor job output conflicts with its original settlement")
        return output | {"job_id": str(job_id), "trace_id": trace_id}

    if (
        job_state not in {"queued", "running"}
        or finished_at is not None
        or effect_state not in {"submitting", "unknown"}
        or provider_reference is not None
        or completed_at is not None
        or plan_state != "reserved"
        or actual_cost is not None
        or reservation_state != "reserved"
        or not reserved_amount.is_finite()
        or reserved_amount <= 0
        or receipt is not None
        or status_events
        or checkpoints
        or cost_evidence
    ):
        raise PermissionError("canonical successor acceptance conflicts with existing publication evidence")

    run = CanonicalRun(workspace_id, program_id, job_id, run_id, TraceContext(trace_id, span_id))
    accepted = PublicationRepository.record_remote_receipt_in_transaction(
        cursor, params["publication_attempt_id"], params["provider_id"], params["remote_id"],
        "accepted", params["acceptance_hash"], None,
    )
    PublicationRepository.record_status_event_in_transaction(
        cursor, params["publication_attempt_id"], "accepted", "submission",
        params["acceptance_hash"], trace_id, span_id,
    )
    CanonicalJobStore.complete_effect_in_transaction(
        cursor, run, params["effect_key"], params["remote_id"], reconciled, params["external_effect_id"],
    )
    settled = CostReservationRepository.settle_in_transaction(cursor, params["budget_reservation_id"], 0)
    if settled.status != CostSettlementStatus.SETTLED:
        raise PermissionError("original successor reservation could not be settled")
    output = _output(params, accepted.id)
    CanonicalJobStore.complete_with_output_in_transaction(cursor, run, "succeeded", output)
    return output | {"job_id": str(job_id), "trace_id": trace_id}


def _output(params: dict, receipt_id: str) -> dict:
    return {
        "publication_state": "accepted",
        "publication_request_id": params["publication_request_id"],
        "publication_plan_id": params["publication_plan_id"],
        "publication_attempt_id": params["publication_attempt_id"],
        "remote_receipt_id": receipt_id,
        "publication_id": None,
        "fixture_submit_count": 1,
        "denial_reason": None,
    }
