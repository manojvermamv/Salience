# Verification

Run the current fixture regression and documentation checks with the [developer testing guide](dev/testing.md).



**Historical scope:** This superseded guide preserves earlier design, evidence, or navigation; its checkpoint is not current project status. Use [V4 progress](v4/progress.md#current-state) and [the V4 blueprint](v4/IMPLEMENTATION-BLUEPRINT.md#current-execution) for the active handoff.

[Original historical evidence](<archive/2026-09-22/docs/verification.md.snapshot>) is retained with its inventory hash. It is superseded source text, not a current execution plan.

Historical [P1 item-7 evidence](v4/item7-evidence.json) records **132 focused / 507 full non-live PASS** at application `e49a214` on 2026-10-04, with 316 source hashes, three independent reviewers and all 17 P1 rows assessed. This dated fixture qualification is not the current application or branch status. Formal PR approval remains NOT RUN. Earlier item-6/preparation reports remain unchanged. Browser fixture tests use provisioned Playwright; live-browser/provider qualification remains NOT RUN. Every published head needs its own required CI/protection inspection.

Historical `bash scripts/verify-phases-7-8.sh` covers durable reservation/actual settlement and verified webhook deduplication. `bash scripts/verify-browser-evidence.sh` requires external provisioning and retains output under `artifacts/browser-evidence/`.

<!-- Historical heading anchors retained for incoming links. -->
<a id="verification"></a>
<a id="earlier-phase-16-baseline"></a>
<a id="browser-evidence"></a>
<a id="phase-78-creative-production"></a>
<a id="architecture-evidence"></a>
<a id="phase-9-governed-publishing"></a>
<a id="phase-19-architecture-evidence"></a>
