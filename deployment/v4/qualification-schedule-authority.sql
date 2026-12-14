-- Install once as the deployment owner after qualification-route-schema.sql.
BEGIN;

CREATE TABLE salience_route_qualification.schedule_grants (
    grant_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    deployment_id uuid NOT NULL,
    environment_id uuid NOT NULL,
    route_id uuid NOT NULL,
    slot_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    fencing_epoch bigint NOT NULL CHECK (fencing_epoch > 0),
    route_manifest_sha256 text COLLATE "C" NOT NULL CHECK (route_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    artifact_lock_sha256 text COLLATE "C" NOT NULL CHECK (artifact_lock_sha256 ~ '^[0-9a-f]{64}$'),
    route_tuple_sha256 text COLLATE "C" NOT NULL CHECK (route_tuple_sha256 ~ '^[0-9a-f]{64}$'),
    operation_id uuid NOT NULL,
    permit_id uuid NOT NULL,
    action_kind text COLLATE "C" NOT NULL CHECK (action_kind IN (
        'schedule_bind', 'schedule_prepare', 'schedule_activate', 'schedule_poll',
        'schedule_pause', 'schedule_resume', 'schedule_readback', 'schedule_rollback',
        'schedule_admit'
    )),
    enabled boolean NOT NULL DEFAULT false,
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at)),
    FOREIGN KEY (route_id, slot_id) REFERENCES salience_route_qualification.slots,
    UNIQUE (deployment_id, environment_id, route_id, slot_id, owner_id, fencing_epoch,
            route_manifest_sha256, artifact_lock_sha256, route_tuple_sha256,
            operation_id, permit_id, action_kind)
);

CREATE TABLE salience_route_qualification.schedule_decisions (
    decision_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grant_id uuid NOT NULL REFERENCES salience_route_qualification.schedule_grants,
    login_role name NOT NULL,
    checked_at timestamptz NOT NULL,
    lease_expires_at timestamptz NOT NULL,
    grant_snapshot jsonb NOT NULL
);

CREATE FUNCTION salience_route_qualification.authorize_schedule_action(
    p_deployment uuid, p_environment uuid, p_route uuid, p_slot uuid, p_owner uuid,
    p_epoch bigint, p_manifest text, p_lock text, p_tuple text,
    p_operation uuid, p_permit uuid, p_action text
)
RETURNS TABLE (decision_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    current_slot salience_route_qualification.slots%ROWTYPE;
    enrolled salience_route_qualification.schedule_grants%ROWTYPE;
    checked timestamptz;
BEGIN
    SELECT * INTO current_slot FROM salience_route_qualification.slots
    WHERE route_id = p_route AND slot_id = p_slot AND login_role = session_user
        AND state = 'leased' AND owner_id = p_owner AND fencing_epoch = p_epoch
        AND route_manifest_sha256 = p_manifest AND artifact_lock_sha256 = p_lock
    FOR SHARE;
    IF NOT FOUND THEN
        RETURN;
    END IF;

    SELECT * INTO enrolled FROM salience_route_qualification.schedule_grants
    WHERE deployment_id = p_deployment AND environment_id = p_environment
        AND route_id = p_route AND slot_id = p_slot AND owner_id = p_owner
        AND fencing_epoch = p_epoch AND route_manifest_sha256 = p_manifest
        AND artifact_lock_sha256 = p_lock AND route_tuple_sha256 = p_tuple
        AND operation_id = p_operation AND permit_id = p_permit AND action_kind = p_action
        AND enabled
    FOR SHARE;
    IF NOT FOUND THEN
        RETURN;
    END IF;

    checked := clock_timestamp();
    IF current_slot.expires_at <= checked OR enrolled.expires_at <= checked THEN
        RETURN;
    END IF;

    RETURN QUERY
    INSERT INTO salience_route_qualification.schedule_decisions AS audit
        (grant_id, login_role, checked_at, lease_expires_at, grant_snapshot)
    VALUES (enrolled.grant_id, session_user, checked, current_slot.expires_at, to_jsonb(enrolled))
    RETURNING audit.decision_id;
END
$$;

REVOKE ALL ON TABLE salience_route_qualification.schedule_grants,
    salience_route_qualification.schedule_decisions FROM PUBLIC;
REVOKE ALL ON FUNCTION salience_route_qualification.authorize_schedule_action(
    uuid, uuid, uuid, uuid, uuid, bigint, text, text, text, uuid, uuid, text
) FROM PUBLIC;

COMMIT;
