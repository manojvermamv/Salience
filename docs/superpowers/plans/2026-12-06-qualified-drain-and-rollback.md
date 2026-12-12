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
- [x] Test incomplete and stale drain evidence. Obtain independent pre-exit readback of stopped polling and scoped active work, confirm host-observed process exit for the same owner and epoch, and exercise canonical rollback from the exact launcher on the disposable target.

On December 12, candidate `c1b31bf6eb838712d76d6aa37b1b6af32419f2e6` passed the combined rehearsal from a pinned image rebuilt from a clean Git archive. The host observer used the split-permission file exchange, Docker, native Temporal mTLS and the read-only persistence primary. It corroborated the shutdown boundary while the registration-only launcher was still running and confirmed that the same boot exited zero. The enrolled schedule remained paused when the resume grant was revoked. Restoring the grant let canonical rollback resume at the first minute slot after the watermark. Exact replay preserved the schedule and canonical state, with two mutation receipts and zero observed workflow executions during drain. The run and cleanup both exited zero. Evidence is retained under `artifacts/v4/desk-plant-care-2026-12-12/`.

The signed scope, named authorities and independent acceptance for the formal target remain open. [Qualification program plan](2026-12-06-salience-program-qualification.md)
