"""Read retained closure evidence for the original held publication in a local fixture.

The local fixture uses the database owner connection for the protected 0061
lineage predicate. This reader opens a read-only transaction.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

import psycopg


def read_held_claimed_publication_closure(
    database_url: str,
    *,
    publication_request_id: UUID,
    operation_id: UUID,
    permit_id: UUID,
    workflow_id: str,
    run_id: str,
    expected_deadline: datetime,
    closure_id: UUID,
    workflow_namespace: str,
) -> bool:
    """Check the exact receipt and current held publication in one database snapshot."""
    if not workflow_namespace or expected_deadline.utcoffset() is None:
        return False
    deadline = expected_deadline.astimezone(timezone.utc)
    with psycopg.connect(database_url, connect_timeout=3, options="-c statement_timeout=3000") as connection:
        connection.read_only = True
        row = connection.execute(
            """SELECT EXISTS (
                SELECT 1
                FROM public.v4_claimed_publication_closures closure
                JOIN public.v4_production_current_dispatch pointer
                  ON pointer.operation_id=closure.operation_id
                 AND pointer.current_permit_id=closure.permit_id AND pointer.current_claim_id=closure.claim_id
                 AND pointer.generation=closure.generation
                JOIN public.v4_production_effect_permits permit
                  ON permit.permit_id=closure.permit_id AND permit.operation_id=closure.operation_id
                 AND permit.generation=closure.generation AND permit.environment_id=closure.environment_id
                 AND permit.recovery_command_id IS NULL
                 AND permit.request_snapshot->>'idempotency_key'=pointer.idempotency_key
                 AND (permit.request_snapshot->>'namespace' IS NULL
                      OR permit.request_snapshot->>'namespace'=closure.namespace)
                JOIN public.v4_production_effect_permit_claims claim
                  ON claim.claim_id=closure.claim_id AND claim.operation_id=closure.operation_id
                 AND claim.permit_id=closure.permit_id AND claim.generation=closure.generation
                JOIN public.v4_production_recovery_work work
                  ON work.work_id=closure.work_id AND work.workspace_id=closure.workspace_id
                 AND work.operation_id=closure.operation_id AND work.source_id=closure.case_id
                 AND work.case_revision=closure.case_revision AND work.source_revision=1
                 AND work.request_fingerprint=closure.request_fingerprint
                 AND work.source_discriminant='cycle_case' AND work.state='reconciling'
                 AND work.reason='unknown_effect'
                JOIN public.v4_recovery_cases recovery
                  ON recovery.id=closure.case_id AND recovery.revision=closure.case_revision
                 AND recovery.state='reconciling'
                JOIN public.v4_cycles cycle ON cycle.id=work.cycle_id AND cycle.state='reconciling'
                JOIN public.publication_requests publication
                  ON publication.id=(permit.request_snapshot->>'publication_request_id')::uuid
                 AND publication.workspace_id=work.workspace_id AND publication.content_program_id=permit.program_id
                 AND publication.publisher_account_id::text=permit.account_id
                 AND publication.publisher_id=permit.provider_id AND publication.state IN ('planned','authorized')
                JOIN public.publication_plans plan
                  ON plan.id=(permit.request_snapshot->>'publication_plan_id')::uuid
                 AND plan.publication_request_id=publication.id AND plan.publisher_id=permit.provider_id
                 AND plan.state IN ('planned','authorized','reserved')
                JOIN public.publication_attempts attempt
                  ON attempt.id=(permit.request_snapshot->>'publication_attempt_id')::uuid
                 AND attempt.publication_plan_id=plan.id AND attempt.state IN ('planned','authorized','submitting','unknown')
                JOIN public.external_effects effect
                  ON effect.id=plan.external_effect_id AND effect.id::text=permit.request_snapshot->>'external_effect_id'
                 AND effect.workspace_id=work.workspace_id AND effect.effect_type='publication'
                 AND effect.idempotency_key=pointer.idempotency_key || ':publish'
                 AND effect.status IN ('submitting','unknown') AND effect.attempted_at>=claim.claimed_at
                 AND effect.completed_at IS NULL AND effect.provider_reference IS NULL
                JOIN public.jobs job ON job.id=effect.job_id AND job.id::text=permit.request_snapshot->>'job_id'
                 AND job.workspace_id=work.workspace_id AND job.content_program_id=permit.program_id
                 AND job.job_type='publication' AND job.workflow_run_id=permit.request_snapshot->>'workflow_run_id'
                 AND job.input_payload->>'workflow_id'=permit.request_snapshot->>'workflow_id'
                JOIN public.v4_cycle_events hold
                  ON hold.cycle_id=work.cycle_id AND hold.intent_id=work.intent_id
                 AND hold.workspace_id=work.workspace_id AND hold.goal_id=work.goal_id
                 AND hold.subject_id=permit.subject_id AND hold.kind='production_publication_liability_held'
                 AND hold.payload @> jsonb_build_object(
                     'schema_version','salience.p1-production-publication-liability-held.v1',
                     'action','reconcile','reason_code','reconciliation_unresolved',
                     'operation_id',closure.operation_id,'permit_id',closure.permit_id,'claim_id',closure.claim_id,
                     'publication_request_id',publication.id,'publication_plan_id',plan.id,
                     'publication_attempt_id',attempt.id,'external_effect_id',effect.id,'job_id',job.id,
                     'current_publication_plan_id',plan.id,'current_external_effect_id',effect.id,
                     'publication_request_present',true,'publication_plan_present',true,'publication_attempt_present',true,
                     'idempotency_key',pointer.idempotency_key,'remote_receipt_id',NULL,'publication_id',NULL)
                 AND (hold.payload->>'fixture_wait_until')::timestamptz=%(deadline)s::timestamptz
                WHERE closure.operation_id=%(operation)s AND closure.permit_id=%(permit)s
                  AND closure.closure_id=%(closure)s AND closure.generation=1
                  AND publication.id=%(publication)s
                  AND permit.request_snapshot->>'workflow_id'=%(workflow)s
                  AND permit.request_snapshot->>'workflow_run_id'=%(run)s
                  AND closure.namespace=%(namespace)s
                  AND permit.request_snapshot->>'remote_receipt_id' IS NULL
                  AND closure.recorded_at >= (hold.payload->>'held_at')::timestamptz
                  AND public.v4_has_claimed_publication_closure_lineage_v1(work.work_id,permit.permit_id,claim.claim_id)
                  AND NOT EXISTS (
                      SELECT 1 FROM public.publication_plans newer
                      WHERE newer.publication_request_id=publication.id AND newer.version>plan.version
                  ) AND NOT EXISTS (
                      SELECT 1 FROM public.publication_attempts newer
                      WHERE newer.publication_plan_id=plan.id AND newer.attempt_number>attempt.attempt_number
                  ) AND NOT EXISTS (
                      SELECT 1 FROM public.remote_publication_receipts receipt WHERE receipt.publication_attempt_id=attempt.id
                  ) AND NOT EXISTS (
                      SELECT 1 FROM public.publications materialized WHERE materialized.publication_request_id=publication.id
                  ) AND NOT EXISTS (
                      SELECT 1 FROM public.publication_status_events status_event
                      WHERE status_event.publication_attempt_id=attempt.id
                        AND (status_event.state NOT IN ('planned','authorized','submitting','unknown')
                             OR status_event.occurred_at>=closure.recorded_at OR status_event.created_at>=closure.recorded_at)
                  ) AND NOT EXISTS (
                      SELECT 1 FROM public.v4_production_recovery_events observation
                      WHERE observation.work_id=work.work_id AND observation.event_kind='remote_read_observation'
                        AND (observation.payload->>'result_class' IN ('in_progress','terminal_success')
                             OR observation.occurred_at>=closure.recorded_at OR observation.created_at>=closure.recorded_at)
                  )
                  AND least(work.deadline,%(deadline)s::timestamptz)>clock_timestamp()
            )""",
            {
                "operation": operation_id, "permit": permit_id, "closure": closure_id,
                "publication": publication_request_id, "workflow": workflow_id, "run": run_id,
                "namespace": workflow_namespace, "deadline": deadline,
            },
        ).fetchone()
    return row is not None and row[0] is True
