# Salience documentation

**Initial audit/design checkpoint (frozen scope):** COMPLETE_REVIEWED for source `7c1ddcda280b510048ad61106c406171edd64f18` and environment `18b15955b9a3be547bd1998ac2c1fce759c99d647fc3eeaa0ea21858e7a81436`; five increments were required, five designs COMPLETE_REVIEWED, and implementation and target qualification NOT RUN. Its 22 final-entry rows remain non-PASS; RG0/RG1 HELD; Slice 7/P2 BLOCKED; production disabled; main unmerged.

Use the [developer guide](dev/README.md) for the code, configuration, API, and tests. To run the effects-disabled development stack, follow the [self-hosting guide](dev/self-hosting.md) or the [Linux hosting example](dev/example-deployment.md).

| To find | Read |
| --- | --- |
| How V4 is designed and which parts are implemented | [Implementation blueprint](v4/IMPLEMENTATION-BLUEPRINT.md) and [current progress](v4/progress.md#current-state) |
| What has been verified and against which candidate | [Validation evidence](v4/validation.md#december-6-qualification-rehearsal) |
| How to prepare a target and execute qualification | [Program plan](superpowers/plans/2026-12-06-salience-program-qualification.md) and [execution checklist](superpowers/plans/2026-12-05-rg0-rg1-end-to-end-rehearsal.md) |
| Why R07 is still open and how to run it | [R07 admission procedure](superpowers/plans/2026-12-06-formal-r07-admission.md) |
| Which gates control P2 and publication | [Release plan](superpowers/plans/2026-12-04-rg0-rg1-to-production.md), [qualification matrix](v4/p1-qualification-matrix.json), and [P0 release ledger](v4/p0-release.json) |
| Earlier guides and design records | [Documentation inventory](v4/inventory.json) and [archive](archive/2026-09-22/README.md) |

RG0 and full RG1 are held, all 22 formal rows remain `NOT RUN`, and P2 is blocked. Publication effects are disabled.

## Historical review checkpoints

**Historical initial-audit checkpoint — 2026-10-27:** This dated snapshot records that production integration and target qualification were NOT RUN for the frozen initial-audit scope; it does not describe later development checkpoints.

P0 and DG1 remain locally qualified. The frozen 0043 repair has its candidate-bound local evidence, and the exact `6f5edc7` branch head has completed review, meta-review, push, and required CI. Exact pushed docs head `67effe8c9c176c0bd1c17fdef20b841c0e14b6de` passed both required checks in Actions run 38610329330; newer documentation/evidence head `62b5a5e6afc8bd6477bbd14a951166edc97ea683` passed both required checks in [Actions run 40553244096](https://github.com/manojvermamv/Salience/actions/runs/40553244096). Slice 1's initial commit-bound audit is complete only for source 7c1ddcda280b510048ad61106c406171edd64f18 and environment digest 18b15955b9a3be547bd1998ac2c1fce759c99d647fc3eeaa0ea21858e7a81436; run 40443346020 passed both required jobs. Its five required designs are COMPLETE_REVIEWED; production integration and target qualification are NOT RUN. Documentation whole-change review is PASS_AFTER_FIX_ROUND_1 for reviewer-reported manifest `cafa0bd46ede2cc8aef51058f46541068a07cd031774c8b5501270bc2385ee9a`; that review does not transfer to later content or exact-candidate CI. The final exact-candidate/environment P1/RG0/RG1 audit remains NOT RUN / BLOCKED. Production integration and target qualification remain NOT RUN. All 22 rows remain non-PASS for final entry; RG0/RG1 are HELD and P2 is BLOCKED. Historical reports remain scoped to their recorded commits.

The [initial audit](v4/p1-rg0-rg1-initial-gap-audit.md) and [review record](v4/p1-rg0-rg1-audit-and-spec-review.md) record five required increments and 22 non-PASS final-entry rows. The five designs are [policy/revocation](superpowers/specs/2026-10-13-p1-production-policy-and-revocation-design.md), [routing/worker fencing](superpowers/specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md), [live Temporal schedules](superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md), [recovery/remote reads/alerts](superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md), and [external RG0/RG1 acceptance](superpowers/specs/2026-10-13-rg0-rg1-external-acceptance-design.md); all are COMPLETE_REVIEWED; production integration and target qualification are NOT RUN.
