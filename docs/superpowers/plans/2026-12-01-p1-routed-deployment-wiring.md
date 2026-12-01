# P1 routed deployment wiring runbook

The deployment launcher starts one registration-only publication worker on an authenticated, effect-disabled route. The named environment `salience-p1-qual-use1` is proposed. This runbook records the inputs and observations an authorized operator needs to run the launcher on a named target. [P1 closure plan](2026-11-29-p1-recovery-and-qualification-closure.md) · [Proposed target](../../v4/validation.md#proposed-named-p1-qualification-target)

## Before launch

- Obtain the approved manifest for the specific environment, workspace, deployment, and qualification window. It must identify the operator, evidence producer, and independent auditor, with separately controlled signing identities. For the proposed target, confirm the isolated AWS account and `us-east-1` region, exact ECR image manifest, ECS task definition and worker slot inventory, private Temporal endpoint and namespace, and RDS PostgreSQL 17 primary. Record any separately scoped mock sink in the manifest. These assets and access require deployment-owner confirmation.
- From the clean candidate, retain the application commit, wheel, exact image manifest digest, installed runtime, and independently approved v2 launch-lock SHA-256. Use the [launch-lock builder](../../../scripts/build_publication_worker_launch_lock.py) with `--route-bundle` to bind the exact target route. Compare the installed and database migration head with the lock’s production head. The `0065_p1_claimed_successor_send` / rollback v12 evidence applies to its recorded fixture candidate. Record the chosen candidate’s own head and readbacks.
- Select the route UUID and slot UUID from the authenticated bundle. Record the environment and deployment UUIDs, route tuple and manifest digests, Temporal endpoint identity, namespace and queue, build ID, wheel and image digests, and workflow and activity allowlists. Verify `compatibility_mode` is `exact-head` and `producer_bindings` is empty. Assign an approved owner UUID to the worker instance and record its mapping to the ECS task ARN.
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

## Start and observe one slot

Configure the task to run the exact approved image at its digest. Set `SALIENCE_DEPLOYMENT_MODE=production` and `SALIENCE_EFFECTS_ENABLED=false` in its environment. With the manifest’s UUIDs in `P1_ROUTE_ID`, `P1_SLOT_ID`, and `P1_OWNER_ID`, use this command for its worker process.

```sh
exec /usr/local/bin/python -I -B -S \
  /run/salience-control/launch-v4-publication-worker.py \
  --deployment-wiring --mode current --worker-kind deployable \
  --route-id "$P1_ROUTE_ID" --slot-id "$P1_SLOT_ID" --owner-id "$P1_OWNER_ID"
```

The explicit flag selects deployment wiring for `current` / `deployable` and requires the authenticated v2 lock. The launcher checks the independent lock pin, verifies the installed artifacts, and completes normal isolated child preflight against the database before loading the verified adapter or claiming the slot. It then uses the existing routed rehearsal, which checks compatibility and current lease again before connecting to Temporal. The worker registers only the route’s allowlists and denies activity execution. The default Dockerfile and Compose commands remain the fixture entry point. Legacy fixture launch and rollback restart use their existing controls. Schedule cutover and producer activation require separate approval and execution.

For an isolated Compose rehearsal, set `P1_PUBLICATION_IMAGE` to the exact candidate image by digest, `P1_CONTROL_BUNDLE_DIR` to the candidate bundle directory, and `P1_DEPLOYMENT_TRUST_DIR` to the independent trust directory. Supply those values, `DATABASE_URL`, and the three UUIDs before invoking the standalone worker service. This service uses the supplied targets and therefore requires the approved route, adapter, and target access. [Routed Compose service](../../../deployment/v4/compose.routed-publication.yaml)

```sh
docker compose -f deployment/v4/compose.routed-publication.yaml up publication-worker
```

Record timestamped readbacks for the running task ARN and exact image digest, the leased route/slot/owner UUIDs and fencing epoch, the route manifest and launch-lock digests, and the workflow and activity pollers on the exact namespace and queue. Match Temporal poller identity to the owner UUID and build ID to the route. Record the request ID and outcomes of any denial probe expressly authorized by the target procedure. Verify the denial precedes canonical publication activity and that the scoped effect and spend counts remain zero.

## Stop and retain evidence

Use the approved graceful stop for the task. The runner handles `SIGTERM` and `SIGINT` as stop requests. The launcher validates the bound drain receipt in process. Retain the stop request and boundary time, the launcher exit outcome, the ECS task’s positive `STOPPED` readback, and independent Temporal confirmation of zero active pollers and zero active tasks for the exact owner, route, and epoch. The Temporal readback must be complete, match the pinned endpoint, namespace, queue and registrations, and be observed at or after the recorded drain boundary. Account for historical poller entries and visibility lag with process and active-work observations.

Hold the slot if the lease or target readback is unavailable, stale, incomplete, or mismatched. Keep the original owner, epoch, and request identity in the record. Confirm transfer through the fenced authority and independently read the resulting slot state before any replacement starts. A launcher exit is only one part of the stop evidence. [Drain and rollback contract](../specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md#drain-rollback-and-restart-fence)

Keep the sanitized observations with the exact target, scoped actor identities, candidate, and execution window. Use the separately controlled evidence store and the producer-signed procedure results to check readiness for final audit. The independent auditor uses fresh observations and signs a separate disposition over the original package digest. Until the named target and audit have run, record them as `NOT RUN`. RG0 and full RG1 are `HELD`, P2 is `BLOCKED`, and production effects remain disabled. [External acceptance procedures](../specs/2026-10-13-rg0-rg1-external-acceptance-design.md#per-row-external-acceptance-procedures) · [Readiness and signed evidence](../../v4/validation.md#signed-external-acceptance-packages)
