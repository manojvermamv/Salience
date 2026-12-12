# Remaining engineering qualification with dummy data

Use the dummy niche Desk Plant Care, generated workspace and account IDs, mock providers, a loopback collector and separate disposable restore destination. Keep effects disabled and the publication budget at zero throughout. Record the exact source, artifact, inputs, red and green results, and cleanup for each slice.

## 1. Drain transport and canonical rollback

Use the split-permission local file exchange that passed the launcher rehearsal. Retain Docker access and the read-only Temporal persistence credential on the host. The request supplies only a shutdown boundary and route identifiers. The host derives authoritative scope from the enrolled worker binding and inspects the same boot before and after readback. Use a fresh directory per boot and a single-use request and response. Direct network observation would add a listener and authentication for the same single-host use case.

- [x] Prove the transport refuses stale, mismatched and duplicate exchanges before accepting the exact shutdown response.
- [x] Package the reusable client and host exchange. Use the current observer and deployment adapter interfaces.
- [x] Rehearse the exact launcher, one enrolled paused dummy schedule, pre-exit and post-exit evidence, revoked-resume denial, canonical rollback and replay with native Temporal mTLS and PostgreSQL-owned grants.
- [x] Verify the next later slot, two mutation receipts, zero workflow executions during drain, and cleanup.

## 2. Recovery case opening

Prefer a database-owned grant consumed in the same transaction as the case writer. Use the existing canonical opening functions. For a topology with a separate route authority, establish a real ordering protocol before allowing a cross-database handoff. A route preflight read alone leaves the grant and canonical write unordered.

- [x] Exercise the exact dummy command with a scoped operator credential. Verify wrong-operation denial, direct-writer denial, both revocation orderings, and exact replay.
- [x] Implement the scoped boundary and restrict the underlying writer and grant rows to their owners.
- [x] Exercise claimed-unknown and expired-unclaimed cases through the controller. Verify atomic case opening and retention of the single opened event and alert intent when the operator replays the committed command after revocation.

## 3. Collector, alerts and coordinated restore

Use separate synthetic collector and recipient processes so delivery and acknowledgment have independent readbacks. Quiesce writers and take a coordinated backup of application PostgreSQL, Temporal persistence and visibility, dummy object data and role/configuration state. Restore into a second isolated stack. The localhost rehearsal measures outcomes. Formal destinations and recovery objectives require their own approval.

- [x] Rehearse loopback delivery and escalation. Verify the owner hold, delivery to the enrolled on-call recipient, durable acknowledgment replay, and refusal of unauthorized or mismatched acknowledgments.
- [x] Capture a pending dummy workflow, linked object digest and denied access from a separate test identity. Restore into a clean disposable destination and verify the namespace, run, pre-restore history, role, object and access denial before completing the original run.
- [x] Record local recovery time, observed data retention, raw artifacts and cleanup.
- [ ] Obtain the approved managed destination, formal recovery objectives, signed target acceptance and independent review.

[Program plan](2026-12-06-salience-program-qualification.md) · [Drain and rollback plan](2026-12-06-qualified-drain-and-rollback.md)

## Desk Plant Care execution record

The December 12 combined run on `c1b31bf6eb838712d76d6aa37b1b6af32419f2e6` used the exact registration-only launcher and enrolled paused schedule. The worker polled both queues and exited zero. Revocation blocked resume, a restored grant allowed rollback to the first minute slot after the watermark, and exact replay preserved both states with two mutation receipts. The disposable run and cleanup exited zero. Evidence is retained under `artifacts/v4/desk-plant-care-2026-12-12/`.

Four local recovery tests covered both claimed-unknown and expired-unclaimed cases. PostgreSQL lock waits established both orderings. Revocation that committed first denied opening. Revocation that followed the opener's grant lock waited for the case commit. Exact replay retained the original receipt, one opened event and one alert intent. A separate database owner installed the grants and the restricted operator used the scoped SQL boundary. The fixtures supplied stage, route and alert decisions. Provisioning those decisions independently on the named target remains open.

The local alert rehearsal exported 17 spans, retained the owner hold, delivered escalation to the loopback on-call recipient, and preserved the exact acknowledgment across replay. Coordinated restore preserved the pre-restore Temporal history, namespace, dummy object, database role and access denial in a separate disposable stack. The original run completed in 14 seconds, with no observed loss of captured fixture state. The recovery, alert and restore evidence is retained under `artifacts/v4/p1-rg0-rg1-readiness-cd21ba3/program-execution-2026-12-06/desk-plant-proof/`. The target manifest remains `DRAFT_UNAPPROVED`.
