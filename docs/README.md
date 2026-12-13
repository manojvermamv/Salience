# Salience documentation

Start with [remaining work](remaining-work.md) for engineering tasks, external approvals and open gates.

| Task | Guide |
| --- | --- |
| Start, operate or recover the fixture | [Self-hosting](dev/self-hosting.md) · [Settings](dev/self-hosting.md#application-settings) · [Troubleshooting](dev/self-hosting.md#troubleshooting) |
| Understand the system | [Architecture](dev/architecture.md) · [Design history](design/README.md) |
| Change and verify code | [Development](dev/README.md) · [Tests](dev/testing.md) |
| Configure providers, edit and review media | [Creative projects](dev/creative-projects.md) |
| Plan release decisions | [Planning](planning/README.md) · [Formal checklist](superpowers/plans/2026-12-05-rg0-rg1-end-to-end-rehearsal.md) |
| Inspect requirements and proof | [Blueprint](v4/IMPLEMENTATION-BLUEPRINT.md) · [Validation](v4/validation.md) · [Progress](v4/progress.md#current-state) |
| Recover superseded documents | [Snapshot index](archive/2026-09-22/README.md) |

## Historical review checkpoints

The October implementation plans and task briefs describe earlier checkouts. To inspect a retired path mentioned in a dated report, use `git show 23044174476be2b1a29e7e22aae4de1691d8f686:<path>`. For an earlier hash use the revision cited by the report. The [release sequence](planning/README.md) governs new runs.

<details><summary>Initial review and evidence boundaries</summary>

**Initial audit/design checkpoint (frozen scope):** COMPLETE_REVIEWED for source `7c1ddcda280b510048ad61106c406171edd64f18` and environment `18b15955b9a3be547bd1998ac2c1fce759c99d647fc3eeaa0ea21858e7a81436`; five increments were required, five designs COMPLETE_REVIEWED, and implementation and target qualification NOT RUN. Its 22 final-entry rows remain non-PASS; RG0/RG1 HELD; Slice 7/P2 BLOCKED; production disabled; main unmerged.

**Historical initial-audit checkpoint — 2026-10-27:** Production integration and target qualification were NOT RUN at that checkpoint.

P0 and DG1 remain locally qualified. Separate evidence is required for production integration and target qualification.

The [initial audit](v4/p1-rg0-rg1-initial-gap-audit.md) identifies the evidence required for production integration and target qualification.

Documentation whole-change review is PASS_AFTER_FIX_ROUND_1 for reviewer-reported manifest `cafa0bd46ede2cc8aef51058f46541068a07cd031774c8b5501270bc2385ee9a`; that review does not transfer to later content or exact-candidate CI. The final exact-candidate/environment P1/RG0/RG1 audit remains NOT RUN / BLOCKED. [Review record](v4/p1-rg0-rg1-audit-and-spec-review.md)

</details>
