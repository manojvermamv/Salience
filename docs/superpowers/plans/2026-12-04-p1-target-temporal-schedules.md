# P1 qualification Temporal schedule target implementation plan

> **For agentic workers:** Use superpowers:subagent-driven-development and the existing schedule control interfaces.

**Goal**  
Read and control a bounded set of enrolled synthetic schedules through the authenticated qualification Temporal connector.

**Architecture**  
The target adapter implements the existing `TemporalScheduleTarget` protocol and reuses `QualificationTemporalAdapter.temporal_connect` to verify the exact endpoint, namespace UUID and TLS peer. An immutable enrollment supplied by the deployment owner describes the expected route and schedule metadata. Remote facts come from Temporal. The schedule control service continues to own canonical policy, authorization, cursor, command and rollback state.

**Spec**  
See the [schedule fencing design](../specs/2026-10-13-p1-live-schedule-fencing-design.md) and [route fencing design](../specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md).

## Constraints

- Use the authenticated effects-disabled route. Scope mutations to enrolled bound schedules and preserve the configured Temporal action, policies and complete cadence spec except for the required resume window.
- The pinned Temporal 1.23 workflow-backed scheduler can acknowledge an update that it ignores. Verify the postcondition through an independent describe after the RPC. Never treat an acknowledgement as the resulting schedule state.
- A bounded qualification namespace has a complete approved schedule list and synthetic action histories established from inception. Compare cumulative action count with recent results. Hold before certification on a gap or truncation. Long-lived histories with gaps require an approved complete history source.
- Never change existing test or development Temporal images, a currently deployed schedule, application migration, publication controls or gate status for this slice.

## Task 1. Compose an authenticated schedule target

**Files**

- Add `src/salience/workflows/qualification_temporal_schedule.py` for the synchronous protocol adapter and narrowly scoped Temporal RPCs.
- Extend `src/salience/workflows/qualification_temporal.py` with the adapter construction method.
- Add `tests/integration/test_qualification_temporal_schedule.py` for disposable Temporal behavior, using a test connection at the connector boundary. Existing qualification connector tests cover exact authenticated namespace binding.

**Interface**

Implement the existing `list_page(page_token)`, `history_page(remote_schedule_id, page_token)`, `describe(remote_schedule_id)`, `pause(remote_schedule_id, command_key)`, and `resume_after(remote_schedule_id, command_key, start_at)` methods. `QualificationTemporalAdapter.build_schedule_target(...)` supplies its authenticated route and connection to the new implementation. Treat supplied `TemporalScheduleDescriptor` values as owner-approved expected schedule scope. Compute the workflow input SHA-256 over the deterministic serialized Temporal payload container. Pin the full workflow action digest and exact schedule creation timestamp from the approved remote inventory. Validate the actual workflow type, workflow ID, task queue, argument hash, single fixed interval and pinned policies/spec. Use route and canonical metadata from the exact enrollment and active schedule state from live readbacks.

- [ ] Add tests that create a synthetic paused schedule, read complete sorted inventory and empty history, pause an enrolled schedule, resume at a strict later watermark, and re-read the stable result on an exact retry. Require exact scope, no mutation for unknown/out-of-scope schedules, drift denial, and fail-closed handling when history cannot be shown complete. Run the positive test before wiring.
- [ ] Use bounded authenticated RPCs to enumerate every page and confirm expected inventory completeness. Sort scope deterministically for the existing inventory controller. Validate raw Temporal descriptions before creating typed readbacks. Use action count and recent results only when the full set is demonstrably retained. Never expose raw schedule arguments in results.
- [ ] Use the raw `UpdateScheduleRequest` with a nonzero server conflict token and stable request ID from the command key. Keep the schedule action and all unrelated values unchanged. Revalidate exact enrollment and read the resulting note, state and later-slot boundary. After an uncertain result, use the same command identity and reconcile via readback. Refuse resume with running actions or an unexpected predecessor state.
- [ ] Exercise focus tests against disposable PostgreSQL and Temporal, check both scheduler readback and cleanup, and run `git diff --check`.

## Follow-on integration

Use `salience.workflows.qualification_schedule_deployment.build_schedule_control` from the effects-disabled deployment composition. Supply the authenticated route and Temporal adapter, expected lease identity, separately credentialed PostgreSQL route authority, workspace, canonical application database URL, schedule enrollment, source approval IDs, action and incarnation pins, and scoped alert sink. Rebuild from the current lease for each new operating window. The controller provides inventory operations and the canonical binding for `ProductionScheduleCutover`. Prove the deployment credential's scope and revocation ordering against both target and canonical reads. Bind already-applied resume reconciliation to the exact command key before the canonical transition. Use a fresh lease and preserve the route identity across renewal. Capture one complete signed schedule procedure only after the target owner approves the corresponding rows.
