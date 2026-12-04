# Single-host development implementation plan

The [P1 closure plan](2026-11-29-p1-recovery-and-qualification-closure.md) calls for a portable, effects-disabled development stack. The checked-in override reuses the fixture API, mock worker launcher, and migration service. The rehearsal uses a separate Compose project.

1. Add a Compose config regression that checks required inputs, a loopback-only API with configurable root path, private internal services, the image and read-only launch bundle, and startup after migration. Verify the test fails without the override, then add `deployment/v4/compose.single-host.yaml`.
2. Document building the image and matching launch bundle from a clean checkout and generating per-project credentials in a private directory. Rehearse on this host under a new Compose project and verify auth, startup sequencing, actual workflow and activity pollers, and durable state across container recreation.
3. Review the diff, run focused regressions and `python3 docs/v4/check.py --self-test`, then record artifact digests and results in the handoff. Keep named-target evidence and signed acceptance tied to their own scope.
