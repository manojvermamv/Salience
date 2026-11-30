"""Issue one guarded successor for an exactly staged claimed publication."""

from alembic import op


revision = "0063_p1_claimed_successor_issue"
down_revision = "0062_p1_claimed_successor_stage"
branch_labels = None
depends_on = None

_SCHEMA = "salience.p1-claimed-publication-successor-issue.v1"
_KIND = "claimed_publication_successor_issue"
_TABLE = "public.v4_claimed_publication_successor_issues"
_STAGE = "public.v4_claimed_publication_successor_stages"
_EVENTS = "public.v4_production_recovery_events"
_CLAIMS = "public.v4_production_effect_permit_claims"
_PERMITS = "public.v4_production_effect_permits"
_READER = "public.v4_read_claimed_publication_successor_issue_source_v1"
_WRITER = "public.v4_issue_claimed_publication_successor_v1"
_ROW_GUARD = "public.v4_guard_claimed_successor_issue_v1"
_EVENT_GUARD = "public.v4_guard_claimed_successor_issue_event_v1"
_CLAIM_FENCE = "public.v4_fence_claimed_successor_issue_claim_v1"
_PROOF_PAYLOAD = "public.v4_claimed_successor_issue_proof_payload_v1"
_COMMIT_GUARD = "public.v4_assert_claimed_successor_issue_committed_v1"
_COMMIT_TRIGGER = "claimed_successor_issue_requires_advance"
_INVENTORY = "public.v4_p1_recovery_rollback_inventory_v10"
_OLD_EVENT_KINDS = """
    'remote_read_observation','alert_intent','delivery_attempt','delivery_receipt',
    'acknowledgment','retry_scheduled','escalation','owner_assignment','owner_unavailable',
    'stop_revocation_fence','held_conflict','same_operation_no_effect_reissue','preclaim_permit_resume'
"""

_READER_SOURCE = """
    DECLARE
        work public.v4_production_recovery_work%ROWTYPE;
        stage public.v4_claimed_publication_successor_stages%ROWTYPE;
        issue public.v4_claimed_publication_successor_issues%ROWTYPE;
        proof public.v4_claimed_publication_closures%ROWTYPE;
        predecessor public.v4_production_effect_permits%ROWTYPE;
        source jsonb;
    BEGIN
        IF current_setting('transaction_isolation')<>'read committed' THEN
            RAISE EXCEPTION 'claimed successor issue requires read committed' USING ERRCODE='42501';
        END IF;
        SELECT * INTO work FROM public.v4_production_recovery_work WHERE work_id=p_work_id FOR UPDATE;
        SELECT * INTO stage FROM public.v4_claimed_publication_successor_stages WHERE work_id=p_work_id;
        IF stage.work_id IS NULL OR work.work_id IS NULL THEN
            RAISE EXCEPTION 'claimed successor issue requires the retained stage' USING ERRCODE='42501';
        END IF;
        SELECT * INTO issue FROM public.v4_claimed_publication_successor_issues WHERE work_id=p_work_id;
        IF issue.work_id IS NULL THEN
            source := public.v4_read_claimed_publication_successor_source_v1(p_work_id);
        ELSE
            -- A committed command may be replayed after its original authority expires.
            -- Its source is reconstructed from the immutable predecessor and retained proof.
            SELECT * INTO STRICT proof FROM public.v4_claimed_publication_closures
                WHERE work_id=p_work_id AND closure_id=issue.closure_id;
            SELECT * INTO STRICT predecessor FROM public.v4_production_effect_permits WHERE permit_id=issue.permit_id;
            source := jsonb_build_object(
                'operation_id',issue.operation_id,'permit_id',issue.permit_id,'claim_id',issue.claim_id,
                'generation',predecessor.generation,'request_fingerprint',proof.request_fingerprint,
                'environment_id',predecessor.environment_id,'namespace',predecessor.request_snapshot->>'namespace',
                'provider_id',predecessor.provider_id,'account_id',predecessor.account_id,
                'original_key',predecessor.request_snapshot->>'idempotency_key','work_id',issue.work_id,
                'workspace_id',issue.workspace_id,'case_id',issue.case_id,'case_revision',issue.case_revision,
                'workspace_stop_revision',issue.workspace_stop_revision,'goal_stop_revision',issue.goal_stop_revision,
                'source_expires_at',issue.permit_expires_at,'closure',to_jsonb(proof),
                'workflow_namespace',issue.workflow_namespace,'workflow_id',issue.workflow_id,
                'run_id',issue.run_id,'hold_deadline',issue.hold_deadline);
        END IF;
        RETURN source || jsonb_build_object(
            'stage',to_jsonb(stage)-'command',
            'issue',CASE WHEN issue.work_id IS NOT NULL THEN to_jsonb(issue)-'command' END);
    END
"""

_PROOF_PAYLOAD_SOURCE = """
    SELECT jsonb_build_object(
        'schema_version','salience.p1-claimed-publication-successor-issue.v1','event_key','claimed-publication-successor-issue'||chr(58)||p_issue.operation_id,
        'operation_id',p_issue.operation_id,'work_id',p_issue.work_id,'case_id',p_issue.case_id,
        'source_id',p_issue.case_id,'request_fingerprint',p_fingerprint,'command_id',p_issue.command_id,
        'stage_decision_id',p_stage_decision,'policy_decision_id',p_issue.decision_id,
        'route_decision_id',p_issue.route_decision_id,'workspace_stop_revision',p_issue.workspace_stop_revision,
        'goal_stop_revision',p_issue.goal_stop_revision,
        'evidence_sha256',encode(public.digest(convert_to((to_jsonb(p_issue)-'command')::text,'UTF8'),'sha256'),'hex'))
"""

_WRITER_SOURCE = """
    DECLARE
        uuid_keys constant text[] := ARRAY[
            'command_id','stage_command_id','closure_id','decision_id','route_decision_id'];
        revision_keys constant text[] := ARRAY['case_revision','workspace_stop_revision','goal_stop_revision'];
        text_keys constant text[] := ARRAY['workflow_namespace','workflow_id','run_id'];
        time_keys constant text[] := ARRAY['hold_deadline','expires_at'];
        command_keys constant text[] := uuid_keys || revision_keys || text_keys || time_keys;
        time_pattern constant text :=
            '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+]00:00)$';
        work public.v4_production_recovery_work%ROWTYPE;
        stage public.v4_claimed_publication_successor_stages%ROWTYPE;
        candidate public.v4_claimed_publication_successor_issues%ROWTYPE;
        prior public.v4_claimed_publication_successor_issues%ROWTYPE;
        permit public.v4_production_effect_permits%ROWTYPE;
        audit public.v4_cycle_events%ROWTYPE;
        source jsonb;
        proof jsonb;
        approval_deadline timestamptz;
    BEGIN
        IF current_setting('transaction_isolation')<>'read committed' THEN
            RAISE EXCEPTION 'claimed successor issue requires read committed' USING ERRCODE='42501';
        END IF;
        IF p_work_id IS NULL OR jsonb_typeof(p_command) IS DISTINCT FROM 'object'
           OR NOT p_command ?& command_keys OR p_command-command_keys<>'{}'::jsonb
           OR EXISTS (
               SELECT 1 FROM unnest(uuid_keys) field(key)
               WHERE jsonb_typeof(p_command->field.key) IS DISTINCT FROM 'string'
                  OR p_command->>field.key !~ '^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$'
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
            RAISE EXCEPTION 'exact typed claimed successor issue command required' USING ERRCODE='22023';
        END IF;

        -- Serialize first on work, including exact replay after the pointer has moved.
        SELECT * INTO work FROM public.v4_production_recovery_work WHERE work_id=p_work_id FOR UPDATE;
        SELECT * INTO prior FROM public.v4_claimed_publication_successor_issues WHERE work_id=p_work_id;
        IF FOUND THEN
            IF prior.command IS DISTINCT FROM p_command THEN
                RAISE EXCEPTION 'claimed successor issue command conflicts with the retained issue'
                    USING ERRCODE='22023';
            END IF;
            RETURN to_jsonb(prior)-'command';
        END IF;
        source := public.v4_read_claimed_publication_successor_issue_source_v1(p_work_id);
        SELECT * INTO STRICT stage FROM public.v4_claimed_publication_successor_stages WHERE work_id=p_work_id;
        IF (p_command->>'stage_command_id')::uuid IS DISTINCT FROM stage.command_id
           OR p_command->'closure_id' IS DISTINCT FROM source->'closure'->'closure_id'
           OR (p_command->>'hold_deadline')::timestamptz IS DISTINCT FROM stage.hold_deadline
           OR stage.hold_deadline IS DISTINCT FROM (source->>'hold_deadline')::timestamptz
           OR EXISTS (
               SELECT 1 FROM unnest(revision_keys || text_keys || ARRAY['closure_id']) field(key)
               WHERE p_command->field.key IS DISTINCT FROM source->'stage'->field.key
                  OR (field.key<>'closure_id' AND p_command->field.key IS DISTINCT FROM source->field.key)
           ) OR EXISTS (
               SELECT 1 FROM unnest(ARRAY['workspace_id','case_id','operation_id','permit_id','claim_id']) field(key)
               WHERE source->'stage'->field.key IS DISTINCT FROM source->field.key
           ) THEN
            RAISE EXCEPTION 'claimed successor issue requires the exact stage, closure, run, hold, case and stops'
                USING ERRCODE='42501';
        END IF;

        SELECT * INTO STRICT permit FROM public.v4_production_effect_permits WHERE permit_id=stage.permit_id;
        IF permit.request_snapshot->>'schema_version' IS DISTINCT FROM 'salience.p1-production-effect-permit.v2'
           OR permit.request_snapshot->>'workspace_stop_revision' IS DISTINCT FROM stage.workspace_stop_revision::text
           OR permit.request_snapshot->>'goal_stop_revision' IS DISTINCT FROM stage.goal_stop_revision::text
           OR p_command->>'decision_id'=p_command->>'route_decision_id'
           OR p_command->>'command_id' IN (p_command->>'decision_id',p_command->>'route_decision_id')
           OR ARRAY[p_command->>'command_id',p_command->>'decision_id',p_command->>'route_decision_id'] && ARRAY[
                stage.command_id::text,stage.decision_id::text,stage.route_decision_id::text,
                permit.route_fence_decision_id::text,
                source->'closure'->>'policy_decision_id',source->'closure'->>'route_decision_id']
        THEN
            RAISE EXCEPTION 'claimed successor issue requires independent policy and route decision evidence'
                USING ERRCODE='42501';
        END IF;

        SELECT (approval.request_context->>'expires_at')::timestamptz INTO approval_deadline
        FROM public.approval_requests approval
        WHERE approval.id=permit.approval_request_id AND approval.status='approved'
          AND approval.workspace_id=permit.workspace_id AND approval.policy_version_id=permit.policy_version_id
          AND approval.effect_type=permit.effect_type AND approval.job_id::text=permit.request_snapshot->>'job_id'
          AND approval.request_context->>'schema_version'='salience.p1-effect-approval.v1'
        FOR SHARE;
        PERFORM 1 FROM public.cost_ledger_entries entry
        WHERE entry.budget_reservation_id=(permit.request_snapshot->>'budget_reservation_id')::uuid
        ORDER BY entry.id FOR SHARE;
        IF approval_deadline IS DISTINCT FROM permit.approval_expires_at OR NOT isfinite(approval_deadline)
           OR EXISTS (
               SELECT 1 FROM public.publisher_webhook_receipts webhook
               WHERE webhook.publication_attempt_id=(permit.request_snapshot->>'publication_attempt_id')::uuid
           ) OR EXISTS (
               SELECT 1 FROM public.cost_ledger_entries entry
               WHERE entry.budget_reservation_id=(permit.request_snapshot->>'budget_reservation_id')::uuid
                 AND (entry.actual_amount IS NOT NULL OR entry.provider_reference IS NOT NULL OR entry.provider_name IS NOT NULL)
           ) OR NOT public.v4_p1_rollback_issue_event_matches_v1(permit.permit_id)
        THEN
            RAISE EXCEPTION 'claimed successor issue requires current approval and unresolved original funding and evidence'
                USING ERRCODE='42501';
        END IF;

        SELECT * INTO STRICT audit FROM public.v4_cycle_events
        WHERE kind='production_permit_issued' AND payload->>'permit_id'=permit.permit_id::text;
        candidate := jsonb_populate_record(NULL::public.v4_claimed_publication_successor_issues,
            p_command || jsonb_build_object(
                'schema_version','salience.p1-claimed-publication-successor-issue.v1','work_id',p_work_id,'workspace_id',stage.workspace_id,
                'case_id',stage.case_id,'operation_id',stage.operation_id,'permit_id',stage.permit_id,
                'claim_id',stage.claim_id,'successor_permit_id',gen_random_uuid(),'generation',2,
                'recorded_at',clock_timestamp(),'command',p_command));
        candidate.permit_expires_at := least(
            candidate.expires_at,stage.expires_at,stage.hold_deadline,(source->>'source_expires_at')::timestamptz,
            approval_deadline,candidate.recorded_at+make_interval(secs=>(permit.request_snapshot->>'ttl_seconds')::int),
            candidate.recorded_at+interval '60 seconds');
        IF candidate.recorded_at<stage.recorded_at OR candidate.permit_expires_at<=candidate.recorded_at THEN
            RAISE EXCEPTION 'claimed successor issue requires fresh and bounded authority' USING ERRCODE='42501';
        END IF;

        proof := public.v4_claimed_successor_issue_proof_payload_v1(candidate,work.request_fingerprint,stage.decision_id);
        PERFORM set_config('salience.claimed_successor_issue_v1',candidate.command_id::text,true);
        INSERT INTO public.v4_production_recovery_events (
            event_id, work_id, event_key, event_kind, occurred_at, created_at, actor_id, policy_decision_id,
            payload, payload_sha256
        ) VALUES (
            candidate.command_id,p_work_id,proof->>'event_key','claimed_publication_successor_issue',candidate.recorded_at,candidate.recorded_at,
            work.owner_id,candidate.decision_id,proof,encode(public.digest(proof::text,'sha256'),'hex'));
        permit.permit_id := candidate.successor_permit_id;
        permit.generation := candidate.generation;
        permit.route_fence_decision_id := candidate.route_decision_id;
        permit.issued_at := candidate.recorded_at;
        permit.expires_at := candidate.permit_expires_at;
        permit.recovery_command_id := candidate.command_id;
        permit.request_snapshot := permit.request_snapshot || jsonb_build_object(
            'generation',permit.generation,'route_fence_decision_id',permit.route_fence_decision_id,
            'recovery_command_id',permit.recovery_command_id);
        INSERT INTO public.v4_production_effect_permits SELECT (permit).*;
        INSERT INTO public.v4_cycle_events (
            id,workspace_id,subject_id,goal_id,intent_id,cycle_id,schema_version,kind,traceparent,payload,created_at
        ) VALUES (
            gen_random_uuid(),audit.workspace_id,audit.subject_id,audit.goal_id,audit.intent_id,audit.cycle_id,
            audit.schema_version,audit.kind,audit.traceparent,audit.payload || jsonb_build_object(
                'permit_id',permit.permit_id,'decision_id',permit.route_fence_decision_id,'database_time',permit.issued_at),
            permit.issued_at);
        INSERT INTO public.v4_claimed_publication_successor_issues SELECT (candidate).*;
        PERFORM set_config('salience.production_current_dispatch_v1','advance',true);
        UPDATE public.v4_production_current_dispatch pointer
        SET generation=2,current_permit_id=candidate.successor_permit_id,current_claim_id=NULL
        WHERE pointer.operation_id=candidate.operation_id AND pointer.generation=1
          AND pointer.current_permit_id=candidate.permit_id AND pointer.current_claim_id=candidate.claim_id
          AND pointer.idempotency_key=permit.request_snapshot->>'idempotency_key';
        IF NOT FOUND THEN
            RAISE EXCEPTION 'claimed successor issue requires the exact original pointer' USING ERRCODE='42501';
        END IF;
        PERFORM set_config('salience.production_current_dispatch_v1','',true);
        PERFORM set_config('salience.claimed_successor_issue_v1','',true);
        IF candidate.permit_expires_at<=clock_timestamp() THEN
            RAISE EXCEPTION 'claimed successor issue authority expired during the write' USING ERRCODE='42501';
        END IF;
        RETURN to_jsonb(candidate)-'command';
    END
"""

_ROW_GUARD_SOURCE = """
    BEGIN
        IF TG_OP<>'INSERT' THEN
            RAISE EXCEPTION 'claimed successor issue receipt is immutable' USING ERRCODE='42501';
        END IF;
        IF current_user::regrole::oid IS DISTINCT FROM (
            SELECT relowner FROM pg_class WHERE oid=TG_RELID
        ) OR current_setting('salience.claimed_successor_issue_v1',true) IS DISTINCT FROM NEW.command_id::text THEN
            RAISE EXCEPTION 'claimed successor issue requires the protected writer' USING ERRCODE='42501';
        END IF;
        RETURN NEW;
    END
"""

_EVENT_GUARD_SOURCE = """
    BEGIN
        IF NEW.event_kind='claimed_publication_successor_issue' OR NEW.payload->>'schema_version'='salience.p1-claimed-publication-successor-issue.v1' THEN
            IF NEW.event_kind<>'claimed_publication_successor_issue' OR NEW.payload->>'schema_version' IS DISTINCT FROM 'salience.p1-claimed-publication-successor-issue.v1'
               OR current_user::regrole::oid IS DISTINCT FROM (
                   SELECT proowner FROM pg_proc WHERE oid=to_regprocedure('public.v4_issue_claimed_publication_successor_v1(uuid,jsonb)')
               ) OR current_setting('salience.claimed_successor_issue_v1',true) IS DISTINCT FROM NEW.event_id::text
            THEN
                RAISE EXCEPTION 'claimed successor issue event requires the protected writer' USING ERRCODE='42501';
            END IF;
        END IF;
        RETURN NEW;
    END
"""

_CLAIM_FENCE_SOURCE = """
    BEGIN
        IF NEW.generation=2 AND (EXISTS (
            SELECT 1 FROM public.v4_claimed_publication_successor_issues issue
            WHERE issue.successor_permit_id=NEW.permit_id
        ) OR EXISTS (
            SELECT 1 FROM public.v4_production_effect_permits permit
            JOIN public.v4_production_recovery_events evidence ON evidence.event_id=permit.recovery_command_id
            WHERE permit.permit_id=NEW.permit_id AND evidence.event_kind='claimed_publication_successor_issue'
        )) THEN
            RAISE EXCEPTION 'claimed publication successor requires a dedicated claim' USING ERRCODE='42501';
        END IF;
        RETURN NEW;
    END
"""

_COMMIT_GUARD_SOURCE = """
    BEGIN
        IF NEW.event_kind='claimed_publication_successor_issue' AND NOT EXISTS (
            SELECT 1 FROM public.v4_claimed_publication_successor_issues issue
            JOIN public.v4_production_effect_permits permit
              ON permit.permit_id=issue.successor_permit_id AND permit.recovery_command_id=NEW.event_id
             AND permit.expires_at=issue.permit_expires_at AND permit.operation_id=issue.operation_id
             AND permit.generation=issue.generation
            JOIN public.v4_production_current_dispatch pointer
              ON pointer.operation_id=permit.operation_id AND pointer.current_permit_id=permit.permit_id
             AND pointer.generation=permit.generation AND pointer.current_claim_id IS NULL
             AND pointer.idempotency_key=permit.request_snapshot->>'idempotency_key'
            WHERE issue.command_id=NEW.event_id AND issue.work_id=NEW.work_id
              AND issue.permit_expires_at>clock_timestamp()
        ) THEN
            RAISE EXCEPTION 'claimed successor issue requires a current atomic generation advance'
                USING ERRCODE='42501';
        END IF;
        RETURN NULL;
    END
"""

_ROUTINES = (
    (_PROOF_PAYLOAD, _TABLE + ",text,uuid", "p_issue " + _TABLE + ",p_fingerprint text,p_stage_decision uuid",
     "jsonb", "sql", "STABLE", False, _PROOF_PAYLOAD_SOURCE),
    (_READER, "uuid", "p_work_id uuid", "jsonb", "plpgsql", "VOLATILE", True, _READER_SOURCE),
    (_WRITER, "uuid,jsonb", "p_work_id uuid,p_command jsonb", "jsonb", "plpgsql", "VOLATILE", True, _WRITER_SOURCE),
    (_ROW_GUARD, "", "", "trigger", "plpgsql", "VOLATILE", False, _ROW_GUARD_SOURCE),
    (_EVENT_GUARD, "", "", "trigger", "plpgsql", "VOLATILE", False, _EVENT_GUARD_SOURCE),
    (_CLAIM_FENCE, "", "", "trigger", "plpgsql", "VOLATILE", True, _CLAIM_FENCE_SOURCE),
    (_COMMIT_GUARD, "", "", "trigger", "plpgsql", "VOLATILE", True, _COMMIT_GUARD_SOURCE),
)
_TRIGGERS = (
    (_TABLE, "guard_claimed_successor_issue_row", "INSERT OR UPDATE OR DELETE", "ROW", _ROW_GUARD, 31),
    (_TABLE, "guard_claimed_successor_issue_truncate", "TRUNCATE", "STATEMENT", _ROW_GUARD, 34),
    (_EVENTS, "guard_claimed_successor_issue_event", "INSERT", "ROW", _EVENT_GUARD, 7),
    (_CLAIMS, "fence_claimed_successor_issue_claim", "INSERT", "ROW", _CLAIM_FENCE, 7),
)


def _set_allowed_event_kinds(kinds: str) -> None:
    op.execute(
        f"""ALTER TABLE {_EVENTS}
            DROP CONSTRAINT v4_production_recovery_events_event_kind_check,
            ADD CONSTRAINT v4_production_recovery_events_event_kind_check CHECK (event_kind IN ({kinds}))"""
    )


def upgrade() -> None:
    op.execute(
        """DO $$ BEGIN
            IF current_user::regrole::oid IS DISTINCT FROM (
                SELECT proowner FROM pg_proc WHERE oid=to_regprocedure(
                'public.v4_advance_production_current_dispatch_v1(uuid,integer,uuid,uuid,text,uuid)'))
            THEN
                RAISE EXCEPTION 'claimed successor issue requires the existing dispatch function owner';
            END IF;
        END $$"""
    )
    _set_allowed_event_kinds(f"{_OLD_EVENT_KINDS},'{_KIND}'")
    op.execute(
        f"""CREATE TABLE {_TABLE} (
            schema_version text NOT NULL CHECK (schema_version='{_SCHEMA}'),
            work_id uuid NOT NULL UNIQUE REFERENCES public.v4_production_recovery_work(work_id) ON DELETE RESTRICT,
            workspace_id uuid NOT NULL REFERENCES public.workspaces(id) ON DELETE RESTRICT,
            case_id uuid NOT NULL REFERENCES public.v4_recovery_cases(id) ON DELETE RESTRICT,
            operation_id uuid NOT NULL UNIQUE,
            permit_id uuid NOT NULL UNIQUE REFERENCES {_PERMITS}(permit_id) ON DELETE RESTRICT,
            claim_id uuid NOT NULL UNIQUE REFERENCES public.v4_claimed_publication_closures(claim_id) ON DELETE RESTRICT,
            closure_id uuid NOT NULL UNIQUE,
            stage_command_id uuid NOT NULL UNIQUE REFERENCES {_STAGE}(command_id) ON DELETE RESTRICT,
            command_id uuid PRIMARY KEY REFERENCES {_EVENTS}(event_id) ON DELETE RESTRICT,
            successor_permit_id uuid NOT NULL UNIQUE REFERENCES {_PERMITS}(permit_id) ON DELETE RESTRICT,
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
            expires_at timestamptz NOT NULL,
            permit_expires_at timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL,
            command jsonb NOT NULL,
            CHECK (permit_id<>successor_permit_id AND command_id<>stage_command_id
                   AND decision_id<>route_decision_id AND command_id NOT IN (decision_id,route_decision_id)),
            CHECK (
                isfinite(recorded_at) AND isfinite(expires_at) AND isfinite(hold_deadline)
                AND isfinite(permit_expires_at) AND recorded_at<permit_expires_at
                AND permit_expires_at<=least(expires_at,hold_deadline,recorded_at+interval '60 seconds')
            )
        )"""
    )
    op.execute(f"CREATE INDEX ix_v4_claimed_successor_issue_workspace ON {_TABLE}(workspace_id,command_id)")
    op.execute(f"REVOKE ALL ON TABLE {_TABLE} FROM PUBLIC")
    for name, signature, parameters, returns, language, volatility, definer, body in _ROUTINES:
        security = "DEFINER" if definer else "INVOKER"
        op.execute(
            f"""CREATE FUNCTION {name}({parameters}) RETURNS {returns}
                LANGUAGE {language} {volatility} SECURITY {security}
                SET search_path=pg_catalog, public SET timezone='UTC'
                AS $function${body}$function$"""
        )
        op.execute(f"REVOKE ALL ON FUNCTION {name}({signature}) FROM PUBLIC")
    op.execute(
        f"""COMMENT ON FUNCTION {_WRITER}(uuid,jsonb) IS
            'Grant EXECUTE solely to the local fixture issue service that verifies current independent policy and route decisions.'"""
    )
    for table, trigger, action, level, function, _ in _TRIGGERS:
        op.execute(
            f"""CREATE TRIGGER {trigger} BEFORE {action} ON {table}
                FOR EACH {level} EXECUTE FUNCTION {function}()"""
        )
        op.execute(f"ALTER TABLE {table} ENABLE ALWAYS TRIGGER {trigger}")
    op.execute(
        f"""CREATE CONSTRAINT TRIGGER {_COMMIT_TRIGGER} AFTER INSERT ON {_EVENTS}
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION {_COMMIT_GUARD}()"""
    )
    op.execute(f"ALTER TABLE {_EVENTS} ENABLE ALWAYS TRIGGER {_COMMIT_TRIGGER}")
    _install_inventory()


def _install_inventory() -> None:
    from hashlib import sha256

    routines = ",\n".join(
        f"('{name}({signature})','{returns}'::regtype,'{language}','{volatility[0].lower()}',"
        f"{str(definer).lower()},'{sha256(body.encode()).hexdigest()}')"
        for name, signature, _, returns, language, volatility, definer, body in _ROUTINES
    )
    triggers = ",\n".join(
        f"('{table}','{trigger}','{function}()',{mask},false)"
        for table, trigger, _, _, function, mask in _TRIGGERS
    )
    triggers += f",('{_EVENTS}','{_COMMIT_TRIGGER}','{_COMMIT_GUARD}()',5,true)"
    op.execute(
        f"""CREATE FUNCTION {_INVENTORY}(p_workspace_id uuid) RETURNS jsonb
            LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path=pg_catalog, public SET timezone='UTC' AS $inventory$
            WITH prior AS (
                SELECT public.v4_p1_recovery_rollback_inventory_v9(p_workspace_id) AS inventory
            ), expected_routines(signature,return_type,language,volatility,definer,source_hash) AS (
                VALUES {routines}
            ), expected_triggers(relation,name,routine,type_mask,deferred) AS (
                VALUES {triggers}
            ), issue_table AS (
                SELECT oid,relowner,relacl FROM pg_class WHERE oid=to_regclass('{_TABLE}') AND relkind='r'
            ), trusted AS MATERIALIZED (
                SELECT (
                    SELECT count(*)={len(_ROUTINES)} FROM expected_routines expected
                    JOIN pg_proc routine ON routine.oid=to_regprocedure(expected.signature)
                    JOIN pg_language language ON language.oid=routine.prolang
                    JOIN issue_table relation ON relation.relowner=routine.proowner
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
                    SELECT 1 FROM issue_table relation
                    WHERE NOT EXISTS (
                        SELECT 1 FROM aclexplode(coalesce(relation.relacl,acldefault('r',relation.relowner))) acl
                        WHERE acl.grantee=0
                    )
                ) AS definition
            ), issues AS (
                SELECT count(*) AS total,
                       coalesce(jsonb_agg(to_jsonb(issue)-'command' ORDER BY issue.command_id),'[]'::jsonb) AS receipts,
                       coalesce(jsonb_agg(jsonb_build_object(
                           'kind','production_claimed_successor_issue_lineage_mismatch',
                           'work_id',issue.work_id,'command_id',issue.command_id
                       ) ORDER BY issue.command_id) FILTER (WHERE NOT CASE WHEN trusted.definition THEN (
                           (issue.work_id,issue.workspace_id,issue.case_id,issue.operation_id,
                            issue.permit_id,issue.claim_id,issue.closure_id,issue.workflow_namespace,issue.workflow_id,
                            issue.run_id,issue.case_revision,issue.workspace_stop_revision,issue.goal_stop_revision,
                            issue.hold_deadline)
                         = (stage.work_id,stage.workspace_id,stage.case_id,stage.operation_id,
                            stage.permit_id,stage.claim_id,stage.closure_id,stage.workflow_namespace,stage.workflow_id,
                            stage.run_id,stage.case_revision,stage.workspace_stop_revision,stage.goal_stop_revision,
                            stage.hold_deadline)
                           AND stage.recorded_at<=issue.recorded_at AND issue.permit_expires_at<=stage.expires_at
                           AND issue.permit_expires_at<=predecessor.approval_expires_at
                           AND issue.permit_expires_at<=(predecessor.request_snapshot->>'execution_deadline')::timestamptz
                           AND ARRAY[issue.command_id,issue.decision_id,issue.route_decision_id] && ARRAY[
                               stage.command_id,stage.decision_id,stage.route_decision_id,predecessor.route_fence_decision_id,
                               closure.policy_decision_id,closure.route_decision_id] IS FALSE
                           AND public.v4_has_claimed_publication_closure_lineage_v1(
                               issue.work_id,issue.permit_id,issue.claim_id)
                           AND closure.closure_id=issue.closure_id
                           AND (successor.operation_id,successor.generation,successor.recovery_command_id,
                                successor.route_fence_decision_id,successor.expires_at,successor.issued_at)
                             = (issue.operation_id,issue.generation,issue.command_id,issue.route_decision_id,
                                issue.permit_expires_at,issue.recorded_at)
                           AND (to_jsonb(successor)-ARRAY[
                               'permit_id','generation','route_fence_decision_id','expires_at',
                               'issued_at','request_snapshot','recovery_command_id'])
                             = (to_jsonb(predecessor)-ARRAY[
                               'permit_id','generation','route_fence_decision_id','expires_at',
                               'issued_at','request_snapshot','recovery_command_id'])
                           AND successor.request_snapshot=predecessor.request_snapshot||jsonb_build_object(
                               'generation',issue.generation,'recovery_command_id',issue.command_id,
                               'route_fence_decision_id',issue.route_decision_id)
                           AND evidence.event_kind='{_KIND}' AND evidence.work_id=issue.work_id
                           AND evidence.actor_id=work.owner_id AND evidence.policy_decision_id=issue.decision_id
                           AND evidence.occurred_at=issue.recorded_at AND evidence.created_at=issue.recorded_at
                           AND evidence.event_key=evidence.payload->>'event_key'
                           AND evidence.payload={_PROOF_PAYLOAD}(issue,work.request_fingerprint,stage.decision_id)
                           AND evidence.payload_sha256=encode(public.digest(evidence.payload::text,'sha256'),'hex')
                           AND (pointer.generation,pointer.current_permit_id,pointer.idempotency_key)
                             = (issue.generation,issue.successor_permit_id,predecessor.request_snapshot->>'idempotency_key')
                           AND pointer.current_claim_id IS NULL AND NOT EXISTS (
                               SELECT 1 FROM {_CLAIMS} claim WHERE claim.permit_id=successor.permit_id)
                           AND public.v4_p1_rollback_issue_event_matches_v1(successor.permit_id)
                           AND (issue.command->>'expires_at')::timestamptz=issue.expires_at
                           AND (issue.command->>'hold_deadline')::timestamptz=issue.hold_deadline
                           AND issue.command-ARRAY['expires_at','hold_deadline']
                             = to_jsonb(issue)-ARRAY[
                                 'schema_version','work_id','workspace_id','case_id','operation_id','permit_id',
                                 'claim_id','successor_permit_id','generation','recorded_at','command',
                                 'expires_at','hold_deadline','permit_expires_at']
                       ) IS TRUE ELSE false END),'[]'::jsonb) AS blockers
                FROM {_TABLE} issue CROSS JOIN trusted
                LEFT JOIN {_STAGE} stage ON stage.command_id=issue.stage_command_id
                LEFT JOIN public.v4_claimed_publication_closures closure ON closure.claim_id=issue.claim_id
                LEFT JOIN {_PERMITS} predecessor ON predecessor.permit_id=issue.permit_id
                LEFT JOIN {_PERMITS} successor ON successor.permit_id=issue.successor_permit_id
                LEFT JOIN public.v4_production_recovery_work work ON work.work_id=issue.work_id
                LEFT JOIN {_EVENTS} evidence ON evidence.event_id=issue.command_id
                LEFT JOIN public.v4_production_current_dispatch pointer ON pointer.operation_id=issue.operation_id
                WHERE issue.workspace_id=p_workspace_id OR work.workspace_id=p_workspace_id
            ), orphans AS (
                SELECT coalesce(jsonb_agg(jsonb_build_object(
                    'kind','production_claimed_successor_issue_missing_receipt',
                    'work_id',evidence.work_id,'command_id',evidence.event_id
                ) ORDER BY evidence.event_id),'[]'::jsonb) AS blockers
                FROM {_EVENTS} evidence
                JOIN public.v4_production_recovery_work work ON work.work_id=evidence.work_id
                WHERE work.workspace_id=p_workspace_id AND evidence.event_kind='{_KIND}'
                  AND NOT EXISTS (SELECT 1 FROM {_TABLE} issue WHERE issue.command_id=evidence.event_id)
            )
            SELECT inventory || jsonb_build_object(
                'schema_version','salience.p1-recovery-rollback-inventory.v10','migration_head','{revision}',
                'claimed_successor_issues',issues.receipts,
                'relation_counts',(inventory->'relation_counts')||jsonb_build_object('claimed_successor_issues',issues.total),
                'blockers',(inventory->'blockers')||issues.blockers||orphans.blockers||CASE WHEN trusted.definition
                    THEN '[]'::jsonb ELSE jsonb_build_array(jsonb_build_object(
                        'kind','production_claimed_successor_issue_definition_mismatch')) END
            )
            FROM prior CROSS JOIN issues CROSS JOIN orphans CROSS JOIN trusted
            $inventory$"""
    )
    op.execute(f"REVOKE ALL ON FUNCTION {_INVENTORY}(uuid) FROM PUBLIC")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout='3s'")
    op.execute(
        f"""DO $downgrade$ BEGIN
            LOCK TABLE {_EVENTS},{_TABLE} IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM {_TABLE}) OR EXISTS (
                SELECT 1 FROM {_EVENTS} WHERE event_kind='{_KIND}'
            ) THEN
                RAISE EXCEPTION 'claimed successor issue receipt prevents destructive downgrade';
            END IF;
            END $downgrade$"""
    )
    op.execute(f"DROP FUNCTION {_INVENTORY}(uuid)")
    op.execute(f"DROP TRIGGER {_COMMIT_TRIGGER} ON {_EVENTS}")
    for table, trigger, *_ in reversed(_TRIGGERS):
        op.execute(f"DROP TRIGGER {trigger} ON {table}")
    for name, signature, *_ in reversed(_ROUTINES):
        op.execute(f"DROP FUNCTION {name}({signature})")
    op.execute(f"DROP TABLE {_TABLE}")
    _set_allowed_event_kinds(_OLD_EVENT_KINDS)
