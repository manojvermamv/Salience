# Initial P1/RG0/RG1 audit and bounded-spec review record

**Review scope:** The initial residual audit and its five bounded design specifications only. The frozen audit source is commit `7c1ddcda280b510048ad61106c406171edd64f18`, tree `af010fba37debad65b9494abc3b70db0a6a2f915`, with environment manifest SHA-256 `18b15955b9a3be547bd1998ac2c1fce759c99d647fc3eeaa0ea21858e7a81436`. Later documentation status updates do not replace or expand that source observation.

**Disposition:** Initial audit and design evaluation **COMPLETE_REVIEWED**.

**Frozen initial-audit scope:** [audit report](p1-rg0-rg1-initial-gap-audit.md), [row inventory](p1-rg0-rg1-initial-gap-audit.json), and the five linked design specs in the [program sequence](../superpowers/specs/2026-10-13-v4-multiplatform-autonomy-program-sequence.md) were reviewed against their recorded 2026-10-27 source/environment. At that initial snapshot, five bounded increments were **REQUIRED**, all five designs were **COMPLETE_REVIEWED**, and implementation/target qualification were **NOT RUN**. This is historical audit scope. All 22 final-entry rows remain non-PASS; RG0/RG1 remain **HELD**; Slice 7 and P2 remain **BLOCKED**; production effects remain disabled; `main` remains unmerged.

## Review chain

| Stage | Durable source report and SHA-256 | Result |
| --- | --- | --- |
| Initial row audit review | [`initial-audit-row-review.md.txt`](reviews/initial-audit-row-review.md.txt) — `54e296b0ca00dc397886f188265a9f9cd2015ab0c395faf39d6d234a1c581c3d` | FAIL: 0 Critical, 3 Important, 2 Minor. It verified the frozen source/environment and identified row provenance, RG0 subchecks, phase ownership, a stale candidate label, and ephemeral subaudit references. |
| Audit rereview, round 1 | [`initial-audit-row-rereview-round1.md.txt`](reviews/initial-audit-row-rereview-round1.md.txt) — `b268cd962222ca35dcf558d45339c576e32d9bcb14da1a7e1932d80664ac848e` | FAIL: prior I1–I3 addressed and M1/M2 resolved; new N1 Important found because the exact policy/routing report copy was scanned as Markdown. |
| Audit contract repair record (rounds 1–2) | [`initial-audit-contract-fix.md.txt`](reviews/initial-audit-contract-fix.md.txt) — `87ed41a656c6fd7bde1c72424872dc38e0bec07e72e7aefef3443214c5994964` | Records both the structured audit repair and the N1 scanner-safe byte-preservation correction. |
| Audit rereview, round 2 | [`initial-audit-row-rereview-round2.md.txt`](reviews/initial-audit-row-rereview-round2.md.txt) — `dccf878b83638d38a288fc2e12012a1582c08b49de33f92fba35287a629a52a6` | ADDRESSED: N1 closed with a byte-identical .md.txt payload and a portable wrapper; 0 new Critical/Important findings. |
| Cross-spec architecture review | [`initial-cross-spec-review.md.txt`](reviews/initial-cross-spec-review.md.txt) — `9c310cecc839cfe334ec8a6c9c1fc940e4637e70aeb9e37e9ef0e2a1c2e6d229` | FAIL: 0 Critical, 7 Important, 0 Minor. The live-schedule spec independently passed; findings covered production permit persistence, authoritative route fencing, rollback ABI/inventory, hold predicates, operationless intent recovery, production case/deadline ownership, and evidence freshness. |
| Cross-spec correction report | [`initial-cross-spec-fix.md.txt`](reviews/initial-cross-spec-fix.md.txt) — `8fe8429d03eda7f5e01a02e3976c5c074ca39bf10d8ba964d8e1fcf393e91e8c` | Resolved I1–I7 across policy, routing, recovery and external acceptance; retained the live-schedule contract and added a focused structural test. |
| Cross-spec rereview | [`initial-cross-spec-rereview.md.txt`](reviews/initial-cross-spec-rereview.md.txt) — `daacc06aefec84c1a665addb2ebc42d660789101cc0897cc6df4f8698fecbc95` | PASS: all I1–I7 addressed; 0 new Critical/Important findings; live-schedule PASS retained. |

The five independent reviewer reports above are exact byte copies of their original review outputs. Both distinct repair reports are also retained as exact `.md.txt` copies so a clean checkout can reproduce the full sequence. No report is loaded by the Markdown link scanner.

## Findings and fix rounds

The initial row review correctly found three material audit-contract gaps: each row needed structured candidate/artifact/environment/evidence binding; the five separate mandatory RG0 external checks needed their own mapping and status; and current-entry dependencies needed separation from preservation and later-phase work. It also found the R03 wording mislabeled historical candidate `7878208` as current and that sub-audit reports were only referenced under `/tmp`.

Audit repair round 1 added the 80 structured row observations, five RG0 check records, the three-way phase split, corrected candidate wording, and durable sub-audit references. Its rereview closed I1–I3 and the two Minor findings, then found N1: placing an exact report with absolute citations under `.md` caused 38 link-check errors. Round 2 preserved its bytes as `.md.txt`, added a portable wrapper, updated hashes/pointers, and passed scoped rereview with no new Critical or Important issue.

The initial cross-spec review correctly found seven Important design inconsistencies. The correction round specified production-compatible permit persistence, authoritative route-action fencing, complete rollback inventory with a versioned authenticated launcher ABI, legal state/reason predicates for both holds, operationless pre-admission intent recovery, production case-command/deadline ownership, and freshness rules for planned versus unplanned transitions. The live-schedule spec retained its independent PASS. Its rereview found all seven findings addressed, no new Critical/Important issue, and the schedule PASS still valid.

## Reviewed content digests

These digests bind each independent verdict to the exact text it reviewed. The final cross-spec review is scoped to the listed design/test content; the status-only header updates below make review state current and do not alter the technical contracts.

### Initial row review

| Reviewed file | SHA-256 |
| --- | --- |
| Initial audit JSON | `458666d983cc51dd2d5f011f8d8beddd34c447f0aaa65be3509d50a4fb34ff5d` |
| Initial audit Markdown | `f26ce9c72ec94a718403a3fa8499674fb397cff54d9d610e6d40b9aa2db4fcdc` |

### Row rereview after repair round 1

| Reviewed file | SHA-256 |
| --- | --- |
| Audit JSON | `f2dab5348f682913ea903da777f7112fc10f722dcd2ca38e7d0f60fceab741c5` |
| Audit Markdown | `2baccbbb604ac1b6821e365b1b68a6c385f94720d70ab931d29c228d193b3336` |
| P1 matrix | `bb6873524be206fc52ce09eab308bbb0ba434716f907d9a20a55879be32bac9f` |
| P0 release record | `a5ec536b8064b64c535e9876e13737b3173e7ef8f2bf08cced76367e19e1d0ee` |
| Contract test | `ad133bf69869d86e6c4e55d4175408de610eaea48d3d395d8382c2d03129f136` |

### Row rereview after repair round 2

| Reviewed file | SHA-256 |
| --- | --- |
| Audit JSON | `09302c98473fa9873831df669eefdfbe3b43de438a1f1d09bc57c81db485c9d7` |
| Audit Markdown | `10f5571297fb97a56687885656a81bc980a66e6fc095edc2926c7f55d0b2c4f9` |
| P1 matrix | `c739ea7fcc22ded9d98ee8c17ff589c1427e4eea46813f22b6168e5ea651f8dc` |
| P0 release record | `440ee9026aefa0deb4ecc7d2a312db87a8bed45b9ff417472096ef764c0e5a36` |
| Contract test | `85b3a0184683d3e4ebefffff6f6ba4b506d9751d20fed6e57c0433c05c5e7458` |

### Initial cross-spec review

| Reviewed specification | SHA-256 |
| --- | --- |
| Policy and revocation | `cc0dae0b2ba1e7019c5ef7bf161c313aeadaaa2001186e558fc635e45a15e8a3` |
| Routing and worker fencing | `8d73f52aeceb94e05d1d2814d9c10201a790613ef9019ebc185bf3bc93c3029e` |
| Live schedule fencing | `2c4e7c88e1adba618e98c1031adea3583af9f045bdf391724cd2007162d1268d` |
| Recovery and alerts | `af9ed3549eb7921e185b681048ebc7683cba72c27fbb23affc542ff1c8928517` |
| External acceptance | `daa8320e42da0b8599fc7e67a2ea940260febd3c2cdffe8cf4830882150da3b5` |

### Cross-spec rereview after corrections

| Reviewed file | SHA-256 |
| --- | --- |
| Policy and revocation | `416ef232c267aced5cea163745812779d53bdd0eda289c18da4b1429547be1b2` |
| Routing and worker fencing | `aa035848fd1495aa13579dfc085349eca164b95a1b3d55222cb0c4279c2db1e2` |
| Live schedule fencing | `ffc1c0ddc14ca43e8d803eb6c407b1fef378e3e38893d65b49b7618aa8b99821` |
| Recovery and alerts | `1c2a4fb00a0fd77d7572b17ab973fb38c368de85fb335e4d59bf6e78912a9307` |
| External acceptance | `12c5a57bb30b07a4cacb63527cfcafc81082b41ed51fcf0efe0d933c38c5dbc4` |
| Focused structural contract test | `3a55bf70e96a1122397fd0a64f06e255dfd36bcd49a5394426f3875ab2162cd3` |

### Current content after final-review repairs

| File | SHA-256 |
| --- | --- |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.json` | `33fe485384dcf60e36df8d48ace6394c80bce0d1bd9e6b9b39c7a905d65676b1` |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.md` | `62aab5afb39f7c47e355a68ccf56e319a72955247515dfbdba8913fd797a5944` |
| `docs/v4/p0-release.json` | `0a0f1969e0497cbec535fb3f854b51cef870a4746eb92f8a67a127566dc9ff75` |
| `docs/v4/p1-qualification-matrix.json` | `7bd051023bb9dc6af4f491fc88984ca5a37de27b4b4533078881c112ef66655b` |
| `docs/superpowers/specs/2026-10-13-p1-production-policy-and-revocation-design.md` | `6be8f5ec6c48491a45a734510cc20af98e2cd7554fdc0409e77c6d9667d42fe2` |
| `docs/superpowers/specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md` | `76921a085e352f86ae77895c824917832a49847c306b76bc56ae2c7e44a23e90` |
| `docs/superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md` | `de5e961bbd1ea756a98e5694b5f079982c5d7958c4b71a86a2de680189717e99` |
| `docs/superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md` | `4d7076fd968c28d78307678fa0b186d446dff6e3f3a88d5507646a828b2605cc` |
| `docs/superpowers/specs/2026-10-13-rg0-rg1-external-acceptance-design.md` | `7334364e5417cbb29143877334a80ea90125e9ce61bff71f67de77a86f61069e` |
| `docs/v4/test_checks.py` | `c915b137417c53b3b3f773eacbfcfea3d62584a21ca11df8288e0c2b4281cf6e` |
| `README.md` | `3f672a0e4bd804a0cc2280c7a57b2a350dbde4991a3ae4e941e3380b16ee3d44` |
| `docs/README.md` | `a4a4ecf415eb38c9947d7632b4ffccbe03dc4629c8ce6b6988082b4386db2c39` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `8ceb85b83e452c10d4b323a709ac6706935013c2d9193bd1bff2b1b8c83d2703` |
| `docs/v4/progress.md` | `053befb5881473f11013232339df407d0ed38100522edb957c83b0fc5dc15791` |
| `docs/v4/validation.md` | `64c021233a1fcaa423c21e33ba8553b2a9cdef69c6f6d565436dd15fdb180fd2` |
| `docs/superpowers/specs/2026-10-13-v4-multiplatform-autonomy-program-sequence.md` | `ba64032ca707c4348c97651fa06beced3df90d1612c38c56de50fed1558947ca` |
| `docs/superpowers/plans/2026-10-27-p1-rg0-rg1-initial-gap-audit.md` | `5d1dd8a86718184d03324144643dfb009cb36243a5bd0c0f14c46844eb3c5cd4` |

## Orchestrator meta-review

The findings were technically valid. The row-level corrections and seven cross-spec corrections close the reported gaps, and the reviewed interfaces are internally consistent across policy, routing, schedules, recovery, and external evidence. The schedule increment remains bounded and independently passing. The audit and its traceable row assignments support exactly five required increments; no sixth increment is required by this review chain.

This orchestrator meta-review accepts only the completed initial audit/spec design evaluation. It does **not** approve implementation, live qualification, production enablement, RG0/RG1 release, P2, merge, or release. Implementation and target qualification remain NOT RUN; all 22 final-entry rows remain non-PASS; RG0/RG1 remain HELD; Slice 7/P2 remain BLOCKED; production remains disabled and `main` remains unmerged. The separate whole-change documentation review is PASS_AFTER_FIX_ROUND_1 for the manifest recorded above; the final exact-candidate/environment P1/RG0/RG1 audit remains NOT RUN and BLOCKED.

## Historical content hash addendum — prior Task 6 fixture checkpoint

This append-only index binds the current documentation and test contents after the fixture-only policy/revocation checkpoint. The review decisions and frozen initial-audit evidence above remain scoped to their recorded source and candidate.

| Path | SHA-256 |
| --- | --- |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.json` | `33fe485384dcf60e36df8d48ace6394c80bce0d1bd9e6b9b39c7a905d65676b1` |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.md` | `62aab5afb39f7c47e355a68ccf56e319a72955247515dfbdba8913fd797a5944` |
| `docs/v4/p0-release.json` | `5038fa02bd73d176cbad6df99a66537fb25cdebc0f8c972f33419070e1145757` |
| `docs/v4/p1-qualification-matrix.json` | `db149716ecdf76fc22638a4dba54e6be9190854769ba72046474fc42e2a02177` |
| `docs/v4/p1-production-policy-revocation-evidence.json` | `f38f7aeb39391a4f76e4d1e89eeb1be6fc4a302b1f936dc6a21def1874f02faf` |
| `docs/superpowers/specs/2026-10-13-p1-production-policy-and-revocation-design.md` | `6be8f5ec6c48491a45a734510cc20af98e2cd7554fdc0409e77c6d9667d42fe2` |
| `docs/superpowers/specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md` | `d4d2c06a1f0925d2826b29a4e2c053f7f7773f660397fe986883c370aee78f67` |
| `docs/superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md` | `04ed59e2ed61ca17dc2c01df3a2964e1569e03e79f0aef2bbfe2ca2d96d5129a` |
| `docs/superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md` | `1c731ee595be6582902aa79f9ebb52d520f6fd18ad6054ca304709ce16aea61c` |
| `docs/superpowers/specs/2026-10-13-rg0-rg1-external-acceptance-design.md` | `2a5d6cff0dd44070b1942e79f073906527b8e2650b62b3473d63542f00bfbcd8` |
| `docs/v4/test_checks.py` | `e12d7056d10333d18a2f90d6104a0610793d90fcf5113634753dd167fe7cbdb5` |
| `README.md` | `3f672a0e4bd804a0cc2280c7a57b2a350dbde4991a3ae4e941e3380b16ee3d44` |
| `docs/README.md` | `956fff1ee80e569dd6ce0cde8a8e08a74aacc26c221ddaa36cb9e55932f5b2c9` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `6e717aae30c9eb3714d760d5e04f8689a33db0b5e0a3d8dcb4e8e63137c7c58b` |
| `docs/v4/progress.md` | `e5ab68f09879d5c06b5eb6827413cfe2c771319c85d3a50f3cba88a58e3cce60` |
| `docs/v4/validation.md` | `72bd84feb01691e89f97aae36b43ed16e8d1ec736cfada7c7ee0e76d723368f1` |
| `docs/superpowers/specs/2026-10-13-v4-multiplatform-autonomy-program-sequence.md` | `ba64032ca707c4348c97651fa06beced3df90d1612c38c56de50fed1558947ca` |
| `docs/superpowers/plans/2026-10-27-p1-rg0-rg1-initial-gap-audit.md` | `5d1dd8a86718184d03324144643dfb009cb36243a5bd0c0f14c46844eb3c5cd4` |

## Historical superseded evidence hash addendum — pre-final Slice 2 candidate

This historical addendum records an earlier local non-live evidence snapshot for candidate `fb2d4d63627f7de7ee9fc2307ab2831491720e12` and migration `0046_production_policy_approval_id_immutability`. It is superseded by the final application provenance alignment below and does not change the frozen initial audit or historical review scope. The documentation status audit intentionally omits its own digest to avoid a recursive self-hash.

| Path | SHA-256 |
| --- | --- |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.json` | `33fe485384dcf60e36df8d48ace6394c80bce0d1bd9e6b9b39c7a905d65676b1` |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.md` | `62aab5afb39f7c47e355a68ccf56e319a72955247515dfbdba8913fd797a5944` |
| `docs/v4/p0-release.json` | `5038fa02bd73d176cbad6df99a66537fb25cdebc0f8c972f33419070e1145757` |
| `docs/v4/p1-qualification-matrix.json` | `d52f8e5cd39497d17511d11f571370be05e602e6822da508d9164023caf117da` |
| `docs/superpowers/specs/2026-10-13-p1-production-policy-and-revocation-design.md` | `6be8f5ec6c48491a45a734510cc20af98e2cd7554fdc0409e77c6d9667d42fe2` |
| `docs/superpowers/specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md` | `d4d2c06a1f0925d2826b29a4e2c053f7f7773f660397fe986883c370aee78f67` |
| `docs/superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md` | `04ed59e2ed61ca17dc2c01df3a2964e1569e03e79f0aef2bbfe2ca2d96d5129a` |
| `docs/superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md` | `1c731ee595be6582902aa79f9ebb52d520f6fd18ad6054ca304709ce16aea61c` |
| `docs/superpowers/specs/2026-10-13-rg0-rg1-external-acceptance-design.md` | `2a5d6cff0dd44070b1942e79f073906527b8e2650b62b3473d63542f00bfbcd8` |
| `docs/v4/test_checks.py` | `9d9b20c78a934957cd3b23acb566357a0b5155dd9b03c72395c2aa14bbe74e5a` |
| `README.md` | `3f672a0e4bd804a0cc2280c7a57b2a350dbde4991a3ae4e941e3380b16ee3d44` |
| `docs/README.md` | `810e735b69988dd567af50870b5d76d12196971f510680755872d8825f2a0b14` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `6e717aae30c9eb3714d760d5e04f8689a33db0b5e0a3d8dcb4e8e63137c7c58b` |
| `docs/v4/progress.md` | `b70485c0cf5c14b45147532cc46cfeae42169f779c532091444976c6a210cad8` |
| `docs/v4/validation.md` | `308c9b6a054708bd359cbf7e3f12a4164f7885c21382f033c9f7f2a23febafdf` |
| `docs/superpowers/specs/2026-10-13-v4-multiplatform-autonomy-program-sequence.md` | `ba64032ca707c4348c97651fa06beced3df90d1612c38c56de50fed1558947ca` |
| `docs/superpowers/plans/2026-10-27-p1-rg0-rg1-initial-gap-audit.md` | `5d1dd8a86718184d03324144643dfb009cb36243a5bd0c0f14c46844eb3c5cd4` |
| `docs/v4/p1-production-policy-revocation-evidence.json` | `7d27f58fb21b9cf06c8098ffbd0c2aa29b647d54d6643a1767845ebf475deb53` |
| `.superpowers/sdd/2026-10-27-p1-production-policy-and-revocation/final-evidence-report.md` | `22b88cec0f18cc3f9ac2a8007b5ee015ee571483aa5e4ce5468dac9fc7b1a1f8` |

## Final application provenance alignment — 2026-10-27

This append-only digest index binds the current documentation and test contents to the final local non-live verifier result for application/source candidate `ec12763e38143f52f1af2661e00932158982f11a`. The sanitized log prints that value as `SOURCE_COMMIT` and has SHA-256 `c643740f100210bad8428433db31ecd2852a538b26ad702224cd28c3f5432020`. The documentation commit is distinct from that application candidate and still requires exact-head CI after push. These hashes do not extend prior review verdicts or establish production acceptance. The documentation status audit omits its own digest to avoid a recursive self-hash.

| Path | SHA-256 |
| --- | --- |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.json` | `33fe485384dcf60e36df8d48ace6394c80bce0d1bd9e6b9b39c7a905d65676b1` |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.md` | `62aab5afb39f7c47e355a68ccf56e319a72955247515dfbdba8913fd797a5944` |
| `docs/v4/p0-release.json` | `5038fa02bd73d176cbad6df99a66537fb25cdebc0f8c972f33419070e1145757` |
| `docs/v4/p1-qualification-matrix.json` | `3506caa0164280e136d0cffb0e095946057d42560648d1a75b5f70f690a5e186` |
| `docs/superpowers/specs/2026-10-13-p1-production-policy-and-revocation-design.md` | `6be8f5ec6c48491a45a734510cc20af98e2cd7554fdc0409e77c6d9667d42fe2` |
| `docs/superpowers/specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md` | `d4d2c06a1f0925d2826b29a4e2c053f7f7773f660397fe986883c370aee78f67` |
| `docs/superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md` | `04ed59e2ed61ca17dc2c01df3a2964e1569e03e79f0aef2bbfe2ca2d96d5129a` |
| `docs/superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md` | `1c731ee595be6582902aa79f9ebb52d520f6fd18ad6054ca304709ce16aea61c` |
| `docs/superpowers/specs/2026-10-13-rg0-rg1-external-acceptance-design.md` | `2a5d6cff0dd44070b1942e79f073906527b8e2650b62b3473d63542f00bfbcd8` |
| `docs/v4/test_checks.py` | `8528619dfb28073bd30f0b344ad1c37e39b8b7d23838bd1af519309948db0655` |
| `README.md` | `3f672a0e4bd804a0cc2280c7a57b2a350dbde4991a3ae4e941e3380b16ee3d44` |
| `docs/README.md` | `f122208f915838df3c58baa1574ea64b04237fa58babac3c02df256c0e0988d4` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `6e717aae30c9eb3714d760d5e04f8689a33db0b5e0a3d8dcb4e8e63137c7c58b` |
| `docs/v4/progress.md` | `1e2985a9733e2c3f2fbadcb9518fb41831edc91c3b88b9144859a2751aa7c543` |
| `docs/v4/validation.md` | `c784063df50f1a9a83d3c6a5cf31b09a393c184aec35c318b9ef6efa5d21839c` |
| `docs/superpowers/specs/2026-10-13-v4-multiplatform-autonomy-program-sequence.md` | `ba64032ca707c4348c97651fa06beced3df90d1612c38c56de50fed1558947ca` |
| `docs/superpowers/plans/2026-10-27-p1-rg0-rg1-initial-gap-audit.md` | `5d1dd8a86718184d03324144643dfb009cb36243a5bd0c0f14c46844eb3c5cd4` |
| `docs/v4/p1-production-policy-revocation-evidence.json` | `e5a5a3d424157479cacaf00eae39614a5abe12ecdb04ac38af0c95692dbd982b` |
| `.superpowers/sdd/2026-10-27-p1-production-policy-and-revocation/final-evidence-report.md` | `551c40b4d6852ab3ab4f42bc2cd26ffd1a0339fa03a5f7c2c0f0d39814d05307` |
| `docs/v4/audits/p1-policy-revocation-ec12763-verifier.log` | `c643740f100210bad8428433db31ecd2852a538b26ad702224cd28c3f5432020` |

## Hosted documentation CI evidence-lock refresh — 2026-10-27

This append-only addendum preserves the prior application provenance snapshot and records the refreshed current evidence lock after hosted documentation run 40551540958 exposed stale Slice 2 file coverage. The verifier log remains byte-identical; these documentation updates do not extend any earlier review or release qualification. The status audit omits its own digest to avoid a recursive self-hash.

| Path | SHA-256 |
| --- | --- |
| `docs/v4/evidence-lock.json` | `b44978d42ed635c8a8b59f2df2bd988a871c47eff3afd3a770d92290a39a771e` |
| `docs/v4/progress.md` | `3fc60a980f20ced6f16372d59acf220a4e8a5caa5e7129578515d536fe81bd68` |


## Hosted documentation/evidence CI reconciliation — 2026-10-27

Actions run [40553244096](https://github.com/manojvermamv/Salience/actions/runs/40553244096) passed for exact pushed documentation/evidence head `62b5a5e6afc8bd6477bbd14a951166edc97ea683`. The `verify` job (122362339840) passed 17:43:24–17:43:32Z; `p0-regression` (122362339085) passed 17:43:23–18:02:43Z. The hosted suite reached migration `0046_production_policy_approval_id_immutability` and reported 908 passed / 26 skipped / 3 warnings in 1082.53 seconds. This result is documentation-head CI and does not replace the local application/source candidate `ec12763e38143f52f1af2661e00932158982f11a` or its verifier-log binding. The active 376-file application lock remains unchanged at SHA-256 `b44978d42ed635c8a8b59f2df2bd988a871c47eff3afd3a770d92290a39a771e`; the preserved verifier log remains byte-identical at SHA-256 `c643740f100210bad8428433db31ecd2852a538b26ad702224cd28c3f5432020`. The next status-only record commit has no self-referential CI run to record and remains `REQUIRED_AFTER_PUSH` until its exact head is externally verified. Production/provider acceptance remains NOT RUN, production effects remain disabled, RG0/full RG1 remain HELD, P2 remains BLOCKED, and `main` remains unmerged. This addendum does not extend historical review or application qualification. The status audit intentionally omits its own digest to avoid recursive hashing.

| Path | SHA-256 |
| --- | --- |
| `docs/v4/evidence-lock.json` | `b44978d42ed635c8a8b59f2df2bd988a871c47eff3afd3a770d92290a39a771e` |
| `docs/README.md` | `a4a4ecf415eb38c9947d7632b4ffccbe03dc4629c8ce6b6988082b4386db2c39` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `8ceb85b83e452c10d4b323a709ac6706935013c2d9193bd1bff2b1b8c83d2703` |
| `docs/v4/p0-release.json` | `46b842dd5883ec44d9ffbfb28fd0e575eb3685e59951830d17bab70b77133222` |
| `docs/v4/p1-production-policy-revocation-evidence.json` | `e5a5a3d424157479cacaf00eae39614a5abe12ecdb04ac38af0c95692dbd982b` |
| `docs/v4/p1-qualification-matrix.json` | `0779b0838e50d77dca569b1e5d4cdb1c56e639560e070d75e2639c55d26c6be6` |
| `docs/v4/progress.md` | `5bf02b6110af159e5680b68de1ac5ee49d28152a44cdd1be82e40d9e98cc5a69` |
| `docs/v4/publication-recovery-hold-successor-evidence.json` | `6bb3ce696cffec2629838f5f30b8eea4acb837cbb81c1bcbc1b4de4f19e8764a` |
| `docs/v4/repository-enforcement-evidence.json` | `fc69f901036971bd64588cf3247d1701939e7525442f196daeab7f1919de11a2` |
| `docs/v4/test_checks.py` | `9a47bd271004526c020b6b27a31fe7433421e14486ca6728ace428d547bcbf9c` |
| `docs/v4/validation.md` | `64c021233a1fcaa423c21e33ba8553b2a9cdef69c6f6d565436dd15fdb180fd2` |

## Current live successor-evidence digest reconciliation — 2026-10-27

This append-only documentation reconciliation updates the digest on the live successor-evidence pointers only. The current artifact `docs/v4/publication-recovery-hold-successor-evidence.json` hashes to `6bb3ce696cffec2629838f5f30b8eea4acb837cbb81c1bcbc1b4de4f19e8764a`; the P0 release ledger and both current matrix `successor_candidate_evidence` entries now bind that digest. The matrix's `historical_0043_qualification` and the initial audit's historical evidence snapshots retain their original `4baef4a2328b26a47abc150f4b2ba47aa7c3d3afa6260c651986142b110054c1` pin. This is a pointer and test-coverage repair only; it does not change the application candidate, verifier-log binding, hosted CI scope, or qualification. Provider/production acceptance remains NOT RUN, production effects remain disabled, RG0/full RG1 remain HELD, P2 remains BLOCKED, and `main` remains unmerged.

The focused documentation test recomputes the current artifact SHA-256, checks the P0 pointer and every current matrix successor pointer, and asserts that the historical 0043 snapshot pin remains distinct. The status audit records the updated handoff hashes. Its own digest remains omitted to avoid recursion; this wrapper's digest is recorded by the status audit and is therefore not included below.

| Path | SHA-256 |
| --- | --- |
| `docs/v4/p0-release.json` | `0a0f1969e0497cbec535fb3f854b51cef870a4746eb92f8a67a127566dc9ff75` |
| `docs/v4/p1-qualification-matrix.json` | `7bd051023bb9dc6af4f491fc88984ca5a37de27b4b4533078881c112ef66655b` |
| `docs/v4/publication-recovery-hold-successor-evidence.json` | `6bb3ce696cffec2629838f5f30b8eea4acb837cbb81c1bcbc1b4de4f19e8764a` |
| `docs/v4/test_checks.py` | `c915b137417c53b3b3f773eacbfcfea3d62584a21ca11df8288e0c2b4281cf6e` |

## Development currentization — 2026-10-28

This append-only digest note records the current text of the four reviewed specs after development-boundary clarifications and the route-identity correction. The review-chain digests and verdicts above remain bound to the exact historical texts and candidates they reviewed. These new hashes are inventory/current-text bindings only; they do not extend the historical review or qualify production.

| File | SHA-256 |
| --- | --- |
| `docs/superpowers/specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md` | `244e914ce0a24b869f5d360fdd0129d6773787ed0e49cb60d08a1fda49918830` |
| `docs/superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md` | `17126661384a5c8e7e46f316919f361f86cbc99792f7095e4e8eb714735ee269` |
| `docs/superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md` | `4a9b88bf864dda3df939eb50868dca10b671e76056b016ee3eb2180f9dad1d7f` |
| `docs/superpowers/specs/2026-10-13-rg0-rg1-external-acceptance-design.md` | `692fb6900dd1f95179ca923574a692da42fb80e55bfd99d7dd044c3f136abd29` |

## Recovery-origin and Task 2 currentization — 2026-10-28

This append-only note records the correction that shared Slice 2 intent/admission/case rows do not persist production origin. The current design adds immutable `v4_production_intent_enrollments` as the typed production-origin authorization record. Task 6's provider-neutral schedule/admission path is the sole writer after live-current policy, stop, and route checks; Task 7 may only consume an exact enrollment. Historical/unmarked rows are not adopted or backfilled. This ruling clarifies development architecture only: it does not extend the original review verdict or qualify/enable production.

The recovery design and implementation plan now agree on exact source IDs and reason/state pairs, the production-only `salience.p1-production-publication-liability.v1` 22-key snapshot, and the separate historical fixture-only 21-key `salience.publication-liability.v1`. Earlier hashes and verdicts in this wrapper are retained as historical evidence. The following hashes bind the corrected current text and planning records only:

| File | SHA-256 |
| --- | --- |
| `docs/superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md` | `bbddebd8731a6119367a72776bcd0be47849436232419f6e95da4e613447a3c1` |
| `docs/superpowers/plans/2026-10-28-p1-remaining-production-development.md` | `9cc14b0611961da5758b934263a032a9364da3fe595ef45fcd1f4ff2c4ffccac` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/planning-report.md` | `0332b1767cc49000cf6a3009bec65e51edd36c1de48ff1cac0a5f3b4e35fb9b0` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/progress.md` | `37b53aab85310e83c730c70b08152311baaa6b8b69d2a7642f5d280d8269d888` |

## Task 3 schedule inventory currentization — 2026-10-28

This append-only note records the corrected current schedule specification and implementation plan. The earlier schedule review digest and `COMPLETE_REVIEWED` verdict remain historical and bind only to the exact text and candidate originally reviewed. These current-text hashes do not extend that verdict or qualify live production. The active application evidence lock and frozen initial audit are unchanged; the status audit omits its own digest to avoid recursion.

| File | SHA-256 |
| --- | --- |
| `docs/superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md` | `13ab87aedf31493bed8511a0c7d6d985882fcec3e189b5b6e769516d8c85eae7` |
| `docs/superpowers/plans/2026-10-28-p1-remaining-production-development.md` | `a7f6613972d716d78a158f6fce2ffa3b991506071e9d4afb54d060c119d2aa9d` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/planning-report.md` | `b3f9f7190569ba9218804364bbcc74a7353f573af94e58a1164cc62de23e58aa` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/progress.md` | `4230b34c327dae6284ff1767019bc24d50978407c84d9760838b51f007f4bf37` |

## Migration-lineage currentization — 2026-10-28

This append-only note supersedes the current-plan migration mapping above while preserving the historical review digests and verdicts. Reviewer verification established that unchanged 0047 rejects Task 7's split-stop and typed deadline-command event evidence. The current additive chain from the original 0046 baseline is 0047 recovery work/events, 0048 schedule bindings, 0049 recovery decision evidence, 0050 typed dispatch reissue, and 0051 rollback verifier v2. Task 7 owns 0049; Task 8 owns 0050; Task 9 owns 0051 and pins the authenticated launcher v2 candidate to exact head `0051_p1_recovery_rollback_v2` and verifier ABI v2. Task 9's 0051 downgrade test proves schema inventory/fingerprint and `alembic_version` remain unchanged after attempted downgrade. Historical Task 9 notes pinning 0050 remain historical only. This correction does not modify migration 0047 or migrations 0044–0048, extend any prior review verdict, or qualify production. Effects remain disabled, external target/owner/credential evidence remains `NOT RUN`/`HELD`, RG0/full RG1 remain `HELD`, P2 remains `BLOCKED`, and `main` remains unmerged.

The following hashes bind the current spec/plan/report/ledger text only. The status audit records these hashes separately; the frozen review chain remains unchanged.

| File | SHA-256 |
| --- | --- |
| `docs/superpowers/specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md` | `76921a085e352f86ae77895c824917832a49847c306b76bc56ae2c7e44a23e90` |
| `docs/superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md` | `de5e961bbd1ea756a98e5694b5f079982c5d7958c4b71a86a2de680189717e99` |
| `docs/superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md` | `4d7076fd968c28d78307678fa0b186d446dff6e3f3a88d5507646a828b2605cc` |
| `docs/superpowers/specs/2026-10-13-rg0-rg1-external-acceptance-design.md` | `7334364e5417cbb29143877334a80ea90125e9ce61bff71f67de77a86f61069e` |
| `docs/superpowers/plans/2026-10-28-p1-remaining-production-development.md` | `98142a4720b483e4cc04254e7482cdbbec3240e1bc992c230d921c7aaaea6a04` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/planning-report.md` | `5ead73f3b32307f59fd4887c353c17616c2024f4d55cb6e3e55a1483e58359a6` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/progress.md` | `93b4e00185656d0e0431bbd3c5a1b6725c9622d0ffae76c48152e366156797d2` |

## Historical Task 11 documentation inventory refresh — 2026-10-28

This dated Task11 note refreshed the documentation path/hash inventory after the exact-source Task 11 report, synthetic evidence package, and progress checkpoint were added. At that time it covered 300 documentation artifacts and 125 Markdown files. The initial audit's source commit, environment manifest, row findings, review digests, and `COMPLETE_REVIEWED` decision above remain frozen to their recorded scope. Task19 later refreshed the active inventory to 307 documentation artifacts and 132 Markdown files; that hash index does not extend the initial review or qualify a production target.

At the Task11 checkpoint, the 376-file/360-inventory lock predated the then-current source paths and both checker modes returned exit 1. Task19 refreshed the active `docs/v4/evidence-lock.json` to 417 exact source/boundary files; normal and self-test checker modes now pass. The Task11 report remains historical. Current exact-candidate outcomes and local-only scope are in [`Task15 report`](../../.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-15-report.md). RG0/full RG1 remain HELD, P2 remains BLOCKED, effects remain disabled, and this note does not claim external qualification.

| Current file | SHA-256 |
| --- | --- |
| `docs/v4/progress.md` | `58713c94c861d781062b33774dbc10ae8aeef87895e217524b747053a8119efe` |
| `docs/v4/p1-remaining-production-development-evidence.json` | `a6e97ad749a121c0498057dae82f3a8dbfbe8f70aecab8a43de2c57314021f64` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-11-report.md` | `c722351383d9ba935128cb634ceac79ffc2f45cd9173de0a91675a6895a14ad2` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/final-evidence-report.md` | `062d622171e1a6b8c05392592c49569ba564f5f4b141bec28dba3d927f5787e9` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/final-review-fix-report.md` | `14b4ee16ba0e71c59313104632c939ce3f0d5df3a04568226d1ac0c5b77ae8a4` |

## Historical whole-change documentation review receipt

The documentation/evidence whole-change review completed as `PASS_AFTER_FIX_ROUND_1` for candidate manifest SHA-256 `cafa0bd46ede2cc8aef51058f46541068a07cd031774c8b5501270bc2385ee9a`. Its scope is the reviewed documentation/evidence change and does not qualify a later exact application candidate. The final exact-candidate/environment P1/RG0/RG1 audit remains NOT RUN and BLOCKED.

| Review record | SHA-256 |
| --- | --- |
| [`final-whole-change-review.md.txt`](reviews/final-whole-change-review.md.txt) | `0f1b136cbb0f24adb596bcb628848f1ec5fdf7723178cd9c0b6bfad31b1aa104` |
| [`final-whole-change-fix.md.txt`](reviews/final-whole-change-fix.md.txt) | `d2449d8760eb4978f796d29c4b3f88a49ccb658aaeb01bd1c2df37fa0b5d8e8f` |
| [`final-whole-change-rereview.md.txt`](reviews/final-whole-change-rereview.md.txt) | `a9618776e2114435b12f147a4221a8018914517e4e21900130a5b259da2c0b5b` |

`documentation_whole_change_review: PASS_AFTER_FIX_ROUND_1`

## Task19 current exact-candidate evidence and gate disposition — 2026-10-29

The current local development evidence is bound to source `c23c4cca72021ce6621eaacd66f2bfc23f4cc129` / tree `d587cda6011bb0b974346353cec7a4856fbaf778` and artifact `be6f713b255f6b654b73ae4343db1db5c07e3840` / tree `419a33459a022d96c843313ffe5112c4e863c862`. The exact artifact passed seven focused groups (399 total) and one full non-live run (1,189 passed, 26 skipped, 3 warnings). The active [evidence lock](evidence-lock.json) and [synthetic acceptance package](p1-remaining-production-development-evidence.json) now bind these current pins; detailed hashes and logs are in the [Task15 report](../../.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-15-report.md).

This local candidate record does not change the frozen initial audit, historical review verdicts, or external gate state. The package remains `SYNTHETIC` / `NO_GO`; all 22 external rows remain `NOT RUN`; synthetic identities remain unverified; production effects remain disabled; publication budget is zero; final audit remains `NOT RUN`; external production trust remains unprovisioned; RG0/full RG1 remain `HELD`; P2 remains `BLOCKED`; and no external qualification is claimed.

## Task19 current documentation digest reconciliation — 2026-10-29

This append-only inventory binds the current navigation, status, source-lock, synthetic-package, and Task13–15 report bytes after the Task19 refresh. It does not revise the frozen initial audit, historical review verdicts, or production qualification. The status audit records this wrapper's final digest and current handoff hashes; the audit omits its own digest, and this table omits the audit file to avoid a recursive hash.

| Path | Current SHA-256 |
|---|---|
| `docs/v4/p1-rg0-rg1-initial-gap-audit.json` | `33fe485384dcf60e36df8d48ace6394c80bce0d1bd9e6b9b39c7a905d65676b1` |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.md` | `62aab5afb39f7c47e355a68ccf56e319a72955247515dfbdba8913fd797a5944` |
| `docs/v4/p0-release.json` | `0a0f1969e0497cbec535fb3f854b51cef870a4746eb92f8a67a127566dc9ff75` |
| `docs/v4/p1-qualification-matrix.json` | `b81b8a573d535946162d031519602ed311e56490ab5f23e4b5c2fee1d5fe28fb` |
| `docs/superpowers/specs/2026-10-13-p1-production-policy-and-revocation-design.md` | `6be8f5ec6c48491a45a734510cc20af98e2cd7554fdc0409e77c6d9667d42fe2` |
| `docs/superpowers/specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md` | `76921a085e352f86ae77895c824917832a49847c306b76bc56ae2c7e44a23e90` |
| `docs/superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md` | `de5e961bbd1ea756a98e5694b5f079982c5d7958c4b71a86a2de680189717e99` |
| `docs/superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md` | `4d7076fd968c28d78307678fa0b186d446dff6e3f3a88d5507646a828b2605cc` |
| `docs/superpowers/specs/2026-10-13-rg0-rg1-external-acceptance-design.md` | `7334364e5417cbb29143877334a80ea90125e9ce61bff71f67de77a86f61069e` |
| `docs/v4/test_checks.py` | `c915b137417c53b3b3f773eacbfcfea3d62584a21ca11df8288e0c2b4281cf6e` |
| `README.md` | `43fab88e0c2a5ff49fb615fa885f2dbcd8183828a435bf710e7b828e8ed673ac` |
| `docs/README.md` | `3fe8cbfcca70081668a84bcc5b6fe45628736908a17cc68df2866f1140f1a392` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `8ceb85b83e452c10d4b323a709ac6706935013c2d9193bd1bff2b1b8c83d2703` |
| `docs/v4/progress.md` | `98e54a32219fbf727e8e5d2a168e809a04f5ad1a7fa692c45968b782df0b2763` |
| `docs/v4/validation.md` | `c1fb44b8d425b4f866c8d72f6734a10f1e4c6f494046c2a7ddc590e38feb8932` |
| `docs/superpowers/specs/2026-10-13-v4-multiplatform-autonomy-program-sequence.md` | `ba64032ca707c4348c97651fa06beced3df90d1612c38c56de50fed1558947ca` |
| `docs/superpowers/plans/2026-10-27-p1-rg0-rg1-initial-gap-audit.md` | `5d1dd8a86718184d03324144643dfb009cb36243a5bd0c0f14c46844eb3c5cd4` |
| `docs/v4/evidence-lock.json` | `f659d348d37e0b873eec45cbcbb37611acf9c86357fed8f9279b5e3949341686` |
| `docs/v4/p1-remaining-production-development-evidence.json` | `5449adc8de5321d15212d771abfc5fab367f80ac683eb0b97077a9a887bd95ac` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/progress.md` | `6f01a4c7837be9dfa3490027d28d4c5684e9f03c56227513fa783edb3f26126a` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-13-report.md` | `fbe06aacca15603465b85ed79a1274c619b267217bea252919d28a84bb56428f` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-14-report.md` | `745aa6dfee6a86f5911d881ff235a0a29cc02a834c55edbfaf559e5751df77f1` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-15-brief.md` | `0dcc031842b3198898b1163689e47873ed9932698c8f4e2812c3b5f56768754d` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-15-report.md` | `9bfdcd17eee5288d415dc101b337c6b05dd1a1b66f255aa1994c48a47c4c5f7b` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/final-evidence-report.md` | `3a13c72f58ff08e66f42de20d693db2db1a26b98168cb09ea952e1a1abaa4ade` |


## Historical Task22/23 local candidate and gate disposition — 2026-10-29

The Task24 local development evidence bound source `db3613482ac78cd708f6aa62e64854626ba7a906` / tree `f6ed4a172065985dd13b92994cb781318e0960f9` to exact artifact `c1c78dd25e467d0ae48e9c949de6aeb555875ea8` / tree `7212ba6537bcdde0196c55152ac0814c59787073`, whose sole parent is the source. Task22 changed only the generated development v2 lock JSON and companion; wheel size/hash are 459,013 bytes / `7e3073d66ffc6f6d0eb9aa4a27e08e506d82b7ecf58d749558cd6544d805a5b6`, local image digest is `24084cf14fadcb711bccefb9ab24c72444c0740ad819d79a3756831b2e008fd6`, source manifest is `b4fbe57aacde546f7733f839211cf211d7a4d12ac35cc901f2c74f90e2c33fe8`, and v2 lock JSON/content plus companion-file hashes are `d7cc873fe32beffcf042db7133b7b134be23d6ad9774b75568f337482a4e7bc1` / `7d30bce4d395dcd3242dff345ecc88f4fe45e2485e8ae6dba43c418d61d6420f`. The v1 lock remains unchanged. The synthetic route IDs are deployment/environment/route/slot `221/222/223/224`; tuple digest `6f56661b24a5032deb6f5bfea8459b17d4efdbdee03d6131ac8ff441f47cd25c`; route-manifest digest `baf5884f361937459d47e3d6467565acc54d2f6a28d0584978556b60e37935dc`. Migration head is `0051_p1_recovery_rollback_v2`, rollback ABI v2; endpoint remains unprovisioned and producer bindings empty.

Task23 passed seven focused groups (38 + 39 + 64 + 79 + 4 + 137 + 45 = **406**) and one full non-live suite (**1,196 passed, 26 skipped, 3 warnings**, log SHA-256 `228705c455ab4dad8f0216bc67bef1ac31563dcae9871a3d1252a5d27b928111`). Exact group hashes and setup/cleanup records are in [Task23 qualification report](../../.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-23-report.md); reproducible build commands and artifact evidence are in [Task22 build report](../../.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-22-report.md).

This addendum supersedes the Task19 current-candidate addendum above for latest local status only. It does not change the frozen initial audit, historical review verdicts, or external qualification. All 22 external/live rows remain `NOT RUN`; identities remain synthetic/unverified; final external audit remains `NOT RUN`; production trust remains unprovisioned; effects remain disabled; budget is zero; package disposition remains `NO_GO` / `UNCHANGED`; RG0/full RG1 remain `HELD`; P2 remains `BLOCKED`; and `main` remains unmerged.

## Historical Task24 handoff hash inventory — 2026-10-29

These SHA-256 values preserve the Task24 handoff snapshot. They are historical and do not describe this refresh. The Task24 wrapper and documentation-status audit were omitted to avoid a cross-file digest cycle; the status audit omitted its own self-hash.

| Path | SHA-256 |
| --- | --- |
| `.superpowers/sdd/2026-10-27-p1-production-policy-and-revocation/final-evidence-report.md` | `551c40b4d6852ab3ab4f42bc2cd26ffd1a0339fa03a5f7c2c0f0d39814d05307` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/final-evidence-report.md` | `c1cef54b03b2766dfeacade2cbba570af437f436298babe10af43da49065a8f1` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/final-review-fix-report.md` | `14b4ee16ba0e71c59313104632c939ce3f0d5df3a04568226d1ac0c5b77ae8a4` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/planning-report.md` | `5ead73f3b32307f59fd4887c353c17616c2024f4d55cb6e3e55a1483e58359a6` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/progress.md` | `3083a2c1ff420d435220ef719c95e49d43731c75376d76babcc0dc89a564d3c6` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-11-report.md` | `65a04c815c0a3a243d3c4d099dca058d79d5f3ca909cba30e607aaa8a6fc4bd7` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-12-brief.md` | `2b2a68c85f4da49341ca208447c537f011be2fbc164290721cc4176401983a4e` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-12-report.md` | `47bae8175c878d98f500e833481747006f0523bfc948e02af57ade546b65aa28` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-13-brief.md` | `3eb7c64461d399c8d51854ef6bcd29d68bdd649c9a0342a061d7ed18b23f8bd0` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-13-report.md` | `e428a660c9d543834fd98a988ed7d0eea80ce5addefb00af931ab46026848ec3` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-14-report.md` | `48cc7f44429a719c6efb7b6e6d7fe0013662608f67a14f32789436c14d8437aa` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-15-brief.md` | `0dcc031842b3198898b1163689e47873ed9932698c8f4e2812c3b5f56768754d` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-15-report.md` | `74d105938bcfdfd94af814d985a3c759c84e54c4e1e6566a91a134696ca90863` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-22-report.md` | `3f8aebe87557d1d90c1d188ad82e7efd9d616964d53e2e11a197fa3a64e88745` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-23-report.md` | `78079f921b52425a101cbb0cdb4ecaad8e65072eecf7bd91c4da4ff616b8af23` |
| `README.md` | `b9ba4540df38eac723c81d4be8907c79c216752682d42e1430f8f28da4fe2ebe` |
| `docs/README.md` | `47a3bb86f4fc31e1fc836852dcb8c6f4f3f32433b46451f34af5e7af32e623a6` |
| `docs/superpowers/plans/2026-10-27-p1-production-policy-and-revocation.md` | `c1564a7ec7d09f63b5aba105678c8b5929619fecc49e5b4bb3e415ed1340672e` |
| `docs/superpowers/plans/2026-10-27-p1-rg0-rg1-initial-gap-audit.md` | `5d1dd8a86718184d03324144643dfb009cb36243a5bd0c0f14c46844eb3c5cd4` |
| `docs/superpowers/plans/2026-10-28-p1-recovery-rollback-v2.md` | `e4548b283023d31bba22a0a73a8472d5cb0e9e4ef0dee77fc058605c58d54787` |
| `docs/superpowers/plans/2026-10-28-p1-remaining-production-development.md` | `98142a4720b483e4cc04254e7482cdbbec3240e1bc992c230d921c7aaaea6a04` |
| `docs/superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md` | `de5e961bbd1ea756a98e5694b5f079982c5d7958c4b71a86a2de680189717e99` |
| `docs/superpowers/specs/2026-10-13-p1-production-policy-and-revocation-design.md` | `6be8f5ec6c48491a45a734510cc20af98e2cd7554fdc0409e77c6d9667d42fe2` |
| `docs/superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md` | `4d7076fd968c28d78307678fa0b186d446dff6e3f3a88d5507646a828b2605cc` |
| `docs/superpowers/specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md` | `76921a085e352f86ae77895c824917832a49847c306b76bc56ae2c7e44a23e90` |
| `docs/superpowers/specs/2026-10-13-rg0-rg1-external-acceptance-design.md` | `7334364e5417cbb29143877334a80ea90125e9ce61bff71f67de77a86f61069e` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `8ceb85b83e452c10d4b323a709ac6706935013c2d9193bd1bff2b1b8c83d2703` |
| `docs/v4/evidence-lock.json` | `dae4e866ade3a1a8adb6b7929b4c1416f5af8c987f4849170f4c3dfaa6ec3819` |
| `docs/v4/p0-release.json` | `0a0f1969e0497cbec535fb3f854b51cef870a4746eb92f8a67a127566dc9ff75` |
| `docs/v4/p1-production-policy-revocation-evidence.json` | `e5a5a3d424157479cacaf00eae39614a5abe12ecdb04ac38af0c95692dbd982b` |
| `docs/v4/p1-qualification-matrix.json` | `fac0cd91cbe9e94376596fd596b771c5efb966b40184df657220d56a6392cbd3` |
| `docs/v4/p1-remaining-production-development-evidence.json` | `cb76e5c076df6850c8f122d43905c16cd5eb815921a4960574b5108c0388eb49` |
| `docs/v4/p1-rg0-rg1-external-acceptance.schema.json` | `0086353075c823f92f78b2d4f5e48005e62660537b70c95864b5f4ed5e2c945c` |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.json` | `33fe485384dcf60e36df8d48ace6394c80bce0d1bd9e6b9b39c7a905d65676b1` |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.md` | `62aab5afb39f7c47e355a68ccf56e319a72955247515dfbdba8913fd797a5944` |
| `docs/v4/progress.md` | `575e447c4e32ad153606b63cd0ab4915780299f63340efde5c2282229c2d64dc` |
| `docs/v4/publication-recovery-hold-evidence.json` | `3cce88e4d692f726be710c1f4db46b1428c9546561424a2ab0ad120363becc66` |
| `docs/v4/publication-recovery-hold-successor-evidence.json` | `6bb3ce696cffec2629838f5f30b8eea4acb837cbb81c1bcbc1b4de4f19e8764a` |
| `docs/v4/repository-enforcement-evidence.json` | `fc69f901036971bd64588cf3247d1701939e7525442f196daeab7f1919de11a2` |
| `docs/v4/test_checks.py` | `c915b137417c53b3b3f773eacbfcfea3d62584a21ca11df8288e0c2b4281cf6e` |
| `docs/v4/validation.md` | `b074e7ac8c9fb8b0ffee1faffbc736f048f77d137e49487603f65a7efd56ebf5` |

## Historical Task30 candidate and gate disposition — 2026-10-29

The active local development candidate is Task25 source `cf070328d035f9010b760431173845c6afdfedee` / tree `d9f57a83364422b2062fdfbe1cf03a87c9af71a0`, bound to Task26 artifact `33cac5cffff973e9cba5e03be6b493065e5f817d` / tree `d324a3257c9149ee65b52a95333ebf9a57ceb8f2`, directly parented by the source and changing only the two generated v2 development lock files. Task25 fixes the async plan/preflight DNS timeout escape by passing active pinned connection host and numeric `hostaddr`; its independent review is PASS/CLEAN with zero findings. The active source lock covers 417 files: 410 source/application files and seven boundary files.

Task26's final wheel is 459,327 bytes / SHA-256 `0c44f28534e1976e13429b3ae14df02acb4f7329e46ff824861489f574c078c6`. The route image identity is the typed linux/amd64 OCI image manifest `ccf73a53169b1e775036afda13b858114b2201905bab155e1bd8036ca49078e0`, config `03ad31fde9e2a0ed843a79639a01a5baf8d1a22d53673790c7df4e6ccff28ecd`, with 14 layers. Two provenance-disabled outputs share the selected manifest/config/layers and referenced blobs byte-for-byte, while root-index `created` annotations and archives differ; no archive-level reproducibility claim is made. The offline derivative uses a cached Task15 runtime base and does not prove source-Dockerfile fidelity or production qualification. Production trust remains absent.

Task28's first runner attempt is historical and superseded: group 02 failed because its environment omitted `COMPOSE_PROJECT_NAME`, producing 412 passed, 1 failed, 113 deselected; the full suite was NOT RUN and group 02 was not rerun. Task29 then ran all seven focused groups serially once and passed 38 + 39 + 71 + 79 + 4 + 137 + 45 = **413 tests**. Its one full non-live suite passed **1,203**, skipped **26**, and emitted **3 warnings** (log SHA-256 `d7d1d0ffe497665fb5be923cfd2a5022cf283b11a36610e3abcd7d35e5a1dc74`). Exact focused log hashes, commands, times, setup, and cleanup are retained in [`task-29-report.md`](../../.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-29-report.md); the exact build and runner-attempt reports are [`task-26-build-report.md`](../../.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-26-build-report.md) and [`task-28-report.md`](../../.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-28-report.md). Task29's disposable project cleanup found zero containers, networks, and volumes.

The synthetic acceptance package is structurally `VALID` and remains `NO_GO` / `UNCHANGED`; all 22 external/live rows, provider acceptance, and final external audit remain `NOT RUN`; identities remain synthetic/unverified; effects remain disabled; budget is zero; RG0/full RG1 remain `HELD`; P2 and later phases remain gated; `main` is unmerged. No exact-head hosted CI or formal PR approval is asserted for this Task30 documentation refresh. Task22/23 remains a historical candidate and its first focused log digest is corrected to `1e2f03e2c7f7898678530c1434fbacb0dd85bd230bc1f8e269e1076b4848906c`.

### Historical Task30 handoff hash inventory — 2026-10-29

SHA-256 values bind the current Task30 documentation/evidence handoff after the refresh. The wrapper and `documentation-status-audit.json` are omitted to avoid a cross-file digest cycle; the status audit omits its own self-hash.

| Path | SHA-256 |
| --- | --- |
| `.superpowers/sdd/2026-10-27-p1-production-policy-and-revocation/final-evidence-report.md` | `551c40b4d6852ab3ab4f42bc2cd26ffd1a0339fa03a5f7c2c0f0d39814d05307` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/final-evidence-report.md` | `7fe3bf369adf70e57d1a5cbfe5446d2c767d6fccc81ba2cb00983eae534026c2` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/final-review-fix-report.md` | `14b4ee16ba0e71c59313104632c939ce3f0d5df3a04568226d1ac0c5b77ae8a4` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/planning-report.md` | `5ead73f3b32307f59fd4887c353c17616c2024f4d55cb6e3e55a1483e58359a6` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/progress.md` | `7a0c85e5f30b75e973c30ce00f00f2dbe2c4114bcb5d18f67faf2006528a0d3b` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-11-report.md` | `65a04c815c0a3a243d3c4d099dca058d79d5f3ca909cba30e607aaa8a6fc4bd7` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-12-brief.md` | `2b2a68c85f4da49341ca208447c537f011be2fbc164290721cc4176401983a4e` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-12-report.md` | `47bae8175c878d98f500e833481747006f0523bfc948e02af57ade546b65aa28` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-13-brief.md` | `3eb7c64461d399c8d51854ef6bcd29d68bdd649c9a0342a061d7ed18b23f8bd0` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-13-report.md` | `e428a660c9d543834fd98a988ed7d0eea80ce5addefb00af931ab46026848ec3` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-14-report.md` | `48cc7f44429a719c6efb7b6e6d7fe0013662608f67a14f32789436c14d8437aa` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-15-brief.md` | `0dcc031842b3198898b1163689e47873ed9932698c8f4e2812c3b5f56768754d` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-15-report.md` | `74d105938bcfdfd94af814d985a3c759c84e54c4e1e6566a91a134696ca90863` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-22-report.md` | `3f8aebe87557d1d90c1d188ad82e7efd9d616964d53e2e11a197fa3a64e88745` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-23-report.md` | `78079f921b52425a101cbb0cdb4ecaad8e65072eecf7bd91c4da4ff616b8af23` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-25-report.md` | `d9a9c4bf5394c7e3042bf0911e8c2c62b7b1992e271ed0b9a3659b9c08c71ee8` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-25-review.md` | `48dfefbda13e7cf448736b9f9e7e49ca5474a96dcfca5a0dfa31aa129d735f54` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-26-build-report.md` | `da464f968a5e7c53420b372b527118453f52cf6aa54dd4e4b35e503501cb4c6b` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-26-build-review.md` | `0f6d93d74769560657572789416efd838ec8bcff31db3e06826894d2e20601af` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-28-report.md` | `277e5f65953a5f19dcc327a5062211fc3abcaceae2955c14ff952b46f05ef3dc` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-29-report.md` | `f954f25db4be2e3eb4e0e2e59da85ac525c90f84ba719399c1b5bd646470638c` |
| `README.md` | `8effeea627f1c848e47511d1b362bbf35dfa9c3b71ea8798b09e4f417533e2d1` |
| `docs/README.md` | `a1647c0096fa1833c08649bc8819ea6b701501c2fa0d2fe527f9613ddaee1467` |
| `docs/superpowers/plans/2026-10-27-p1-production-policy-and-revocation.md` | `c1564a7ec7d09f63b5aba105678c8b5929619fecc49e5b4bb3e415ed1340672e` |
| `docs/superpowers/plans/2026-10-27-p1-rg0-rg1-initial-gap-audit.md` | `5d1dd8a86718184d03324144643dfb009cb36243a5bd0c0f14c46844eb3c5cd4` |
| `docs/superpowers/plans/2026-10-28-p1-recovery-rollback-v2.md` | `e4548b283023d31bba22a0a73a8472d5cb0e9e4ef0dee77fc058605c58d54787` |
| `docs/superpowers/plans/2026-10-28-p1-remaining-production-development.md` | `98142a4720b483e4cc04254e7482cdbbec3240e1bc992c230d921c7aaaea6a04` |
| `docs/superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md` | `de5e961bbd1ea756a98e5694b5f079982c5d7958c4b71a86a2de680189717e99` |
| `docs/superpowers/specs/2026-10-13-p1-production-policy-and-revocation-design.md` | `6be8f5ec6c48491a45a734510cc20af98e2cd7554fdc0409e77c6d9667d42fe2` |
| `docs/superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md` | `4d7076fd968c28d78307678fa0b186d446dff6e3f3a88d5507646a828b2605cc` |
| `docs/superpowers/specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md` | `76921a085e352f86ae77895c824917832a49847c306b76bc56ae2c7e44a23e90` |
| `docs/superpowers/specs/2026-10-13-rg0-rg1-external-acceptance-design.md` | `7334364e5417cbb29143877334a80ea90125e9ce61bff71f67de77a86f61069e` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `8ceb85b83e452c10d4b323a709ac6706935013c2d9193bd1bff2b1b8c83d2703` |
| `docs/v4/evidence-lock.json` | `bcb4c35b748307933bb375b90c71acf13bd127df103c5f7f7da44a273e1a607b` |
| `docs/v4/p0-release.json` | `0a0f1969e0497cbec535fb3f854b51cef870a4746eb92f8a67a127566dc9ff75` |
| `docs/v4/p1-production-policy-revocation-evidence.json` | `e5a5a3d424157479cacaf00eae39614a5abe12ecdb04ac38af0c95692dbd982b` |
| `docs/v4/p1-qualification-matrix.json` | `9f03ddf9fc76905683c7e286a81d7a2a408e6f3439ac66cda09e1ce03750499a` |
| `docs/v4/p1-remaining-production-development-evidence.json` | `8c8764119ca6d99d00216896bdc2e9e4d66a7e7c7eadbfc73638c401f1ae1f09` |
| `docs/v4/p1-rg0-rg1-external-acceptance.schema.json` | `0086353075c823f92f78b2d4f5e48005e62660537b70c95864b5f4ed5e2c945c` |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.json` | `33fe485384dcf60e36df8d48ace6394c80bce0d1bd9e6b9b39c7a905d65676b1` |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.md` | `62aab5afb39f7c47e355a68ccf56e319a72955247515dfbdba8913fd797a5944` |
| `docs/v4/progress.md` | `8315c4628e93772b717ba07d5c9c09d1149bbaa69b36e8080520c7ce0ae9b0bc` |
| `docs/v4/publication-recovery-hold-evidence.json` | `3cce88e4d692f726be710c1f4db46b1428c9546561424a2ab0ad120363becc66` |
| `docs/v4/publication-recovery-hold-successor-evidence.json` | `6bb3ce696cffec2629838f5f30b8eea4acb837cbb81c1bcbc1b4de4f19e8764a` |
| `docs/v4/repository-enforcement-evidence.json` | `fc69f901036971bd64588cf3247d1701939e7525442f196daeab7f1919de11a2` |
| `docs/v4/test_checks.py` | `c915b137417c53b3b3f773eacbfcfea3d62584a21ca11df8288e0c2b4281cf6e` |
| `docs/v4/validation.md` | `68b84f64f30d842b6b570c642a7cda60151808e5de8b40051ae0c2e01c15f355` |

## Task36 current candidate and gate disposition — 2026-10-29

The active source lock is bound to Task34/35 source `546ac4ed794afc123ea02586a37d4a4457590582` / tree `278e2bbf074fdf07b701f87f925c537dd916e118` and covers 417 paths; its raw SHA-256 is `09100cb7aee864227d78112aa7729a1cded7790d34cc33687c5e2a3732188e55`. The exact Task34 development artifact is `fe6b3795ce4453beb6c6bbafcc20cd3be91b3b87` / tree `124037b25c754751e2447c7d8639800f9f35d238`, directly parented by source and changing only the generated v2 development lock JSON and companion.

Task25 fix round 2 explicitly clears the original mixed Unix/TCP `hostaddr` list when a Unix socket is selected, while TCP remains numerically pinned. The complete current readback unit file passed 29 tests. An independent fix-loop rereview of source `546ac4e` against parent `951ee1a00fb31040765140679720bf02ec7e3d5a` returned Spec PASS, Quality PASS — CLEAN, and zero findings; the earlier `8c31e84` review remains scoped to its source. The full review is durably preserved in [the Task25 review record](../../.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-25-review.md): source report SHA-256 `6d26fc9717cfd888eea26025d442dbbf1a42174343d967d85b3dcb92c2131644`, durable record SHA-256 `42de4ad70cc6192d03cd983359d30a8ca631fc52cf2dc6d8c8c2fd6ee0d08b8d`. Eight Markdown hard-break suffixes were normalized to `<br>`; all other review-body bytes are unchanged.

Task34’s 250-entry source manifest is `bc73519f454a95ada057dae27b6a71ac1c0ad1b73db419175666b23e65c410d4`; two source exports match at `20fd5248161ef33bc6d5e4dbeb4f359a25fde1142bf86736c9cda75fb90af565` (23,521,280 bytes), and two 459,449-byte wheels match at `49d5c34e7d6770d963e6dc065a6b058fe6e08e8880bf8ea0ebbffd34e072d12f`. The selected typed linux/amd64 OCI manifest is `f1c69d4a45caa33310162335eaf084057017e667b46fc925f93a6ea3b9f9b4af`, config `b93060c5466a0a90b4c3b2e0fcff8dc77c087748dc43100cdc6e23949a039f7a`, with 14 layer hashes and sizes recorded in the Task34 build report. Selected payload blobs match across the two builds; created annotations and OCI archive hashes differ, so root-layout/archive reproducibility is not claimed. The offline cached Task15 base and temporary Dockerfile do not establish source-Dockerfile fidelity.

Task35’s corrected Compose project `salience-p1-task35-q-35a80dc40a2a` ran seven focused groups serially once: `38 + 39 + 80 + 79 + 4 + 137 + 45 = 422` passed. The full non-live run passed 1,212, skipped 26, and emitted 3 warnings; exact command lines, timestamps, log hashes, migration head, and cleanup evidence are in the Task35 report. Group 03 is 80 because the current readback unit file collects 29 cases versus Task32’s historical 28; the collection-only command executed no test bodies. Cleanup ended at `2026-10-29T18:44:20Z` with zero containers, networks, and volumes.

The initial Task35 harness attempt used an async SQLAlchemy URL scheme for the direct psycopg `TEST_DATABASE_URL`; four focused groups failed during setup, 3/7 groups passed, and the full suite was NOT RUN. It is retained as `HARNESS_SETUP_ERROR; NONAUTHORITATIVE; NOT CANDIDATE FAILURE`, with cleanup at `2026-10-29T17:38:31Z` and SHA-256 `d59b95e500c3bcd7046a5cc902d6b2e0d6da601e2297de96b42bdfc1a2c1a252`; no resources remained. The corrected Task35 attempt used the libpq `postgresql://` scheme and is the authoritative local qualification.

The synthetic acceptance package retains all 22 external rows as **NOT RUN**, unverified synthetic identities, final audit **NOT RUN**, effects disabled, budget zero, gate mutation false, and **NO_GO / UNCHANGED**. RG0 and full RG1 remain **HELD**, P2 remains **BLOCKED**, later phases remain gated, and `main` remains unmerged. No exact-head hosted CI or formal PR approval is claimed for this future documentation commit; hosted CI remains **NOT RUN** until push.

### Task36 current handoff hash inventory — 2026-10-29

SHA-256 values bind the current Task36 documentation/evidence handoff. The wrapper and `documentation-status-audit.json` are omitted to avoid a cross-file digest cycle; the audit self-hash remains null.

| Path | SHA-256 |
| --- | --- |
| `.superpowers/sdd/2026-10-27-p1-production-policy-and-revocation/final-evidence-report.md` | `551c40b4d6852ab3ab4f42bc2cd26ffd1a0339fa03a5f7c2c0f0d39814d05307` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/final-evidence-report.md` | `bf9b9bf5e0356449b6bedcddf97b3858463c2f52742d3a40113a489ee26b163f` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/final-review-fix-report.md` | `14b4ee16ba0e71c59313104632c939ce3f0d5df3a04568226d1ac0c5b77ae8a4` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/planning-report.md` | `5ead73f3b32307f59fd4887c353c17616c2024f4d55cb6e3e55a1483e58359a6` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/progress.md` | `2a1a9251350588f5fbd8ba74dbfc368c12f527af7f14e88395ff58e7e72ffbad` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-11-report.md` | `65a04c815c0a3a243d3c4d099dca058d79d5f3ca909cba30e607aaa8a6fc4bd7` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-12-brief.md` | `2b2a68c85f4da49341ca208447c537f011be2fbc164290721cc4176401983a4e` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-12-report.md` | `47bae8175c878d98f500e833481747006f0523bfc948e02af57ade546b65aa28` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-13-brief.md` | `3eb7c64461d399c8d51854ef6bcd29d68bdd649c9a0342a061d7ed18b23f8bd0` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-13-report.md` | `e428a660c9d543834fd98a988ed7d0eea80ce5addefb00af931ab46026848ec3` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-14-report.md` | `48cc7f44429a719c6efb7b6e6d7fe0013662608f67a14f32789436c14d8437aa` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-15-brief.md` | `0dcc031842b3198898b1163689e47873ed9932698c8f4e2812c3b5f56768754d` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-15-report.md` | `74d105938bcfdfd94af814d985a3c759c84e54c4e1e6566a91a134696ca90863` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-22-report.md` | `3f8aebe87557d1d90c1d188ad82e7efd9d616964d53e2e11a197fa3a64e88745` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-23-report.md` | `78079f921b52425a101cbb0cdb4ecaad8e65072eecf7bd91c4da4ff616b8af23` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-25-report.md` | `69f0798aaad67df3791601b6095ca48fff2cef2dbbdb41297162ce193a75a28f` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-25-review.md` | `42de4ad70cc6192d03cd983359d30a8ca631fc52cf2dc6d8c8c2fd6ee0d08b8d` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-26-build-report.md` | `da464f968a5e7c53420b372b527118453f52cf6aa54dd4e4b35e503501cb4c6b` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-26-build-review.md` | `0f6d93d74769560657572789416efd838ec8bcff31db3e06826894d2e20601af` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-28-report.md` | `277e5f65953a5f19dcc327a5062211fc3abcaceae2955c14ff952b46f05ef3dc` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-29-report.md` | `f954f25db4be2e3eb4e0e2e59da85ac525c90f84ba719399c1b5bd646470638c` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-31-build-report.md` | `2e5f23066d852f52b95e6dcbe76ad3101d6d94f0d03c170ec25cd9ecec291978` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-31-build-review.md` | `03a219e829ac9d34fb9ed5001fdea7c5851d88b90262e7bcb5bd0e0ca84211b9` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-32-report.md` | `02f40cf48c0802a329e74575b6085c4163e7c708918047dcb47df74af4e76cc1` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-34-build-report.md` | `f2191f02a28df94d1cf9d08fc8f315f02e270f2ee63fbcf681ef96e4e05d85c4` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-34-build-review.md` | `6992a5f72cc184c939b2375b660a86ae4bf453275cf5c1ff1db5abc8a0637d43` |
| `.superpowers/sdd/2026-10-28-p1-remaining-production-development/task-35-report.md` | `4fbce11cd0daeefd3c6d2dc4be378b022e9123e66a28c59ece20992268013781` |
| `README.md` | `c94d99cabf8bd76f2dd29d807b3446eae4bc8a75a897969d853633d703faeaa4` |
| `docs/README.md` | `5bb6b385761cf2d82812ec93b86b4115f7b556b20dc39e96b45a36905fdd783f` |
| `docs/superpowers/plans/2026-10-27-p1-production-policy-and-revocation.md` | `c1564a7ec7d09f63b5aba105678c8b5929619fecc49e5b4bb3e415ed1340672e` |
| `docs/superpowers/plans/2026-10-27-p1-rg0-rg1-initial-gap-audit.md` | `5d1dd8a86718184d03324144643dfb009cb36243a5bd0c0f14c46844eb3c5cd4` |
| `docs/superpowers/plans/2026-10-28-p1-recovery-rollback-v2.md` | `e4548b283023d31bba22a0a73a8472d5cb0e9e4ef0dee77fc058605c58d54787` |
| `docs/superpowers/plans/2026-10-28-p1-remaining-production-development.md` | `98142a4720b483e4cc04254e7482cdbbec3240e1bc992c230d921c7aaaea6a04` |
| `docs/superpowers/specs/2026-10-13-p1-live-schedule-fencing-design.md` | `de5e961bbd1ea756a98e5694b5f079982c5d7958c4b71a86a2de680189717e99` |
| `docs/superpowers/specs/2026-10-13-p1-production-policy-and-revocation-design.md` | `6be8f5ec6c48491a45a734510cc20af98e2cd7554fdc0409e77c6d9667d42fe2` |
| `docs/superpowers/specs/2026-10-13-p1-production-recovery-and-alerts-design.md` | `4d7076fd968c28d78307678fa0b186d446dff6e3f3a88d5507646a828b2605cc` |
| `docs/superpowers/specs/2026-10-13-p1-production-routing-and-worker-fencing-design.md` | `76921a085e352f86ae77895c824917832a49847c306b76bc56ae2c7e44a23e90` |
| `docs/superpowers/specs/2026-10-13-rg0-rg1-external-acceptance-design.md` | `7334364e5417cbb29143877334a80ea90125e9ce61bff71f67de77a86f61069e` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `8ceb85b83e452c10d4b323a709ac6706935013c2d9193bd1bff2b1b8c83d2703` |
| `docs/v4/evidence-lock.json` | `09100cb7aee864227d78112aa7729a1cded7790d34cc33687c5e2a3732188e55` |
| `docs/v4/p0-release.json` | `0a0f1969e0497cbec535fb3f854b51cef870a4746eb92f8a67a127566dc9ff75` |
| `docs/v4/p1-production-policy-revocation-evidence.json` | `e5a5a3d424157479cacaf00eae39614a5abe12ecdb04ac38af0c95692dbd982b` |
| `docs/v4/p1-qualification-matrix.json` | `fb3ae1b5af6844bcf6e2d72c5c2d8f2444c6f2156c30e5d4cdd17f0cdd24768e` |
| `docs/v4/p1-remaining-production-development-evidence.json` | `9712af1be052ae418a26d4c0ac600ce15a191d49b31517885926e3cc72d598ad` |
| `docs/v4/p1-rg0-rg1-external-acceptance.schema.json` | `0086353075c823f92f78b2d4f5e48005e62660537b70c95864b5f4ed5e2c945c` |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.json` | `33fe485384dcf60e36df8d48ace6394c80bce0d1bd9e6b9b39c7a905d65676b1` |
| `docs/v4/p1-rg0-rg1-initial-gap-audit.md` | `62aab5afb39f7c47e355a68ccf56e319a72955247515dfbdba8913fd797a5944` |
| `docs/v4/progress.md` | `ee9fb3c67f7d3054cfd821cb2206ebb6ebc1fa22751e68c1c4ac401aba04660c` |
| `docs/v4/publication-recovery-hold-evidence.json` | `3cce88e4d692f726be710c1f4db46b1428c9546561424a2ab0ad120363becc66` |
| `docs/v4/publication-recovery-hold-successor-evidence.json` | `6bb3ce696cffec2629838f5f30b8eea4acb837cbb81c1bcbc1b4de4f19e8764a` |
| `docs/v4/repository-enforcement-evidence.json` | `fc69f901036971bd64588cf3247d1701939e7525442f196daeab7f1919de11a2` |
| `docs/v4/test_checks.py` | `c915b137417c53b3b3f773eacbfcfea3d62584a21ca11df8288e0c2b4281cf6e` |
| `docs/v4/validation.md` | `ea9a8542919690e417e575c37e5f50e804d47edf4c87a179502674256319e2ed` |

## P1 follow-up handoff hashes — 2026-11-22

The table binds the development handoff after the schedule, recovery, acceptance, and verifier follow-up. The Task36 tables retain their October 29 scope. The external target, final audit, and release gates remain held. See [current progress](progress.md#current-state).

| Path | SHA-256 |
| --- | --- |
| `README.md` | `e33ff1b9e4b87d9394f273ef197fbc90f62711b6d97880fa50cb518edc12ea16` |
| `docs/README.md` | `67719f215c8bb3e564073238805a8016a071e21b5c70facc79117f559c31371c` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `812ae6dbfef9a9cb0a7e29fa7e80e228bbcee4d97f549e66d6575ad4a2c53506` |
| `docs/v4/progress.md` | `1a518c682495ad3ea32602065883009652d7dc6a9fe18f656a583212d85de60b` |
| `docs/v4/validation.md` | `6058dbac9fbe77e3c45dd48fcba2fa90ab4e5f87e5d81b1aee58f759df982755` |
| `docs/v4/test_checks.py` | `8b753e4f977efeeeb3f90d70adc4d367730dbc9579d8f6ca83ae0ef5ed3aaf82` |
| `docs/v4/evidence-lock.json` | `8a2ba41c0da37f20486d56b42446cfa3fa04d74215e982a5305b80b3b53536fe` |
| `docs/v4/p1-qualification-matrix.json` | `c7de522514872cf4e6ec437db35491e0091e5bf517bfc13f9f0f1fc2d5c74c93` |
| `docs/v4/p1-rg0-rg1-external-acceptance.schema.json` | `16cbdd59abc82c587d0d05de44dec0d867893d0bc8207df20d7f1bbe85805154` |
| `docs/superpowers/specs/2026-10-13-v4-multiplatform-autonomy-program-sequence.md` | `2b3a10096385285418196450dc4a87797f2f9ef913994220b73d0fdf7af2ff3a` |

## P1 acceptance procedure handoff hashes — 2026-11-22

This update binds the development checkout for row-specific acceptance procedures. The earlier P1 follow-up table is bound to published commit `59d863c`. External qualification and the independent final audit remain open. [Verification and scope](validation.md#p1-follow-up-verification)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `64f5fa2baafd01f271222f2459f967d9e678ca208d3a4367378bfc221b088f78` |
| `docs/v4/validation.md` | `85127bfbb5a852947a5fae5c73f849dd45ee17f27870714583f980630be86573` |
| `docs/v4/test_checks.py` | `561a33f1c36dd19bdce168882e695e7e356d4eecfaa0df674294611f7b3354b4` |
| `docs/v4/evidence-lock.json` | `61f7570218ed123b42561bd37e1e04e11c833eebc7d55d4577a1f5272148840b` |
| `docs/v4/p1-qualification-matrix.json` | `423af674bb1770c8b4b9658a7ccd04edd6ae38e3c76302b462f47e5b11ba4b15` |

## P1 recovery case and rollback handoff hashes — 2026-11-22

This update binds the recovery command transactions and the successor rollback verifier. The approved target and independent audit remain open. [Verification and scope](validation.md#production-case-commands-and-rollback-verifier-v3)

| Path | SHA-256 |
| --- | --- |
| `README.md` | `77c05d91f9015e6ee7e4b3ca993c4ab2159f4f1b24ee38c3fde13a6a2b88d3d3` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `b16dcb243e68b90f4d4eeab95f0e493633696def8c6a3f575b71082c11190d6e` |
| `docs/v4/progress.md` | `56fb57ad9323fa542750eeecc78fce611049b532814dacddcfb7a1f41c8559af` |
| `docs/v4/validation.md` | `12bed5ba31661fc2dbe2c07708b4d5e9e9be3f68a9e39e27f2baf3bf9808af0e` |
| `docs/v4/evidence-lock.json` | `97366799657e9cf5fa8be38ba0e4858e88a406fbd63f5508aac766f354c25175` |
| `docs/v4/p1-qualification-matrix.json` | `ecf4a12e4de0064d823d7b69d8b305d9fb010db5645023381281fd0c535d16b8` |

## Local image and restart evidence hashes — 2026-11-23

This update records a fixture image and restart rehearsal using source `8c2cd7c3ba46be5886f29636a9fe54017f43ee6b`. [Verification and scope](validation.md#local-image-and-compose-restart-rehearsal)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/progress.md` | `a79ba51becca4c5e9a6fc47b4d4bf346ef9ed3b71f000ed53302268a3855bfb9` |
| `docs/v4/validation.md` | `b700dfed061fbb332509c36e1202565903a932ddf0687d7f4f9a35d70e97288b` |
| `docs/v4/p1-qualification-matrix.json` | `1c9eea0d3071421fce0b319d28d8d1beb58d3d0d801f92db5e4cfd0ec58cdce6` |
| `docs/v4/test_checks.py` | `1ece1a194329ce088db5660f50a36eeab843a4e8d426ec5c587a055bbbbfc9e6` |

## P1 migration compatibility evidence hashes — 2026-11-23

This update records the historical v2 test isolation and the guarded deadline race tests. [Verification and scope](validation.md#production-case-commands-and-rollback-verifier-v3)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/evidence-lock.json` | `c65b675096841ae4e80c45297701c7c0e71956a0633dc803b98b97b4393c9931` |
| `docs/v4/p1-qualification-matrix.json` | `1b983ceb5c9f14d3ee7080e6f8e90bbc03334302dfce598b931bf6975a72f239` |
| `docs/v4/validation.md` | `f8a1c28b84d2a586a0cc67430ac3f51ad7f38b76dc234a201858f58769967c0a` |

## P1 recovery opening and rollback v4 evidence hashes — 2026-11-23

This update records canonical production case opening and the successor rollback verifier. [Verification and scope](validation.md#production-recovery-opening-and-rollback-verifier-v4)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `e1d3bc671fd57a02ac5bcf8b3fabfefffc291731b44385b9cabec55a45875bdc` |
| `docs/v4/progress.md` | `62c8c37592eb01fb92f35a5db55cc6e5234d528d20cc6e5c61e17740e1bf2f3f` |
| `docs/v4/validation.md` | `bec1d4005fb9efad4ef021a8fe51ae29a689fecd968dad9ecfcf86d2d8f4bb4d` |
| `docs/v4/test_checks.py` | `fa6f3f097d9a5fab18ed420e18e70b76807eb38095daee59e1c82230a11bd6f7` |
| `docs/v4/evidence-lock.json` | `8fe751ff7129e9f986fb5b917fe8ba51020e6a235db6495674eda74aacbc9d0b` |
| `docs/v4/p1-qualification-matrix.json` | `b55299184070ae6bacf074ce302fdf159f65fec7518ef68418aebeb9004d9534` |

## Exact `0055` fixture image evidence hashes — 2026-11-23

This update records the wheel, image, restart, and installed case-opening and rollback checks for `b7e74997fa5f92a7909858cc136f85d97c55ad47`. [Fixture verification](validation.md#local-image-and-compose-restart-rehearsal)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/progress.md` | `a7c82629754241a20de51ac45d8c6b589128f8b503f05f5a40023e6fede8149b` |
| `docs/v4/validation.md` | `a2c66774a81f70def0f9992bc7ee343f48561060bd6143a9b15b255ead6d8a48` |
| `docs/v4/p1-qualification-matrix.json` | `08d61c2b727c9452ed8b1674c30b896776cc5d72b2beb8c9705fc4e97433f045` |
| `docs/v4/test_checks.py` | `fc7b022e46e79c86d29878172ff77aee0f8c089a824e5ca5c18c4d338930d111` |

## P1 expired-unclaimed permit and rollback v5 evidence hashes — 2026-11-24

This update records the local preclaim permit amendment, exact rollback verifier, and proposed named target. [Verification and scope](validation.md#expired-unclaimed-publication-permit-recovery-and-rollback-verifier-v5)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `682c0c7e7cbdabce58d038f30de40095a04373d0062029bd9454d20624ea4df4` |
| `docs/v4/progress.md` | `0a9e18956bc23c972ba4a1428d22776d2ee17ac603e9e940d12e298b80b6fae5` |
| `docs/v4/validation.md` | `4582af64774c0fe4536cb20a48e7f390a6cd86e77f4f5c72d79767ec0b5824f4` |
| `docs/v4/test_checks.py` | `c6c9bcc8f73f566271513d4c74d383fc617ee8f1100035fdf80f3c71a372e876` |
| `README.md` | `b0374d8c22f4802c71e26549ee7f8fe13643a47e9ee8deef6b16586c06d1c0c7` |
| `docs/v4/evidence-lock.json` | `eb3da62652859bb64cab766a0a570030ed508b7d032fa0536ce86cef7f2dee24` |
| `docs/v4/p1-qualification-matrix.json` | `60fc803889180e8b64460eabb0b91ed447f62fbaaa73741ae9c3716c713edc47` |

## P1 reserved-plan claimed opening and rollback v6 evidence hashes — 2026-11-24

This update records canonical reserved-plan case opening and the exact v6 migration readback. [Verification and scope](validation.md#claimed-publication-with-a-canonical-reserved-plan)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `227f18af6dd28f26e9f2220156fdcdd195aa5dd3f5f0c1d2f2ef8b8ea3182d1e` |
| `docs/v4/progress.md` | `2c6721ac56672b5f5abc6afa4808a260d710ba58708f6ce94ea4abdeda32244a` |
| `docs/v4/validation.md` | `a9d9a8ae0f7b60e11336d7a6965a4fc94a852e690a36d4cb76a18ecafb695c59` |
| `docs/v4/test_checks.py` | `36a39c935c70e2bddfad539ffb94e2724fbc0d4d474d52455651ebb205a6ace3` |
| `README.md` | `17c55bf2e57aa8910f911a2cd8623840509df20f40837ab9806861a66986295a` |
| `docs/v4/evidence-lock.json` | `c5476b50e52cd949951dd5cd40ebb2efba1d861d3e9d7a67cf054f78f53dae11` |
| `docs/v4/p1-qualification-matrix.json` | `33a68fa7ab1372a76bf8bafab64b2cf86619d96903fb7fae51fbabf1c2fcd116` |

## P1 production funding and rollback v7 evidence hashes — 2026-11-25

This update records approved production reservation adoption and enforcement of the claimed finality boundary. [Verification and scope](validation.md#funded-production-authorization-and-claimed-reissue-fence)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `d40b582839fcb9685f9604da907a93c463430c411cedce076e9405239e36d7b3` |
| `docs/v4/progress.md` | `9d9354ceef5517166a3a33777b7601685e022aaaf23dadc8243a1713c51a6842` |
| `docs/v4/validation.md` | `9869cf7c408c24146ec682fd1d93b4797f019001b9ad30c8a39bdd793af74ac0` |
| `docs/v4/test_checks.py` | `ec1a33a5c8152b227ed17cb5c4c2b0ae5b7f0e54ef40f61077cfb49e3703a985` |
| `README.md` | `dbfa93b10cc65da969f363d7186a53d94f7190ffcefd55b3f326a65650c7709e` |
| `docs/v4/evidence-lock.json` | `96eb0d33b2eb1895700d29a8f45de969bcdebeb3de772d2bb20f287bab599fa2` |
| `docs/v4/p1-qualification-matrix.json` | `f24ab3e126f0eb1b844d569aa1df2d7a0ed945de1fd71aa8ff1f3fd3a7864325` |

## P1 committed receipt replay and routed launcher trust evidence hashes — 2026-11-25

This update records local verification for retrying a committed receipt in its original workflow and carrying independent trust into the isolated routed launch preflight. [Verification and scope](validation.md#committed-publication-receipt-replay)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `fa6e8c99715b3190d6f0191217d9ac56b282a025136c4268275442d75b2ae886` |
| `docs/v4/progress.md` | `e414692fbc0118931cafdee6598d8309d0365afab87d00f9f1c134fea4d9dd35` |
| `docs/v4/validation.md` | `31d52ed8a3d2af17e553d5a3909fbd9b8b4e371a0a5a5827f8b4533c0367b46b` |
| `docs/v4/test_checks.py` | `fa3ea81689e220e16419123a641c794ebbc395d0efe6b8220b4f6e24fb88a1c9` |
| `README.md` | `dbfa93b10cc65da969f363d7186a53d94f7190ffcefd55b3f326a65650c7709e` |
| `docs/v4/evidence-lock.json` | `8e30966727205375eb62f6c260f79bc81b887511abc0caf7c67916207d01b41c` |
| `docs/v4/p1-qualification-matrix.json` | `6fb5b23f7e96c1cf802241286c9ca737e0121abc0bfa6213cec1380acd544d94` |

## P1 authenticated routed worker rehearsal evidence hashes — 2026-11-25

This update records the typed launcher and effects-disabled routed worker rehearsal. [Verification and scope](validation.md#independent-current-route-trust)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `2ff03f5c38ff564a50a5722f4774363e4757d8bfac02e80ccd1d8fabc764ac3b` |
| `docs/v4/progress.md` | `ee1a8c9623b378f528fb986ccc9215f883f28d0477178028203e675e360bae3e` |
| `docs/v4/validation.md` | `9f8eff87b98fd406080bc5f91b4cac05b16d59523525f77ab16482e9509cdb47` |
| `docs/v4/test_checks.py` | `15fb4b765cac24a204236e3edf2d0943f404043bb65b6fd65f1163913b5c0c14` |
| `README.md` | `dbfa93b10cc65da969f363d7186a53d94f7190ffcefd55b3f326a65650c7709e` |
| `docs/v4/evidence-lock.json` | `e7d129a5eb3de6b15e80d845b11af13ef83ffc6412888a6de67ea8720924dc8d` |
| `docs/v4/p1-qualification-matrix.json` | `444e5472b9ebb0c841a470b780a7b96a294f89061f37bb4ce812319cd5d7094b` |

## P1 claimed publication fixture send barrier evidence hashes — 2026-11-25

This update records exact mock predecessor closure and the canonical hold after a claimed ambiguous send. [Verification and scope](validation.md#fixture-publication-send-finality)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `2ff03f5c38ff564a50a5722f4774363e4757d8bfac02e80ccd1d8fabc764ac3b` |
| `docs/v4/progress.md` | `774dca08c4b1ea00b9fc8410b1c0c7cc900345e914bc41002abc6ac274021c1a` |
| `docs/v4/validation.md` | `f69a3e28f389717b454250c8a3ffdcfd26f4c2a1a91c21d12eda32ad92cbba34` |
| `docs/v4/test_checks.py` | `8cb3e0877d87a1507d9fe8f3ab952e02d98737383fea33496af5e92b4eefb5a7` |
| `README.md` | `dbfa93b10cc65da969f363d7186a53d94f7190ffcefd55b3f326a65650c7709e` |
| `docs/v4/evidence-lock.json` | `d8d2e07060c847e763fe8166ec1d7933c7d08c6db1b6a28e2d469f855fa26013` |
| `docs/v4/p1-qualification-matrix.json` | `26b63d6f0a6929981632196071dccc05b3ab1ee30985bcc2454fa1b73d433bb0` |

## P1 original-run claimed recovery wait evidence hashes — 2026-11-25

This update records the original-run wait for an exact claimed publication and the primary-clock recovery read fence. [Verification and scope](validation.md#claimed-publication-recovery-wait)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `2ff03f5c38ff564a50a5722f4774363e4757d8bfac02e80ccd1d8fabc764ac3b` |
| `docs/v4/progress.md` | `4a06e71cb5a254e97f6954506908c4e287069c7469a91259cf9a27ad64534730` |
| `docs/v4/validation.md` | `bbc8d956a53ea27c14d49cebfe189a1185b93745182359f245e956cdac9a6a20` |
| `docs/v4/test_checks.py` | `bbef0ab336e9bc2ed21f8642e2f49885dddb17104c623cd5672986a971f61f1f` |
| `README.md` | `dbfa93b10cc65da969f363d7186a53d94f7190ffcefd55b3f326a65650c7709e` |
| `docs/v4/evidence-lock.json` | `351b907646bd2a192daf62e0e9c9cddd2d46fb694e96c7818261ccd88b4a0745` |
| `docs/v4/p1-qualification-matrix.json` | `da464abbb17e863106e77f3500510ee08b720ed6e4cbdda8870d262016a6d838` |

## P1 protected claimed publication closure evidence hashes — 2026-11-26

This update records protected intake and rollback verification for signed fixture closure evidence. [Verification and scope](validation.md#protected-claimed-publication-closure-evidence)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `b5ee2fa8b3556f7a2975ad1b62bd31eeeeb158dc4f0d4d69071abb452f4f7bc9` |
| `docs/v4/progress.md` | `817a3d7cc472197cb6985b874e1208e56e339d90570de655e04bc9d39584c8e3` |
| `docs/v4/validation.md` | `ae81d931bc8fd64aeb34c780530e9833accd3eeed5ff7726b44059bc93cc3329` |
| `docs/v4/test_checks.py` | `ba4d1c3a3a5a254c2ef4db77d1e7d7b8e21183213ed1fb1e89c9431546684580` |
| `README.md` | `279d9d9b9205733bf3036703a2237055d5e97e5a2b04ddf92a0f1c7422cfe4ef` |
| `docs/v4/evidence-lock.json` | `32d41cd4ffa032f27cd579c8ac743b8d86de8ac9b6986c79382be41de3d213cd` |
| `docs/v4/p1-qualification-matrix.json` | `0e6fb8481e7d5f2095a99a5993696a5665a946e098780bc693d02a9cb54641de` |

## P1 fixture successor and live closure intake evidence hashes — 2026-11-27

This update records live original-run fixture proof intake and isolated successor acceptance. [Verification and scope](validation.md#protected-claimed-publication-closure-evidence)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `b5ee2fa8b3556f7a2975ad1b62bd31eeeeb158dc4f0d4d69071abb452f4f7bc9` |
| `docs/v4/progress.md` | `817a3d7cc472197cb6985b874e1208e56e339d90570de655e04bc9d39584c8e3` |
| `docs/v4/validation.md` | `5ce6f9a1cc446fff33807858b7c07c9fa33a2385898217641b11ca2f2c02a282` |
| `docs/v4/test_checks.py` | `ba4d1c3a3a5a254c2ef4db77d1e7d7b8e21183213ed1fb1e89c9431546684580` |
| `README.md` | `279d9d9b9205733bf3036703a2237055d5e97e5a2b04ddf92a0f1c7422cfe4ef` |
| `docs/v4/evidence-lock.json` | `eef6213deb42468d782c1cd492a50f3537803665a1a26d1ff90857cedd8e676e` |
| `docs/v4/p1-qualification-matrix.json` | `35ead4909c355247711ba6439b1327527200b5471b48647e29c766fa4c6d1b13` |

## P1 fixture closure readback evidence hashes — 2026-11-29

The original fixture run checks a retained closure during its durable wait. [Verification scope](validation.md#protected-claimed-publication-closure-evidence)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/validation.md` | `2696b3a5ad8f5f162659a2d84ef77012b23e8e5266e8a57b0c77ad0b0cd1d6d3` |
| `docs/v4/evidence-lock.json` | `6a0f2a267becbf803b7ad7dfc12e8a826e2065dbf8d79c1e7f1aab070b4ec23e` |
| `docs/v4/p1-qualification-matrix.json` | `3c1ec0e385851c7cb2902595fecce3a2d8f19d7fbdac473957bde439f503baf4` |

## P1 closure audit and exact fixture restart — 2026-11-29

[Ordered closure plan](../superpowers/plans/2026-11-29-p1-recovery-and-qualification-closure.md) · [Verification](validation.md#exact-0061-fixture-restart-at-092b3f7)

| Path | SHA-256 |
| --- | --- |
| `docs/v4/validation.md` | `6db87f947001f145bd32ba4f85fb31a165ae8f35d356cb7727a94f6ce17b48cc` |
| `docs/v4/evidence-lock.json` | `46e32a06387c3b97b9f3e5cacae5d57e8ce6bd15504cbad677b65cc360582ea0` |
| `docs/v4/p1-qualification-matrix.json` | `43b1eb49ec3d19c9ff429a2d334fb7aafe61af94c69087afbd8cf8df94b47e37` |
| `docs/v4/progress.md` | `63d500240e3b047ed292e2f6df72743fe87bc5d9a3d534926e635a24211011eb` |

## P1 claimed successor staging evidence hashes — 2026-11-29

[Validation and scope](validation.md#guarded-claimed-publication-successor-stage)

| Path | SHA-256 |
| --- | --- |
| `README.md` | `db270051476f021d95ce2b6ce0596bef543d135cc3f463c9c4377f5237d1adc7` |
| `docs/v4/validation.md` | `242e16ed185f26cedf03b0640b867ab1ace097d71f9345a0907f182064b1ce92` |
| `docs/v4/progress.md` | `8560d0bd77a82ee30773fa5ae16d577935089fb9c9f9f12893d94154ad450d4b` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `1a94862ddf2bf2eac02096eddfa3dba837a4a2b1c9b03d111cda4d62be10b5ab` |
| `docs/v4/evidence-lock.json` | `ea45f382f1a492e93cd6f87a816e5c47406f80a2e4f8dd8515278cc809e69c85` |
| `docs/v4/p1-qualification-matrix.json` | `ae1a564e2f7f553c99619857f8b2be436c041b48e392ae5512e458db025ed484` |

## P1 claimed successor issuance evidence hashes — 2026-11-29

[Validation and scope](validation.md#guarded-claimed-publication-successor-issue)

| Path | SHA-256 |
| --- | --- |
| `README.md` | `a2fe9e3eeeeca3b3bbec84816099d3f230ff7cfcc5e408f85b45be1ddce3860d` |
| `docs/v4/validation.md` | `dd295988f2f05c0793e249d00dd513c288f75ed28ecb2dbfdf8b89382be3dcea` |
| `docs/v4/progress.md` | `f2a409069422356d404e91c86dd05d6d84734ff559a1694fa3a069de8c25af0f` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `a49269b1ea8427e3ca2b27e829385f0b80a5a8f7d634cc8a7dff482d59bc0138` |
| `docs/v4/evidence-lock.json` | `79375a2a3f9e78182b23cb19fe9c6ce152ac6fd55acc03d57297e000019acc7b` |
| `docs/v4/p1-qualification-matrix.json` | `aa43a27135d725d2e07064ea8e9951aec2c87c82664d66108b0aba38b3ff783c` |

## P1 dedicated fixture successor claim evidence hashes

[Validation](validation.md#guarded-claimed-publication-successor-claim)

| Path | SHA-256 |
| --- | --- |
| `README.md` | `39fb82373fe983b1933cff2f36da564bfaab27af1a0f1251b94d4451144a664e` |
| `docs/v4/validation.md` | `3632d8283d22bddee2e1141f32c793ef2f46fa829bfa628a099a72e1a07ccc25` |
| `docs/v4/progress.md` | `df66520cb23fa65ec416aea3f6f6396a12c8cef074623fd91dea4bd51d880516` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `726da687c6e8990540e309846e378e59fe7b36a60d33ff72dfeea3917fe60047` |
| `docs/v4/evidence-lock.json` | `099121e13f508438e894c287698f00acf00aac9dd1a6dc305d32d5db29586989` |
| `docs/v4/p1-qualification-matrix.json` | `9c0624ece8b04c4c00f7759ed660e69aa5b383b8b38b4f762d27ca148bc63425` |

## P1 guarded fixture successor send and settlement evidence hashes

[Validation](validation.md#guarded-claimed-publication-successor-send-and-settlement)

| Path | SHA-256 |
| --- | --- |
| `README.md` | `908310004385b684e82b7d53e5d8cdec51799e45a3c31ce7a573e56335d62b85` |
| `docs/v4/validation.md` | `e92bb54da5ac90fe7f38b84ac7be9415beb5d15dbc7495784b0c9ec2adcc1982` |
| `docs/v4/progress.md` | `99fbcdabd55f98ca22406ee5b7e4aa33db4311da616ceae8008d4193346d3b81` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `6dc477df24ddaa1ffedaeca64d844df81f020a8cad11328f3b839220e382cfe5` |
| `docs/v4/evidence-lock.json` | `b85ad03cf6fa3e03b470514dd5f118ba157d9bc2076431976f9a9197ac2b6e44` |
| `docs/v4/p1-qualification-matrix.json` | `650de2a30dc979d2ed961dfffd1b8a3afc4ade86d00430715b4ad72b919e459f` |

## P1 effects-disabled routed deployment wiring evidence hashes

[Validation](validation.md#effects-disabled-routed-deployment-wiring)

| Path | SHA-256 |
| --- | --- |
| `README.md` | `908310004385b684e82b7d53e5d8cdec51799e45a3c31ce7a573e56335d62b85` |
| `docs/v4/validation.md` | `b24d3588a28bf26c68d264337f3df99a774c700c3fe3810b5ba4a33ea976b814` |
| `docs/v4/progress.md` | `b49f5bf7165671b48d484589da5304bbce03649dad4e76dc8f79f8c6fb3546f7` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `f84fb977d6f4175aafb8aa58e63793908414753cf8d7b1229b504edb25a0e7ff` |
| `docs/v4/evidence-lock.json` | `2fb557a52a8213f64d270c0f985445783f37db0cc49c27372d222b8d4e2f5564` |
| `docs/v4/p1-qualification-matrix.json` | `b46c621e8eb2e00abd17d8175d3d2c3e34d859a92a065de8ab294f02c4b15e39` |

## P1 named-target qualification preparation evidence hashes

[Validation](validation.md#proposed-named-p1-qualification-target)

| Path | SHA-256 |
| --- | --- |
| `README.md` | `908310004385b684e82b7d53e5d8cdec51799e45a3c31ce7a573e56335d62b85` |
| `docs/v4/validation.md` | `fdae8beef4b335cd99c80f3fbb8fb1c835e49f24ca3c3c682ab687a1401867b3` |
| `docs/v4/progress.md` | `eed7426fc3275c993bbfc6a3c13202f8ac5a422395e826f27408a6ca3e4f7ebc` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `f84fb977d6f4175aafb8aa58e63793908414753cf8d7b1229b504edb25a0e7ff` |
| `docs/v4/evidence-lock.json` | `f05f1626a95ee50398d62ea8c297d72544cecb399df4372f19876a9fcaafdb36` |
| `docs/v4/p1-qualification-matrix.json` | `e9ffa9655a2b122aca3102f06adc6a5baafa4bc9557561f7d7367241ed96b23a` |

## Self-hosted deployment handoff hashes

[Current validation](validation.md#self-hosted-deployment-and-p1-qualification)

| Path | SHA-256 |
| --- | --- |
| `README.md` | `3f4d1265e3b3fd5cf616dbdf5ff9a80717fa21750ff9e0062c899f98d32947b2` |
| `docs/v4/validation.md` | `de2455ea5295e889acb9048ce4af1e9a0b83b32d3279c5da1b2e9f09ebf9930c` |
| `docs/v4/progress.md` | `36fbd06485368106a409b4844f6207a531ca2f26754c968126f90f2bd02f4f58` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `dbf9aade0a535e5579fea7953c1760992d2e6f3562609f6377cfdce711857ebe` |
| `docs/v4/evidence-lock.json` | `b2982430b4f2560bde6693a015d4e7dda8d5f865f0de2347501dc5d2544087ff` |
| `docs/v4/p1-qualification-matrix.json` | `bcdea4b5577a62a79db4f9138bcf80fc6d1b223c33caacd82196a85c6beac2b0` |
| `docs/v4/test_checks.py` | `2b602a1c0447fda68367c4facbc677bc23bc30295014463df253f572fa358ab5` |
| `docs/README.md` | `262b63df4822fd2d2bb5150e544211b68f900a1e1274768355cf2b1e2adb4c7a` |

## Portable self-hosting handoff hashes

[Current validation](validation.md#self-hosted-deployment-and-p1-qualification)

| Path | SHA-256 |
| --- | --- |
| `README.md` | `e93b4aabf030484882703bc32ef313c5f35b49e2fb24eb870e86a2e987d10ad7` |
| `docs/v4/validation.md` | `5f81433215457c66b33fdf9f52268621d57a3a656be3e9de482a3c6b23ef7f37` |
| `docs/v4/progress.md` | `ff2e0d161599f200aa9f9cefbd04071ea7dfc6c8cb6ad93c77c5d1db52a09654` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `bbdde93ec0448205fc032269d0b9505cb721c1cf06659ef8498309ac152ccd98` |
| `docs/v4/evidence-lock.json` | `4030c0f75850e12a38b6c7359e2962161e197065214fb12e205f5202a4d5b890` |
| `docs/v4/p1-qualification-matrix.json` | `9f0b8f22fceb377a8d34c15d770406519d893d06463616e526f89dff33b239c1` |
| `docs/v4/test_checks.py` | `2b602a1c0447fda68367c4facbc677bc23bc30295014463df253f572fa358ab5` |
| `docs/README.md` | `ffc3642529a438a2fe6ff27c28dd844f573116eb79f064490ce24af2c6f2dbdb` |

## Local creative project handoff hashes

[Current validation](validation.md#self-hosted-deployment-and-p1-qualification)

| Path | SHA-256 |
| --- | --- |
| `README.md` | `cadef52492562edf90086b769a7012f8c86f9aa9275cac3972278b20935dcd27` |
| `docs/v4/validation.md` | `f1030057360fb332248cd283fd5de90e25462a86f55949dbe89936c527e1958f` |
| `docs/v4/progress.md` | `e03354ffe64d67321183f900d5b12f9200d269e4b189c690310998a23287f78b` |
| `docs/v4/IMPLEMENTATION-BLUEPRINT.md` | `a18ddaf7ace5547e5c555a2c92154415d1f2790f4ce950ec1ecebfec3c92bfee` |
| `docs/v4/evidence-lock.json` | `dd96a54f1fff55d11520ea2a3e122cc7aa912d6cc856a7558fae5189682792a4` |
| `docs/v4/p1-qualification-matrix.json` | `82ad8187acda10e359c784aba33820a8d3a5ace561e200cc7c1e8952397020c5` |
| `docs/v4/test_checks.py` | `053ab2f1dac36b7e61f483a8e87829cac5a53d0ac59d8723c3f310563117f72a` |
| `docs/README.md` | `3e0c04d12bdab8626c84469b0b13baf2f0824c1a0fe247af7a6b4e7bd400b933` |
| `docs/superpowers/specs/2026-10-13-v4-multiplatform-autonomy-program-sequence.md` | `7229f3877fbe89703ed68ec693f33fd9adca1d80ad57ed64f077bad2aa5a1910` |
