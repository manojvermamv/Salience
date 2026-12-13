# Salience planning

Salience researches content ideas, records where information came from, and prepares briefs and production plans. It gives reviewers a way to trace a proposed claim to its evidence and check a proposed asset before approving wider use.

## Manager overview

| Area | Status |
| --- | --- |
| Run a fixture | A self-hosted Compose deployment can start on a local machine or server. The source rehearsal recovered jobs after restart. CI verified recreation on a disposable build. The installed target still needs qualification. |
| Prepare a video | Structured requests can retain the brief and its lineage and produce a shot plan. The preview stops at planning. A separate project rehearsal used synthetic clips and audio to verify editing, playback and local exports. Real footage, speech and independent review remain open. |
| Formal qualification | See the [current gates](../remaining-work.md#approvals-and-evidence). Publication requires separate approval. |

See the [self-hosting guide](../dev/self-hosting.md), [deployment example](../dev/example-deployment.md), and [validation evidence](../v4/validation.md).

Use [remaining work](../remaining-work.md) for the current risks, blockers and next checks. A public code preview demonstrates the fixture only.

## Release sequence

| Order | Deliverable | Dependency or exit evidence |
| --- | --- | --- |
| 1 | Reproduce the fixture from a clean checkout | Verify the local launcher, health, dry-run readback, and persistence after recreation. |
| 2 | Approve a qualification target | Record target identities and scope, row operators, evidence signers, an independent auditor, and the release authority. Verify approved monitoring, alert and restore objectives. |
| 3 | Freeze one candidate and run every formal row | Pin source, image, wheel, launch configuration and migration. Run R05 and R06 before R07. |
| 4 | Audit evidence and record a release decision | Independently recheck the signed exact-target package and record the RG0 and full RG1 outcome. |
| 5 | Begin P2 after GO | Start Slice 8 readiness and retain YouTube as the first required P2 adapter scope. A real publication canary requires separate approval. |

Before freezing, check both CI jobs and separate PR approval. Repeat the preview through claim review, creative QA, policy and rights checks, one mock receipt and restart. Check terminal denials and zero publication budget. Verify the target, rollback image and configuration before any controlled mutation. Stop on a failed prerequisite and preserve both the failure and any rerun.

Follow the [execution checklist](../superpowers/plans/2026-12-05-rg0-rg1-end-to-end-rehearsal.md) and [R07 procedure](../superpowers/plans/2026-12-06-formal-r07-admission.md). Wave 1 covers five RG0 rows. Waves 2–6 cover 17 full RG1 rows. Include the five P0 proofs. Verify the producer-signed package with [the acceptance checker](../../scripts/check-p1-external-acceptance.py) and independent trust before audit. A change to pinned inputs requires a new freeze and fresh affected evidence. Record decisions in the [matrix](../v4/p1-qualification-matrix.json) and [release ledger](../v4/p0-release.json).

After GO, verify P2 permissions, quota, expiry and revocation. Follow the [program sequence](../superpowers/specs/2026-10-13-v4-multiplatform-autonomy-program-sequence.md) through P3 attribution, P4 evaluation and P5 capability lifecycle. P6 is optional. For a separately authorized canary, restrict the account, goal, budget and expiry. Test stop and restore first. Require operator readback and review before expansion.

## Rehearsal history

[Desk Plant Care](../v4/validation.md#desk-plant-care-fixture-evidence) records the launcher, recovery, alert and restore trials. Restart with the same volume alone cannot demonstrate recovery from backup.

The October Task 15 plan pinned source `237288e21f5489cbd7efa984a0fe4bc53aede392` and tree `dbc9a9919a9b8b281b6ee44e82b4c1980daf8883`. The [execution report](../../.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-15-report.md) records the actual attempt. Use [historical review checkpoints](../README.md#historical-review-checkpoints) to retrieve retired instructions.

## Decision log

- Use a loopback fixture launcher with a new Compose project and private state per deployment. The launcher builds an exact source artifact and reuses it with the same saved settings on subsequent starts. [Launcher](../../scripts/self-host.sh) · [Smoke verification](../../scripts/smoke-single-host.sh)
- Allow a self-hosted or hosted qualification target that meets the same isolation, approval, recovery and independent-readback requirements. [Target criteria](../v4/validation.md#proposed-named-p1-qualification-target)
- Separate the video brief and shot plan from renderer qualification. The creative workflow records a denial before provider submission for structured video in the current fixture. [Creative workflow](../../src/salience/workflows/creative.py) · [Video verification scope](../dev/creative-projects.md#structured-video-intent)
- Keep project approval separate from publication. Signed owners use distinct program directories and permissions. Recheck access before handing over media. [Project delivery](../dev/architecture.md#optional-hosted-project-jobs)
