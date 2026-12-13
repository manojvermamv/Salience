# Remaining work

This is the active checklist. Close items against an exact candidate and link its evidence. [Release ledger](v4/p0-release.json) · [Qualification matrix](v4/p1-qualification-matrix.json)

## Engineering

- [ ] **Verify hosted regression.** The [workflow](../.github/workflows/v4-documentation.yml) now provisions the media tools. Confirm both required jobs on the reviewed commit and investigate any remaining failures. [Earlier failure and local retry](v4/validation.md#media-tooling-regression)
- [ ] **Installed runtime.** Prepare a matching wheel, image, launch lock and [0066 schema](../migrations/versions/0066_avatar_inventory.py) for the qualification target. The last inspected bundle ends at 0065. Include private project paths, policies and media tools for [signed project jobs](dev/creative-projects.md#signed-access-for-multiple-fixture-programs). The default preview omits them.
- [ ] **Personal media.** Qualify a trusted launcher and isolated worker image before enabling any personal role. Prove per-job data isolation, cancellation, cleanup and revocation at dispatch and delivery. Keep [execution blocked](../src/salience/creative/project_generation.py) until then. Fictional generation is independent. [Probe limits](dev/creative-projects.md#isolation-rehearsal)
- [ ] **Target integration.** Bind independent schedule, lease, recovery, alert and storage authorities. Demonstrate drain, rollback and replay with independent readback. [Deployment wiring](superpowers/plans/2026-12-01-p1-routed-deployment-wiring.md)

## Approvals and evidence

1. **Candidate and environment.** Check both jobs and verify [branch enforcement](v4/verify_repository.py) on the exact candidate. [Disposable smoke](https://github.com/manojvermamv/Salience/actions/runs/49106539479) passed 0066 recreation. On the approved target verify restricted roles, worker readiness under load, upgrade, recovery, alert acknowledgement and backup restore against agreed time and data-loss limits. [Fixture evidence](v4/validation.md#self-host-reconciliation)
2. **Live media.** Approve provider routes, models, licences, rights, compute and budget. Exercise the [configured adapters](dev/creative-projects.md#configure-providers-by-capability) with real planning, moving footage, English speech and lip sync. The original Edge AI job stopped at planning. Prove continuous detection during cable removal and the speaking shot first. Review the [35-second master](v4/validation.md#self-host-reconciliation) against the original intent, with action timestamps and SHA-256.
3. **Playback and delivery.** Check the exact reviewed file on Windows, Linux, Android and iOS for seeking, captions and audio. Only synthetic Ubuntu Chromium playback was verified. Validate YouTube Shorts, Instagram Reels and TikTok independently. Local exports grant no publication permission.
4. **Formal acceptance.** Approve the target and named independent roles, freeze one candidate and execute [all 22 rows](superpowers/plans/2026-12-05-rg0-rg1-end-to-end-rehearsal.md). Run R05 and R06 before [R07](superpowers/plans/2026-12-06-formal-r07-admission.md), including enrolled trials if enabled. All remain NOT RUN. Obtain independent audit and record RG0 and full RG1 decisions. Both are held. P2 requires GO. Publication remains disabled pending later gates and separate approval.
