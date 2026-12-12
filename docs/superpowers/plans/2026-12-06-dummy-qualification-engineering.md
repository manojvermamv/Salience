# Remaining engineering qualification with dummy data

Use the dummy niche Desk Plant Care, generated workspace and account IDs, mock providers, a loopback collector and separate disposable restore destination. Keep effects disabled and the publication budget at zero throughout. Record the exact source, artifact, inputs, red and green results, and cleanup for each slice.

## 1. Drain transport and canonical rollback

Use the split-permission local file exchange that passed the launcher rehearsal. Retain Docker access and the read-only Temporal persistence credential on the host. The request supplies only a shutdown boundary and route identifiers. The host derives authoritative scope from the enrolled worker binding and inspects the same boot before and after readback. Use a fresh directory per boot and a single-use request and response. Direct network observation would add a listener and authentication for the same single-host use case.

- [x] Prove the transport refuses stale, mismatched and duplicate exchanges before accepting the exact shutdown response.
- [x] Package the reusable client and host exchange. Use the current observer and deployment adapter interfaces.
- [ ] Rehearse the exact launcher, one enrolled paused dummy schedule, pre-exit and post-exit evidence, revoked-resume denial, canonical rollback and replay with native Temporal mTLS and PostgreSQL-owned grants.
- [ ] Verify the next later slot, exact mutation receipts, no extra execution, and cleanup.

## 2. Recovery case opening

Prefer a database-owned grant consumed in the same transaction as the case writer. Use the existing canonical opening functions. For a topology with a separate route authority, establish a real ordering protocol before allowing a cross-database handoff. A route preflight read alone leaves the grant and canonical write unordered.

- [ ] Start with a failing test using an exact dummy case command and a scoped operator credential. Cover caller-supplied authority, revocation before opening, opening before revocation, wrong operation and replay.
- [ ] Implement the scoped boundary and restrict the underlying writer and grant rows to their owners.
- [ ] Exercise claimed-unknown and expired-unclaimed cases through the installed controller. Verify case, work, audit and alert intent commit together. Retain the canonical receipt across a lost response and retry.

## 3. Collector, alerts and coordinated restore

Use separate synthetic collector and recipient processes so delivery and acknowledgment have independent readbacks. Quiesce writers and take a coordinated backup of application PostgreSQL, Temporal persistence and visibility, dummy object data and role/configuration state. Restore into a second isolated stack. The localhost rehearsal measures outcomes. Formal destinations and recovery objectives require their own approval.

- [ ] Reproduce missing acknowledgment, lost delivery response and restart before connecting the sinks. Verify stable delivery identity, acknowledgment by the enrolled recipient, escalation and hold preservation.
- [ ] Capture a pending dummy workflow, linked object digest and denied access from a separate test identity. Restore into the clean destination and verify namespaces, run and history, roles, object bytes and the access denial before resuming the original run.
- [ ] Record observed recovery time and data loss window, raw artifacts and cleanup. Keep signed target acceptance and independent review open until their separate evidence exists.

[Program plan](2026-12-06-salience-program-qualification.md) · [Drain and rollback plan](2026-12-06-qualified-drain-and-rollback.md)

## Desk Plant Care execution record

The coordinated native-mTLS rollback passed with the synthetic SDK worker. Revocation and exact replay preserved the schedule. The exact launcher and paused schedule passed a separate run. Combining the exact launcher and canonical rollback remains open.

The deployment-owned recovery SQL boundary passed for claimed-unknown and expired-unclaimed cases. Four focused tests covered opening, revocation, exact replay and prior canonical behavior. The scoped operator invokes only the SQL opening boundary. The case fixture supplies stage, route and alert decisions. Independent decision provisioning and a concurrent ordering rehearsal remain open.

The loopback collector, recipient and acknowledgment rehearsal passed, as did four alert regressions. Coordinated fixture restore preserved the original Temporal history, namespace, dummy object and database role, and completed the original run in 13 seconds. The managed destination, formal recovery objectives and independent evidence remain pending.
