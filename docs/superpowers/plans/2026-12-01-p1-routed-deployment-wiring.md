# P1 routed deployment wiring runbook

The deployment launcher starts one registration-only publication worker on an authenticated, effects-disabled route. Choose an isolated self-hosted or hosted target. Select a stable target identity and an isolated database, Temporal namespace and queue for qualification. The target may use self-hosted Temporal and PostgreSQL. [P1 closure plan](2026-11-29-p1-recovery-and-qualification-closure.md) · [Current deployment](../../v4/validation.md#self-hosted-deployment-and-p1-qualification)

## Before launch

- Record the authorized operator and independent reader, host or runtime identity, environment and workspace IDs, deployment ID, and UTC qualification window.
- Record the exact image digest, service or container identity, network boundary, PostgreSQL primary and migration head, and Temporal endpoint, namespace UUID and task queue. Record the scoped client identity, separate read-only control and trust mounts, mock sink and evidence store.
- From the clean candidate, retain the application commit, wheel, exact image manifest digest, installed runtime, and independently approved v2 launch-lock SHA-256. Use the [launch-lock builder](../../../scripts/build_publication_worker_launch_lock.py) with `--route-bundle` to bind the exact target route. Compare the installed and database migration head with the lock’s production head. The `0065_p1_claimed_successor_send` / rollback v12 evidence applies to its recorded fixture candidate. Record the chosen candidate’s own head and readbacks.
- Select the route UUID and slot UUID from the authenticated bundle. Record the environment and deployment UUIDs, route tuple and manifest digests, Temporal endpoint identity, namespace and queue, build ID, wheel and image digests, and workflow and activity allowlists. Verify `compatibility_mode` is `exact-head` and `producer_bindings` is empty. Assign an approved owner UUID to the worker instance and record its mapping to the container or service instance.
- Read back the target slot and queue before starting. Verify the slot is eligible to claim from the current fenced authority and that the isolated queue has no existing producer, backlog, or unexpected pollers. Establish how the deployment will account for the worker’s active tasks and confirm process termination independently of Temporal poller history or visibility. Keep effects disabled, publication budget at zero, and provider credentials and public egress outside the worker.

## Stage the immutable files

Mount these regular files read-only from deployment-controlled storage. Restrict write access to the release or deployment controls responsible for each artifact. Inject `DATABASE_URL` through the deployment’s secret mechanism for the scoped runtime role. Retain artifact digests and deployment identifiers without recording secret values.

| Path | Content |
| --- | --- |
| `/run/salience-control/launch-v4-publication-worker.py` | Launcher bytes pinned by the candidate lock |
| `/run/salience-control/publication-worker-launch-lock.json` | Canonical v2 lock for the candidate, installed runtime, and target route bundle |
| `/run/salience-control/publication-worker-launch-lock.sha256` | Candidate lock’s companion digest |
| `/run/salience-deployment/production-launch-lock.sha256` | Independently approved digest of the exact same lock bytes, supplied by deployment trust |
| `/run/salience-deployment/publication-route-adapter.py` | Reviewed adapter for the approved target, deployed outside the candidate artifacts |
| `/run/salience-deployment/publication-route-adapter.sha256` | Independently pinned digest of the adapter source bytes |
| `/opt/salience-artifacts/salience.whl` | Wheel retained in the exact candidate image |

Digest files contain a single lowercase SHA-256 value and a trailing newline. Publish the deployment pins through the approved trust channel so replacing candidate files cannot also change the expected digests.

The adapter exports a zero-argument `build_adapter()` factory whose result has attributes `route_authority`, `temporal_connect`, and `temporal_readback`. Use the deployment-owned `salience.p1-route-fence.v1` authority to claim, renew and read the route’s fenced slot. `temporal_connect(temporal_endpoint_id, *, namespace)` returns a client whose `namespace`, `route_endpoint_id`, `route_build_id`, `route_artifact_sha256`, and `route_image_sha256` match the pinned route. `temporal_readback.read_worker(route_id, slot_id)` provides a fresh, complete observation bound to that owner and epoch. The adapter needs bounded calls and target-specific credentials. [Route authority protocol](../../../src/salience/cycles/production_routing.py) · [Worker readback contract](../../../src/salience/workflows/temporal_readback.py)

Install the qualification lease schema as its deployment owner. Enroll the exact slot and approved next boot owner, and give the worker its scoped function-only login. Use that login with `QualificationRouteAuthority`. Construct `QualificationTemporalAdapter` from the authenticated route, observed Temporal namespace UUID, deployment mTLS material, observed worker identity, and a separate asynchronous observer that returns the exact readback and independently verified poll stop time in `QualificationDrainObservation`. Give the observer transport-level deadlines and cancellation support. Return the lease authority, the adapter’s `temporal_connect` method, and the adapter itself as `temporal_readback` from `build_adapter()`. Keep the worker’s lease credential separate from its application database credential. [Lease schema](../../../deployment/v4/qualification-route-schema.sql) · [Temporal connector and readback](../../../src/salience/workflows/qualification_temporal.py)

## Start and observe one slot

Configure the task to run the exact approved image at its digest. Set `SALIENCE_DEPLOYMENT_MODE=production` and `SALIENCE_EFFECTS_ENABLED=false` in its environment. With the manifest’s UUIDs in `P1_ROUTE_ID`, `P1_SLOT_ID`, and `P1_OWNER_ID`, use this command for its worker process.

```sh
exec /usr/local/bin/python -I -B -S \
  /run/salience-control/launch-v4-publication-worker.py \
  --deployment-wiring --mode current --worker-kind deployable \
  --route-id "$P1_ROUTE_ID" --slot-id "$P1_SLOT_ID" --owner-id "$P1_OWNER_ID"
```

The explicit flag selects deployment wiring for `current` / `deployable` and requires the authenticated v2 lock. The launcher checks the independent lock pin, verifies the installed artifacts, and completes normal isolated child preflight against the database before loading the verified adapter or claiming the slot. It then uses the existing routed rehearsal, which checks compatibility and current lease again before connecting to Temporal. The worker registers only the route’s allowlists and denies activity execution. The default Dockerfile and Compose commands remain the fixture entry point. Schedule cutover and producer activation require separate approval and execution.

For an isolated Compose rehearsal, set `P1_PUBLICATION_IMAGE` to the exact candidate image by digest, `P1_CONTROL_BUNDLE_DIR` to the candidate bundle directory, and `P1_DEPLOYMENT_TRUST_DIR` to the independent trust directory. Supply those values, `DATABASE_URL`, and the three UUIDs before invoking the standalone worker service. This service uses the supplied targets and therefore requires the approved route, adapter, and target access. [Routed Compose service](../../../deployment/v4/compose.routed-publication.yaml)

```sh
docker compose -f deployment/v4/compose.routed-publication.yaml up publication-worker
```

Record timestamped readbacks for the running container or service instance ID and exact image digest, the leased route/slot/owner UUIDs and fencing epoch, the route manifest and launch-lock digests, and the workflow and activity pollers on the exact namespace and queue. Match Temporal poller identity to the owner UUID and build ID to the route. Record the request ID and outcomes of any denial probe expressly authorized by the target procedure. Verify the denial precedes canonical publication activity and that the scoped effect and spend counts remain zero.

## Stop and retain evidence

Use the approved graceful stop for the task. The runner handles `SIGTERM` and `SIGINT` as stop requests. The launcher validates the bound drain receipt in process. Retain the stop request and boundary time, the launcher exit outcome, a positive process-stop readback from the container runtime or supervisor, and independent Temporal confirmation of zero active pollers and zero active tasks for the exact owner, route, and epoch. The Temporal readback must be complete, match the pinned endpoint, namespace, queue and registrations, and be observed at or after the recorded drain boundary. Account for historical poller entries and visibility lag with process and active-work observations.

Hold the slot if the lease or target readback is unavailable, stale, incomplete, or mismatched. Keep the original owner, epoch, and request identity in the record. Confirm transfer through the fenced authority and independently read the resulting slot state before any replacement starts. [Drain and rollback contract](../specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md#drain-rollback-and-restart-fence)

## Local stop and lease transfer

Use the [host observer](../../../deployment/v4/local_qualification_observer.py) and [transfer controller](../../../deployment/v4/local_qualification_transfer.py) from the Docker host. Use Python 3.13 with Salience installed. Keep the target in registration-only mode with an empty producer list, no schedules, and a dedicated namespace without persisted workflow executions. This procedure deliberately holds a route that contains any workflow history. Routes carrying work require a separate active-work and liability accounting procedure.

1. Prepare a new PostgreSQL login scoped to the lease database. Grant it schema usage and execute on only the route's claim, renew, and read functions. The controller checks the effective privileges both before shutdown and in the lease transition.
2. Prepare a host-owned settings file and a route binding. Use JSON for both. The settings file names the lease database and points to the retained launch lock and its deployment pin, the mTLS observer credentials, the exact namespace UUID, the Temporal backing database name and PostgreSQL system ID, the read-only observer DSN, and the deployment's protected admin psql wrapper. It names the old and new logins, new boot owner, operator lock, and a unique stop request path. The route binding names the exact current Docker container ID, image, start time, route, slot, owner, epoch, build, manifest and lock digests, and Temporal endpoint name, namespace and queue.
3. Run `python deployment/v4/local_qualification_transfer.py SETTINGS BINDING PROOF` on the host. The controller takes the operator lock, checks the running boot, command and lease, records stop intent on disk, requests SIGTERM, and waits. Its post-exit observer reads Docker, the authenticated Temporal endpoint, and the bound PostgreSQL primary. Check both poller types. Accept historical entries only for the prior owner and build before the observed exit. The controller requires a complete stopped-state observation at most 20 seconds old, with zero schedules and zero persisted executions. In one transaction PostgreSQL checks the old route, slot, owner, epoch and pins, journals the proof digest and rearms the slot. Reuse the same stop request path after an interrupted stop to resume the exact boot. Keep the Docker evidence and operator files under host control and outside worker mounts.
4. Start the pinned replacement only after reading the committed journal and armed slot. The PostgreSQL authority advances the epoch when the replacement claims. With an existing proof file, run the same command with `--reconcile` to check whether the exact proof committed. If it did not commit, retain that attempt and use a new proof path for a fresh observation.

The host disk retains the stop intent and proof and serializes the local operator command. PostgreSQL remains the durable fencing authority. A retained file does not authorize a successor. The host observer uses a separate mTLS certificate and a PostgreSQL login restricted to the execution namespace column and cluster-identity readback. The launcher can exit with code 78 while its in-process observer is unavailable. This local procedure requires positive post-exit evidence and records that earlier exit separately.

After the replacement claims, verify renewal, old-owner denial, both poller types, unchanged canonical effect counts and development sandbox continuity. The [local transfer evidence](../../v4/validation.md#local-host-stop-observation-and-lease-transfer) records the two transitions from epoch one through epoch three and the proof digests.

## Rollback preflight

1. Bind the already-deployed exact candidate, launch lock, route, lease owner and epoch, Docker container, PostgreSQL server and migration, and authenticated Temporal namespace and queue to fresh readbacks. Use the host observer's separate mTLS identity and read-only database login.
2. Exercise the installed rollback entry point with effects disabled and the scoped target database. Preserve independent route, runtime and persistence observations and require a stopped, expired slot to deny restart. Preserve the original scope and leave the slot fenced if a compatible approved prior artifact or populated recovery workspace is unavailable.
3. Exercise the deployed recovery boundary and retained exact-head fixture tests. Keep fixture results and live target readbacks attributable to their scope. Record approval, populated-workspace, and live authority gaps before any positive restart. Keep backup and restore deferred and formal acceptance held.

If the deployment installs `pgcrypto` under a bootstrap owner and revokes default public execution, grant the digest overloads to the owner of the inventory functions. The local target uses `p1q_migration` for that role. Keep the worker login restricted to its exact-head read.

```sql
GRANT EXECUTE ON FUNCTION public.digest(text, text), public.digest(bytea, text) TO p1q_migration;
```

For the recorded `0065_p1_claimed_successor_send` candidate, verify that the inventory owner can read v12 and that the worker login is denied direct inventory execution. An empty inventory provides a scope check. A restart also needs a populated recovery workspace, its exact live route claim, independent worker readback, and a reviewed prior artifact compatible with the current head. The standalone rollback launcher needs a deployment-owned authenticated executor in addition to those readbacks.

The rollback executor's deployment composition must supply the expected v2 launch-lock digest from deployment-controlled trust. Supply it independently of the digest in the candidate bundle. The launcher compares them before loading the installed runtime or invoking the rollback verifier or executor.

The [target preflight](../../v4/validation.md#qualification-target-rollback-and-recovery-preflight) returned an empty inventory. Both launcher probes exited 78 and the expired slot stayed fenced.

## Bounded rollback execution

For an approved rollback, replace the current-mode launcher arguments with `--deployment-wiring --mode rollback-restart --worker-kind deployable --workspace-id "$WORKSPACE_ID"`. The digest-pinned deployment adapter must expose a separate `build_rollback_adapter()` factory with explicit `effects_enabled=False`, the versioned route authority, synchronous Temporal worker readback, and a synchronous executor. The factory composes dependencies. The executor receives the authenticated handoff only after the workspace verifier succeeds. Return an integer process exit status or a completed process with an integer exit status. The launcher rechecks the workspace inventory and readbacks before interpreting the outcome. The registration-only adapter exposes no rollback factory.

Supply [build_rollback_executor](../../../src/salience/workflows/publication_deployment.py) with deployment-owned `workspace_id`, independently approved v2 `launch_lock_sha256` and positive finite `timeout_seconds`. Return the resulting callable as `deployable_executor`. Run the immutable command on the Linux launcher’s main thread with default child-exit handling. Allow time for execution and final verification before lease expiry. Repeat verification even on startup failure, timeout or shutdown. Provide external containment for a forced supervisor kill or descendants that leave the child process group.

The prior `d9a15f3` image exited 1 before connecting under `--network none` in effects-disabled production mode. Use it only for offline replay and negative startup checks. The [bounded executor record](../../v4/validation.md#bounded-rollback-executor) covers packaging at `dd7376c7f9427bd8e2bba3576b305e61bc411ebd` and unchanged v12 inventory, history and mock receipts around a stand-in child. The [later isolated rehearsal](../../v4/validation.md#full-isolated-rollback-target-rehearsal) used a populated fixture and an empty qualification namespace. It did not exercise live lease transfer. See the [recovery design](../specs/2026-10-13-p1-production-recovery-and-alerts-design.md).

## Schedule authority

For separately approved synthetic schedule operations, follow the [installation, grant and decision queries](../../../deployment/v4/qualification-aws/README.md#enroll-a-qualification-schedule-action) in the separate lease database. Install the route, schedule authority and schedule dispatch schemas in that order as deployment owner. After the slot is claimed, grant the slot login execution of `authorize_schedule_action` and `reserve_schedule_dispatch` without direct table or grant management access. Leave application migrations and the three existing lease functions unchanged.

Enroll one finite grant per exact action. Match the login, deployment, environment, route, slot, owner, epoch, manifest, artifact lock, route tuple, operation and permit. Renewal in the same epoch preserves valid grants. Transfer requires new grants. Verify denial on revocation, expiry, release, mismatch or authority failure. Each successful `QualificationRouteAuthority.authorize_action` decision has a distinct database UUID. Reconcile it to the retained grant snapshot and request scope. Lease-only installations deny schedule actions. Provider, recovery and worker activity permissions remain separate. [Schedule fencing design](../specs/2026-10-13-p1-live-schedule-fencing-design.md)

## Temporal schedule control

1. Rebuild the controller with [build_schedule_control](../../../src/salience/workflows/qualification_schedule_deployment.py) for each operating window. Supply the canonical application database URL, workspace, authenticated route, current expected lease, separately credentialed PostgreSQL authority, `QualificationTemporalAdapter`, approved enrollment, source approval IDs, action digests, creation times in nanoseconds and scoped alert sink. Keep effects disabled and use mock provider egress only. Keep policy, stop, cursor and canonical transitions in the application controller and `ProductionScheduleCutover`.
2. Verify the endpoint, TLS peer and namespace UUID. Enumerate the complete approved inventory and compare each live description with its enrollment. Pin the creation time, full workflow action, workflow type and ID, queue, single fixed interval and policies. Hash the deterministically serialized Temporal input payload container without exposing raw arguments. Require complete synthetic history from inception. Match cumulative action count to recent results and verify each run. Hold on drift, missing schedules, unexpected scope or truncated history. Longer histories require an approved complete source.
3. Pause or resume only enrolled bound schedules. Verify revocation before dispatch against target and canonical reads. The [Temporal adapter](../../../src/salience/workflows/qualification_temporal_schedule.py) reserves the command UUID and fingerprint immediately before dispatch, uses the same UUID as request ID and requires a nonzero conflict token. Preserve the action, policies and cadence except for the resume start window. Resume only a drained, paused predecessor with no running actions.
4. Independently describe the result. Temporal 1.23 can acknowledge an ignored update. Check the exact command note, state, changed conflict token and, on resume, a next slot strictly after the approved watermark. For a lost reply, retain the reservation and reconcile the same command UUID and watermark before advancing canonical state. Never resend a reserved command. Hold if the exact outcome cannot be verified. Capture the signed procedure after target-owner approval. [Qualification schedule evidence](../../v4/validation.md#qualification-schedule-adapters)

## Hand off named-target acceptance

1. Freeze the candidate commit and tree, signed build provenance, wheel and image digests, launch and adapter pins, and authenticated target manifest. Assign named accountable owners, operators, and independent reviewers with scoped authorization. Agree on versioned procedures and numeric freshness limits before execution. Keep effects disabled and the publication budget at zero.
2. Preserve redacted raw artifacts under separate evidence-store control. Capture the fenced route claim and epoch from the route authority, the process identity and image from the host runtime, the deployed schema and scope from PostgreSQL, and the registrations and active-work observations from Temporal. Retain the stop request and the independent termination and drain observations with their request IDs, times, identities, target scope, immutable URIs, and SHA-256 digests.
3. Record each of the 22 rows and every additional manifest target against the required check IDs. Give each required check its own immutable raw result. Preserve pre-state and final-state observations and the verified rollback, planned transition, or `NO_MUTATION` record. The routed worker rehearsal supplies evidence only for the specific checks it exercises. [Per-row procedures and five P0 proofs](../specs/2026-10-13-rg0-rg1-external-acceptance-design.md#per-row-external-acceptance-procedures) · [Required check IDs](../../../src/salience/acceptance/_procedure_checks.py)
4. Have the named evidence producer sign the format `1.1` manifest and package. Supply the checker with a separately controlled trust file containing the producer and final auditor's Ed25519 public keys. Keep the signing keys and their custody separate. [Signing and trust format](../../v4/validation.md#signed-external-acceptance-packages)

```sh
python scripts/check-p1-external-acceptance.py \
  --package "$ACCEPTANCE_PACKAGE" \
  --schema docs/v4/p1-rg0-rg1-external-acceptance.schema.json \
  --trust-file "$ACCEPTANCE_TRUST_FILE"
```

When the checker returns `READY_FOR_FINAL_AUDIT`, the named independent auditor takes fresh readbacks for every target, checks the evidence against the current ledgers and deployed candidate, and signs a separate disposition bound to the original package digest. Attach the audit record and run the checker again. The checker reports `gate_state=UNCHANGED`. The accountable release decision is separate. [Final audit and invalidation](../specs/2026-10-13-rg0-rg1-external-acceptance-design.md#invalidation-and-final-audit-handoff)

The development fixture API smoke checks and the isolated route rehearsal have separate evidence. Named-target execution, all 22 external acceptance rows, and final independent audit are `NOT RUN`. RG0 and full RG1 are `HELD`, P2 is `BLOCKED`, and production effects are disabled. [Deployment and qualification status](../../v4/validation.md#self-hosted-deployment-and-p1-qualification)

## Registration rehearsal

Use a separate database migration role. Limit application access to the required schema readback and lease access to the three route functions. Freeze the image, wheel, launch lock, adapter digest, mTLS namespace UUID, queue, route, slot and boot owner. Verify the empty queue and denied inputs before claiming the slot.

Keep producer bindings empty. Check both poller types and the matching lease owner and epoch. An inert start on a different queue must remain unclaimed. The registered workflow must deny its first activity without canonical mutations. Capture counts, histories and the final fenced readback. [Recorded rehearsals](../../v4/validation.md)
