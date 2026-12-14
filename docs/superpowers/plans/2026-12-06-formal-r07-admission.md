# Formal R07 admission execution plan

R07 qualifies the single G0 admission decision on an approved target with publication effects disabled and a zero publication budget. The local rehearsal uses PostgreSQL and Temporal fixtures with synthetic goals. The deployed schedule admission uses the existing production-shaped enrollment path. Keep its authorization checks in place and use the canonical admission engine. [Formal row contract](../specs/2026-10-13-rg0-rg1-external-acceptance-design.md#per-row-external-acceptance-procedures)

## Preparation

- [ ] Bind the exact reviewed build, deployment, workspace, account, schema, route and policy to the signed run manifest. Read back effects disabled and zero publication budget.
- [ ] Verify current R05 and R06 results on that scope, the production-policy prerequisite, and the authorized procedure, rollback, evidence retention and freshness limits.
- [ ] Assign the admission owner, operator and a distinct independent reviewer. Obtain read access to the goal, baseline, quota, capacity, permit and no-effect sink counters. Use separate synthetic goals or requests to isolate the first decision predicate each case should reach.
- [ ] Resolve trial applicability with the accountable owner and reviewer. The current no-trial contract has no assignments. The formal case stays open until the owner and reviewer record applicability on the approved target. If trials are enabled under later phase authority, prepare an approved enrollment and a separate ineligible enrollment with the same other admission prerequisites. Record any unresolved check as held.

## Procedure and evidence

| Sequence | Required check | Exact observable |
| --- | --- | --- |
| 1 | Approved goal | Current linked goal and baseline. One admission, cycle and start record for the exact due intent. A replay retains the same IDs. |
| 2 | Stale admission | Superseded revision or expired request returns the expected stale decision before allocation. |
| 3 | Overlap | In-flight slot conflict is coalesced or blocked according to the bound overlap policy, with no extra cycle or dispatch. |
| 4 | Out of scope | Foreign actor, workspace or account is denied at the actual authority boundary. Capture its access or route readback even when the command never reaches G0. |
| 5 | Capacity | Exhaust active-cycle capacity while total quota remains available. Record a capacity deferral and verify no new cycle. |
| 6 | Quota | Reach the per-goal cycle limit with available active-cycle capacity. Record the quota denial and stable replay. |
| 7 | Budget | Hit the scoped allocation limit while the other predicates pass. Expect `deferred/budget_capacity` and read back unchanged reservations and allocations for the deferred request. |
| 8 | Trial eligibility | Record the approved applicability decision. If enabled, prove the ineligible enrollment gets an exact denial and the eligible control reaches G0. Local unknown trial field rejection is fixture evidence. |
| 9 | No permit or call | Compare before and after canonical admissions, cycles, outbox, allocations, permits and attempts for every denied intent, plus independent sink counters. For a deferred decision, confirm the same eligibility revision remains fenced until an authorized wake. |

Preserve request, result, actor, target and trace IDs and the canonical before and after readbacks. Keep decisions and receipts. Cancel or archive only the approved synthetic inputs. The reviewer independently checks the predicates and no-effect evidence, then records the row disposition against the signed manifest. Collect exact executable, entry point, arguments and digest from the approved target before the formal run.

## Local implementation and review

- [x] Exercise G0 with the quota, capacity and overlap predicates using the canonical database. Confirm one stable decision and no extra work at quota denial.
- [x] Exercise production-shaped enrollment plus admission with a deliberately missing baseline, durable intent, valid route grant and a baseline hold. Keep the separately approved-baseline positive control. Recheck replay and no dispatch eligibility on a held request.
- [x] Run the cadence, admission, budget, goal and baseline checks, the signed no-trial ingress test and the production-shaped schedule admission checks. Retain JUnit, source hashes, and cleanup readback.
- [x] Review the local changes and update the draft evidence record. Formal R07 stays `NOT RUN` until approved scope and its prerequisites are verified.
