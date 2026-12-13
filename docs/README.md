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

The [initial review](v4/p1-rg0-rg1-audit-and-spec-review.md) covers its frozen inputs only. A new candidate requires independent formal qualification. Real publication is disabled.

To retrieve a retired document, find its deletion with `git log --diff-filter=D --format=%H -- <path>` and use `git show <deletion-commit>^:<path>`. For an exact historical digest use the revision cited in the report. Follow the [release sequence](planning/README.md) for new work.
