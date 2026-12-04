# Deployment-owned rollback executor wiring

1. Compose a rollback executor and readbacks from the digest-pinned adapter on the explicit `--deployment-wiring --mode rollback-restart` path. Enforce the independent lock, exact runtime, and workspace shape first. Keep the registration-only adapter and fixture startup behavior.
2. Exercise the real launcher with valid and invalid adapter inputs. Require pending verification or missing readbacks to prevent execution. Use a disposable fixture for the positive handoff and retain the before/after ordering.
3. Recheck the live registration target and acceptance boundaries. Positive restart on the target needs an approved compatible prior artifact, approved executor, and populated workspace with a live exact route claim. Backup and restore remain deferred.
