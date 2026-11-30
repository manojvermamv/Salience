# P1 recovery and qualification closure

The baseline for this plan is branch commit `092b3f7`. The [current handoff](../../v4/progress.md#current-state) and [validation record](../../v4/validation.md) retain the dated evidence.

## Verified implementation at the baseline

- Schedule due admission, rollback liability and watermark verification, retry after a lost rollback commit, and renewal of a lease under the same fencing epoch have local regression coverage.
- Production-shaped review, resume, terminalization and archive use restricted case commands. Expired, never-claimed permit renewal, reserved-plan case opening, committed receipt replay, and signed fixture closure intake have local coverage.
- A mock gateway verifies predecessor closure in its own SQLite store. It accepts an exact generation-two send once with the original key and denies delayed generation-one sends. A separately enrolled Temporal fixture checks the retained closure on the original run using the PostgreSQL hold deadline.
- The signed acceptance checker enforces named checks per target and separates pre-audit readiness from final audit. The exact fixture image for `f123336` is recorded. The two subsequent changes need exact-image evidence, and hosted CI is tracked separately.

## Current fixture checkpoint

The `0064` fixture checkpoint adds the restricted claim on the original Temporal execution, exact replay, and rollback verifier v11. The exact local image rehearsal is recorded separately. The remaining local recovery path starts with a dedicated send authorization on that execution and ends with one recorded mock acceptance and one canonical settlement. After cancellation or expiry, the workflow may recover an already recorded acceptance by readback. The workflow holds unresolved liabilities for further recovery. [Fixture claim and evidence](../../v4/validation.md#guarded-claimed-publication-successor-claim)

## Work in order

1. Retain signed regression coverage for final auditor independence from the owner, operator and reviewer on child targets. The validator already enforces these exclusions. Preserve the synthetic package disposition and the release ledgers.
2. Use the fixture gateway’s read-only acceptance lookup for recovery after cancellation or expiry. Add a restricted claimed-publication continuation transaction. Bind the original workflow and run, retained closure, approved case revision, immutable original request, reservation, latest evidence, stops, and database-clock deadline. Add a new authority decision and durable receipt. Commit the decision, immutable successor and dispatch pointer together. Preserve the claim-clock evidence fence and keep generation-one history.
3. Integrate the transaction with the original enrolled Temporal run and a separately authorized mock gateway. Require current route and claim authority before a send. Cover cancellation, expiry, a replacement run, concurrent commands, reply loss before and after issue or send, and late predecessor denial. Preserve reconciliation when the send outcome is unknown. Record one permit, one claim, one provider acceptance, and one settlement for the successful successor.
4. Extend rollback verification and authenticated launcher compatibility for the successor schema. Test populated upgrade and retention, stale or altered evidence, historical head checks, and refusal to downgrade populated evidence. Keep rollback fixture readbacks distinct from physical worker stop and lease transfer on a named target.
5. Build from a clean application commit. Record source, wheel, image, runtime lock, installed migration, PostgreSQL and Temporal tests, Compose restart, and effect-disabled routing and acceptance checks. Record any cancelled or skipped CI job separately.
6. Stage the approved named environment, exact route and producer composition, fenced route authority, gateway, and operator identities. The current proposal is the isolated ECS/Fargate target `salience-p1-qual-use1`. Use an actual authorized manifest and distinct trusted evidence-producer and auditor identities.
7. Run every approved procedure on every relevant target. Preserve the producer-signed package digest for the independent final audit and verify its separate disposition against the release ledgers. Leave RG0 and full RG1 held, production effects disabled, and P2 blocked until the recorded prerequisites are satisfied.

## Regression boundaries

Use the real controller, restricted PostgreSQL writer, authenticated worker launcher and Temporal workflow for the corresponding checks. Fixture trust qualifies the local gateway history. Named-target execution and independent acceptance require provisioned authorities and separately attributable readbacks.
