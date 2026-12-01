-- Install atomically as the deployment owner in the separate qualification
-- lease database. Keep ownership and all table privileges from worker roles.
-- Use a unique login per slot and grant that login USAGE on this schema and
-- EXECUTE on the three functions named in the REVOKE below.
--
-- The deployment owner enrolls the authenticated identity, including the
-- approved worker owner UUID, and sets claim_enabled after checking the target.
-- After a claim, preserve the slot row and epoch. To rearm, independently
-- confirm the prior process stopped and its work drained, then change leased
-- to released or terminated, replace login_role and approved_owner_id with
-- the successor's login and owner UUID, and set claim_enabled. Match the
-- previous owner and epoch in the update and retain the proof externally.
BEGIN;

CREATE SCHEMA salience_route_qualification;

CREATE TABLE salience_route_qualification.slots (
    route_id uuid NOT NULL,
    slot_id uuid NOT NULL,
    login_role name NOT NULL UNIQUE,
    approved_owner_id uuid NOT NULL,
    route_manifest_sha256 text COLLATE "C" NOT NULL
        CHECK (route_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    artifact_lock_sha256 text COLLATE "C" NOT NULL
        CHECK (artifact_lock_sha256 ~ '^[0-9a-f]{64}$'),
    build_id text COLLATE "C" NOT NULL CHECK (btrim(build_id) <> ''),
    lease_ttl_seconds integer NOT NULL DEFAULT 30
        CHECK (lease_ttl_seconds BETWEEN 1 AND 300),
    claim_enabled boolean NOT NULL DEFAULT false,
    state text NOT NULL DEFAULT 'unclaimed'
        CHECK (state IN ('unclaimed', 'leased', 'released', 'terminated')),
    owner_id uuid,
    expires_at timestamptz,
    fencing_epoch bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (route_id, slot_id),
    CHECK (
        (state = 'unclaimed' AND fencing_epoch = 0 AND owner_id IS NULL AND expires_at IS NULL)
        OR (
            state <> 'unclaimed' AND fencing_epoch > 0 AND owner_id IS NOT NULL
            AND expires_at IS NOT NULL AND isfinite(expires_at)
        )
    ),
    CHECK (state <> 'leased' OR (NOT claim_enabled AND approved_owner_id = owner_id)),
    CHECK (NOT claim_enabled OR approved_owner_id IS DISTINCT FROM owner_id)
);

CREATE FUNCTION salience_route_qualification.claim_slot(
    p_route uuid, p_slot uuid, p_owner uuid, p_manifest text, p_lock text, p_build text
)
RETURNS SETOF salience_route_qualification.slots
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    slot salience_route_qualification.slots%ROWTYPE;
BEGIN
    SELECT * INTO slot
    FROM salience_route_qualification.slots
    WHERE route_id = p_route AND slot_id = p_slot AND login_role = session_user
        AND route_manifest_sha256 = p_manifest AND artifact_lock_sha256 = p_lock
        AND build_id = p_build AND claim_enabled AND state <> 'leased'
        AND approved_owner_id = p_owner
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN;
    END IF;

    RETURN QUERY
    UPDATE salience_route_qualification.slots
    SET owner_id = p_owner, fencing_epoch = slot.fencing_epoch + 1,
        expires_at = clock_timestamp() + make_interval(secs => slot.lease_ttl_seconds),
        claim_enabled = false, state = 'leased'
    WHERE route_id = slot.route_id AND slot_id = slot.slot_id
    RETURNING *;
END
$$;

CREATE FUNCTION salience_route_qualification.renew_slot(
    p_route uuid, p_slot uuid, p_owner uuid, p_epoch bigint, p_expiry timestamptz,
    p_manifest text, p_lock text
)
RETURNS SETOF salience_route_qualification.slots
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    slot salience_route_qualification.slots%ROWTYPE;
    checked_at timestamptz;
    new_expiry timestamptz;
BEGIN
    SELECT * INTO slot
    FROM salience_route_qualification.slots
    WHERE route_id = p_route AND slot_id = p_slot AND login_role = session_user
        AND state = 'leased' AND owner_id = p_owner AND fencing_epoch = p_epoch
        AND expires_at = p_expiry AND route_manifest_sha256 = p_manifest
        AND artifact_lock_sha256 = p_lock
    FOR UPDATE;

    IF NOT FOUND THEN
        RETURN;
    END IF;

    checked_at := clock_timestamp();
    new_expiry := checked_at + make_interval(secs => slot.lease_ttl_seconds);
    IF slot.expires_at <= checked_at OR new_expiry <= slot.expires_at THEN
        RETURN;
    END IF;

    RETURN QUERY
    UPDATE salience_route_qualification.slots
    SET expires_at = new_expiry
    WHERE route_id = slot.route_id AND slot_id = slot.slot_id
    RETURNING *;
END
$$;

CREATE FUNCTION salience_route_qualification.read_slot(p_route uuid, p_slot uuid)
RETURNS SETOF salience_route_qualification.slots
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    slot salience_route_qualification.slots%ROWTYPE;
BEGIN
    SELECT * INTO slot
    FROM salience_route_qualification.slots
    WHERE route_id = p_route AND slot_id = p_slot AND login_role = session_user
    FOR SHARE;

    IF FOUND THEN
        IF slot.state = 'leased' AND slot.expires_at <= clock_timestamp() THEN
            slot.state := 'expired';
        END IF;
        RETURN NEXT slot;
    END IF;
END
$$;

REVOKE ALL ON SCHEMA salience_route_qualification FROM PUBLIC;
REVOKE ALL ON TABLE salience_route_qualification.slots FROM PUBLIC;
REVOKE ALL ON FUNCTION
    salience_route_qualification.claim_slot(uuid, uuid, uuid, text, text, text),
    salience_route_qualification.renew_slot(uuid, uuid, uuid, bigint, timestamptz, text, text),
    salience_route_qualification.read_slot(uuid, uuid)
FROM PUBLIC;

COMMIT;
