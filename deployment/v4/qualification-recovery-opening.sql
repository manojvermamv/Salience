-- Install as the canonical database owner. Grant the caller only schema usage
-- and execute on open_case(jsonb). Keep direct writer access with the owner.
CREATE SCHEMA salience_recovery_qualification;
REVOKE ALL ON SCHEMA salience_recovery_qualification FROM PUBLIC;

CREATE TABLE salience_recovery_qualification.opening_grants (
    login name NOT NULL,
    request jsonb NOT NULL CHECK (jsonb_typeof(request) = 'object'),
    authority jsonb NOT NULL CHECK (jsonb_typeof(authority) = 'object'),
    enabled boolean NOT NULL DEFAULT false,
    PRIMARY KEY (login, request)
);
REVOKE ALL ON salience_recovery_qualification.opening_grants FROM PUBLIC;

CREATE FUNCTION salience_recovery_qualification.open_case(p_request jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog
AS $$
DECLARE
    grant_row salience_recovery_qualification.opening_grants%ROWTYPE;
    receipt jsonb;
    preclaim boolean := p_request->>'opening_kind' = 'expired_unclaimed_permit';
BEGIN
    SELECT * INTO grant_row
    FROM salience_recovery_qualification.opening_grants
    WHERE login = session_user AND request = p_request
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'exact deployment opening grant required' USING ERRCODE = '42501';
    END IF;
    IF preclaim THEN
        receipt := public.v4_open_production_preclaim_case_v1(p_request, NULL);
    ELSE
        receipt := public.v4_open_production_recovery_case_v1(p_request, NULL);
    END IF;
    IF receipt IS NOT NULL THEN
        RETURN receipt;
    END IF;
    IF NOT grant_row.enabled THEN
        RAISE EXCEPTION 'current deployment opening grant required' USING ERRCODE = '42501';
    END IF;
    IF preclaim THEN
        RETURN public.v4_open_production_preclaim_case_v1(p_request, grant_row.authority);
    END IF;
    RETURN public.v4_open_production_recovery_case_v1(p_request, grant_row.authority);
END;
$$;
REVOKE ALL ON FUNCTION salience_recovery_qualification.open_case(jsonb) FROM PUBLIC;
