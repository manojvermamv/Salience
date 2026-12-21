# Remaining work

Not built or not proven yet. Each item is something a developer can pick up.

## Not built

- [ ] A user interface. Everything goes through the API and CLI.
- [ ] A real AI reviewer. The fixture stand-in always approves (`ai:fixture-approver`); connect a real one before offering `autonomous` outside a fixture.
- [ ] Schedules for starting cycles.
- [ ] Multiple teams, a real model provider, real platform publishing, and account or budget setup for the base.

## Not proven

- [ ] Real creative runs. The fixture API refuses non-dry-run creative work without an explicitly enabled worker policy, so a goal with a spending limit above zero parks.
- [ ] The publish gate and publication stage against the live local stack. They are covered only by tests with stand-in stages and a database test of the approval row.
- [ ] Evidence quality: research sources are offline and untrusted, and the stand-in reviewer approves their claims.
- [ ] Personal-media execution. It stays [blocked](../src/salience/creative/project_generation.py) until an isolated worker and launcher are qualified.
- [ ] The full integration and end-to-end suites on one machine: some tests need Docker or Linux.
- [ ] Formal qualification on a target environment (restricted roles, upgrade, recovery, backup restore).
- [ ] Live media with real providers, and playback checks on the target devices.
