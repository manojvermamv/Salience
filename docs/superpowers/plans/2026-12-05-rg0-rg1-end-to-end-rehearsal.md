# RG0 and RG1 end-to-end qualification plan

For open work see [remaining work](../../remaining-work.md). Use this procedure for an effects-disabled qualification run. The execution manager records prerequisites, owners, evidence and retries. Keep the operator, row approver, producer, independent reviewer, auditor and release authority identifiable. Record conflicts of interest and preserve independent read access.

## Test setup

Use a disposable Compose project in an isolated rehearsal environment, a wheel built from the current workspace, PostgreSQL at the candidate migration head, and a fresh Temporal namespace. Keep the lease credential separate from the canonical database credential. Use a synthetic workspace, goal, schedule, publication operation, mock provider, and local alert recipient. Use a zero publication budget. Preserve the existing development and qualification deployments. Before signing a candidate, repeat the applicable checks on the reviewed, frozen build and approved target.

## Manager's execution checklist

For a local rehearsal, pin the source and wheel and label simulated roles. Retain skipped and failed checks alongside successful ones. Continue independent checks around a missing approval, but hold dependent steps. Only signed formal evidence can change the ledger.

| Step | Manager action and test | Completion evidence |
| --- | --- | --- |
| 01. Baseline and intake | Read the local branch and dirty paths, remote heads and PR, repository rules, current release ledgers and development health. Inventory draft target, checklist, toolchain, evidence and existing deployment. Run the synthetic checker as a negative control. | Record current branch, candidate base, formal row count, protection/required-check visibility, PR status, missing appointments and no-effect state. Store command output and checker result. |
| 02. Open qualification scope | Prepare an isolated self-hosted or hosted target proposal. Bind the environment, deployment, synthetic workspace, account allowlist, secret references, network and egress controls, database roles, Temporal mTLS namespace and queue, storage, telemetry and restore destination. Assemble the appointment and approval packet, including per-row operator and reviewer, producer and independently managed trust, final auditor and release authority. | Approved scope and named authority records with references, validity windows and independent read access. Prove credentials are scoped and the target can reject cross-workspace, revoked and expired authority. |
| 03. Close schedule and route wiring | Connect the installed schedule factory through the target operator entry point to deployment-owned PostgreSQL authority and the authenticated Temporal transport. Recheck exact leases, enrollment and distinct credentials. Exercise pause, due admission, rollback to a later slot and unknown acknowledgment, including route drain/transfer. | Exact remote state and canonical cursor agree. Denials have zero mutation, retries have one reserved send, and unresolved commands retain a fenced outcome. Record the worker/queue and before/after stop, drain and route readbacks. |
| 04. Close recovery wiring | Connect the normal case-opening entry point to deployment-owned authorization and the canonical writers. Exercise claimed unknown and expired unclaimed operations, exact retry, authority change/revocation, and the configured read-only provider reconciliation path with mock effects. | Exact original operation, permit/claim, workflow and case receipt match across retry. Verify revoke/write ordering and scoped denial. Reconcile deadline work, remote result and retained liabilities. |
| 05. Close collector and alert wiring | Register the approved collector, destination, named acknowledger and escalation path. Trigger a correlated no-secret hold event and inject a lost response, restart and missed acknowledgment. | Separate collector export/delivery proof, external receipt, named acknowledgment and escalation receipt. Replay uses one delivery identity per tier and preserves the recovery hold. This evidence feeds R01 as well as the relevant RG1 rows. |
| 06. Close backup and restore | Obtain approved retention, jurisdiction, RPO/RTO and restore scope. Quiesce writers and recover canonical PostgreSQL, Temporal persistence and visibility, managed object data and required role/configuration state into the isolated destination. Reconcile pending remote outcomes before allowing resume. | Capture encryption/retention and authority readbacks, namespace and history identity, restored byte hashes and access denials, measured RPO/RTO, and safe cleanup. R69 consumes this evidence. |
| 07. Verify and freeze candidate | Complete the bounded P1 increment evidence, resolve repository enforcement and exact-head CI, and collect the separate formal PR approval. Build from a reviewed clean tree, verify migration, pin wheel, images, launcher and config, and deploy via the approved path. Sign the run manifest before row execution. | One exact commit/tree, signed provenance, compatible rollback artifact, immutable deployment/target digests, runbooks, approved freshness limits and mutation contracts, and effects-disabled/zero-budget readbacks. |
| 08. Formal wave 1 | Execute R01, R22, R69, R16F, R23F in that order using the per-row checklist. | Cover all five distinct P0 proofs: independent safety review, identity/ingress, managed storage/restore, collector/alert delivery, and remote repository enforcement. Preserve external and independent readbacks for each row. |
| 09. Formal wave 2 | Execute R02, R03, R05 in that order after their prerequisites pass. | All required child checks and the signed row dispositions for this wave. |
| 10. Formal wave 3 | Execute R06, R15, R53 in that order after their prerequisites pass. | All required child checks and the signed row dispositions for this wave. |
| 11. Formal wave 4 | Execute R07, R17, R32 in that order after their prerequisites pass. | All required child checks and the signed row dispositions for this wave. |
| 12. Formal wave 5 | Execute R08, R10, R18, R33, R35 in that order after their prerequisites pass. | All required child checks and the signed row dispositions for this wave. |
| 13. Formal wave 6 | Execute R09, R13, R34 in that order after their prerequisites pass. | All required child checks and the signed row dispositions for this wave. |
| 14. Audit and release decision | Assemble and hash the immutable package, obtain the producer signature, and run the pinned checker with independent trust. Handoff to the final auditor for a fresh readback of all 22 rows and both ledgers. Re-run the checker over the completed package and present the specified disposition to the release authority. | Producer signature, independently signed final disposition, checker output, and recorded exact-candidate RG0/full RG1 decision. |
| 15. P2 readiness | Open Slice 8 after the recorded GO. Prepare and test provider/account capability proposals, permission scope, quotas, budget, expiry and remediation with effects disabled. | Reviewed Slice 8 evidence and its own gate decision. Continue later applicable slices in program order, each with its own spec, evidence and approval. |
| 16. Publication canary | After applicable later gates pass, prepare provider, account, goal, duration, workload budget and stop limits. Obtain separate signed rollout approval, then execute and watch one bounded canary under the approved scope. | Live end-to-end evidence, alert/stop and rollback proof, reconciliation and reviewed decision to stop or expand. Expansion requires its own approval. |

## Formal row execution

Use one run manifest and the existing checklist of 22 rows and 121 checks per primary target. Expand account/resource child checks where the row requires them. Within each row, verify prerequisites, read exact pre-state and record the signed procedure and principal before executing. Capture the positive result and expected denials with raw redacted output, timestamps, command and trace IDs, and an external receipt or readback. Have the independent reviewer confirm scope, freshness, rollback or verified transition, and final liabilities before recording the row disposition. Retain immutable paths and digests. A missing prerequisite, stale observation, unknown mutation or failed rollback holds dependent work. A changed common manifest requires a new run. Row-specific drift requires a rerun of the affected row and its dependents.

Run the checker from the frozen toolchain using the package and approved trust file:

```sh
python scripts/check-p1-external-acceptance.py \
  --package "$SAL_ACCEPTANCE_PACKAGE" \
  --schema docs/v4/p1-rg0-rg1-external-acceptance.schema.json \
  --trust-file "$SAL_ACCEPTANCE_TRUST"
```

### Execution record

Working records are under `artifacts/v4/p1-rg0-rg1-readiness-cd21ba3/managed-execution/`. The manager records the current step, accountable role, exact blocker, last evidence and next action there. The existing draft target manifest and row checklist remain the sources for per-target scope and per-check procedures.

## Row waves

Use steps 08–13 above in order. The platform and schedule owners handle route checks, the recovery owner verifies case opening, the on-call team acknowledges alerts, and storage and platform owners verify restore. A row owner must retain signed dispositions for every applicable child check.

Use the [acceptance design](../specs/2026-10-13-rg0-rg1-external-acceptance-design.md) for each row’s evidence and dependency rules. The local checklist under `artifacts/v4/p1-rg0-rg1-readiness-cd21ba3/` maps the required checks to entry points, evidence sources and roles. Record omissions and failed readbacks before moving dependent checks forward. Preserve the existing formal ledger until signed evidence is available.

## Rehearsal evidence and release dependencies

Start with the installed-wheel schedule tests. Next run the existing recovery and alert regressions in separate pytest invocations against the disposable services. Those recovery and alert fixtures exercise canonical persistence and failure paths. The deployment still needs an owner-controlled case-opening authority and an approved alert destination. For restore, the existing synthetic PostgreSQL and Temporal rehearsal is the local baseline. A named storage owner, approved managed object storage, retention scope and measurable restore objectives are required for formal execution.

Record the exact command, artifact digests, test results, readback scope and cleanup for each rehearsal. Stop and preserve evidence if a phase fails. Proceed with independent local checks when a signed external prerequisite is pending. Use the [release plan](../../planning/README.md#release-sequence) for release sequencing.

## Inputs to collect before formal execution

| Decision | Record | Blocks |
| --- | --- | --- |
| Qualification target | Approved environment and deployment ID, workspace, PostgreSQL roles, namespace UUID, queue, lease scope, credentials and approved mock egress | Installed target exercise and signed manifest |
| Operators and review | Named row owners and approvers, operator, alert recipient, producer, independent auditor and release authority. Record authority scope and trust-key fingerprints | Formal mutations, independent proof and release decision |
| Storage and delivery | Approved storage and restore destination, retention and recovery objectives, alert endpoint and escalation route | R69 and alert delivery evidence |
| Candidate | Reviewed commit and tree, protection and exact-head CI readbacks, PR approval, signed build provenance and wheel/image digests | Formal execution for all rows |
| Procedures | Authorized schedule, rollback and failure drills, test data, recovery limits and evidence freshness windows | Affected formal row waves |

Record missing inputs against their owning role and continue the authorized synthetic rehearsals. Use the existing readiness checklist as the per-check evidence register.

## Local rehearsal results

The autonomous run recorded outcomes for all 22 rows and 121 checks on local candidate `4e2b9ef2aef12dd45e93c29af145ddcb330b4e21`. The signed rehearsal package is under `artifacts/v4/p1-rg0-rg1-readiness-cd21ba3/autonomous-rehearsal-4e2b9ef/`. It includes the wheel, procedure logs, a 23-second coordinated synthetic restore and the failure and retest for the installed validator data layout. Exact-head hosted CI and the R07 ineligible-trial denial were unexercised on that candidate. The later [R07 fixture follow-up](../../v4/validation.md#r07-admission-with-trials-disabled) covers trial input denial at the effects-disabled ingress. Formal target scope, production-facing readbacks and independent human approval remain open. Keep both release gates held.

See the [later combined launcher, recovery and restore results](../../v4/validation.md#desk-plant-care-fixture-evidence) for the separate Desk Plant Care rehearsal.

The installed wheel passed 90 schedule and route checks on disposable PostgreSQL and Temporal. A separate mTLS smoke check verified the listener and rejected a mismatched namespace UUID. Recovery opening passed 11 fixture checks and alert delivery passed five. Five storage fixture checks verified conditional writes, isolation and integrity behavior. The first focused run exposed an inherited environment variable in a missing-flag test. The test now isolates that variable and passed in the schedule run.

The restore rehearsal copied PostgreSQL and both Temporal persistence databases into a fresh deployment. It preserved migration 0065, workspace, namespace UUID, workflow and run IDs, and the pre-restore history digest. The same run completed 16 seconds after restore began. Coordinated managed object restore, role recovery and approved recovery objectives remain open. All three disposable projects were removed and the development API reported ready.

The draft target manifest points to the logs, JUnit reports, restore readbacks and synthetic checker output under `artifacts/v4/p1-rg0-rg1-readiness-cd21ba3/end-to-end-rehearsal/`. The checker returned `VALID / NO_GO / UNCHANGED`. All 22 formal rows remain `NOT RUN`.

For the next target exercise, bind the schedule composition to the approved credentials, connect the recovery case opener to deployment-owned authority, enroll the alert destination, and agree on the coordinated restore procedure. Assign named authorities before freeze. Re-run the smoke and failure cases on the exact reviewed candidate, then execute the formal row waves.
