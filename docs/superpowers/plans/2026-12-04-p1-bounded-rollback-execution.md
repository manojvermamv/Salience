# Bounded rollback execution implementation plan

Use the deployment adapter ABI to supervise the authenticated prior-worker subprocess. The executor binds to an externally supplied workspace and launch-lock digest and requires explicit effects-disabled production rollback mode. The launcher remains responsible for verifying the image, immutable command, and pre-process and post-process readbacks.

The adapter's `build_rollback_adapter()` supplies `route_authority`, `temporal_readback`, `effects_enabled=False`, and a `deployable_executor` from `build_rollback_executor`. Configure the executor from deployment-owned workspace and lock values. Invoke it on the Linux launcher's main thread with default child-exit handling. Allow enough time for the process to finish and for post-process verification before the matching lease expires. The executor returns the process exit status. A timeout, startup failure, or shutdown signal still requires the launcher's post-process verifier before the launcher reports failure. The deployment must provide containment for a forced supervisor kill and for descendants that leave the worker process group.

The retained prior image from `d9a15f3` exited with status `1` when started with production mode and effects disabled under `--network none`. The installed worker rejects production startup before connecting. This image remains suitable for offline replay and negative startup checks. A positive restart needs an approved prior artifact with a supported production entry point and a live exact-lock claim on the populated qualification scope.

- [x] Add a reusable rollback executor in `salience.workflows.publication_deployment` and test real subprocess success, nonzero exit, timeout, shutdown, process group cleanup, and mismatched scope and effects configuration.
- [x] Exercise the executor in the populated `0065` rollback integration. Verify the same inventory, history, and mock receipts around the child and retain the exact test evidence.
- [x] Record candidate prerequisites and package the executor from detached commit `dd7376c7f9427bd8e2bba3576b305e61bc411ebd`. Target qualification requires an approved prior artifact and external readbacks for a populated claim that matches the candidate lock.

[Deployment ABI](2026-12-04-p1-rollback-executor-wiring.md) · [Recovery design](../specs/2026-10-13-p1-production-recovery-and-alerts-design.md)
