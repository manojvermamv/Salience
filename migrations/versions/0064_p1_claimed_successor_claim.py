"""Retain the dedicated fixture claim for an issued publication successor."""

from alembic import op

revision = "0064_p1_claimed_successor_claim"
down_revision = "0063_p1_claimed_successor_issue"
branch_labels = None
depends_on = None

_SCHEMA = "salience.p1-claimed-publication-successor-claim.v1"
_KIND = "claimed_publication_successor_claim"
_TABLE = "public.v4_claimed_publication_successor_claims"
_LIVE_CLOSURE = "public.v4_read_issued_successor_original_closure_v1"
_LIVE_STAGE = "public.v4_read_issued_successor_original_stage_v1"
_READER = "public.v4_read_claimed_publication_successor_claim_source_v1"
_WRITER = "public.v4_claim_claimed_publication_successor_v1"
_PAYLOAD = "public.v4_claimed_successor_claim_payload_v1"
_MATCH = "public.v4_has_claimed_successor_claim_lineage_v1"
_ROW_GUARD = "public.v4_guard_claimed_successor_claim_receipt_v1"
_EVENT_GUARD = "public.v4_guard_claimed_successor_claim_event_v1"
_ROLE_GUARD = "public.v4_guard_claimed_successor_claim_actor_v1"
_COMMIT_GUARD = "public.v4_assert_claimed_successor_claim_committed_v1"
_COMMIT_TRIGGER = "claimed_successor_claim_requires_pointer"
_INVENTORY = "public.v4_p1_recovery_rollback_inventory_v11"
_ISSUE_INVENTORY = "public.v4_p1_recovery_rollback_inventory_v10_for_v11"
_EVENTS = "public.v4_production_recovery_events"
_CLAIMS = "public.v4_production_effect_permit_claims"
_PERMITS = "public.v4_production_effect_permits"
_ISSUES = "public.v4_claimed_publication_successor_issues"
_ISSUE_FENCE = "public.v4_fence_claimed_successor_issue_claim_v1"
_COOKIE = "salience.claimed_successor_claim_v1"
_RECEIPT_PRIVATE_FIELDS = "ARRAY['command','writer_txid']"


def _replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise ValueError("unexpected predecessor SQL for claimed successor claim")
    return source.replace(old, new, 1)


def _definitions():
    from importlib import import_module

    _closure = import_module("migrations.versions.0061_p1_claimed_closure_evidence")
    _stage = import_module("migrations.versions.0062_p1_claimed_successor_stage")
    _issue = import_module("migrations.versions.0063_p1_claimed_successor_issue")

    # Preserve all of the original live checks. Only their pointer binding differs
    # after issue: the locked pointer names the successor, while the retained
    # original claim still identifies the canonical external effect and run.
    _LIVE_CLOSURE_BODY = _replace_once(
        _closure._READER_SOURCE,
        "        policy public.policy_versions%ROWTYPE;",
        f"        issue {_ISSUES}%ROWTYPE;\n        policy public.policy_versions%ROWTYPE;",
    )
    _LIVE_CLOSURE_BODY = _replace_once(
        _LIVE_CLOSURE_BODY,
        """    SELECT * INTO pointer FROM public.v4_production_current_dispatch
        WHERE operation_id=work.operation_id AND generation=1 FOR SHARE;
        IF NOT public.v4_has_claimed_publication_closure_lineage_v1(
            work.work_id,pointer.current_permit_id,pointer.current_claim_id
        ) THEN""",
        f"""    SELECT * INTO pointer FROM public.v4_production_current_dispatch
        WHERE operation_id=work.operation_id AND generation=2 AND current_claim_id IS NULL FOR UPDATE;
        SELECT * INTO issue FROM {_ISSUES} WHERE work_id=p_work_id;
        IF issue.work_id IS NULL OR pointer.operation_id IS NULL
           OR (issue.operation_id,issue.generation,issue.successor_permit_id)
                IS DISTINCT FROM (pointer.operation_id,pointer.generation,pointer.current_permit_id)
           OR NOT public.v4_has_claimed_publication_closure_lineage_v1(
               work.work_id,issue.permit_id,issue.claim_id
           ) THEN""",
    )
    _LIVE_CLOSURE_BODY = _replace_once(_LIVE_CLOSURE_BODY, "WHERE permit_id=pointer.current_permit_id;", "WHERE permit_id=issue.permit_id;")
    _LIVE_CLOSURE_BODY = _replace_once(_LIVE_CLOSURE_BODY, "WHERE claim_id=pointer.current_claim_id;", "WHERE claim_id=issue.claim_id;")
    _LIVE_STAGE_BODY = _replace_once(_stage._READER_SOURCE, f"{_closure._READER}(p_work_id)", f"{_LIVE_CLOSURE}(p_work_id)")
    # Reservation key-share locks protect ledger insert FKs. Use NOWAIT because
    # settlement can already hold the reservation while waiting for the plan.
    _LIVE_STAGE_BODY = _replace_once(
        _LIVE_STAGE_BODY, "FOR SHARE OF reservation,budget;",
        "FOR UPDATE OF reservation NOWAIT FOR SHARE OF budget NOWAIT;",
    )

    _READER_BODY = f"""
    DECLARE
        work public.v4_production_recovery_work%ROWTYPE;
        issue {_ISSUES}%ROWTYPE;
        stage {_stage._TABLE}%ROWTYPE;
        prior {_TABLE}%ROWTYPE;
        original {_PERMITS}%ROWTYPE;
        successor {_PERMITS}%ROWTYPE;
        source jsonb;
        approval_deadline timestamptz;
        valid_until timestamptz;
        now_at_check timestamptz;
    BEGIN
        IF current_setting('transaction_isolation')<>'read committed' OR pg_is_in_recovery()
            OR current_setting('transaction_read_only')<>'off' THEN
            RAISE EXCEPTION 'claimed successor claim requires a read committed primary transaction' USING ERRCODE='42501';
        END IF;
        SELECT * INTO work FROM public.v4_production_recovery_work WHERE work_id=p_work_id FOR UPDATE;
        SELECT * INTO issue FROM {_ISSUES} WHERE work_id=p_work_id;
        IF work.work_id IS NULL OR issue.work_id IS NULL THEN
            RAISE EXCEPTION 'claimed successor claim requires a retained issue' USING ERRCODE='42501';
        END IF;
        SELECT * INTO prior FROM {_TABLE} WHERE work_id=p_work_id;
        IF FOUND THEN
            RETURN {_issue._READER}(p_work_id) || jsonb_build_object(
                'claim',to_jsonb(prior)-{_RECEIPT_PRIVATE_FIELDS},'database_time',clock_timestamp());
        END IF;
        BEGIN
            source := {_LIVE_STAGE}(p_work_id);
        EXCEPTION WHEN lock_not_available THEN
            RAISE EXCEPTION 'claimed successor claim funding is concurrent' USING ERRCODE='42501';
        END;
        SELECT * INTO STRICT stage FROM {_stage._TABLE} WHERE command_id=issue.stage_command_id;
        SELECT * INTO STRICT original FROM {_PERMITS} WHERE permit_id=issue.permit_id;
        SELECT * INTO STRICT successor FROM {_PERMITS} WHERE permit_id=issue.successor_permit_id FOR SHARE;

        IF EXISTS (
            SELECT 1 FROM unnest(ARRAY[
                'operation_id','permit_id','claim_id','workspace_id','case_id','case_revision',
                'workspace_stop_revision','goal_stop_revision','workflow_namespace','workflow_id','run_id'
            ]) field(key)
            WHERE to_jsonb(issue)->field.key IS DISTINCT FROM source->field.key
               OR to_jsonb(issue)->field.key IS DISTINCT FROM to_jsonb(stage)->field.key
        ) OR issue.closure_id::text IS DISTINCT FROM source->'closure'->>'closure_id'
          OR issue.closure_id IS DISTINCT FROM stage.closure_id
          OR issue.hold_deadline IS DISTINCT FROM (source->>'hold_deadline')::timestamptz
          OR issue.hold_deadline IS DISTINCT FROM stage.hold_deadline
          OR (successor.operation_id,successor.generation,successor.recovery_command_id,
              successor.route_fence_decision_id,successor.expires_at,successor.issued_at)
             IS DISTINCT FROM (issue.operation_id,issue.generation,issue.command_id,
              issue.route_decision_id,issue.permit_expires_at,issue.recorded_at)
          OR (to_jsonb(successor)-ARRAY[
              'permit_id','generation','route_fence_decision_id','issued_at','expires_at','request_snapshot','recovery_command_id'])
             IS DISTINCT FROM (to_jsonb(original)-ARRAY[
              'permit_id','generation','route_fence_decision_id','issued_at','expires_at','request_snapshot','recovery_command_id'])
          OR successor.request_snapshot IS DISTINCT FROM original.request_snapshot||jsonb_build_object(
              'generation',issue.generation,'route_fence_decision_id',issue.route_decision_id,'recovery_command_id',issue.command_id)
          OR EXISTS (SELECT 1 FROM {_CLAIMS} WHERE permit_id=successor.permit_id)
          OR NOT public.v4_p1_rollback_issue_event_matches_v1(successor.permit_id)
          OR NOT EXISTS (
              SELECT 1 FROM {_EVENTS} event WHERE event.event_id=issue.command_id
                AND event.work_id=p_work_id AND event.event_kind='{_issue._KIND}'
                AND event.actor_id=work.owner_id AND event.policy_decision_id=issue.decision_id
                AND event.occurred_at=issue.recorded_at AND event.created_at=issue.recorded_at
                AND event.payload={_issue._PROOF_PAYLOAD}(issue,work.request_fingerprint,stage.decision_id)
                AND event.event_key=event.payload->>'event_key'
                AND event.payload_sha256=encode(public.digest(event.payload::text,'sha256'),'hex')
          ) THEN
            RAISE EXCEPTION 'claimed successor claim requires the exact issued permit and original lineage' USING ERRCODE='42501';
        END IF;

        SELECT (approval.request_context->>'expires_at')::timestamptz INTO approval_deadline
        FROM public.approval_requests approval
        WHERE approval.id=successor.approval_request_id AND approval.status='approved'
          AND approval.workspace_id=successor.workspace_id AND approval.policy_version_id=successor.policy_version_id
          AND approval.effect_type=successor.effect_type AND approval.job_id::text=successor.request_snapshot->>'job_id'
          AND approval.request_context->>'schema_version'='salience.p1-effect-approval.v1'
        FOR SHARE;
        PERFORM 1 FROM public.cost_ledger_entries entry
        WHERE entry.budget_reservation_id=(successor.request_snapshot->>'budget_reservation_id')::uuid
        ORDER BY entry.id FOR SHARE;
        IF approval_deadline IS DISTINCT FROM successor.approval_expires_at OR NOT isfinite(approval_deadline)
           OR EXISTS (
               SELECT 1 FROM public.publisher_webhook_receipts webhook
               WHERE webhook.publication_attempt_id=(successor.request_snapshot->>'publication_attempt_id')::uuid
           ) OR EXISTS (
               SELECT 1 FROM public.cost_ledger_entries entry
               WHERE entry.budget_reservation_id=(successor.request_snapshot->>'budget_reservation_id')::uuid
                 AND (entry.actual_amount IS NOT NULL OR entry.provider_reference IS NOT NULL OR entry.provider_name IS NOT NULL)
           ) OR EXISTS (
               SELECT 1 FROM {_EVENTS} event WHERE event.work_id=p_work_id
                 AND event.event_kind IN ('stop_revocation_fence','held_conflict','same_operation_no_effect_reissue','preclaim_permit_resume')
           )
        THEN
            RAISE EXCEPTION 'claimed successor claim requires current approval and unresolved original funding and evidence'
                USING ERRCODE='42501';
        END IF;
        now_at_check := clock_timestamp();
        valid_until := least(
            (source->>'source_expires_at')::timestamptz,issue.permit_expires_at,stage.expires_at,
            issue.expires_at,issue.hold_deadline,approval_deadline,
            (successor.request_snapshot->>'execution_deadline')::timestamptz);
        IF now_at_check>=valid_until OR now_at_check<issue.recorded_at THEN
            RAISE EXCEPTION 'claimed successor claim authority has expired' USING ERRCODE='42501';
        END IF;
        RETURN source || jsonb_build_object(
            'stage',to_jsonb(stage)-'command','issue',to_jsonb(issue)-'command','claim',NULL,
            'source_expires_at',valid_until,'database_time',now_at_check);
    END
"""

    _PAYLOAD_BODY = f"""
    SELECT jsonb_build_object(
        'schema_version','{_SCHEMA}','event_key','claimed-publication-successor-claim'||chr(58)||p_receipt.operation_id,
        'operation_id',p_receipt.operation_id,'work_id',p_receipt.work_id,'case_id',p_receipt.case_id,
        'source_id',p_receipt.case_id,'request_fingerprint',p_fingerprint,'command_id',p_receipt.command_id,
        'policy_decision_id',p_receipt.decision_id,
        'route_decision_id',p_receipt.route_decision_id,'workspace_stop_revision',p_receipt.workspace_stop_revision,
        'goal_stop_revision',p_receipt.goal_stop_revision,
        'evidence_sha256',encode(public.digest(convert_to((to_jsonb(p_receipt)-{_RECEIPT_PRIVATE_FIELDS})::text,'UTF8'),'sha256'),'hex'))
"""

    _WRITER_BODY = f"""
    DECLARE
        uuid_keys constant text[] := ARRAY[
            'command_id','issue_command_id','successor_permit_id','decision_id','route_decision_id','run_attestation_id'];
        revision_keys constant text[] := ARRAY['case_revision','workspace_stop_revision','goal_stop_revision'];
        text_keys constant text[] := ARRAY['workflow_namespace','workflow_id','run_id'];
        time_keys constant text[] := ARRAY['hold_deadline','expires_at','run_attested_at'];
        command_keys constant text[] := uuid_keys || revision_keys || text_keys || time_keys;
        time_pattern constant text :=
            '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}T[0-9]{{2}}:[0-9]{{2}}:[0-9]{{2}}([.][0-9]{{1,6}})?(Z|[+]00:00)$';
        work public.v4_production_recovery_work%ROWTYPE;
        prior {_TABLE}%ROWTYPE;
        receipt {_TABLE}%ROWTYPE;
        audit public.v4_cycle_events%ROWTYPE;
        source jsonb;
        proof jsonb;
        valid_until timestamptz;
    BEGIN
        IF current_setting('transaction_isolation')<>'read committed' OR pg_is_in_recovery()
            OR current_setting('transaction_read_only')<>'off' THEN
            RAISE EXCEPTION 'claimed successor claim requires a read committed primary transaction' USING ERRCODE='42501';
        END IF;
        IF p_work_id IS NULL OR jsonb_typeof(p_command) IS DISTINCT FROM 'object'
           OR NOT p_command ?& command_keys OR p_command-command_keys<>'{{}}'::jsonb
           OR EXISTS (
               SELECT 1 FROM unnest(uuid_keys) field(key)
               WHERE jsonb_typeof(p_command->field.key) IS DISTINCT FROM 'string'
                  OR p_command->>field.key !~ '^[a-f0-9]{{8}}(-[a-f0-9]{{4}}){{3}}-[a-f0-9]{{12}}$'
           ) OR EXISTS (
               SELECT 1 FROM unnest(revision_keys) field(key)
               WHERE jsonb_typeof(p_command->field.key) IS DISTINCT FROM 'number'
                  OR p_command->>field.key !~ '^[1-9][0-9]*$'
           ) OR EXISTS (
               SELECT 1 FROM unnest(text_keys) field(key)
               WHERE jsonb_typeof(p_command->field.key) IS DISTINCT FROM 'string'
                  OR length(p_command->>field.key) NOT BETWEEN 1 AND 512
                  OR p_command->>field.key ~ '[[:cntrl:]]'
           ) OR EXISTS (
               SELECT 1 FROM unnest(time_keys) field(key)
               WHERE jsonb_typeof(p_command->field.key) IS DISTINCT FROM 'string'
                  OR p_command->>field.key !~ time_pattern
           ) THEN
            RAISE EXCEPTION 'exact typed claimed successor claim command required' USING ERRCODE='22023';
        END IF;

        SELECT * INTO work FROM public.v4_production_recovery_work WHERE work_id=p_work_id FOR UPDATE;
        SELECT * INTO prior FROM {_TABLE} WHERE work_id=p_work_id;
        IF FOUND THEN
            IF prior.command IS DISTINCT FROM p_command THEN
                RAISE EXCEPTION 'claimed successor claim command conflicts with the retained claim' USING ERRCODE='22023';
            END IF;
            RETURN to_jsonb(prior)-{_RECEIPT_PRIVATE_FIELDS};
        END IF;
        source := {_READER}(p_work_id);
        IF p_command->'issue_command_id' IS DISTINCT FROM source->'issue'->'command_id'
           OR p_command->'successor_permit_id' IS DISTINCT FROM source->'issue'->'successor_permit_id'
           OR (p_command->>'hold_deadline')::timestamptz IS DISTINCT FROM (source->>'hold_deadline')::timestamptz
           OR EXISTS (
               SELECT 1 FROM unnest(revision_keys || text_keys) field(key)
               WHERE p_command->field.key IS DISTINCT FROM source->field.key
           ) THEN
            RAISE EXCEPTION 'claimed successor claim requires the exact issued permit, run, hold, case and stops' USING ERRCODE='42501';
        END IF;
        IF (SELECT count(DISTINCT value) FROM unnest(ARRAY[
               p_command->>'command_id',p_command->>'decision_id',p_command->>'route_decision_id',p_command->>'run_attestation_id'
           ]) evidence(value)) <> 4
           OR ARRAY[p_command->>'command_id',p_command->>'decision_id',p_command->>'route_decision_id',p_command->>'run_attestation_id']
              && ARRAY[
                  source->'issue'->>'command_id',source->'issue'->>'decision_id',source->'issue'->>'route_decision_id',
                  source->'stage'->>'command_id',source->'stage'->>'decision_id',source->'stage'->>'route_decision_id',
                  source->'closure'->>'closure_id',source->'closure'->>'policy_decision_id',source->'closure'->>'route_decision_id',
                  (SELECT route_fence_decision_id::text FROM {_PERMITS} WHERE permit_id=(source->>'permit_id')::uuid),
                  (SELECT route_fence_decision_id::text FROM {_CLAIMS} WHERE claim_id=(source->>'claim_id')::uuid)
              ]
        THEN
            RAISE EXCEPTION 'claimed successor claim requires independent policy, route and run attestation evidence'
                USING ERRCODE='42501';
        END IF;

        receipt := jsonb_populate_record(NULL::{_TABLE},p_command||jsonb_build_object(
            'schema_version','{_SCHEMA}','work_id',p_work_id,'workspace_id',work.workspace_id,'case_id',work.source_id,
            'operation_id',work.operation_id,'permit_id',source->'permit_id','claim_id',source->'claim_id',
            'generation',2,'successor_claim_id',gen_random_uuid(),'recorded_at',clock_timestamp(),'command',p_command,
            'writer_txid',pg_current_xact_id()::text));
        valid_until := (source->>'source_expires_at')::timestamptz;
        IF receipt.expires_at<=receipt.recorded_at OR receipt.expires_at>valid_until
           OR receipt.run_attested_at<(source->'issue'->>'recorded_at')::timestamptz
           OR receipt.run_attested_at NOT BETWEEN receipt.recorded_at-interval '10 seconds' AND receipt.recorded_at THEN
            RAISE EXCEPTION 'claimed successor claim requires fresh and bounded authority and run attestation' USING ERRCODE='42501';
        END IF;

        IF NOT public.v4_p1_rollback_claim_event_matches_v1(receipt.claim_id) THEN
            RAISE EXCEPTION 'claimed successor claim requires the exact original claim audit' USING ERRCODE='42501';
        END IF;
        SELECT * INTO STRICT audit FROM public.v4_cycle_events
        WHERE kind='production_permit_claimed' AND payload->>'claim_id'=receipt.claim_id::text;
        proof := {_PAYLOAD}(receipt,work.request_fingerprint);
        PERFORM set_config('{_COOKIE}',receipt.successor_claim_id::text,true);
        INSERT INTO {_EVENTS} (
            event_id,work_id,event_key,event_kind,occurred_at,created_at,actor_id,policy_decision_id,payload,payload_sha256
        ) VALUES (
            receipt.command_id,p_work_id,proof->>'event_key','{_KIND}',receipt.recorded_at,receipt.recorded_at,
            work.owner_id,receipt.decision_id,proof,encode(public.digest(proof::text,'sha256'),'hex'));
        INSERT INTO {_TABLE} SELECT (receipt).*;
        INSERT INTO {_CLAIMS} (claim_id,permit_id,operation_id,generation,route_fence_decision_id,claimed_at)
        VALUES (receipt.successor_claim_id,receipt.successor_permit_id,receipt.operation_id,receipt.generation,
                receipt.route_decision_id,receipt.recorded_at);
        PERFORM public.v4_advance_production_current_dispatch_v1(
            receipt.operation_id,receipt.generation,receipt.successor_permit_id,receipt.successor_claim_id,source->>'original_key',NULL);
        INSERT INTO public.v4_cycle_events (
            id,workspace_id,subject_id,goal_id,intent_id,cycle_id,schema_version,kind,traceparent,payload,created_at
        ) VALUES (
            gen_random_uuid(),audit.workspace_id,audit.subject_id,audit.goal_id,audit.intent_id,audit.cycle_id,
            audit.schema_version,audit.kind,audit.traceparent,audit.payload||jsonb_build_object(
                'permit_id',receipt.successor_permit_id,'claim_id',receipt.successor_claim_id,
                'decision_id',receipt.route_decision_id,'database_time',receipt.recorded_at),receipt.recorded_at);
        PERFORM set_config('{_COOKIE}','',true);
        IF receipt.expires_at<=clock_timestamp() THEN
            RAISE EXCEPTION 'claimed successor claim authority expired during the write' USING ERRCODE='42501';
        END IF;
        RETURN to_jsonb(receipt)-{_RECEIPT_PRIVATE_FIELDS};
    END
"""

    _WRITER_OWNER = f"""(
    SELECT proowner FROM pg_proc WHERE oid=to_regprocedure('{_WRITER}(uuid,jsonb)')
)"""

    # The invoker check runs with the INSERT caller's identity. The existing
    # definer fence can then inspect protected evidence even for an ordinary role
    # with INSERT access and no SELECT permissions on the receipt.
    _ROLE_GUARD_BODY = f"""
    BEGIN
        IF nullif(current_setting('{_COOKIE}',true),'') IS NOT NULL
           AND current_user::regrole::oid IS DISTINCT FROM {_WRITER_OWNER} THEN
            RAISE EXCEPTION 'claimed successor dedicated claim requires the protected writer' USING ERRCODE='42501';
        END IF;
        RETURN NEW;
    END
"""

    _ROW_GUARD_BODY = f"""
    BEGIN
        IF TG_OP<>'INSERT' THEN
            RAISE EXCEPTION 'claimed successor claim receipt is immutable' USING ERRCODE='42501';
        END IF;
        IF current_user::regrole::oid IS DISTINCT FROM {_WRITER_OWNER}
           OR current_setting('{_COOKIE}',true) IS DISTINCT FROM NEW.successor_claim_id::text
           OR NEW.writer_txid IS DISTINCT FROM pg_current_xact_id()::text THEN
            RAISE EXCEPTION 'claimed successor claim receipt requires the protected writer' USING ERRCODE='42501';
        END IF;
        RETURN NEW;
    END
"""

    _EVENT_GUARD_BODY = f"""
    BEGIN
        IF NEW.event_kind='{_KIND}' OR NEW.payload->>'schema_version'='{_SCHEMA}' THEN
            IF NEW.event_kind<>'{_KIND}' OR NEW.payload->>'schema_version' IS DISTINCT FROM '{_SCHEMA}'
               OR current_user::regrole::oid IS DISTINCT FROM {_WRITER_OWNER}
               OR nullif(current_setting('{_COOKIE}',true),'') IS NULL THEN
                RAISE EXCEPTION 'claimed successor claim event requires the protected writer' USING ERRCODE='42501';
            END IF;
        END IF;
        RETURN NEW;
    END
"""

    _FENCE_BODY = _replace_once(
        _issue._CLAIM_FENCE_SOURCE,
        """        RAISE EXCEPTION 'claimed publication successor requires a dedicated claim' USING ERRCODE='42501';""",
        f"""        IF current_setting('{_COOKIE}',true) IS DISTINCT FROM NEW.claim_id::text OR NOT EXISTS (
                SELECT 1
                FROM {_TABLE} receipt
                JOIN {_ISSUES} issue ON issue.command_id=receipt.issue_command_id
                  AND issue.successor_permit_id=receipt.successor_permit_id
                  AND issue.work_id=receipt.work_id AND issue.operation_id=receipt.operation_id
                JOIN {_EVENTS} event ON event.event_id=receipt.command_id
                  AND event.work_id=receipt.work_id AND event.event_kind='{_KIND}'
                JOIN public.v4_production_current_dispatch pointer
                  ON pointer.operation_id=receipt.operation_id AND pointer.generation=receipt.generation
                  AND pointer.current_permit_id=receipt.successor_permit_id AND pointer.current_claim_id IS NULL
                WHERE receipt.successor_claim_id=NEW.claim_id AND receipt.successor_permit_id=NEW.permit_id
                  AND receipt.operation_id=NEW.operation_id AND receipt.generation=NEW.generation
                  AND receipt.route_decision_id=NEW.route_fence_decision_id AND receipt.recorded_at=NEW.claimed_at
                  AND receipt.writer_txid=pg_current_xact_id()::text AND receipt.expires_at>clock_timestamp()
            ) THEN
                RAISE EXCEPTION 'claimed publication successor requires a dedicated claim' USING ERRCODE='42501';
            END IF;""",
    )

    _MATCH_BODY = f"""
    SELECT EXISTS (
        SELECT 1
        FROM {_TABLE} receipt
        JOIN {_ISSUES} issue ON issue.command_id=receipt.issue_command_id
        JOIN {_stage._TABLE} stage ON stage.command_id=issue.stage_command_id
        JOIN {_closure._TABLE} closure ON closure.closure_id=issue.closure_id
        JOIN public.v4_production_recovery_work work ON work.work_id=receipt.work_id
        JOIN {_EVENTS} event ON event.event_id=receipt.command_id
        JOIN {_PERMITS} successor ON successor.permit_id=receipt.successor_permit_id
        JOIN {_PERMITS} original ON original.permit_id=receipt.permit_id
        JOIN {_CLAIMS} original_claim ON original_claim.claim_id=receipt.claim_id
        JOIN {_CLAIMS} claimed ON claimed.claim_id=receipt.successor_claim_id
        JOIN public.v4_production_current_dispatch pointer ON pointer.operation_id=receipt.operation_id
        WHERE receipt.command_id=p_command_id
          AND (receipt.work_id,receipt.workspace_id,receipt.case_id,receipt.operation_id,
               receipt.permit_id,receipt.claim_id,receipt.successor_permit_id,receipt.generation,
               receipt.case_revision,receipt.workspace_stop_revision,receipt.goal_stop_revision,
               receipt.workflow_namespace,receipt.workflow_id,receipt.run_id,receipt.hold_deadline)
            = (issue.work_id,issue.workspace_id,issue.case_id,issue.operation_id,
               issue.permit_id,issue.claim_id,issue.successor_permit_id,issue.generation,
               issue.case_revision,issue.workspace_stop_revision,issue.goal_stop_revision,
               issue.workflow_namespace,issue.workflow_id,issue.run_id,issue.hold_deadline)
          AND (claimed.permit_id,claimed.operation_id,claimed.generation,claimed.route_fence_decision_id,claimed.claimed_at)
            = (receipt.successor_permit_id,receipt.operation_id,receipt.generation,receipt.route_decision_id,receipt.recorded_at)
          AND (pointer.current_permit_id,pointer.current_claim_id,pointer.generation,pointer.idempotency_key)
            = (receipt.successor_permit_id,receipt.successor_claim_id,receipt.generation,original.request_snapshot->>'idempotency_key')
          AND public.v4_p1_rollback_claim_event_matches_v1(receipt.successor_claim_id)
          AND receipt.run_attested_at>=issue.recorded_at
          AND receipt.run_attested_at BETWEEN receipt.recorded_at-interval '10 seconds' AND receipt.recorded_at
          AND receipt.expires_at<=least(issue.permit_expires_at,issue.expires_at,issue.hold_deadline,
              stage.expires_at,successor.expires_at,successor.approval_expires_at,
              (successor.request_snapshot->>'execution_deadline')::timestamptz)
          AND ARRAY[receipt.command_id,receipt.decision_id,receipt.route_decision_id,receipt.run_attestation_id] && ARRAY[
              issue.command_id,issue.decision_id,issue.route_decision_id,stage.command_id,stage.decision_id,stage.route_decision_id,
              closure.closure_id,closure.policy_decision_id,closure.route_decision_id,
              original.route_fence_decision_id,original_claim.route_fence_decision_id] IS FALSE
          AND event.work_id=receipt.work_id AND event.event_kind='{_KIND}'
          AND event.actor_id=work.owner_id AND event.policy_decision_id=receipt.decision_id
          AND event.occurred_at=receipt.recorded_at AND event.created_at=receipt.recorded_at
          AND event.event_key=event.payload->>'event_key'
          AND event.payload={_PAYLOAD}(receipt,work.request_fingerprint)
          AND event.payload_sha256=encode(public.digest(event.payload::text,'sha256'),'hex')
          AND (receipt.command->>'hold_deadline')::timestamptz=receipt.hold_deadline
          AND (receipt.command->>'expires_at')::timestamptz=receipt.expires_at
          AND (receipt.command->>'run_attested_at')::timestamptz=receipt.run_attested_at
          AND receipt.command-ARRAY['hold_deadline','expires_at','run_attested_at']
              = to_jsonb(receipt)-ARRAY['schema_version','work_id','workspace_id','case_id','operation_id',
                  'permit_id','claim_id','generation','successor_claim_id','recorded_at','command','writer_txid',
                  'hold_deadline','expires_at','run_attested_at']
    )
"""

    _COMMIT_BODY = f"""
    BEGIN
        IF NEW.event_kind='{_KIND}' AND NOT EXISTS (
            SELECT 1 FROM {_TABLE} receipt
            WHERE receipt.command_id=NEW.event_id AND receipt.work_id=NEW.work_id
              AND receipt.writer_txid=pg_current_xact_id()::text AND receipt.expires_at>clock_timestamp()
              AND {_MATCH}(receipt.command_id)
        ) THEN
            RAISE EXCEPTION 'claimed successor claim requires an exact atomic claim and pointer' USING ERRCODE='42501';
        END IF;
        RETURN NULL;
    END
"""

    _ROUTINES = (
        (_LIVE_CLOSURE, "uuid", "p_work_id uuid", "jsonb", "plpgsql", "VOLATILE", True, _LIVE_CLOSURE_BODY),
        (_LIVE_STAGE, "uuid", "p_work_id uuid", "jsonb", "plpgsql", "VOLATILE", True, _LIVE_STAGE_BODY),
        (_READER, "uuid", "p_work_id uuid", "jsonb", "plpgsql", "VOLATILE", True, _READER_BODY),
        (_WRITER, "uuid,jsonb", "p_work_id uuid,p_command jsonb", "jsonb", "plpgsql", "VOLATILE", True, _WRITER_BODY),
        (_PAYLOAD, f"{_TABLE},text", f"p_receipt {_TABLE},p_fingerprint text", "jsonb", "sql", "STABLE", False, _PAYLOAD_BODY),
        (_MATCH, "uuid", "p_command_id uuid", "boolean", "sql", "STABLE", False, _MATCH_BODY),
        (_ROW_GUARD, "", "", "trigger", "plpgsql", "VOLATILE", False, _ROW_GUARD_BODY),
        (_EVENT_GUARD, "", "", "trigger", "plpgsql", "VOLATILE", False, _EVENT_GUARD_BODY),
        (_ROLE_GUARD, "", "", "trigger", "plpgsql", "VOLATILE", False, _ROLE_GUARD_BODY),
        (_COMMIT_GUARD, "", "", "trigger", "plpgsql", "VOLATILE", True, _COMMIT_BODY),
    )
    return _ROUTINES, _FENCE_BODY


# This sorts before fence_claimed_successor_issue_claim and runs for every INSERT.
_TRIGGERS = (
    (_TABLE, "guard_claimed_successor_claim_row", "INSERT OR UPDATE OR DELETE", "ROW", _ROW_GUARD, 31),
    (_TABLE, "guard_claimed_successor_claim_truncate", "TRUNCATE", "STATEMENT", _ROW_GUARD, 34),
    (_EVENTS, "guard_claimed_successor_claim_event", "INSERT", "ROW", _EVENT_GUARD, 7),
    (_CLAIMS, "check_claimed_successor_claim_actor", "INSERT", "ROW", _ROLE_GUARD, 7),
)


def _set_fence(body: str) -> None:
    op.execute(
        f"""CREATE OR REPLACE FUNCTION {_ISSUE_FENCE}() RETURNS trigger
            LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog, public SET timezone='UTC'
            AS $function${body}$function$"""
    )


def upgrade() -> None:
    from importlib import import_module

    issue_migration = import_module("migrations.versions.0063_p1_claimed_successor_issue")
    routines, fence = _definitions()
    op.execute(
        f"""DO $$ BEGIN
            IF current_user::regrole::oid IS DISTINCT FROM (
                SELECT proowner FROM pg_proc WHERE oid=to_regprocedure(
                    'public.v4_advance_production_current_dispatch_v1(uuid,integer,uuid,uuid,text,uuid)'))
               OR current_user::regrole::oid IS DISTINCT FROM (
                SELECT proowner FROM pg_proc WHERE oid=to_regprocedure('{_ISSUE_FENCE}()'))
            THEN
                RAISE EXCEPTION 'claimed successor claim requires the existing dispatch function owner';
            END IF;
        END $$"""
    )
    issue_migration._set_allowed_event_kinds(f"{issue_migration._OLD_EVENT_KINDS},'{issue_migration._KIND}','{_KIND}'")
    op.execute(
        f"""CREATE TABLE {_TABLE} (
            schema_version text NOT NULL CHECK (schema_version='{_SCHEMA}'),
            work_id uuid NOT NULL UNIQUE REFERENCES public.v4_production_recovery_work(work_id) ON DELETE RESTRICT,
            workspace_id uuid NOT NULL REFERENCES public.workspaces(id) ON DELETE RESTRICT,
            case_id uuid NOT NULL REFERENCES public.v4_recovery_cases(id) ON DELETE RESTRICT,
            operation_id uuid NOT NULL UNIQUE,
            permit_id uuid NOT NULL UNIQUE REFERENCES {_PERMITS}(permit_id) ON DELETE RESTRICT,
            claim_id uuid NOT NULL UNIQUE REFERENCES {_CLAIMS}(claim_id) ON DELETE RESTRICT,
            issue_command_id uuid NOT NULL UNIQUE REFERENCES {_ISSUES}(command_id) ON DELETE RESTRICT,
            command_id uuid PRIMARY KEY REFERENCES {_EVENTS}(event_id) ON DELETE RESTRICT,
            successor_permit_id uuid NOT NULL UNIQUE REFERENCES {_PERMITS}(permit_id) ON DELETE RESTRICT,
            successor_claim_id uuid NOT NULL UNIQUE REFERENCES {_CLAIMS}(claim_id)
                ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED,
            generation integer NOT NULL CHECK (generation=2),
            workflow_namespace text NOT NULL,
            workflow_id text NOT NULL,
            run_id text NOT NULL,
            case_revision integer NOT NULL CHECK (case_revision=1),
            workspace_stop_revision bigint NOT NULL CHECK (workspace_stop_revision>0),
            goal_stop_revision bigint NOT NULL CHECK (goal_stop_revision>0),
            hold_deadline timestamptz NOT NULL,
            decision_id uuid NOT NULL UNIQUE,
            route_decision_id uuid NOT NULL UNIQUE,
            run_attestation_id uuid NOT NULL UNIQUE,
            run_attested_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL,
            writer_txid text NOT NULL,
            command jsonb NOT NULL,
            CHECK (permit_id<>successor_permit_id AND claim_id<>successor_claim_id AND command_id<>issue_command_id
                   AND decision_id<>route_decision_id AND command_id NOT IN (decision_id,route_decision_id)
                   AND run_attestation_id NOT IN (command_id,decision_id,route_decision_id)),
            CHECK (isfinite(recorded_at) AND isfinite(expires_at) AND isfinite(hold_deadline)
                   AND isfinite(run_attested_at) AND run_attested_at<=recorded_at
                   AND recorded_at<expires_at AND expires_at<=hold_deadline)
        )"""
    )
    op.execute(f"CREATE INDEX ix_v4_claimed_successor_claim_workspace ON {_TABLE}(workspace_id,command_id)")
    op.execute(f"REVOKE ALL ON TABLE {_TABLE} FROM PUBLIC")
    for name, signature, params, returns, language, volatility, definer, body in routines:
        security = "DEFINER" if definer else "INVOKER"
        op.execute(
            f"""CREATE FUNCTION {name}({params}) RETURNS {returns}
                LANGUAGE {language} {volatility} SECURITY {security}
                SET search_path=pg_catalog, public SET timezone='UTC'
                AS $function${body}$function$"""
        )
        op.execute(f"REVOKE ALL ON FUNCTION {name}({signature}) FROM PUBLIC")
    op.execute(
        f"""COMMENT ON FUNCTION {_WRITER}(uuid,jsonb) IS
            'Grant EXECUTE solely to the local fixture claim service verifying fresh policy, route and held-run evidence.'"""
    )
    for table, trigger, action, level, function, _ in _TRIGGERS:
        op.execute(
            f"CREATE TRIGGER {trigger} BEFORE {action} ON {table} FOR EACH {level} EXECUTE FUNCTION {function}()"
        )
        op.execute(f"ALTER TABLE {table} ENABLE ALWAYS TRIGGER {trigger}")
    op.execute(
        f"""CREATE CONSTRAINT TRIGGER {_COMMIT_TRIGGER} AFTER INSERT ON {_EVENTS}
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION {_COMMIT_GUARD}()"""
    )
    op.execute(f"ALTER TABLE {_EVENTS} ENABLE ALWAYS TRIGGER {_COMMIT_TRIGGER}")
    _set_fence(fence)
    _install_inventory(routines, fence)


def _issue_inventory_sql(fence: str) -> str:
    from hashlib import sha256
    from importlib import import_module
    from types import FunctionType, SimpleNamespace

    _issue = import_module("migrations.versions.0063_p1_claimed_successor_issue")
    # Compile the predecessor migration's static SQL with a local operation
    # recorder. Catalog definitions are evidence for attestation only.
    statements: list[str] = []
    predecessor = _issue._install_inventory
    emit = FunctionType(
        predecessor.__code__, predecessor.__globals__ | {"op": SimpleNamespace(execute=statements.append)}
    )
    emit()
    source, _ = statements
    source = _replace_once(source, f"CREATE FUNCTION {_issue._INVENTORY}(", f"CREATE FUNCTION {_ISSUE_INVENTORY}(")
    source = _replace_once(source, "WITH prior AS (", "WITH prior AS MATERIALIZED (")
    source = _replace_once(
        source, sha256(_issue._CLAIM_FENCE_SOURCE.encode()).hexdigest(), sha256(fence.encode()).hexdigest()
    )
    return _replace_once(
        source,
        f"""AND pointer.current_claim_id IS NULL AND NOT EXISTS (
                               SELECT 1 FROM {_CLAIMS} claim WHERE claim.permit_id=successor.permit_id)""",
        f"""AND (
                               (pointer.current_claim_id IS NULL AND NOT EXISTS (
                                   SELECT 1 FROM {_CLAIMS} claim WHERE claim.permit_id=successor.permit_id))
                               OR EXISTS (
                                   SELECT 1 FROM {_TABLE} receipt WHERE receipt.issue_command_id=issue.command_id
                                     AND receipt.successor_claim_id=pointer.current_claim_id
                                     AND {_MATCH}(receipt.command_id))
                           )""",
    )


def _install_inventory(definitions, fence: str) -> None:
    from hashlib import sha256

    source = _issue_inventory_sql(fence)
    inventory_body = source.split("$inventory$")[1]
    op.execute(source)
    op.execute(f"REVOKE ALL ON FUNCTION {_ISSUE_INVENTORY}(uuid) FROM PUBLIC")
    routines = ",\n".join(
        f"('{name}({signature})','{returns}'::regtype,'{language}','{volatility[0].lower()}',"
        f"{str(definer).lower()},'{sha256(body.encode()).hexdigest()}')"
        for name, signature, _, returns, language, volatility, definer, body in definitions
    )
    routines += f",('{_ISSUE_INVENTORY}(uuid)','jsonb'::regtype,'sql','s',true,'{sha256(inventory_body.encode()).hexdigest()}')"
    triggers = ",\n".join(
        f"('{table}','{trigger}','{function}()',{mask},false)"
        for table, trigger, _, _, function, mask in _TRIGGERS
    )
    triggers += f",('{_EVENTS}','{_COMMIT_TRIGGER}','{_COMMIT_GUARD}()',5,true)"
    op.execute(
        f"""CREATE FUNCTION {_INVENTORY}(p_workspace_id uuid) RETURNS jsonb
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path=pg_catalog, public SET timezone='UTC' AS $inventory$
            WITH prior AS MATERIALIZED (
                SELECT {_ISSUE_INVENTORY}(p_workspace_id) AS inventory
            ), expected_routines(signature,return_type,language,volatility,definer,source_hash) AS (
                VALUES {routines}
            ), expected_triggers(relation,name,routine,type_mask,deferred) AS (
                VALUES {triggers}
            ), receipt_table AS (
                SELECT oid,relowner,relacl FROM pg_class WHERE oid=to_regclass('{_TABLE}') AND relkind='r'
            ), trusted AS MATERIALIZED (
                SELECT (
                    SELECT count(*)={len(definitions)+1} FROM expected_routines expected
                    JOIN pg_proc routine ON routine.oid=to_regprocedure(expected.signature)
                    JOIN pg_language language ON language.oid=routine.prolang
                    JOIN receipt_table relation ON relation.relowner=routine.proowner
                    WHERE routine.prorettype=expected.return_type AND NOT routine.proretset
                      AND routine.prosecdef=expected.definer AND routine.provolatile::text=expected.volatility
                      AND language.lanname=expected.language
                      AND routine.proconfig=ARRAY['search_path=pg_catalog, public','TimeZone=UTC']
                      AND encode(sha256(convert_to(routine.prosrc,'UTF8')),'hex')=expected.source_hash
                      AND NOT EXISTS (
                          SELECT 1 FROM aclexplode(coalesce(routine.proacl,acldefault('f',routine.proowner))) acl
                          WHERE acl.grantee=0
                      )
                ) AND (
                    SELECT count(*)={len(_TRIGGERS)+1} FROM expected_triggers expected
                    JOIN pg_trigger guard ON guard.tgrelid=to_regclass(expected.relation) AND guard.tgname=expected.name
                    WHERE guard.tgfoid=to_regprocedure(expected.routine) AND guard.tgtype=expected.type_mask
                      AND guard.tgenabled='A' AND NOT guard.tgisinternal
                      AND guard.tgdeferrable=expected.deferred AND guard.tginitdeferred=expected.deferred
                      AND guard.tgqual IS NULL AND guard.tgnargs=0
                ) AND EXISTS (
                    SELECT 1 FROM receipt_table relation
                    WHERE NOT EXISTS (
                        SELECT 1 FROM aclexplode(coalesce(relation.relacl,acldefault('r',relation.relowner))) acl
                        WHERE acl.grantee=0
                    )
                ) AS definition
            ), receipts AS (
                SELECT count(*) AS total,
                       coalesce(jsonb_agg(to_jsonb(receipt)-{_RECEIPT_PRIVATE_FIELDS}
                          ORDER BY receipt.command_id),'[]'::jsonb) AS evidence,
                       coalesce(jsonb_agg(jsonb_build_object(
                           'kind','production_claimed_successor_claim_lineage_mismatch',
                           'work_id',receipt.work_id,'command_id',receipt.command_id
                       ) ORDER BY receipt.command_id) FILTER (WHERE NOT CASE WHEN trusted.definition
                           THEN {_MATCH}(receipt.command_id) ELSE false END),'[]'::jsonb) AS blockers
                FROM {_TABLE} receipt CROSS JOIN trusted
                LEFT JOIN public.v4_production_recovery_work work ON work.work_id=receipt.work_id
                WHERE receipt.workspace_id=p_workspace_id OR work.workspace_id=p_workspace_id
            ), orphans AS (
                SELECT coalesce(jsonb_agg(jsonb_build_object(
                    'kind','production_claimed_successor_claim_missing_receipt',
                    'work_id',event.work_id,'command_id',event.event_id
                ) ORDER BY event.event_id),'[]'::jsonb) AS blockers
                FROM {_EVENTS} event
                JOIN public.v4_production_recovery_work work ON work.work_id=event.work_id
                WHERE work.workspace_id=p_workspace_id
                  AND (event.event_kind='{_KIND}' OR event.payload->>'schema_version'='{_SCHEMA}')
                  AND NOT EXISTS (SELECT 1 FROM {_TABLE} receipt WHERE receipt.command_id=event.event_id)
            )
            SELECT inventory || jsonb_build_object(
                'schema_version','salience.p1-recovery-rollback-inventory.v11','migration_head','{revision}',
                'claimed_successor_claims',receipts.evidence,
                'relation_counts',(inventory->'relation_counts')||jsonb_build_object('claimed_successor_claims',receipts.total),
                'blockers',(inventory->'blockers')||receipts.blockers||orphans.blockers||CASE WHEN trusted.definition
                    THEN '[]'::jsonb ELSE jsonb_build_array(jsonb_build_object(
                        'kind','production_claimed_successor_claim_definition_mismatch')) END
            )
            FROM prior CROSS JOIN receipts CROSS JOIN orphans CROSS JOIN trusted
            $inventory$"""
    )
    op.execute(f"REVOKE ALL ON FUNCTION {_INVENTORY}(uuid) FROM PUBLIC")


def downgrade() -> None:
    from importlib import import_module

    issue_migration = import_module("migrations.versions.0063_p1_claimed_successor_issue")
    routines, _ = _definitions()
    op.execute("SET LOCAL lock_timeout='3s'")
    op.execute(
        f"""DO $downgrade$ BEGIN
            LOCK TABLE {_EVENTS},{_TABLE} IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM {_TABLE}) OR EXISTS (
                SELECT 1 FROM {_EVENTS} WHERE event_kind='{_KIND}' OR payload->>'schema_version'='{_SCHEMA}'
            ) OR EXISTS (
                SELECT 1 FROM {_CLAIMS} claim JOIN {_ISSUES} issue ON issue.successor_permit_id=claim.permit_id
            ) THEN
                RAISE EXCEPTION 'claimed successor claim receipt prevents destructive downgrade';
            END IF;
            END $downgrade$"""
    )
    op.execute(f"DROP FUNCTION {_INVENTORY}(uuid)")
    op.execute(f"DROP FUNCTION {_ISSUE_INVENTORY}(uuid)")
    _set_fence(issue_migration._CLAIM_FENCE_SOURCE)
    op.execute(f"DROP TRIGGER {_COMMIT_TRIGGER} ON {_EVENTS}")
    for table, trigger, *_ in reversed(_TRIGGERS):
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
    for name, signature, *_ in reversed(routines):
        op.execute(f"DROP FUNCTION {name}({signature})")
    op.execute(f"DROP TABLE {_TABLE}")
    issue_migration._set_allowed_event_kinds(f"{issue_migration._OLD_EVENT_KINDS},'{issue_migration._KIND}'")
