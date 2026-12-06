# P1 qualification schedule authority implementation plan

> **For agentic workers:** Use superpowers:subagent-driven-development to implement and review each task. Steps use checkboxes.

**Goal**  
Use deployment-owned PostgreSQL grants to authorize exact schedule actions on a current qualification route lease.

**Architecture**  
The existing qualification lease service stays responsible for the current slot and worker identity. An additive deployment schema upgrade enrolls specific approved schedule actions for that lease. The runtime login uses a restricted function to obtain an action decision. Schedule policy, stop and canonical lifecycle checks remain in their existing application entry points.

**Spec**  
See the [schedule fencing design](../specs/2026-10-13-p1-live-schedule-fencing-design.md) and [route fencing design](../specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md).

## Constraints

- Use the separately scoped qualification lease database. Application migrations stay at `0065_p1_claimed_successor_send` for this slice.
- Keep the existing three lease functions and slot enrollment behavior compatible.
- Positive decisions are limited to the schedule action names already present in the production schedule controller and intent enrollment writer. The provider, recovery and worker activity controls continue to deny without their own authority.
- Qualification remains effects-disabled with a zero publication budget.
- The subsequent installed schedule integration must bind current authorization to the authenticated Temporal namespace, queue and exact schedule mutation. This slice supplies the route decision consumed by that integration.

## Review focus

- A granted operation on a released, expired, renewed or transferred slot must use the current lease rules. Renewal within an exact epoch preserves valid grants. Transfer requires a new grant for the new epoch.
- An owner revocation, expiry, role outside the slot, or authority outage must return a denial.
- Missing or mismatched deployment, environment, tuple digest, route/artifact digests, scope IDs or action must deny.
- The runtime role must be unable to create grants, read grant tables directly, or authorize any publication action.
- New decisions need distinct database-issued identities and retained request scope.

## Task 1. Add exact PostgreSQL schedule action authorization

**Files**

- Add `deployment/v4/qualification-schedule-authority.sql` as an additive installation after `qualification-route-schema.sql`.
- Extend `src/salience/workflows/qualification_route_authority.py`.
- Add regressions to `tests/integration/test_qualification_route_authority.py`.
- Document enrollment, role grants and evidence readback in `deployment/v4/qualification-aws/README.md` or the routed deployment runbook.

**Interface**

Keep `QualificationRouteAuthority.authorize_action(request: RouteFenceRequest) -> RouteFenceDecision`. A successful schedule lookup returns the database-issued decision UUID and retains the exact request object. A missing lookup or PostgreSQL failure returns the existing `route_fence_denied` decision.

- [ ] Add integration tests that grant one exact schedule action against a claimed slot. Require two successful invocations to receive distinct decision UUIDs and verify that the database owner can reconcile each ID to the grant and request. Verify runtime direct access is denied.
- [ ] Exercise each scope mismatch, unauthorized role, missing function/permission, disabled or expired grant, expired lease, slot transfer and a non-schedule action. Record the failing positive regression before implementation.
- [ ] Add the owner-controlled grant and decision tables and one restricted `authorize_schedule_action` routine. Use `session_user`, the current leased slot's complete binding and exact grant tuple. Lock slot first and grant second and evaluate expiry against database time after acquiring locks. Match deployment, environment, route, slot, owner, epoch, manifest, lock, tuple, operation, permit and action. Retain a fresh decision UUID with grant and request scope. Deny missing bindings and prevent general action authorization.
- [ ] Wire the existing adapter to the routine with bound query parameters and reuse the current fail-closed database handling. Leave lease-only installations functional.
- [ ] Run `pytest tests/integration/test_qualification_route_authority.py -q` against separate disposable PostgreSQL and Temporal services. Run `git diff --check` and review the deployment and regression changes.

## Follow-on integration

1. Implement the existing `TemporalScheduleTarget` protocol on the authenticated Temporal connection with exact namespace, queue, action and complete inventory/history checks. Verify that out-of-scope schedules and incomplete history hold, and that pause/resume reconcile by stable command and exact readback.
2. Use both adapters through an installed authenticated schedule entry point. Exercise current grants, revocation before dispatch, pause/stop, lost replies, replay, and approved later-slot rollback. Run synthetic operations with mock provider egress only.
3. Connect recovery case opening, case commands, deadlines and read-only reconciliation through the deployed owner-backed grants. Retain original operation and Temporal identities. Connect approved alert delivery, acknowledgement and escalation independently of case disposition.
4. Qualify the prior worker and restore path, freeze the candidate, and execute the formal checklist after target and procedure approvals.
