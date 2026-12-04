#!/usr/bin/env python3
"""Transfer a stopped, producerless local qualification slot as its host operator."""

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit
from uuid import UUID

from psycopg import sql
from salience.cycles.production_routing import parse_route_bundle, route_manifest_sha256
from temporalio.service import TLSConfig


MAX_OBSERVATION_AGE = timedelta(seconds=20)


def require_route_binding(binding: dict, route, namespace_id: UUID) -> None:
    scope = route.route_tuple
    endpoint = urlsplit("//" + scope.temporal_endpoint_id)
    expected = {
        "route_id": str(route.route_id),
        "route_manifest_sha256": route_manifest_sha256(route),
        "artifact_lock_sha256": route.artifact_lock_sha256,
        "build_id": route.worker_build_id,
        "image_id": f"sha256:{route.image_sha256}",
        "temporal_server_name": endpoint.hostname,
        "namespace": scope.namespace,
        "namespace_id": str(namespace_id),
        "task_queue": scope.task_queue,
    }
    if (
        any(binding.get(field) != value for field, value in expected.items())
        or UUID(binding["slot_id"]) not in route.slots
        or scope.producer_bindings
        or scope.compatibility_mode != "exact-head"
    ):
        raise PermissionError("host observation does not match the pinned producerless route")


def load_pinned_route(settings: dict, binding: dict):
    raw = Path(settings["launch_lock"]).read_bytes()
    digest = Path(settings["launch_lock_pin"]).read_text()
    if digest != sha256(raw).hexdigest() + "\n":
        raise PermissionError("host observer launch lock differs from deployment trust")
    bundle = json.loads(raw)["production"]["route_bundle"]
    matches = [
        route for route in parse_route_bundle(bundle, expected_lock_sha256=digest.strip())
        if str(route.route_id) == binding["route_id"]
    ]
    if len(matches) != 1:
        raise PermissionError("host observer cannot identify the pinned route")
    return matches[0]


def require_fresh_proof(observation: dict) -> None:
    try:
        boundary = "started_at" if observation["stop_requested_at"] is None else "stop_requested_at"
        requested, finished, observed = (
            datetime.fromisoformat(observation[field])
            for field in (boundary, "finished_at", "observed_at")
        )
        now = datetime.now(timezone.utc)
        eligible = (
            observation["complete"] is True
            and observation["stopped"] is True
            and all(
                type(observation[field]) is int and observation[field] == 0
                for field in ("namespace_workflow_executions", "namespace_schedules")
            )
            and requested <= finished <= observed <= now
            and now - observed <= MAX_OBSERVATION_AGE
        )
    except (KeyError, TypeError, ValueError):
        eligible = False
    if not eligible:
        raise PermissionError("stopped and empty qualification namespace evidence is incomplete or stale")


def retain_proof(path: Path, observation: dict) -> str:
    raw = (json.dumps(observation, sort_keys=True, separators=(",", ":")) + "\n").encode()
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as file:
        file.write(raw)
        file.flush()
        os.fsync(file.fileno())
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return sha256(raw).hexdigest()


def run_admin(admin_psql: Path, database: str, query: sql.Composable) -> str:
    result = subprocess.run(
        [str(admin_psql), "-X", "--set=ON_ERROR_STOP=1", "-qAt", "-d", database],
        input=query.as_string(), text=True, capture_output=True, timeout=8, check=False,
    )
    if result.returncode:
        raise PermissionError("PostgreSQL rejected the local lease compare-and-swap")
    return result.stdout.strip()


def lease_matches(admin_psql: Path, database: str, login: str, binding: dict) -> bool:
    query = sql.SQL("""
        SELECT EXISTS (SELECT FROM salience_route_qualification.slots
        WHERE route_id = {} AND slot_id = {} AND owner_id = {} AND fencing_epoch = {}
          AND login_role = {} AND route_manifest_sha256 = {} AND artifact_lock_sha256 = {}
          AND build_id = {} AND state = 'leased' AND NOT claim_enabled
          AND expires_at > clock_timestamp());
    """).format(*(sql.Literal(value) for value in (
        UUID(binding["route_id"]), UUID(binding["slot_id"]), UUID(binding["owner_id"]),
        binding["fencing_epoch"], login, binding["route_manifest_sha256"],
        binding["artifact_lock_sha256"], binding["build_id"],
    )))
    return run_admin(admin_psql, database, query) == "t"


def verify_journal(admin_psql: Path, database: str, new_login: str, new_owner: UUID,
                   observation: dict, proof_digest: str) -> bool:
    query = sql.SQL("""
SELECT to_regclass('salience_route_qualification.local_transfers') IS NOT NULL AS present
\\gset
\\if :present
SELECT EXISTS (SELECT FROM salience_route_qualification.local_transfers
    WHERE route_id = {} AND slot_id = {} AND old_owner = {} AND old_epoch = {}
      AND new_login = {} AND new_owner = {} AND observation_sha256 = {});
\\else
SELECT false;
\\endif
""").format(*(sql.Literal(value) for value in (
        UUID(observation["route_id"]), UUID(observation["slot_id"]), UUID(observation["owner_id"]),
        observation["fencing_epoch"], new_login, new_owner, proof_digest,
    )))
    return run_admin(admin_psql, database, query) == "t"


def successor_allowed(login: str) -> sql.Composable:
    return sql.SQL("""
        EXISTS (
            SELECT 1 FROM pg_catalog.pg_roles
            WHERE rolname = {new_login} AND rolcanlogin
                AND NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)
                AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = pg_roles.oid)
        )
        AND has_database_privilege({new_login}, current_database(), 'CONNECT')
        AND NOT EXISTS (SELECT FROM pg_database
            WHERE (datname <> current_database() AND has_database_privilege({new_login}, oid, 'CONNECT'))
               OR has_database_privilege({new_login}, oid, 'CREATE,TEMPORARY'))
        AND has_schema_privilege({new_login}, 'salience_route_qualification', 'USAGE')
        AND NOT EXISTS (SELECT FROM pg_namespace AS ns
            WHERE ns.nspname !~ '^pg_' AND ns.nspname <> 'information_schema'
              AND (has_schema_privilege({new_login}, ns.oid, 'CREATE')
                OR (ns.nspname <> 'salience_route_qualification'
                    AND has_schema_privilege({new_login}, ns.oid, 'USAGE'))))
        AND NOT EXISTS (
            SELECT FROM pg_class AS relation JOIN pg_namespace AS ns ON ns.oid = relnamespace
            WHERE ns.nspname !~ '^pg_' AND ns.nspname <> 'information_schema'
            AND CASE
                WHEN relkind IN ('r', 'p', 'v', 'm', 'f') THEN
                    has_table_privilege({new_login}, relation.oid,
                        'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                    OR has_any_column_privilege({new_login}, relation.oid, 'SELECT,INSERT,UPDATE,REFERENCES')
                WHEN relkind = 'S' THEN
                    has_sequence_privilege({new_login}, relation.oid, 'USAGE,SELECT,UPDATE')
                ELSE false
            END)
        AND (
            SELECT array_agg(proc.oid ORDER BY proc.oid)
            FROM pg_proc AS proc JOIN pg_namespace AS ns ON ns.oid = pronamespace
            WHERE ns.nspname !~ '^pg_' AND ns.nspname <> 'information_schema'
              AND has_function_privilege({new_login}, proc.oid, 'EXECUTE')
        ) = ARRAY(
            SELECT exact_function FROM unnest(ARRAY[
                'salience_route_qualification.claim_slot(uuid,uuid,uuid,text,text,text)'::regprocedure::oid,
                'salience_route_qualification.renew_slot(uuid,uuid,uuid,bigint,timestamptz,text,text)'::regprocedure::oid,
                'salience_route_qualification.read_slot(uuid,uuid)'::regprocedure::oid
            ]) AS exact_function ORDER BY exact_function
        )
""").format(new_login=sql.Literal(login))


def rearm(admin_psql: Path, database: str, old_login: str, new_login: str, new_owner: UUID,
          observation: dict, proof_digest: str) -> None:
    require_fresh_proof(observation)
    old_owner = UUID(observation["owner_id"])
    if old_owner == new_owner or old_login == new_login:
        raise PermissionError("transfer requires a distinct boot owner and lease login")
    values = {
        "route": UUID(observation["route_id"]),
        "slot": UUID(observation["slot_id"]),
        "owner": old_owner,
        "epoch": observation["fencing_epoch"],
        "build": observation["build_id"],
        "manifest": observation["route_manifest_sha256"],
        "lock": observation["artifact_lock_sha256"],
        "observed": datetime.fromisoformat(observation["observed_at"]),
        "old_login": old_login,
        "new_login": new_login,
        "new_owner": new_owner,
        "proof": proof_digest,
        "requires_expired_lease": observation["stop_requested_at"] is None,
    }
    query = sql.SQL("""
BEGIN;
SET LOCAL ROLE p1q_lease_owner;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '4s';
SET LOCAL synchronous_commit = on;
CREATE TABLE IF NOT EXISTS salience_route_qualification.local_transfers (
    route_id uuid NOT NULL,
    slot_id uuid NOT NULL,
    old_owner uuid NOT NULL,
    old_epoch bigint NOT NULL,
    old_login name NOT NULL,
    new_owner uuid NOT NULL,
    new_login name NOT NULL,
    observed_at timestamptz NOT NULL,
    observation_sha256 text NOT NULL UNIQUE CHECK (observation_sha256 ~ '^[0-9a-f]{{64}}$'),
    transferred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (route_id, slot_id, old_epoch)
);
WITH rearmed AS (
    UPDATE salience_route_qualification.slots
    SET state = 'terminated', approved_owner_id = {new_owner},
        login_role = {new_login}, claim_enabled = true
    WHERE route_id = {route} AND slot_id = {slot}
        AND state = 'leased' AND NOT claim_enabled AND owner_id = {owner}
        AND approved_owner_id = {owner} AND fencing_epoch = {epoch}
        AND login_role = {old_login} AND build_id = {build}
        AND route_manifest_sha256 = {manifest} AND artifact_lock_sha256 = {lock}
        AND (NOT {requires_expired_lease} OR expires_at <= clock_timestamp())
        AND {observed} BETWEEN clock_timestamp() - interval '20 seconds' AND clock_timestamp()
        AND ({successor_allowed})
    RETURNING route_id, slot_id
), journaled AS (
    INSERT INTO salience_route_qualification.local_transfers
        (route_id, slot_id, old_owner, old_epoch, old_login, new_owner, new_login,
         observed_at, observation_sha256)
    SELECT route_id, slot_id, {owner}, {epoch}, {old_login}, {new_owner}, {new_login},
        {observed}, {proof}
    FROM rearmed
    RETURNING 1
)
SELECT EXISTS (SELECT 1 FROM journaled) AS moved
\\gset
\\if :moved
COMMIT;
\\else
ROLLBACK;
SELECT 1 / 0;
\\endif
""").format(
        successor_allowed=successor_allowed(new_login),
        **{key: sql.Literal(value) for key, value in values.items()},
    )
    try:
        run_admin(admin_psql, database, query)
    except (PermissionError, subprocess.TimeoutExpired):
        if not verify_journal(admin_psql, database, new_login, new_owner, observation, proof_digest):
            raise
        return
    if not verify_journal(admin_psql, database, new_login, new_owner, observation, proof_digest):
        raise PermissionError("the matching committed lease transfer could not be read back")


def stop_worker(settings: dict, binding: dict) -> dict:
    from local_qualification_observer import _inspect_stopped, capture_running_worker

    request_path = Path(settings["stop_request"])
    signal_path = request_path.with_suffix(".signal.json")
    if request_path.exists():
        request = json.loads(request_path.read_bytes())
        if any(request.get(key) != value for key, value in binding.items()):
            raise PermissionError("saved stop request names a different worker")
        try:
            _inspect_stopped(request)
        except PermissionError:
            pass
        else:
            return request | {"signal_acknowledged": signal_path.exists()}
    else:
        request = None
    if not lease_matches(Path(settings["admin_psql"]), settings["lease_database"],
                         settings["old_login"], binding):
        raise PermissionError("running worker does not have the exact live qualification lease")
    capture_running_worker(binding)
    if request is None:
        request = binding | {"stop_requested_at": datetime.now(timezone.utc).isoformat()}
        retain_proof(request_path, request)
    command = ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock", "container"]
    isolated_env = {"PATH": "/usr/bin:/bin"}
    subprocess.run(
        [*command, "kill", "--signal=TERM", binding["container_id"]],
        env=isolated_env, capture_output=True, check=True, timeout=8,
    )
    if not signal_path.exists():
        retain_proof(signal_path, {
            "container_id": binding["container_id"],
            "signal": "SIGTERM",
            "acknowledged_at": datetime.now(timezone.utc).isoformat(),
        })
    subprocess.run(
        [*command, "wait", binding["container_id"]],
        env=isolated_env, capture_output=True, check=True, timeout=45,
    )
    return request | {"signal_acknowledged": True}


async def transfer(settings: dict, binding: dict, proof_path: Path) -> str:
    from local_qualification_observer import observe_stopped_worker

    with Path(settings["operator_lock"]).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        route = load_pinned_route(settings, binding)
        require_route_binding(binding, route, UUID(settings["temporal_namespace_id"]))
        tls = TLSConfig(
            domain=binding["temporal_server_name"],
            server_root_ca_cert=Path(settings["temporal_ca"]).read_bytes(),
            client_cert=Path(settings["temporal_client_cert"]).read_bytes(),
            client_private_key=Path(settings["temporal_client_key"]).read_bytes(),
        )
        if proof_path.exists():
            raise PermissionError("proof path already exists. Reconcile that attempt before retrying")
        admin_psql = Path(settings["admin_psql"])
        database = settings["lease_database"]
        old_login, new_login = settings["old_login"], settings["new_login"]
        new_owner = UUID(settings["new_owner"])
        if str(new_owner) == binding["owner_id"] or old_login == new_login:
            raise PermissionError("transfer requires a distinct boot owner and lease login")
        precheck = sql.SQL("SELECT COALESCE(({}), false);").format(successor_allowed(new_login))
        if run_admin(admin_psql, database, precheck) != "t":
            raise PermissionError("successor does not have exactly the scoped lease privileges")
        binding = stop_worker(settings, binding)
        observation = await observe_stopped_worker(
            binding=binding,
            observation_dsn=Path(settings["observer_dsn_file"]).read_text().strip(),
            temporal_target=settings["temporal_target"],
            tls=tls,
            expected_database=settings["temporal_database"],
            expected_system_id=settings["temporal_database_system_id"],
        )
        # The host observer returns only after positive proof of termination.
        observation = observation | {
            "stopped": True,
            "signal_acknowledged": binding["signal_acknowledged"],
            "temporal_database": settings["temporal_database"],
            "temporal_database_system_id": settings["temporal_database_system_id"],
        }
        require_fresh_proof(observation)
        digest = retain_proof(proof_path, observation)
        rearm(
            admin_psql, database, old_login, new_login, new_owner, observation, digest,
        )
        return digest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("settings", type=Path)
    parser.add_argument("binding", type=Path)
    parser.add_argument("proof", type=Path)
    parser.add_argument("--reconcile", action="store_true", help="check a retained proof against the journal")
    args = parser.parse_args()
    try:
        settings = json.loads(args.settings.read_bytes())
        binding = json.loads(args.binding.read_bytes())
        if args.reconcile:
            raw = args.proof.read_bytes()
            observation = json.loads(raw)
            route = load_pinned_route(settings, binding)
            require_route_binding(observation, route, UUID(settings["temporal_namespace_id"]))
            if any(observation.get(key) != value for key, value in binding.items()):
                raise PermissionError("retained proof names a different worker")
            digest = sha256(raw).hexdigest()
            if not verify_journal(Path(settings["admin_psql"]), settings["lease_database"],
                                  settings["new_login"], UUID(settings["new_owner"]), observation, digest):
                raise PermissionError("no committed lease transfer matches this proof")
        else:
            digest = asyncio.run(transfer(settings, binding, args.proof))
    except PermissionError as error:
        print(f"Transfer denied: {error}", file=sys.stderr)
        return 1
    except (KeyError, OSError, ValueError, subprocess.SubprocessError):
        print("Transfer denied: local evidence or operator services are unavailable", file=sys.stderr)
        return 1
    action = "Committed transfer verified" if args.reconcile else "Slot rearmed"
    print(f"{action}. Observation SHA-256 {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
