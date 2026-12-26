# Remaining work

Not built or not proven yet. Each item is something a developer can pick up.

## Not built

- [ ] Checks for the older creative and publishing steps, which work without a video. A person is asked there, except in the offline fixture.
- [ ] Starting a cycle from an existing brief or package. One-off runs and goals always start at research.
- [ ] Paging for `GET /v1/base/goals` and `GET /v1/base/goals/{id}/cycles`.
- [ ] Merge the P0 v4 goal system with the base. The signed-identity P0 app keeps its frozen legacy routers.
- [ ] Hosted creative project jobs start work outside the base; bring them under it or retire them.
- [ ] Multiple teams, and account or budget setup for the base. A goal's budget is made by hand.
- [ ] Keeping a disputed claim: a decision can turn single claims down, not name one to keep, so claims that sources disagree about are left out for people too.
- [ ] Settings in `.env.example` for the two judges and for reading articles.
- [ ] Spend line is shown only after a successful creative step; show it when a spending step fails, is refused or is stopped.
- [ ] Money display uses floats and a hard-coded $; use Decimal and the budget currency before real spending.
- [ ] Production plan from a video intent on offline sources. Offline fixture sources propose no claims for a video intent, so the cycle is held at the brief and never reaches the creative step that returns the plan.
- [ ] Posting: a writer that opens a video as it is asked to. The Mac's own takes no such wish, so nothing is tried about openings with it. A writer's card should say what it can be asked for; now a small table in [choices.py](../src/salience/base/choices.py) does.
- [ ] Posting: tags, and what YouTube asks about videos for children.
- [ ] The older `publish` account: with a video, a yes ends with "Posting is not connected yet; the video is saved." Remove it once nothing uses it.
- [ ] Videos: delete kept clips that nothing needs any more. Each can be 150 MB.
- [ ] A brief reused because its verified claims did not change keeps its first-written prohibited claims and claim review queue; only its required claims are guaranteed current.
- [ ] Idempotency key for one-off runs (a retried `content base run` after a timeout creates a second run).
- [ ] Answers to comments written by Salience itself, from the post's checked facts. An agent or a person writes them now.
- [ ] A thread from a finished video. A channel makes either from the same field.
- [ ] Changing the topic or the places of a goal that is no channel. It needs a new goal.
- [ ] Linux: a voice and an ear, so that videos can be made there too. A connected voice and ear would use a provider's speech, as [the connected writer and eye](dev/models.md) use its model.
- [ ] Answering as the model over MCP. An agent does it with `content model` in a terminal now.
- [ ] LinkedIn, Pinterest and TikTok: renewing their tokens by itself.

## Not proven

- [ ] A connected model of a real provider with a real key ([models](dev/models.md)). Tried with stand-ins, and with an agent that answered in its place.
- [ ] Posting: any post to a real network. The own page is proven on the real stack; for the others tests use stand-ins on this machine.
- [ ] Posting: how much real numbers vary, which decides whether anything can be learned from them. The own page is seen by its owner only, so nothing was learned from real people yet.
- [ ] Videos: a real paid tool with the owner's own account. Only stand-ins have been used.
- [ ] Real creative runs. The fixture API refuses non-dry-run creative work without an explicitly enabled worker policy, so a goal with a spending limit above zero parks.
- [ ] The publish gate and publication stage against the live local stack. They are covered only by tests with stand-in stages and a database test of the approval row.
- [ ] Evidence quality: the stand-in reviewer approves every claim it is shown, and `confirmed` rests on a small model that still takes some plans, fears and hearsay for facts ([what it means](dev/base-contract.md#claims-from-articles-that-were-read)).
- [ ] The stack, the service and what the browser draws on a real Linux. They were tried on a Mac with stand-ins; `.github/workflows/local-stack.yml` tries them there once the branch is on GitHub.
- [ ] Personal-media execution. It stays [blocked](../src/salience/creative/project_generation.py) until an isolated worker and launcher are qualified.
- [ ] The full integration and end-to-end suites on one machine: some tests need Docker or Linux.
- [ ] Formal qualification on a target environment (restricted roles, upgrade, recovery, backup restore).
- [ ] Live media with real providers, and playback checks on the target devices.

## Frozen

The publication qualification code (rollback verifiers, routed worker launcher, lease SQL, acceptance checker, `cycles/` recovery) is frozen: kept working, not extended, and kept out of the base's path. Revisit it once the base, a user interface and one real provider work, and rebuild only the checks real publishing needs. The AWS Terraform module was removed; it is in git history before this commit.

Base-only migrations keep rollback verifier v14. A migration after `0067_base_contract` that touches only `base_*` tables, and whose foreign keys point only at base tables or at `workspaces`, `content_programs`, `budgets` or `approval_requests`, declares `base_only = True` and is listed in `BASE_ONLY_MIGRATIONS` ([base_only_migrations.py](../src/salience/db/base_only_migrations.py)). The frozen head checks read a head reached through such migrations, such as `0068_base_safety`, as `0067_base_contract`, and launch locks keep recording `0067_base_contract`. Any other migration after 0067 needs a new rollback verifier: [test_base_only_migrations.py](../tests/unit/test_base_only_migrations.py) fails until it has one.
