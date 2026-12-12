# P1 recovery and qualification closure

The baseline for this plan is branch commit `092b3f7`. The [current handoff](../../v4/progress.md#current-state) and [validation record](../../v4/validation.md) retain the dated evidence.

## Verified implementation at the baseline

- Schedule due admission, rollback liability and watermark verification, retry after a lost rollback commit, and renewal of a lease under the same fencing epoch have local regression coverage.
- Production-shaped review, resume, terminalization and archive use restricted case commands. Expired, never-claimed permit renewal, reserved-plan case opening, committed receipt replay, and signed fixture closure intake have local coverage.
- A mock gateway verifies predecessor closure in its own SQLite store. It accepts an exact generation-two send once with the original key and denies delayed generation-one sends. A separately enrolled Temporal fixture checks the retained closure on the original run using the PostgreSQL hold deadline.
- The signed acceptance checker enforces named checks per target and separates pre-audit readiness from final audit. The exact fixture image for `f123336` is recorded. The two subsequent changes need exact-image evidence, and hosted CI is tracked separately.

## Completed checkpoints

The `0065` fixture checkpoint sends and settles an exact claimed successor on its original Temporal execution after a lost mock acceptance reply. Rollback v12, exact-image rehearsal, and tests for signed row evidence and auditor independence are recorded. A separate single-host fixture run exercised the API, worker, PostgreSQL and Temporal. [Fixture send evidence](../../v4/validation.md#guarded-claimed-publication-successor-send-and-settlement) · [Self-hosted fixture evidence](../../v4/validation.md#self-hosted-deployment-and-p1-qualification)

The checked-in single-host override passed clean-volume deployment, authentication, worker registration, and persistence across container recreation in a separate project. [Runbook](../../../deployment/v4/single-host.md) · [Rehearsal evidence](../../v4/validation.md#clean-checkout-single-host-development-rehearsal)

The isolated registration-only rehearsal verified epoch-four lease renewal after an observed exit and transfer. The wrong trust pin, unapproved boot owner, and duplicate launch were rejected during earlier rehearsals. The host observer verified the previous process exit and an empty Temporal namespace before the current owner claimed the slot. [Live restart evidence](../../v4/validation.md#approved-live-registration-restart)

## Remaining development in order

1. **Qualify rollback on the chosen target.** The populated fixture refused destructive rollback and preserved the original workflow and effect identities through the bounded launcher bootstrap. Bind target-owned route and worker readbacks to an approved compatible prior worker, its authenticated executor, and a populated exact-lock scope. Backup and restore rehearsal is deferred. [Populated launcher rehearsal](../../v4/validation.md#parallel-qualification-checks)
2. **Finish target-bound P1 integration.** The registration-only probe verified the unexpected queue and unapproved activity boundaries on the target. Connect the approved schedule, recovery policy, route decisions, and controlled mock gateway for qualified procedures. Add real-entry-point regressions for due admission, lease transfer during dispatch, rollback, recovery and alerts. Keep qualified mock procedures scoped to their fixture identities and real effects disabled. Build a clean exact candidate and retain the source, image, launch-lock and execution digests.
3. **Run all 22 acceptance rows and the independent final audit.** Record the chosen target and candidate in a signed manifest. Assign the required operator, producer and independent auditor. Run each approved procedure on its scoped target and retain immutable raw results for each required check. Preserve the producer-signed package digest for the final auditor’s fresh rechecks and separate signed disposition. [Acceptance handoff](2026-12-01-p1-routed-deployment-wiring.md#hand-off-named-target-acceptance)
4. **Record the release decision before starting P2.** Keep RG0 and full RG1 held until the accountable release decision verifies the ledgers and audit. Keep production effects disabled until separately authorized. P2 and later phases follow the [approved program sequence](../specs/2026-10-13-v4-multiplatform-autonomy-program-sequence.md).

## Verification scope

A named target can be self-hosted or hosted if it meets the isolation and access requirements. Keep the development deployment smoke checks, isolated route rehearsal, exact artifact checks and signed acceptance results attributable to their actual scope. All 22 external rows start from `NOT RUN`.
