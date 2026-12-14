"""Retain restricted successor authorization for the exact held claimed publication."""

from alembic import op


revision = "0062_p1_claimed_successor_stage"
down_revision = "0061_p1_claimed_closure_evidence"
branch_labels = None
depends_on = None

_SCHEMA = "salience.p1-claimed-publication-successor-stage.v1"
_TABLE = "public.v4_claimed_publication_successor_stages"
_HOLD = "public.v4_claimed_successor_hold_deadline_v1"
_READER = "public.v4_read_claimed_publication_successor_source_v1"
_STAGE = "public.v4_stage_claimed_publication_successor_v1"
_GUARD = "public.v4_guard_claimed_successor_stage_v1"
_INVENTORY = "public.v4_p1_recovery_rollback_inventory_v9"

_HOLD_SOURCE = """
    SELECT CASE WHEN count(*)=1 THEN min((hold.payload->>'fixture_wait_until')::timestamptz) END
    FROM public.v4_claimed_publication_closures closure
    JOIN public.v4_production_recovery_work work
      ON work.work_id=closure.work_id AND work.workspace_id=closure.workspace_id
     AND work.source_id=closure.case_id AND work.operation_id=closure.operation_id
     AND work.request_fingerprint=closure.request_fingerprint
    JOIN public.v4_production_effect_permits permit
      ON permit.permit_id=closure.permit_id AND permit.operation_id=closure.operation_id
     AND permit.generation=closure.generation AND permit.environment_id=closure.environment_id
    JOIN public.v4_cycle_events hold
      ON hold.cycle_id=work.cycle_id AND hold.intent_id=work.intent_id
     AND hold.workspace_id=work.workspace_id AND hold.goal_id=work.goal_id
     AND hold.subject_id=permit.subject_id AND hold.kind='production_publication_liability_held'
     AND hold.payload @> jsonb_build_object(
         'schema_version','salience.p1-production-publication-liability-held.v1',
         'action','reconcile','reason_code','reconciliation_unresolved',
         'operation_id',closure.operation_id,'permit_id',closure.permit_id,'claim_id',closure.claim_id,
         'publication_request_id',permit.request_snapshot->'publication_request_id',
         'publication_plan_id',permit.request_snapshot->'publication_plan_id',
         'publication_attempt_id',permit.request_snapshot->'publication_attempt_id',
         'external_effect_id',permit.request_snapshot->'external_effect_id',
         'job_id',permit.request_snapshot->'job_id',
         'current_publication_plan_id',permit.request_snapshot->'publication_plan_id',
         'current_external_effect_id',permit.request_snapshot->'external_effect_id',
         'publication_request_present',true,'publication_plan_present',true,'publication_attempt_present',true,
         'idempotency_key',permit.request_snapshot->'idempotency_key',
         'budget_id',permit.request_snapshot->'budget_id',
         'budget_reservation_id',permit.request_snapshot->'budget_reservation_id',
         'remote_receipt_id',NULL,'publication_id',NULL)
    WHERE closure.work_id=p_work_id AND closure.claim_id=p_claim_id AND closure.generation=1
      AND (permit.request_snapshot->>'namespace' IS NULL OR permit.request_snapshot->>'namespace'=closure.namespace)
      AND hold.payload ? 'fixture_wait_until'
      AND isfinite((hold.payload->>'fixture_wait_until')::timestamptz)
      AND (hold.payload->>'fixture_wait_until')::timestamptz>(hold.payload->>'held_at')::timestamptz
      AND (hold.payload->>'fixture_wait_until')::timestamptz<=(hold.payload->>'held_at')::timestamptz+interval '2 minutes'
      AND (hold.payload->>'fixture_wait_until')::timestamptz<=(permit.request_snapshot->>'execution_deadline')::timestamptz
      AND hold.created_at<=closure.recorded_at
      AND (hold.payload->>'held_at')::timestamptz<=closure.recorded_at
"""

_READER_SOURCE = """
    DECLARE
        source jsonb;
        proof public.v4_claimed_publication_closures%ROWTYPE;
        snapshot jsonb;
        hold_deadline timestamptz;
        reservation_deadline timestamptz;
        valid_until timestamptz;
    BEGIN
        -- Take the inherited locks in order before examining the retained closure,
        -- original reservation, and evidence that may have arrived after closure.
        source := public.v4_read_claimed_publication_closure_source_v1(p_work_id);
        SELECT * INTO proof FROM public.v4_claimed_publication_closures
        WHERE work_id=p_work_id AND workspace_id=(source->>'workspace_id')::uuid
          AND operation_id=(source->>'operation_id')::uuid AND case_id=(source->>'case_id')::uuid
          AND permit_id=(source->>'permit_id')::uuid AND claim_id=(source->>'claim_id')::uuid
          AND generation=1 AND case_revision=(source->>'case_revision')::integer;
        IF proof.work_id IS NULL THEN
            RAISE EXCEPTION 'claimed successor stage requires the retained original closure' USING ERRCODE='42501';
        END IF;
        SELECT request_snapshot INTO STRICT snapshot FROM public.v4_production_effect_permits
        WHERE permit_id=proof.permit_id;
        PERFORM 1 FROM public.v4_cycle_events hold
        JOIN public.v4_production_recovery_work work ON hold.cycle_id=work.cycle_id
        WHERE work.work_id=p_work_id AND hold.kind='production_publication_liability_held'
          AND hold.payload->>'permit_id'=proof.permit_id::text
          AND hold.payload->>'claim_id'=proof.claim_id::text
        ORDER BY hold.id FOR SHARE OF hold;
        hold_deadline := public.v4_claimed_successor_hold_deadline_v1(p_work_id,proof.claim_id);
        valid_until := least(hold_deadline,(source->>'source_expires_at')::timestamptz);
        IF hold_deadline IS NULL OR valid_until<=clock_timestamp() THEN
            RAISE EXCEPTION 'claimed successor stage requires a current original hold' USING ERRCODE='42501';
        END IF;

        SELECT least(reservation.expires_at,budget.period_end) INTO reservation_deadline
        FROM public.publication_plans plan
        JOIN public.external_effects effect ON effect.id=plan.external_effect_id
        JOIN public.budget_reservations reservation ON reservation.id=plan.budget_reservation_id
        JOIN public.budgets budget ON budget.id=reservation.budget_id
        JOIN public.v4_production_effect_permits permit ON permit.permit_id=proof.permit_id
        WHERE plan.id=(snapshot->>'publication_plan_id')::uuid AND plan.state='reserved'
          AND plan.actual_cost_micros IS NULL
          AND reservation.id=(snapshot->>'budget_reservation_id')::uuid
          AND budget.id=(snapshot->>'budget_id')::uuid AND budget.workspace_id=proof.workspace_id
          AND budget.content_program_id=permit.program_id AND budget.scope='publisher_account:'||permit.account_id
          AND budget.status='active' AND (budget.period_start IS NULL OR budget.period_start<=clock_timestamp())
          AND reservation.job_id=effect.job_id AND reservation.external_effect_id=effect.id
          AND effect.idempotency_key=(source->>'original_key')||chr(58)||'publish'
          AND reservation.reservation_key=effect.idempotency_key AND reservation.status='reserved'
          AND reservation.reserved_amount>0 AND reservation.reserved_amount<'Infinity'::numeric
          AND reservation.estimated_amount BETWEEN 0 AND reservation.reserved_amount
          AND isfinite(reservation.expires_at) AND reservation.expires_at>effect.attempted_at
        FOR SHARE OF reservation,budget;
        IF reservation_deadline IS NULL OR reservation_deadline<=clock_timestamp() OR EXISTS (
            SELECT 1 FROM public.publication_status_events event
            WHERE event.publication_attempt_id=(snapshot->>'publication_attempt_id')::uuid
              AND (event.occurred_at>=proof.recorded_at OR event.created_at>=proof.recorded_at)
        ) OR EXISTS (
            SELECT 1 FROM public.v4_production_recovery_events observation
            WHERE observation.work_id=p_work_id AND observation.event_kind='remote_read_observation'
              AND (observation.occurred_at>=proof.recorded_at OR observation.created_at>=proof.recorded_at)
        ) THEN
            RAISE EXCEPTION 'claimed successor stage conflicts with current publication evidence or reservation'
                USING ERRCODE='42501';
        END IF;
        valid_until := least(valid_until,reservation_deadline);
        IF valid_until<=clock_timestamp() THEN
            RAISE EXCEPTION 'claimed successor stage hold expired during source validation' USING ERRCODE='42501';
        END IF;
        RETURN source || jsonb_build_object(
            'closure',to_jsonb(proof),
            'workflow_namespace',proof.namespace,'workflow_id',snapshot->>'workflow_id',
            'run_id',snapshot->>'workflow_run_id','hold_deadline',hold_deadline,'source_expires_at',valid_until
        );
    END
"""

_STAGE_SOURCE = """
    DECLARE
        command_keys constant text[] := ARRAY[
            'command_id','closure_id','workflow_namespace','workflow_id','run_id','case_revision',
            'workspace_stop_revision','goal_stop_revision','hold_deadline','decision_id','route_decision_id','expires_at'];
        uuid_keys constant text[] := ARRAY['command_id','closure_id','decision_id','route_decision_id'];
        revision_keys constant text[] := ARRAY['case_revision','workspace_stop_revision','goal_stop_revision'];
        text_keys constant text[] := ARRAY['workflow_namespace','workflow_id','run_id'];
        time_keys constant text[] := ARRAY['hold_deadline','expires_at'];
        time_pattern constant text :=
            '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+]00:00)$';
        source jsonb;
        candidate public.v4_claimed_publication_successor_stages%ROWTYPE;
        prior public.v4_claimed_publication_successor_stages%ROWTYPE;
        result jsonb;
    BEGIN
        -- Check evidence in fresh snapshots after acquiring its source locks.
        IF current_setting('transaction_isolation')<>'read committed' THEN
            RAISE EXCEPTION 'claimed successor stage requires read committed' USING ERRCODE='42501';
        END IF;
        IF p_work_id IS NULL OR jsonb_typeof(p_command) IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'exact typed claimed successor stage command required' USING ERRCODE='22023';
        END IF;
        IF NOT p_command ?& command_keys OR p_command - command_keys <> '{}'::jsonb
           OR EXISTS (
               SELECT 1 FROM unnest(uuid_keys) field(key)
               WHERE jsonb_typeof(p_command->field.key)<>'string'
                  OR p_command->>field.key !~ '^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
           ) OR EXISTS (
               SELECT 1 FROM unnest(revision_keys) field(key)
               WHERE jsonb_typeof(p_command->field.key)<>'number'
                  OR p_command->>field.key !~ '^[1-9][0-9]*$'
           ) OR EXISTS (
               SELECT 1 FROM unnest(text_keys) field(key)
               WHERE jsonb_typeof(p_command->field.key)<>'string'
                  OR length(p_command->>field.key) NOT BETWEEN 1 AND 512
                  OR p_command->>field.key ~ '[[:cntrl:]]'
           ) OR EXISTS (
               SELECT 1 FROM unnest(time_keys) field(key)
               WHERE jsonb_typeof(p_command->field.key)<>'string' OR p_command->>field.key !~ time_pattern
           ) THEN
            RAISE EXCEPTION 'exact typed claimed successor stage command required' USING ERRCODE='22023';
        END IF;

        source := public.v4_read_claimed_publication_successor_source_v1(p_work_id);
        IF EXISTS (
            SELECT 1 FROM unnest(revision_keys || text_keys) field(key)
            WHERE p_command->field.key IS DISTINCT FROM source->field.key
        ) OR p_command->'closure_id' IS DISTINCT FROM source->'closure'->'closure_id'
          OR p_command->'decision_id'=source->'closure'->'policy_decision_id'
          OR p_command->'route_decision_id'=source->'closure'->'route_decision_id'
          OR (p_command->>'hold_deadline')::timestamptz<>(source->>'hold_deadline')::timestamptz
        THEN
            RAISE EXCEPTION 'claimed successor stage requires the exact closure, run, hold, case and stops'
                USING ERRCODE='42501';
        END IF;

        candidate := jsonb_populate_record(NULL::public.v4_claimed_publication_successor_stages,
            p_command || jsonb_build_object(
                'schema_version','salience.p1-claimed-publication-successor-stage.v1',
                'work_id',p_work_id,'workspace_id',source->'workspace_id','case_id',source->'case_id',
                'operation_id',source->'operation_id','permit_id',source->'permit_id','claim_id',source->'claim_id',
                'recorded_at',clock_timestamp(),'command',p_command));
        IF candidate.recorded_at<(source->'closure'->>'recorded_at')::timestamptz
           OR candidate.expires_at<=candidate.recorded_at
           OR candidate.expires_at>(source->>'source_expires_at')::timestamptz THEN
            RAISE EXCEPTION 'fresh and bounded claimed successor stage authority required' USING ERRCODE='42501';
        END IF;

        SELECT * INTO prior FROM public.v4_claimed_publication_successor_stages WHERE work_id=p_work_id;
        IF FOUND THEN
            IF prior.command IS DISTINCT FROM p_command THEN
                RAISE EXCEPTION 'claimed successor stage command conflicts with the retained stage' USING ERRCODE='22023';
            END IF;
            result := to_jsonb(prior) - 'command';
        ELSE
            PERFORM set_config('salience.claimed_successor_stage_v1',candidate.command_id::text,true);
            INSERT INTO public.v4_claimed_publication_successor_stages AS stage SELECT (candidate).*
            RETURNING to_jsonb(stage) - 'command' INTO result;
            PERFORM set_config('salience.claimed_successor_stage_v1','',true);
        END IF;
        IF candidate.expires_at<=clock_timestamp() THEN
            RAISE EXCEPTION 'claimed successor stage authority expired during the write' USING ERRCODE='42501';
        END IF;
        RETURN result;
    END
"""

_GUARD_SOURCE = """
    BEGIN
        IF TG_OP<>'INSERT' THEN
            RAISE EXCEPTION 'claimed successor stage receipt is immutable' USING ERRCODE='42501';
        END IF;
        IF current_user::regrole::oid IS DISTINCT FROM (
            SELECT relowner FROM pg_class WHERE oid=TG_RELID
        ) OR current_setting('salience.claimed_successor_stage_v1',true) IS DISTINCT FROM NEW.command_id::text THEN
            RAISE EXCEPTION 'claimed successor stage requires the protected writer' USING ERRCODE='42501';
        END IF;
        RETURN NEW;
    END
"""

_ROUTINES = (
    (_HOLD, "uuid,uuid", "p_work_id uuid,p_claim_id uuid", "timestamptz", "sql", "STABLE", False, _HOLD_SOURCE),
    (_READER, "uuid", "p_work_id uuid", "jsonb", "plpgsql", "VOLATILE", True, _READER_SOURCE),
    (_STAGE, "uuid,jsonb", "p_work_id uuid,p_command jsonb", "jsonb", "plpgsql", "VOLATILE", True, _STAGE_SOURCE),
    (_GUARD, "", "", "trigger", "plpgsql", "VOLATILE", False, _GUARD_SOURCE),
)


def upgrade() -> None:
    op.execute(
        f"""CREATE TABLE {_TABLE} (
            schema_version text NOT NULL CHECK (schema_version='{_SCHEMA}'),
            work_id uuid NOT NULL UNIQUE REFERENCES public.v4_production_recovery_work(work_id) ON DELETE RESTRICT,
            workspace_id uuid NOT NULL REFERENCES public.workspaces(id) ON DELETE RESTRICT,
            case_id uuid NOT NULL REFERENCES public.v4_recovery_cases(id) ON DELETE RESTRICT,
            operation_id uuid NOT NULL,
            permit_id uuid NOT NULL REFERENCES public.v4_production_effect_permits(permit_id) ON DELETE RESTRICT,
            claim_id uuid NOT NULL UNIQUE REFERENCES public.v4_claimed_publication_closures(claim_id) ON DELETE RESTRICT,
            closure_id uuid NOT NULL UNIQUE,
            command_id uuid PRIMARY KEY,
            workflow_namespace text NOT NULL,
            workflow_id text NOT NULL,
            run_id text NOT NULL,
            case_revision integer NOT NULL CHECK (case_revision=1),
            workspace_stop_revision bigint NOT NULL CHECK (workspace_stop_revision>0),
            goal_stop_revision bigint NOT NULL CHECK (goal_stop_revision>0),
            hold_deadline timestamptz NOT NULL,
            decision_id uuid NOT NULL,
            route_decision_id uuid NOT NULL,
            expires_at timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL,
            command jsonb NOT NULL,
            CHECK (
                isfinite(recorded_at) AND isfinite(expires_at) AND isfinite(hold_deadline)
                AND recorded_at<expires_at AND expires_at<=hold_deadline
            )
        )"""
    )
    op.execute(f"CREATE INDEX ix_v4_claimed_successor_stages_workspace ON {_TABLE}(workspace_id,command_id)")
    op.execute(f"REVOKE ALL ON TABLE {_TABLE} FROM PUBLIC")
    for name, signature, params, returns, language, volatility, definer, body in _ROUTINES:
        security = "DEFINER" if definer else "INVOKER"
        op.execute(
            f"""CREATE FUNCTION {name}({params}) RETURNS {returns}
                LANGUAGE {language} {volatility} SECURITY {security}
                SET search_path=pg_catalog, public SET timezone='UTC'
                AS $function${body}$function$"""
        )
        op.execute(f"REVOKE ALL ON FUNCTION {name}({signature}) FROM PUBLIC")
    op.execute(
        f"""COMMENT ON FUNCTION {_STAGE}(uuid,jsonb) IS
            'Retains a stage receipt. Grant EXECUTE solely to the trusted local stage service that verifies current policy and route decisions.'"""
    )
    for trigger, action, level in (
        ("guard_claimed_successor_stage_row", "INSERT OR UPDATE OR DELETE", "ROW"),
        ("guard_claimed_successor_stage_truncate", "TRUNCATE", "STATEMENT"),
    ):
        op.execute(
            f"""CREATE TRIGGER {trigger} BEFORE {action} ON {_TABLE}
                FOR EACH {level} EXECUTE FUNCTION {_GUARD}()"""
        )
        op.execute(f"ALTER TABLE {_TABLE} ENABLE ALWAYS TRIGGER {trigger}")
    _install_inventory()


def _install_inventory() -> None:
    from hashlib import sha256

    expectations = ",\n".join(
        f"('{name}({signature})','{returns}'::regtype,'{language}','{volatility[0].lower()}',"
        f"{str(definer).lower()},'{sha256(body.encode()).hexdigest()}')"
        for name, signature, _, returns, language, volatility, definer, body in _ROUTINES
    )
    op.execute(
        f"""CREATE FUNCTION {_INVENTORY}(p_workspace_id uuid)
            RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path=pg_catalog, public SET timezone='UTC' AS $inventory$
            WITH prior AS (
                SELECT public.v4_p1_recovery_rollback_inventory_v8(p_workspace_id) AS inventory
            ), expected_routines(signature,return_type,language,volatility,definer,source_hash) AS (
                VALUES {expectations}
            ), expected_triggers(name,type_mask) AS (
                VALUES ('guard_claimed_successor_stage_row',31),
                       ('guard_claimed_successor_stage_truncate',34)
            ), stage_table AS (
                SELECT oid,relowner,relacl FROM pg_class WHERE oid=to_regclass('{_TABLE}') AND relkind='r'
            ), trusted AS MATERIALIZED (
                SELECT (
                    SELECT count(*)={len(_ROUTINES)} FROM expected_routines expected
                    JOIN pg_proc routine ON routine.oid=to_regprocedure(expected.signature)
                    JOIN pg_language language ON language.oid=routine.prolang
                    JOIN stage_table relation ON relation.relowner=routine.proowner
                    WHERE routine.prorettype=expected.return_type AND NOT routine.proretset
                      AND routine.prosecdef=expected.definer AND routine.provolatile::text=expected.volatility
                      AND language.lanname=expected.language
                      AND routine.proconfig=ARRAY['search_path=pg_catalog, public','TimeZone=UTC']
                      AND encode(sha256(convert_to(routine.prosrc,'UTF8')),'hex')=expected.source_hash
                      AND NOT EXISTS (
                          SELECT 1 FROM aclexplode(COALESCE(routine.proacl,acldefault('f',routine.proowner))) acl
                          WHERE acl.grantee=0 OR (acl.grantee<>routine.proowner AND (
                              acl.is_grantable OR expected.signature NOT IN ('{_READER}(uuid)','{_STAGE}(uuid,jsonb)')
                          ))
                      )
                ) AND (
                    SELECT count(*)=2 FROM expected_triggers expected
                    JOIN pg_trigger guard ON guard.tgrelid=to_regclass('{_TABLE}') AND guard.tgname=expected.name
                    WHERE guard.tgfoid=to_regprocedure('{_GUARD}()')
                      AND guard.tgtype=expected.type_mask AND guard.tgenabled='A'
                      AND NOT guard.tgisinternal AND guard.tgnargs=0 AND guard.tgqual IS NULL
                ) AND NOT EXISTS (
                    SELECT 1 FROM stage_table relation
                    CROSS JOIN LATERAL aclexplode(COALESCE(relation.relacl,acldefault('r',relation.relowner))) acl
                    WHERE acl.grantee<>relation.relowner AND (acl.grantee=0 OR acl.privilege_type<>'SELECT')
                ) AS definition
            ), stages AS (
                SELECT COALESCE(jsonb_agg(to_jsonb(stage)-'command' ORDER BY stage.command_id),'[]'::jsonb) AS receipts,
                       count(*) AS total,
                       COALESCE(jsonb_agg(jsonb_build_object(
                           'kind','production_claimed_successor_stage_lineage_mismatch',
                           'work_id',stage.work_id,'command_id',stage.command_id
                       ) ORDER BY stage.command_id) FILTER (WHERE trusted.definition AND NOT CASE
                           WHEN trusted.definition THEN (
                               {_HOLD}(stage.work_id,stage.claim_id)=stage.hold_deadline
                               AND stage.workspace_id=closure.workspace_id AND stage.case_id=closure.case_id
                               AND stage.case_revision=closure.case_revision AND stage.operation_id=closure.operation_id
                               AND stage.permit_id=closure.permit_id AND stage.closure_id=closure.closure_id
                               AND stage.workflow_namespace=closure.namespace
                               AND stage.workflow_id=permit.request_snapshot->>'workflow_id'
                               AND stage.run_id=permit.request_snapshot->>'workflow_run_id'
                               AND stage.recorded_at>=closure.recorded_at
                               AND stage.decision_id<>closure.policy_decision_id
                               AND stage.route_decision_id<>closure.route_decision_id
                               AND stage.command->>'expires_at' IS NOT NULL
                               AND (stage.command->>'expires_at')::timestamptz=stage.expires_at
                               AND stage.command->>'hold_deadline' IS NOT NULL
                               AND (stage.command->>'hold_deadline')::timestamptz=stage.hold_deadline
                               AND (stage.command-ARRAY['expires_at','hold_deadline'])=
                                   (to_jsonb(stage)-ARRAY[
                                      'schema_version','work_id','workspace_id','case_id','operation_id','permit_id',
                                      'claim_id','recorded_at','command','expires_at','hold_deadline'])
                           ) IS TRUE ELSE false END),'[]'::jsonb) AS blockers
                FROM {_TABLE} stage CROSS JOIN trusted
                LEFT JOIN public.v4_production_recovery_work work ON work.work_id=stage.work_id
                LEFT JOIN public.v4_claimed_publication_closures closure
                  ON closure.work_id=stage.work_id AND closure.claim_id=stage.claim_id
                LEFT JOIN public.v4_production_effect_permits permit ON permit.permit_id=stage.permit_id
                WHERE stage.workspace_id=p_workspace_id OR work.workspace_id=p_workspace_id
            )
            SELECT inventory || jsonb_build_object(
                'schema_version','salience.p1-recovery-rollback-inventory.v9','migration_head','{revision}',
                'claimed_successor_stages',stages.receipts,
                'relation_counts',(inventory->'relation_counts')
                    || jsonb_build_object('claimed_successor_stages',stages.total),
                'blockers',(inventory->'blockers') || stages.blockers || CASE WHEN trusted.definition
                    THEN '[]'::jsonb ELSE jsonb_build_array(jsonb_build_object(
                        'kind','production_claimed_successor_stage_definition_mismatch')) END)
            FROM prior CROSS JOIN stages CROSS JOIN trusted
            $inventory$"""
    )
    op.execute(f"REVOKE ALL ON FUNCTION {_INVENTORY}(uuid) FROM PUBLIC")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout='3s'")
    op.execute(
        f"""DO $downgrade$ BEGIN
            LOCK TABLE {_TABLE} IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM {_TABLE}) THEN
                RAISE EXCEPTION 'claimed successor stage receipt prevents destructive downgrade';
            END IF;
            END $downgrade$"""
    )
    op.execute(f"DROP FUNCTION {_INVENTORY}(uuid)")
    op.execute(f"DROP TABLE {_TABLE}")
    for name, signature, *_ in reversed(_ROUTINES):
        op.execute(f"DROP FUNCTION {name}({signature})")
