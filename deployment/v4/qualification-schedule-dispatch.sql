-- Install once after qualification-schedule-authority.sql in the separate lease database.
BEGIN;

CREATE TABLE salience_route_qualification.schedule_dispatch_receipts (
    command_id uuid PRIMARY KEY,
    fingerprint text COLLATE "C" NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    decision_id uuid NOT NULL UNIQUE REFERENCES salience_route_qualification.schedule_decisions,
    reserved_at timestamptz NOT NULL
);

CREATE FUNCTION salience_route_qualification.reserve_schedule_dispatch(
    p_deployment uuid, p_environment uuid, p_route uuid, p_slot uuid, p_owner uuid,
    p_epoch bigint, p_manifest text, p_lock text, p_tuple text,
    p_operation uuid, p_permit uuid, p_action text, p_command uuid, p_fingerprint text
)
RETURNS TABLE (fresh boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    current_decision salience_route_qualification.schedule_decisions%ROWTYPE;
    dispatch_deadline timestamptz;
BEGIN
    IF p_action NOT IN ('schedule_pause', 'schedule_resume') OR p_action IS NULL
        OR p_command IS NULL OR p_fingerprint IS NULL
        OR p_fingerprint COLLATE "C" !~ '^[0-9a-f]{64}$' THEN
        RETURN;
    END IF;

    -- The nested function holds the slot and exact grant locks through this transaction.
    -- Fetch its decision in a separate statement so its insert is visible.
    SELECT a.decision_id INTO current_decision.decision_id
    FROM salience_route_qualification.authorize_schedule_action(
        p_deployment, p_environment, p_route, p_slot, p_owner, p_epoch,
        p_manifest, p_lock, p_tuple, p_operation, p_permit, p_action
    ) AS a;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT d.* INTO STRICT current_decision FROM salience_route_qualification.schedule_decisions d
    WHERE d.decision_id = current_decision.decision_id;

    INSERT INTO salience_route_qualification.schedule_dispatch_receipts
        (command_id, fingerprint, decision_id, reserved_at)
    VALUES (p_command, p_fingerprint, current_decision.decision_id, clock_timestamp())
    ON CONFLICT (command_id) DO NOTHING;

    IF FOUND THEN
        -- A competing insert may have delayed this claim. Check the clock after arbitration.
        -- The caller's Temporal RPC has a three-second deadline.
        dispatch_deadline := clock_timestamp() + interval '4 seconds';
        IF current_decision.lease_expires_at <= dispatch_deadline OR
            (current_decision.grant_snapshot->>'expires_at')::timestamptz <= dispatch_deadline THEN
            RAISE EXCEPTION 'insufficient schedule dispatch lifetime' USING ERRCODE = '42501';
        END IF;
        RETURN QUERY SELECT true;
    ELSE
        RETURN QUERY
        SELECT false FROM salience_route_qualification.schedule_dispatch_receipts r
        JOIN salience_route_qualification.schedule_decisions d USING (decision_id)
        WHERE r.command_id = p_command AND r.fingerprint = p_fingerprint
            AND d.login_role = current_decision.login_role
            AND d.grant_id = current_decision.grant_id
            AND (d.grant_snapshot - 'expires_at' - 'enabled')
                = (current_decision.grant_snapshot - 'expires_at' - 'enabled');
    END IF;
END
$$;

REVOKE ALL ON TABLE salience_route_qualification.schedule_dispatch_receipts FROM PUBLIC;
REVOKE ALL ON FUNCTION salience_route_qualification.reserve_schedule_dispatch(
    uuid, uuid, uuid, uuid, uuid, bigint, text, text, text, uuid, uuid, text, uuid, text
) FROM PUBLIC;

COMMIT;
