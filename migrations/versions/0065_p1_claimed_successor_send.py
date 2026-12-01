"""Authorize fixture successor sends on the exact retained claim and execution."""

from alembic import op


revision = "0065_p1_claimed_successor_send"
down_revision = "0064_p1_claimed_successor_claim"
branch_labels = None
depends_on = None

_SENDS = "public.v4_claimed_publication_successor_sends"
_CANCELLATIONS = "public.v4_claimed_publication_successor_send_cancellations"
_SCHEMA = "salience.p1-claimed-publication-successor-send.v1"
_CANCEL_SCHEMA = "salience.p1-claimed-publication-successor-send-cancellation.v1"
_READER = "public.v4_read_claimed_publication_successor_send_v1"
_LOCK = "public.v4_lock_claimed_publication_successor_send_v1"
_AUTHORIZE = "public.v4_authorize_claimed_publication_successor_send_v1"
_CANCEL = "public.v4_cancel_claimed_publication_successor_send_v1"
_LIVE_CLOSURE = "public.v4_read_claimed_successor_send_live_closure_v1"
_LIVE_STAGE = "public.v4_read_claimed_successor_send_live_stage_v1"
_SEND_LINEAGE = "public.v4_has_claimed_successor_send_lineage_v1"
_ROW_GUARD = "public.v4_guard_claimed_successor_send_row_v1"
_INVENTORY = "public.v4_p1_recovery_rollback_inventory_v12"
_COOKIE = "salience.claimed_successor_send_v1"

_BINDING_TYPES = "uuid,text,text,text"
_BINDING = "p_claim_command_id uuid,p_namespace text,p_workflow_id text,p_run_id text"
_ARGUMENTS = "p_claim_command_id,p_namespace,p_workflow_id,p_run_id"
_AUTHORIZE_TYPES = "uuid,text,text,text,uuid,uuid,timestamptz"

_TABLES = (
    (_SENDS, "claimed_successor_sends"),
    (_CANCELLATIONS, "claimed_successor_send_cancellations"),
)
_TRIGGERS = (
    (_SENDS, "guard_claimed_successor_sends_row", "INSERT OR UPDATE OR DELETE", "ROW", 31),
    (_SENDS, "guard_claimed_successor_sends_truncate", "TRUNCATE", "STATEMENT", 34),
    (_CANCELLATIONS, "guard_claimed_successor_send_cancellations_row", "INSERT OR UPDATE OR DELETE", "ROW", 31),
    (_CANCELLATIONS, "guard_claimed_successor_send_cancellations_truncate", "TRUNCATE", "STATEMENT", 34),
)


def _definitions():
    from importlib import import_module

    claim = import_module("migrations.versions.0064_p1_claimed_successor_claim")
    issue = import_module("migrations.versions.0063_p1_claimed_successor_issue")
    stage = import_module("migrations.versions.0062_p1_claimed_successor_stage")
    closure = import_module("migrations.versions.0061_p1_claimed_closure_evidence")
    routines, _ = claim._definitions()
    predecessor = {routine[0]: routine[-1] for routine in routines}

    # Reuse the same live reads and lock order as claim. The pointer must now
    # name the claimed successor, while canonical publication rows remain original.
    live_closure = claim._replace_once(
        predecessor[claim._LIVE_CLOSURE],
        "generation=2 AND current_claim_id IS NULL FOR UPDATE;",
        "generation=2 AND current_claim_id IS NOT NULL FOR UPDATE;",
    )
    live_closure = claim._replace_once(
        live_closure,
        f"           OR NOT public.v4_has_claimed_publication_closure_lineage_v1(",
        f"""           OR NOT EXISTS (
               SELECT 1 FROM {claim._TABLE} receipt
               WHERE receipt.work_id=p_work_id AND receipt.successor_claim_id=pointer.current_claim_id
                 AND {claim._MATCH}(receipt.command_id)
           )
           OR NOT public.v4_has_claimed_publication_closure_lineage_v1(""",
    )
    live_stage = claim._replace_once(
        predecessor[claim._LIVE_STAGE], f"{claim._LIVE_CLOSURE}(p_work_id)", f"{_LIVE_CLOSURE}(p_work_id)",
    )

    lineage = f"""
    SELECT EXISTS (
        SELECT 1
        FROM {claim._TABLE} receipt
        JOIN {issue._TABLE} issue ON issue.command_id=receipt.issue_command_id
        JOIN {stage._TABLE} stage ON stage.command_id=issue.stage_command_id
        JOIN {closure._TABLE} closure ON closure.closure_id=issue.closure_id
        JOIN {claim._PERMITS} successor ON successor.permit_id=receipt.successor_permit_id
        JOIN {claim._PERMITS} original ON original.permit_id=receipt.permit_id
        JOIN {claim._CLAIMS} original_claim ON original_claim.claim_id=receipt.claim_id
        JOIN public.v4_production_recovery_work work ON work.work_id=receipt.work_id
        JOIN {claim._EVENTS} event ON event.event_id=issue.command_id
        WHERE receipt.command_id=p_claim_command_id AND {claim._MATCH}(receipt.command_id)
          AND public.v4_p1_rollback_claim_event_matches_v1(receipt.claim_id)
          AND public.v4_p1_rollback_issue_event_matches_v1(successor.permit_id)
          AND (event.work_id,event.event_kind,event.actor_id,event.policy_decision_id,
               event.occurred_at,event.created_at)
            = (receipt.work_id,'{issue._KIND}',work.owner_id,issue.decision_id,issue.recorded_at,issue.recorded_at)
          AND event.event_key=event.payload->>'event_key'
          AND event.payload={issue._PROOF_PAYLOAD}(issue,work.request_fingerprint,stage.decision_id)
          AND event.payload_sha256=encode(public.digest(event.payload::text,'sha256'),'hex')
          AND work.request_fingerprint=encode(public.digest(original.request_snapshot::text,'sha256'),'hex')
          AND (successor.operation_id,successor.generation,successor.recovery_command_id,
               successor.route_fence_decision_id,successor.expires_at,successor.issued_at)
            = (issue.operation_id,issue.generation,issue.command_id,
               issue.route_decision_id,issue.permit_expires_at,issue.recorded_at)
          AND (to_jsonb(successor)-ARRAY[
              'permit_id','generation','route_fence_decision_id','issued_at','expires_at','request_snapshot','recovery_command_id'])
            = (to_jsonb(original)-ARRAY[
              'permit_id','generation','route_fence_decision_id','issued_at','expires_at','request_snapshot','recovery_command_id'])
          AND successor.request_snapshot=original.request_snapshot||jsonb_build_object(
              'generation',issue.generation,'route_fence_decision_id',issue.route_decision_id,'recovery_command_id',issue.command_id)
          AND (receipt.workflow_namespace,receipt.workflow_id,receipt.run_id)
            = (closure.namespace,original.request_snapshot->>'workflow_id',original.request_snapshot->>'workflow_run_id')
          AND CASE WHEN p_decision_id IS NULL AND p_route_decision_id IS NULL THEN true ELSE (
              p_decision_id IS NOT NULL AND p_route_decision_id IS NOT NULL AND p_decision_id<>p_route_decision_id
              AND NOT ARRAY[p_decision_id,p_route_decision_id] && ARRAY[
                  '00000000-0000-0000-0000-000000000000'::uuid,
                  receipt.command_id,receipt.decision_id,receipt.route_decision_id,receipt.run_attestation_id,
                  receipt.work_id,receipt.operation_id,receipt.case_id,
                  receipt.permit_id,receipt.claim_id,receipt.successor_permit_id,receipt.successor_claim_id,
                  issue.command_id,issue.decision_id,issue.route_decision_id,
                  stage.command_id,stage.decision_id,stage.route_decision_id,
                  closure.closure_id,closure.policy_decision_id,closure.route_decision_id,
                  original.route_fence_decision_id,original_claim.route_fence_decision_id
              ]
          ) END
    )
"""

    historical = f"""
    DECLARE
        result jsonb;
    BEGIN
        SELECT jsonb_build_object(
            'operation_id',issue.operation_id,'permit_id',issue.permit_id,'claim_id',issue.claim_id,
            'generation',original.generation,'request_fingerprint',closure.request_fingerprint,
            'environment_id',original.environment_id,'namespace',original.request_snapshot->>'namespace',
            'provider_id',original.provider_id,'account_id',original.account_id,
            'original_key',original.request_snapshot->>'idempotency_key','work_id',issue.work_id,
            'workspace_id',issue.workspace_id,'case_id',issue.case_id,'case_revision',issue.case_revision,
            'workspace_stop_revision',issue.workspace_stop_revision,'goal_stop_revision',issue.goal_stop_revision,
            'source_expires_at',issue.permit_expires_at,'closure',to_jsonb(closure),
            'workflow_namespace',issue.workflow_namespace,'workflow_id',issue.workflow_id,
            'run_id',issue.run_id,'hold_deadline',issue.hold_deadline,
            'stage',to_jsonb(stage)-'command','issue',to_jsonb(issue)-'command',
            'claim',to_jsonb(receipt)-{claim._RECEIPT_PRIVATE_FIELDS},
            'request_snapshot',successor.request_snapshot,
            'dispatch',to_jsonb(send),'cancellation',to_jsonb(cancellation),'database_time',clock_timestamp()
        ) INTO result
        FROM {claim._TABLE} receipt
        JOIN {issue._TABLE} issue ON issue.command_id=receipt.issue_command_id
        JOIN {stage._TABLE} stage ON stage.command_id=issue.stage_command_id
        JOIN {closure._TABLE} closure ON closure.closure_id=issue.closure_id
        JOIN {claim._PERMITS} original ON original.permit_id=receipt.permit_id
        JOIN {claim._PERMITS} successor ON successor.permit_id=receipt.successor_permit_id
        LEFT JOIN {_SENDS} send ON send.claim_command_id=receipt.command_id
        LEFT JOIN {_CANCELLATIONS} cancellation ON cancellation.claim_command_id=receipt.command_id
        WHERE receipt.command_id=p_claim_command_id
          AND (receipt.workflow_namespace,receipt.workflow_id,receipt.run_id)=(p_namespace,p_workflow_id,p_run_id)
          AND {_SEND_LINEAGE}(receipt.command_id,send.decision_id,send.route_decision_id);
        IF result IS NULL THEN
            RAISE EXCEPTION 'claimed successor send requires the exact retained claim and original execution'
                USING ERRCODE='42501';
        END IF;
        RETURN result;
    END
"""

    lock = f"""
    BEGIN
        IF current_setting('transaction_isolation')<>'read committed' OR pg_is_in_recovery()
            OR current_setting('transaction_read_only')<>'off' THEN
            RAISE EXCEPTION 'claimed successor send requires a read committed primary transaction' USING ERRCODE='42501';
        END IF;
        PERFORM 1 FROM public.v4_production_recovery_work work
        JOIN {claim._TABLE} receipt ON receipt.work_id=work.work_id
        WHERE receipt.command_id=p_claim_command_id
          AND (receipt.workflow_namespace,receipt.workflow_id,receipt.run_id)=(p_namespace,p_workflow_id,p_run_id)
        FOR UPDATE OF work;
        RETURN {_READER}({_ARGUMENTS});
    END
"""

    authorize = f"""
    DECLARE
        retained jsonb;
        source jsonb;
        prior {_SENDS}%ROWTYPE;
        receipt {_SENDS}%ROWTYPE;
        successor {claim._PERMITS}%ROWTYPE;
        snapshot jsonb;
        approval_deadline timestamptz;
        valid_until timestamptz;
        work_id_at_claim uuid;
    BEGIN
        retained := {_LOCK}({_ARGUMENTS});
        work_id_at_claim := (retained->>'work_id')::uuid;
        IF retained->'cancellation'<>'null'::jsonb THEN
            RAISE EXCEPTION 'claimed successor send authority was cancelled' USING ERRCODE='42501';
        END IF;
        SELECT * INTO prior FROM {_SENDS} WHERE claim_command_id=p_claim_command_id;
        IF prior.claim_command_id IS NOT NULL AND (p_decision_id,p_route_decision_id,p_expires_at)
            IS DISTINCT FROM (prior.decision_id,prior.route_decision_id,prior.expires_at) THEN
            RAISE EXCEPTION 'claimed successor send conflicts with the retained authority' USING ERRCODE='22023';
        END IF;
        IF p_decision_id IS NULL OR p_route_decision_id IS NULL OR p_expires_at IS NULL
           OR NOT isfinite(p_expires_at) OR NOT {_SEND_LINEAGE}(p_claim_command_id,p_decision_id,p_route_decision_id) THEN
            RAISE EXCEPTION 'claimed successor send requires independent typed policy and route evidence' USING ERRCODE='42501';
        END IF;
        BEGIN
            source := {_LIVE_STAGE}(work_id_at_claim);
        EXCEPTION WHEN lock_not_available THEN
            RAISE EXCEPTION 'claimed successor send funding is concurrent' USING ERRCODE='42501';
        END;
        IF EXISTS (
            SELECT 1 FROM unnest(ARRAY[
                'operation_id','permit_id','claim_id','workspace_id','case_id','case_revision',
                'workspace_stop_revision','goal_stop_revision','workflow_namespace','workflow_id','run_id','hold_deadline'
            ]) field(key)
            WHERE retained->field.key IS DISTINCT FROM source->field.key
        ) OR retained->'issue'->'closure_id' IS DISTINCT FROM source->'closure'->'closure_id' THEN
            RAISE EXCEPTION 'claimed successor send requires the unchanged case, stops and original hold' USING ERRCODE='42501';
        END IF;
        SELECT * INTO STRICT successor FROM {claim._PERMITS}
        WHERE permit_id=(retained->'claim'->>'successor_permit_id')::uuid FOR SHARE;
        snapshot := successor.request_snapshot;
        -- The live source already locks the canonical request, attempt, job
        -- and reservation. Require that they can still record this acceptance.
        IF NOT EXISTS (
            SELECT 1 FROM public.jobs job
            WHERE job.id=(snapshot->>'job_id')::uuid
              AND job.state IN ('queued','running') AND job.finished_at IS NULL
        ) OR NOT EXISTS (
            SELECT 1 FROM public.publication_requests request
            JOIN public.publication_plans plan ON plan.publication_request_id=request.id
            JOIN public.publication_attempts attempt ON attempt.publication_plan_id=plan.id
            WHERE request.id=(snapshot->>'publication_request_id')::uuid
              AND request.request_key=snapshot->>'idempotency_key'
              AND plan.id=(snapshot->>'publication_plan_id')::uuid
              AND attempt.id=(snapshot->>'publication_attempt_id')::uuid
              AND attempt.idempotency_key=(snapshot->>'idempotency_key')||':attempt:'||attempt.attempt_number
        ) OR EXISTS (
            SELECT 1 FROM public.job_checkpoints checkpoint
            WHERE checkpoint.job_id=(snapshot->>'job_id')::uuid AND checkpoint.state='publication.accepted'
        ) OR EXISTS (
            SELECT 1 FROM public.creative_job_effects creative
            WHERE creative.budget_reservation_id=(snapshot->>'budget_reservation_id')::uuid
        ) OR EXISTS (
            SELECT 1 FROM public.v4_allocation_reservations allocation
            WHERE allocation.reservation_id=(snapshot->>'budget_reservation_id')::uuid
        ) THEN
            RAISE EXCEPTION 'claimed successor send conflicts with canonical publication settlement evidence'
                USING ERRCODE='42501';
        END IF;
        SELECT (approval.request_context->>'expires_at')::timestamptz INTO approval_deadline
        FROM public.approval_requests approval
        WHERE approval.id=successor.approval_request_id AND approval.status='approved'
          AND approval.workspace_id=successor.workspace_id AND approval.policy_version_id=successor.policy_version_id
          AND approval.effect_type=successor.effect_type AND approval.job_id::text=snapshot->>'job_id'
          AND approval.request_context->>'schema_version'='salience.p1-effect-approval.v1'
        FOR SHARE;
        PERFORM 1 FROM public.cost_ledger_entries entry
        WHERE entry.budget_reservation_id=(snapshot->>'budget_reservation_id')::uuid
        ORDER BY entry.id FOR SHARE;
        IF approval_deadline IS DISTINCT FROM successor.approval_expires_at OR NOT isfinite(approval_deadline)
           OR EXISTS (
               SELECT 1 FROM public.publisher_webhook_receipts webhook
               WHERE webhook.publication_attempt_id=(snapshot->>'publication_attempt_id')::uuid
           ) OR EXISTS (
               SELECT 1 FROM public.cost_ledger_entries entry
               WHERE entry.budget_reservation_id=(snapshot->>'budget_reservation_id')::uuid
                 AND (entry.actual_amount IS NOT NULL OR entry.provider_reference IS NOT NULL
                      OR entry.provider_name IS NOT NULL OR entry.usage->>'kind'='settlement')
           ) OR EXISTS (
               SELECT 1 FROM {claim._EVENTS} event WHERE event.work_id=work_id_at_claim
                 AND event.event_kind IN (
                    'stop_revocation_fence','held_conflict','same_operation_no_effect_reissue','preclaim_permit_resume'
                 )
           ) THEN
            RAISE EXCEPTION 'claimed successor send requires current approval and unresolved original funding and evidence'
                USING ERRCODE='42501';
        END IF;

        receipt := ROW('{_SCHEMA}',p_claim_command_id,p_decision_id,p_route_decision_id,clock_timestamp(),p_expires_at);
        valid_until := least(
            (source->>'source_expires_at')::timestamptz,
            (retained->'stage'->>'expires_at')::timestamptz,
            (retained->'issue'->>'expires_at')::timestamptz,
            (retained->'claim'->>'expires_at')::timestamptz,
            successor.expires_at,approval_deadline,
            (snapshot->>'execution_deadline')::timestamptz
        );
        IF receipt.recorded_at<(retained->'claim'->>'recorded_at')::timestamptz
           OR p_expires_at<=receipt.recorded_at OR p_expires_at>valid_until THEN
            RAISE EXCEPTION 'claimed successor send requires current bounded authority' USING ERRCODE='42501';
        END IF;
        IF prior.claim_command_id IS NOT NULL THEN
            RETURN to_jsonb(prior);
        END IF;
        PERFORM set_config('{_COOKIE}',p_claim_command_id::text,true);
        INSERT INTO {_SENDS} SELECT (receipt).*;
        PERFORM set_config('{_COOKIE}','',true);
        IF p_expires_at<=clock_timestamp() THEN
            RAISE EXCEPTION 'claimed successor send authority expired during authorization' USING ERRCODE='42501';
        END IF;
        RETURN to_jsonb(receipt);
    END
"""

    cancel = f"""
    DECLARE
        retained jsonb;
        receipt {_CANCELLATIONS}%ROWTYPE;
    BEGIN
        retained := {_LOCK}({_ARGUMENTS});
        IF retained->'cancellation'<>'null'::jsonb THEN
            RETURN retained->'cancellation';
        END IF;
        receipt := ROW('{_CANCEL_SCHEMA}',p_claim_command_id,clock_timestamp());
        IF receipt.recorded_at<greatest(
            (retained->'claim'->>'recorded_at')::timestamptz,
            (retained->'dispatch'->>'recorded_at')::timestamptz
        ) THEN
            RAISE EXCEPTION 'claimed successor cancellation requires monotonic database time' USING ERRCODE='42501';
        END IF;
        PERFORM set_config('{_COOKIE}',p_claim_command_id::text,true);
        INSERT INTO {_CANCELLATIONS} SELECT (receipt).*;
        PERFORM set_config('{_COOKIE}','',true);
        RETURN to_jsonb(receipt);
    END
"""

    row_guard = f"""
    BEGIN
        IF TG_OP<>'INSERT' THEN
            RAISE EXCEPTION 'claimed successor send evidence is immutable' USING ERRCODE='42501';
        END IF;
        IF current_user::regrole::oid IS DISTINCT FROM (
            SELECT proowner FROM pg_proc WHERE oid=CASE TG_TABLE_NAME
                WHEN 'v4_claimed_publication_successor_sends' THEN to_regprocedure('{_AUTHORIZE}({_AUTHORIZE_TYPES})')
                WHEN 'v4_claimed_publication_successor_send_cancellations' THEN to_regprocedure('{_CANCEL}({_BINDING_TYPES})')
            END
        ) OR current_setting('{_COOKIE}',true) IS DISTINCT FROM NEW.claim_command_id::text THEN
            RAISE EXCEPTION 'claimed successor send evidence requires its protected writer' USING ERRCODE='42501';
        END IF;
        RETURN NEW;
    END
"""

    return (
        (_LIVE_CLOSURE, "uuid", "p_work_id uuid", "jsonb", "plpgsql", "VOLATILE", False, live_closure),
        (_LIVE_STAGE, "uuid", "p_work_id uuid", "jsonb", "plpgsql", "VOLATILE", False, live_stage),
        (_SEND_LINEAGE, "uuid,uuid,uuid", "p_claim_command_id uuid,p_decision_id uuid,p_route_decision_id uuid",
         "boolean", "sql", "STABLE", False, lineage),
        (_ROW_GUARD, "", "", "trigger", "plpgsql", "VOLATILE", False, row_guard),
        (_READER, _BINDING_TYPES, _BINDING, "jsonb", "plpgsql", "VOLATILE", True, historical),
        (_LOCK, _BINDING_TYPES, _BINDING, "jsonb", "plpgsql", "VOLATILE", True, lock),
        (_AUTHORIZE, _AUTHORIZE_TYPES, f"{_BINDING},p_decision_id uuid,p_route_decision_id uuid,p_expires_at timestamptz",
         "jsonb", "plpgsql", "VOLATILE", True, authorize),
        (_CANCEL, _BINDING_TYPES, _BINDING, "jsonb", "plpgsql", "VOLATILE", True, cancel),
    )


def upgrade() -> None:
    from importlib import import_module

    claim = import_module("migrations.versions.0064_p1_claimed_successor_claim")
    op.execute(f"""CREATE TABLE {_SENDS} (
        schema_version text NOT NULL CHECK (schema_version='{_SCHEMA}'),
        claim_command_id uuid PRIMARY KEY REFERENCES {claim._TABLE}(command_id) ON DELETE RESTRICT,
        decision_id uuid NOT NULL UNIQUE,
        route_decision_id uuid NOT NULL UNIQUE,
        recorded_at timestamptz NOT NULL,
        expires_at timestamptz NOT NULL,
        CHECK (decision_id<>route_decision_id AND isfinite(recorded_at) AND isfinite(expires_at) AND recorded_at<expires_at)
    )""")
    op.execute(f"""CREATE TABLE {_CANCELLATIONS} (
        schema_version text NOT NULL CHECK (schema_version='{_CANCEL_SCHEMA}'),
        claim_command_id uuid PRIMARY KEY REFERENCES {claim._TABLE}(command_id) ON DELETE RESTRICT,
        recorded_at timestamptz NOT NULL CHECK (isfinite(recorded_at))
    )""")
    for table, _ in _TABLES:
        op.execute(f"REVOKE ALL ON TABLE {table} FROM PUBLIC")
    definitions = _definitions()
    for name, signature, params, returns, language, volatility, definer, body in definitions:
        security = "DEFINER" if definer else "INVOKER"
        op.execute(
            f"""CREATE FUNCTION {name}({params}) RETURNS {returns}
                LANGUAGE {language} {volatility} SECURITY {security}
                SET search_path=pg_catalog, public SET timezone='UTC'
                AS $function${body}$function$"""
        )
        op.execute(f"REVOKE ALL ON FUNCTION {name}({signature}) FROM PUBLIC")
    for table, trigger, action, level, _ in _TRIGGERS:
        op.execute(f"CREATE TRIGGER {trigger} BEFORE {action} ON {table} FOR EACH {level} EXECUTE FUNCTION {_ROW_GUARD}()")
        op.execute(f"ALTER TABLE {table} ENABLE ALWAYS TRIGGER {trigger}")
    op.execute(
        f"""COMMENT ON FUNCTION {_AUTHORIZE}({_AUTHORIZE_TYPES}) IS
            'Grant EXECUTE solely to the local fixture sender verifying independent policy and route evidence.'"""
    )
    _install_inventory(claim, definitions)


def _install_inventory(claim, definitions) -> None:
    from hashlib import sha256

    routines = ",\n".join(
        f"('{name}({signature})','{returns}'::regtype,'{language}','{volatility[0].lower()}',"
        f"{str(definer).lower()},'{sha256(body.encode()).hexdigest()}')"
        for name, signature, _, returns, language, volatility, definer, body in definitions
    )
    tables = ",\n".join(f"('{table}')" for table, _ in _TABLES)
    triggers = ",\n".join(f"('{table}','{trigger}',{mask})" for table, trigger, _, _, mask in _TRIGGERS)
    op.execute(
        f"""CREATE FUNCTION {_INVENTORY}(p_workspace_id uuid) RETURNS jsonb
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path=pg_catalog, public SET timezone='UTC' AS $inventory$
            WITH prior AS MATERIALIZED (
                SELECT {claim._INVENTORY}(p_workspace_id) AS inventory
            ), expected_routines(signature,return_type,language,volatility,definer,source_hash) AS (
                VALUES {routines}
            ), expected_triggers(relation,name,type_mask) AS (
                VALUES {triggers}
            ), expected_tables(relation) AS (
                VALUES {tables}
            ), trusted AS MATERIALIZED (
                SELECT (
                    SELECT count(*)={len(definitions)} FROM expected_routines expected
                    JOIN pg_proc routine ON routine.oid=to_regprocedure(expected.signature)
                    JOIN pg_language language ON language.oid=routine.prolang
                    WHERE routine.proowner=current_user::regrole::oid
                      AND routine.prorettype=expected.return_type AND NOT routine.proretset
                      AND routine.prosecdef=expected.definer AND routine.provolatile::text=expected.volatility
                      AND language.lanname=expected.language
                      AND routine.proconfig=ARRAY['search_path=pg_catalog, public','TimeZone=UTC']
                      AND encode(sha256(convert_to(routine.prosrc,'UTF8')),'hex')=expected.source_hash
                      AND NOT EXISTS (
                          SELECT 1 FROM aclexplode(coalesce(routine.proacl,acldefault('f',routine.proowner))) acl
                          WHERE acl.grantee=0
                      )
                ) AND (
                    SELECT count(*)={len(_TRIGGERS)} FROM expected_triggers expected
                    JOIN pg_trigger guard ON guard.tgrelid=to_regclass(expected.relation) AND guard.tgname=expected.name
                    WHERE guard.tgfoid=to_regprocedure('{_ROW_GUARD}()') AND guard.tgtype=expected.type_mask
                      AND guard.tgenabled='A' AND NOT guard.tgisinternal AND NOT guard.tgdeferrable
                      AND guard.tgqual IS NULL AND guard.tgnargs=0
                ) AND (
                    SELECT count(*)={len(_TABLES)} FROM expected_tables expected
                    JOIN pg_class relation ON relation.oid=to_regclass(expected.relation)
                    WHERE relation.relkind='r' AND relation.relowner=current_user::regrole::oid AND NOT EXISTS (
                        SELECT 1 FROM aclexplode(coalesce(relation.relacl,acldefault('r',relation.relowner))) acl
                        WHERE acl.grantee=0
                    )
                ) AS definition
            ), sends AS (
                SELECT count(*) AS total,
                       coalesce(jsonb_agg(to_jsonb(send) ORDER BY send.claim_command_id),'[]'::jsonb) AS evidence,
                       coalesce(jsonb_agg(jsonb_build_object(
                           'kind','production_claimed_successor_send_lineage_mismatch','claim_command_id',send.claim_command_id
                       ) ORDER BY send.claim_command_id) FILTER (WHERE NOT CASE WHEN trusted.definition THEN
                           {_SEND_LINEAGE}(send.claim_command_id,send.decision_id,send.route_decision_id)
                           AND isfinite(send.recorded_at) AND isfinite(send.expires_at)
                           AND send.recorded_at>=receipt.recorded_at
                           AND send.expires_at>send.recorded_at AND send.expires_at<=receipt.expires_at
                       ELSE false END),'[]'::jsonb) AS blockers
                FROM {_SENDS} send CROSS JOIN trusted
                JOIN {claim._TABLE} receipt ON receipt.command_id=send.claim_command_id
                WHERE receipt.workspace_id=p_workspace_id
            ), cancellations AS (
                SELECT count(*) AS total,
                       coalesce(jsonb_agg(to_jsonb(cancellation) ORDER BY cancellation.claim_command_id),'[]'::jsonb) AS evidence,
                       coalesce(jsonb_agg(jsonb_build_object(
                           'kind','production_claimed_successor_send_cancellation_lineage_mismatch',
                           'claim_command_id',cancellation.claim_command_id
                       ) ORDER BY cancellation.claim_command_id) FILTER (WHERE NOT CASE WHEN trusted.definition THEN
                           {_SEND_LINEAGE}(cancellation.claim_command_id,NULL,NULL)
                           AND isfinite(cancellation.recorded_at)
                           AND cancellation.recorded_at>=greatest(receipt.recorded_at,send.recorded_at)
                       ELSE false END),'[]'::jsonb) AS blockers
                FROM {_CANCELLATIONS} cancellation CROSS JOIN trusted
                JOIN {claim._TABLE} receipt ON receipt.command_id=cancellation.claim_command_id
                LEFT JOIN {_SENDS} send ON send.claim_command_id=cancellation.claim_command_id
                WHERE receipt.workspace_id=p_workspace_id
            )
            SELECT inventory || jsonb_build_object(
                'schema_version','salience.p1-recovery-rollback-inventory.v12','migration_head','{revision}',
                'claimed_successor_sends',sends.evidence,
                'claimed_successor_send_cancellations',cancellations.evidence,
                'relation_counts',(inventory->'relation_counts')||jsonb_build_object(
                    'claimed_successor_sends',sends.total,'claimed_successor_send_cancellations',cancellations.total),
                'blockers',(inventory->'blockers')||sends.blockers||cancellations.blockers||CASE WHEN trusted.definition
                    THEN '[]'::jsonb ELSE jsonb_build_array(jsonb_build_object(
                        'kind','production_claimed_successor_send_definition_mismatch')) END
            )
            FROM prior CROSS JOIN sends CROSS JOIN cancellations CROSS JOIN trusted
            $inventory$"""
    )
    op.execute(f"REVOKE ALL ON FUNCTION {_INVENTORY}(uuid) FROM PUBLIC")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout='3s'")
    op.execute(f"""DO $downgrade$ BEGIN
        LOCK TABLE {_SENDS},{_CANCELLATIONS} IN ACCESS EXCLUSIVE MODE;
        IF EXISTS (SELECT 1 FROM {_SENDS}) OR EXISTS (SELECT 1 FROM {_CANCELLATIONS}) THEN
            RAISE EXCEPTION 'claimed successor send evidence prevents destructive downgrade';
        END IF;
        END $downgrade$""")
    op.execute(f"DROP FUNCTION {_INVENTORY}(uuid)")
    for table, _ in _TABLES:
        op.execute(f"DROP TABLE {table}")
    for name, signature, *_ in reversed(_definitions()):
        op.execute(f"DROP FUNCTION {name}({signature})")
