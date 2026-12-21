# Routed publication worker runbook

How to launch, stop, transfer and roll back one registration-only publication worker on an authenticated, effects-disabled route, and how to hand a named target to external acceptance. None of this is needed for the fixture stack ([self-hosting.md](self-hosting.md)) or the base contract ([base-contract.md](base-contract.md)).

Status on this branch: the code paths below exist and have fixture tests. Named-target execution, the 22 external acceptance rows and the final audit have not been run. Production effects stay disabled.

Current pins:

| Item | Value |
| --- | --- |
| Migration head | `0067_base_contract`. Base-only migrations after it (`0068_base_safety`, listed in [base_only_migrations.py](../../src/salience/db/base_only_migrations.py)) keep this head and v14 |
| Rollback verifier | `salience.p1-recovery-rollback-verifier.v14` ([p1_recovery_rollback.py](../../src/salience/cycles/p1_recovery_rollback.py)) |
| Route authority protocol | `salience.p1-route-fence.v1` ([production_routing.py](../../src/salience/cycles/production_routing.py)) |
| Launcher | [launch-v4-publication-worker.py](../../scripts/launch-v4-publication-worker.py) |
| Lock builder | [build_publication_worker_launch_lock.py](../../scripts/build_publication_worker_launch_lock.py) |
| Compose service | [compose.routed-publication.yaml](../../deployment/v4/compose.routed-publication.yaml) |
| Lease SQL | [qualification-route-schema.sql](../../deployment/v4/qualification-route-schema.sql), [qualification-schedule-authority.sql](../../deployment/v4/qualification-schedule-authority.sql), [qualification-schedule-dispatch.sql](../../deployment/v4/qualification-schedule-dispatch.sql) |

## 1. Before launch

Choose an isolated target (self-hosted or hosted) with its own PostgreSQL database, Temporal namespace and task queue. Record:

- Operator and independent reader; host or runtime identity; environment, workspace and deployment IDs; UTC window.
- Image digest, container or service identity, network boundary, PostgreSQL primary and migration head, Temporal endpoint, namespace UUID and queue, scoped client identity, the read-only control and trust mounts, mock sink and evidence store.
- From a clean candidate: commit, wheel, image manifest digest, installed runtime and the independently approved v2 launch-lock SHA-256. Build the lock with `--route-bundle` to bind the target route. The installed and database migration head must equal the lock's head (`0067_base_contract` here) or reach it only through base-only migrations; the lock still records `0067_base_contract`.
- Route and slot UUIDs from the authenticated bundle, route tuple and manifest digests, build ID, workflow and activity allowlists. `compatibility_mode` must be `exact-head` and `producer_bindings` empty. Assign an approved owner UUID to the worker instance.

Read back the slot and queue first: the slot must be claimable from the current fenced authority, and the queue must have no producer, backlog or unexpected pollers. Decide how you will observe the worker's active tasks and process exit without relying on Temporal poller history. Keep effects disabled, publication budget at zero, and provider credentials and public egress out of the worker.

## 2. Stage the immutable files

Mount these read-only from deployment-controlled storage. Inject `DATABASE_URL` for the scoped runtime role through the deployment's secret mechanism; never record its value.

| Path | Content |
| --- | --- |
| `/run/salience-control/launch-v4-publication-worker.py` | Launcher bytes pinned by the lock |
| `/run/salience-control/publication-worker-launch-lock.json` | Canonical v2 lock for candidate, runtime and route bundle |
| `/run/salience-control/publication-worker-launch-lock.sha256` | The lock's companion digest |
| `/run/salience-deployment/production-launch-lock.sha256` | Independently approved digest of the same lock bytes |
| `/run/salience-deployment/publication-route-adapter.py` | Reviewed adapter for the target |
| `/run/salience-deployment/publication-route-adapter.sha256` | Independent digest of the adapter |
| `/opt/salience-artifacts/salience.whl` | Wheel inside the candidate image |

Digest files hold one lowercase SHA-256 and a newline. Publish the `/run/salience-deployment` pins through a separate trust channel so replacing candidate files cannot change them.

The adapter exports `build_adapter()` returning an object with `route_authority`, `temporal_connect` and `temporal_readback`:

- `route_authority`: a `QualificationRouteAuthority` ([qualification_route_authority.py](../../src/salience/workflows/qualification_route_authority.py)) on the lease database, using the slot's function-only login (separate from the application database login).
- `temporal_connect(temporal_endpoint_id, *, namespace)` and `temporal_readback.read_worker(route_id, slot_id)`: a `QualificationTemporalAdapter` ([qualification_temporal.py](../../src/salience/workflows/qualification_temporal.py)) built from the route, the observed namespace UUID, mTLS material, the observed worker identity and an async observer returning `QualificationDrainObservation`. Give the observer deadlines and cancellation.

Install the lease schema as its owner and enroll the slot and the approved next boot owner before launch.

## 3. Start one slot

Run the image at its digest with `SALIENCE_DEPLOYMENT_MODE=production`, `SALIENCE_EFFECTS_ENABLED=false` and the three UUIDs:

```bash
exec /usr/local/bin/python -I -B -S \
  /run/salience-control/launch-v4-publication-worker.py \
  --deployment-wiring --mode current --worker-kind deployable \
  --route-id "$P1_ROUTE_ID" --slot-id "$P1_SLOT_ID" --owner-id "$P1_OWNER_ID"
```

The launcher checks the independent lock pin, verifies installed artifacts, runs the isolated child preflight against the database, then loads the adapter, claims the slot, rechecks compatibility and lease, and connects. The worker registers only the route's allowlists and denies activity execution. It exits 78 when a required observation is unavailable.

Compose rehearsal: set `P1_PUBLICATION_IMAGE` (by digest), `P1_CONTROL_BUNDLE_DIR`, `P1_DEPLOYMENT_TRUST_DIR`, `DATABASE_URL`, `P1_ROUTE_ID`, `P1_SLOT_ID`, `P1_OWNER_ID`, then:

```bash
docker compose -f deployment/v4/compose.routed-publication.yaml up publication-worker
```

Record timestamped readbacks of: container ID and image digest; leased route, slot, owner and epoch; manifest and lock digests; workflow and activity pollers on the exact namespace and queue (poller identity = owner UUID, build ID = route). For any authorized denial probe, record the request ID and confirm the denial precedes publication activity and effect and spend counts stay zero.

## 4. Stop and keep evidence

Stop gracefully (`SIGTERM` or `SIGINT`); the launcher validates the drain receipt in process. Keep: stop request and boundary time, launcher exit outcome, a process-stop readback from the runtime or supervisor, and an independent Temporal readback (at or after the boundary) showing zero pollers and zero active tasks for the owner, route and epoch. Hold the slot if any lease or target readback is unavailable, stale, incomplete or mismatched. Start nothing new until the fenced authority shows the transfer.

## 5. Local stop and lease transfer

Uses [local_qualification_observer.py](../../deployment/v4/local_qualification_observer.py) and [local_qualification_transfer.py](../../deployment/v4/local_qualification_transfer.py) on the Docker host, Python 3.13 with Salience installed. Only for a registration-only route: no producers, no schedules, no persisted workflow executions. A route holding any workflow history is refused.

1. Create a new lease-database login with schema usage and execute on only the claim, renew and read functions. The controller re-checks these privileges.
2. Write two JSON files. Settings: lease database; paths to the launch lock and its deployment pin; observer mTLS credentials; namespace UUID; Temporal backing database name and PostgreSQL system ID; read-only observer DSN; protected admin psql wrapper; old and new logins; new boot owner; operator lock; a unique stop-request path. Binding: current container ID, image, start time, route, slot, owner, epoch, build, manifest and lock digests, Temporal endpoint name, namespace and queue.
3. Run:

   ```bash
   python deployment/v4/local_qualification_transfer.py SETTINGS BINDING PROOF
   ```

   It takes the operator lock, checks the boot and lease, records stop intent, sends `SIGTERM`, then requires a stopped-state observation at most 20 seconds old (Docker, Temporal, PostgreSQL; zero schedules and executions). One PostgreSQL transaction checks the old pins, journals the proof digest and rearms the slot. After an interrupted stop, rerun with the same stop-request path.
4. Start the replacement only after reading the committed journal and armed slot; its claim advances the epoch. With an existing proof file, add `--reconcile` to check whether it committed; if not, use a new proof path.

Then verify renewal, old-owner denial, both poller types and unchanged effect counts.

## 6. Rollback

Preflight:

1. Bind the deployed candidate, lock, route, owner and epoch, container, PostgreSQL server and migration, and Temporal namespace and queue to fresh readbacks (observer mTLS identity, read-only login).
2. Run the installed rollback entry point with effects disabled on the scoped database. A stopped, expired slot must deny restart. Without a compatible approved prior artifact or a populated recovery workspace, leave the slot fenced.
3. Check the inventory owner can read the v14 inventory and the worker login cannot execute it directly. If `pgcrypto` was installed by a bootstrap owner with public execute revoked, grant `public.digest(text, text)` and `public.digest(bytea, text)` to the inventory-function owner.

Execution: replace the launcher arguments with

```bash
--deployment-wiring --mode rollback-restart --worker-kind deployable --workspace-id "$WORKSPACE_ID"
```

The adapter must also export `build_rollback_adapter()` with `effects_enabled=False`, the route authority, a synchronous Temporal readback and `deployable_executor`. Build the executor with `build_rollback_executor(workspace_id=..., launch_lock_sha256=..., timeout_seconds=...)` ([publication_deployment.py](../../src/salience/workflows/publication_deployment.py)), using the independently approved lock digest. Run on the launcher's main thread, leave time before lease expiry for final verification, and contain forced kills externally. The registration-only adapter has no rollback factory.

## 7. Schedule actions

In the lease database, install the three SQL files in order (route schema, schedule authority, schedule dispatch). After the slot is claimed, grant its login execute on `salience_route_qualification.authorize_schedule_action` and `reserve_schedule_dispatch` (exact signatures are in the SQL). As owner, insert one enabled row per exact action into `salience_route_qualification.schedule_grants`, binding deployment, environment, route, slot, owner, epoch, manifest, lock and route-tuple digests, operation and permit UUIDs, action and a finite expiry. Renewal in the same epoch keeps grants; a transfer needs new ones. Revoke with `enabled = false`.

Reconcile each authorization decision:

```sql
SELECT decision_id, grant_id, login_role, checked_at, lease_expires_at, grant_snapshot
FROM salience_route_qualification.schedule_decisions
WHERE decision_id = :decision_id;
```

To pause or resume schedules, rebuild the controller per window with `build_schedule_control(...)` ([qualification_schedule_deployment.py](../../src/salience/workflows/qualification_schedule_deployment.py)); it refuses unless `SALIENCE_EFFECTS_ENABLED=false`. It compares each live schedule with its enrollment and holds on drift, missing schedules or truncated history. The [schedule adapter](../../src/salience/workflows/qualification_temporal_schedule.py) reserves a command UUID immediately before dispatch and never resends a reserved command. After a lost reply, describe the schedule and reconcile that same command before advancing.

## 8. Hand off to external acceptance

1. Freeze candidate commit and tree, build provenance, wheel and image digests, launch and adapter pins and the target manifest. Name owners, operators and independent reviewers. Agree on versioned procedures and freshness limits.
2. Keep redacted raw artifacts in a separately controlled evidence store, each with request ID, time, identity, scope, immutable URI and SHA-256.
3. Record all 22 rows and their required check IDs ([_procedure_checks.py](../../src/salience/acceptance/_procedure_checks.py)) against the schema [p1-rg0-rg1-external-acceptance.schema.json](../v4/p1-rg0-rg1-external-acceptance.schema.json).
4. The evidence producer signs the format `1.1` package. A separately held trust file holds the producer's and auditor's Ed25519 public keys.

```bash
python scripts/check-p1-external-acceptance.py \
  --package "$ACCEPTANCE_PACKAGE" \
  --schema docs/v4/p1-rg0-rg1-external-acceptance.schema.json \
  --trust-file "$ACCEPTANCE_TRUST_FILE"
```

At `READY_FOR_FINAL_AUDIT`, the independent auditor takes fresh readbacks, signs a separate disposition bound to the package digest, and the checker runs again. The release decision is separate from the checker.
