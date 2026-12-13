# Reference management implementation plan

Work locally in six ordered steps. Keep live configuration distinct from signed or historical evidence. Never resolve a moving branch again during a frozen run.

1. **Sources.** Resolve the checkout or supplied revision once in `docs/v4/verify_repository.py`. Use validated GitHub repository and target branch references. Record the resolved identities. Test forks, invalid input and commit binding offline.
2. **Configuration.** Share CLI connection defaults and queue selection across settings, Compose and the restart rehearsal. Keep local service and exposed fixture ports distinct. Verify overrides and defaults. Preserve fixed launcher trust paths.
3. **Build and CI.** Carry the real wheel identity through Docker while retaining the stable launch artifact. Run one non-live suite command in CI and local verification, with FFmpeg and FFprobe preflight. Test changed versions, missing tools and collection.
4. **Evidence.** Add a deterministic local check and explicit refresh for current inventories, hashes and counts. Preserve historical tables, independent approvals and qualification results. Test drift and idempotence.
5. **Documentation.** Link readers to the source for mutable status, settings and checks. Keep one authoritative statement of the frozen review. Check navigation and preserve archival evidence.
6. **Regression.** Run drift and boundary checks in CI. Exercise focused tests, docs, reference checks, links, diagrams and whitespace locally. Keep remote CI and deployment qualification separate.
