# Installed qualification drain and rollback verification

Use the existing host observer to verify the exact stopped worker and the Temporal persistence primary. Use the existing schedule controller for canonical and remote rollback after drain. Both run effects-disabled against disposable resources.

- [x] Add a regression in `tests/unit/test_local_qualification_observer.py` for an exactly enrolled paused schedule without actions. Confirm the existing observer cannot produce this evidence.
- [x] Extend the observer with an explicit schedule scope. Preserve the existing empty-namespace default used for lease transfer. Require an exact complete inventory and a paused schedule with no action history in the bounded rehearsal scope. Verify that mismatched inventory, running actions, and unavailable readbacks hold.
- [x] Run the installed observer on native Temporal mTLS and a disposable PostgreSQL primary. Check live-worker refusal, confirmed exit, and readback of the paused predecessor. Retain the negative and positive results and verify cleanup.
- [x] Exercise the canonical rollback with the existing schedule facade and its real PostgreSQL and Temporal boundaries. Record the next slot and stable repeat readback before declaring the combined procedure verified.

[Schedule target plan](2026-12-04-p1-target-temporal-schedules.md) · [Program plan](2026-12-06-salience-program-qualification.md)

The disposable combined rehearsal verified both poll queues, running-worker refusal, stopped-worker readback, revoked-resume denial, and canonical rollback through the authenticated target. It retained one pause receipt and one resume receipt and recorded an idempotent rollback replay. The worker ran the Temporal SDK with synthetic registrations. Approved launcher provenance and formal named-target acceptance remain open.

## Owner-approved launcher rehearsal

- [x] Build the image and launch controls from the pinned source. Rehearse the fixture application from the real loopback browser with effects disabled. Verify the completed job survives container recreation, replay keeps the same identity, and a valid live request is denied.
- [x] Start the exact registration-only routed launcher on native-mTLS Temporal. Read back the original lease, image digest, and workflow and activity pollers.
- [x] Reproduce graceful stop with the registration-only adapter and record the terminal result. The launcher exited 78 because the adapter provided no independent drain readback. The original slot stayed fenced.
- [ ] Provide independent readback of the worker's stopped polling boundary and scoped active work while the launcher is still alive. Confirm the process exit from the host afterward and keep the two observations bound to the same owner, epoch and candidate. Test incomplete or stale observation first. Rerun the exact launcher and canonical rollback with valid evidence before recording closure.

The in-process observer reached green in the isolated producerless launcher run. A separately running host observer corroborated the SDK stop boundary against Docker, native Temporal mTLS and the read-only persistence primary. The same boot then exited zero and passed the after-exit check. The rehearsal used a split-permission file exchange. Package the observer transport and repeat with the paused predecessor and canonical rollback in the same run.
