# Salience qualification program

Use the [remaining-work checklist](../../remaining-work.md) for open tasks. This page records sequencing and decisions. The matrix and release ledger record formal status. [Qualification matrix](../../v4/p1-qualification-matrix.json) · [Release ledger](../../v4/p0-release.json)

| Order | Deliverable | Dependency or exit evidence |
| --- | --- | --- |
| 1 | Reproduce the fixture from a clean checkout | Verify the local launcher, health, dry-run readback, and persistence after recreation. |
| 2 | Approve a qualification target | Record target identities and scope, row operators, evidence signers, an independent auditor, and the release authority. Verify approved monitoring, alert and restore objectives. |
| 3 | Freeze one candidate and run all 22 formal rows | Pin source, image, wheel, launch configuration and migration. Run R05 and R06 before R07. |
| 4 | Audit evidence and record a release decision | Independently recheck the signed exact-target package and record the RG0 and full RG1 outcome. |
| 5 | Begin P2 after GO | Start Slice 8 readiness and retain YouTube as the first required P2 adapter scope. A real publication canary requires separate approval. |

[Qualification program](../../superpowers/plans/2026-12-06-salience-program-qualification.md) · [Execution checklist](../../superpowers/plans/2026-12-05-rg0-rg1-end-to-end-rehearsal.md) · [Release sequence](../../superpowers/plans/2026-12-04-rg0-rg1-to-production.md)

## Decision log

- Use a loopback fixture launcher with a new Compose project and private state per deployment. The launcher builds an exact source artifact and reuses it with the same saved settings on subsequent starts. [Launcher](../../../scripts/self-host.sh) · [Smoke verification](../../../scripts/smoke-single-host.sh)
- Allow a self-hosted or hosted qualification target that meets the same isolation, approval, recovery and independent-readback requirements. [Target criteria](../../v4/validation.md#proposed-named-p1-qualification-target)
- Separate the video brief and shot plan from renderer qualification. The creative workflow records a denial before provider submission for structured video in the current fixture. [Creative workflow](../../../src/salience/workflows/creative.py) · [Video verification scope](../../superpowers/plans/2026-12-12-video-intent.md)

- Keep project approval separate from publication. Signed owners use distinct program directories and permissions. Recheck access before handing over media. [Project delivery](../../dev/architecture.md#optional-hosted-project-jobs)

## Risks and dependencies

- The inspected bundle ends at `0065`. Qualify a matching `0066` build and launch lock, restart it with its saved volume and verify the same job. Keep personal-media workers disabled pending isolation evidence. [Reconciliation](../../v4/validation.md#self-host-reconciliation)

- Signed target approval, independent access, and row evidence remain outstanding. R07 needs same-target R05/R06 evidence and a recorded disposition of trial eligibility. [R07 procedure](../../superpowers/plans/2026-12-06-formal-r07-admission.md)
- The local restart smoke checks persistence with its original volume. Formal backup and restore need a separate approved exercise with recovery time and data-loss objectives. [Fixture backup](../../dev/self-hosting.md#back-up-a-fixture-deployment)
- Structured production still needs an approved renderer and a review of an exported asset for action coverage, motion, continuity, audio, and rights. [Video verification scope](../../superpowers/plans/2026-12-12-video-intent.md)
