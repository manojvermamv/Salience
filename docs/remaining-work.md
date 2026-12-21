# Remaining work

Not built or not proven yet. Each item is something a developer can pick up.

## Not built

- [ ] A user interface. Everything goes through the API and CLI.
- [ ] A real AI reviewer. The fixture stand-in always approves (`ai:fixture-approver`); connect a real one before offering `autonomous` outside a fixture.
- [ ] Base schedules (recurring cycles). The base has none; recurring runs need a design on top of goals and cycles.
- [ ] Starting a cycle from an existing brief or package. One-off runs and goals always start at research.
- [ ] Paging for `GET /v1/base/goals` and `GET /v1/base/goals/{id}/cycles`.
- [ ] Merge the P0 v4 goal system with the base. The signed-identity P0 app keeps its frozen legacy routers.
- [ ] Hosted creative project jobs start work outside the base; bring them under it or retire them.
- [ ] Multiple teams, a real model provider, real platform publishing, and account or budget setup for the base.
- [ ] Stop does not cancel research or brief runs; needed before research spends money.
- [ ] Spend line is shown only after a successful creative step; show it when a spending step fails, is refused or is stopped.
- [ ] Money display uses floats and a hard-coded $; use Decimal and the budget currency before real spending.
- [ ] Production plan from a video intent on offline sources. Offline fixture sources propose no claims for a video intent, so the cycle is held at the brief and never reaches the creative step that returns the plan.
- [ ] Production plan from a video intent on RSS sources through the base. The brief stage researches again, and an excerpt claim's fingerprint includes the new evidence ids, so the brief proposes fresh unverified claims instead of the ones the evidence gate checked; the cycle is held at the brief. Shown by the strict xfail in [test_base_video_intent.py](../tests/e2e/test_base_video_intent.py).
- [ ] Idempotency key for one-off runs (a retried `content base run` after a timeout creates a second run).

## Not proven

- [ ] Real creative runs. The fixture API refuses non-dry-run creative work without an explicitly enabled worker policy, so a goal with a spending limit above zero parks.
- [ ] The publish gate and publication stage against the live local stack. They are covered only by tests with stand-in stages and a database test of the approval row.
- [ ] Evidence quality: research sources are offline and untrusted, and the stand-in reviewer approves their claims.
- [ ] Personal-media execution. It stays [blocked](../src/salience/creative/project_generation.py) until an isolated worker and launcher are qualified.
- [ ] The full integration and end-to-end suites on one machine: some tests need Docker or Linux.
- [ ] Formal qualification on a target environment (restricted roles, upgrade, recovery, backup restore).
- [ ] Live media with real providers, and playback checks on the target devices.

## Frozen

The publication qualification code (rollback verifiers, routed worker launcher, lease SQL, acceptance checker, `cycles/` recovery) is frozen: kept working, not extended, and kept out of the base's path. Revisit it once the base, a user interface and one real provider work, and rebuild only the checks real publishing needs. The AWS Terraform module was removed; it is in git history before this commit.

Base-only migrations keep rollback verifier v14. A migration after `0067_base_contract` that touches only `base_*` tables, and whose foreign keys point only at base tables or at `workspaces`, `content_programs`, `budgets` or `approval_requests`, declares `base_only = True` and is listed in `BASE_ONLY_MIGRATIONS` ([base_only_migrations.py](../src/salience/db/base_only_migrations.py)). The frozen head checks read a head reached through such migrations, such as `0068_base_safety`, as `0067_base_contract`, and launch locks keep recording `0067_base_contract`. Any other migration after 0067 needs a new rollback verifier: [test_base_only_migrations.py](../tests/unit/test_base_only_migrations.py) fails until it has one.
