# Base safety fixes and qualification freeze

Branch: `feat/base-contract`. First of two designs from the fresh base audit. The second removes the direct stage routes and adds one-off runs as single-cycle base goals.

## Why

The base must let any goal run fully automated or human-driven without the things people hate in autonomous systems: actions that can't be stopped, surprise spending, being asked the same question twice, and silent stalls. The audit found four places where the base breaks that promise. It also found that every base migration forces a new publication rollback verifier, which ties the base to frozen qualification code.

## Goals

1. Stopping a goal or ending a cycle also stops a running creative job.
2. `max_cycle_spend_micros` is a hard ceiling on what one cycle can spend, enforced by the existing budget ledger.
3. Claims a person rejected stay rejected. Nobody is asked about them again, and automation can never approve them later.
4. A crash between opening an automated approval and getting its answer does not leave an autonomous goal waiting on a person.
5. Claims re-sent to a person carry their real source counts.
6. Future base-only migrations need no new rollback verifier. The frozen verifier v14 stays the last one.
7. Panic control: one owner action stops everything in a workspace at once, and a status read says, in plain words, what is still running or spending.
8. The `salience.base` package passes strict static type checking, enforced by a test.

## Non-goals

- Removing or routing the direct stage routes (second design).
- A real AI reviewer, confidence scores, the general UI list and history routes, pause, notification read state (later designs). The panic status read in goal 7 is the one UI-facing read included here, because panic handling cannot wait for a UI.
- Any change to publication qualification behaviour beyond goal 6.
- Real (non-dry-run) creative effects. They stay refused by the worker policy; the ceiling must be correct anyway.

## Anti-goals

- A stop that reports "stopped" while work is still running or spending.
- A limit that is only checked against estimates, or that retries and variants can exceed.
- Weakening the publication fence: a migration that touches publication tables must still be refused at the v14 head.

## Approaches chosen

The owner picked the first two. From this point on the owner delegated choices to Claude; those are marked *Claude's pick*.

**Spending ceiling: a per-cycle budget** (chosen). The rejected alternative passed the cap into the creative run so it could check its estimate before reserving. That checks estimates, not the ledger, and changes a workflow with recorded histories.

**Freeze: base-only migrations** (chosen). The rejected alternative put base tables on their own Alembic branch. That gives the database two heads and would mean changing every head check in the frozen code.

**Claim rejection: per claim** (*Claude's pick*). Rejected alternatives: (B) rejecting the request marks nothing, which keeps the repeat asking; (C) rejecting the request marks every claim, which permanently kills good claims because of one bad one.

**Panic control: a workspace-wide stop plus a plain status read** (*Claude's pick*). Rejected alternatives: a global kill switch that also blocks new goals until manually cleared (harder to recover from, and a frightened user may not find the switch to clear it); or only a per-goal stop (already exists, too slow when several goals are running).

**Type safety: mypy in strict mode on `salience.base`** (*Claude's pick*). Mypy is the established checker for pydantic and SQLAlchemy code. Strict mode is applied only to the base package, so the rest of the repository is not forced to change now.

## Design

### 1. Stop cancels creative work

- Add `cancel_creative(job_id) -> ControlCreativeRun | None` to the `ControlPlane` protocol (`src/salience/api/dependencies.py`). In-memory: mark the run cancelled if not terminal. Temporal: signal `CreativeProductionWorkflow.request_cancellation`, mirroring `cancel_publication`.
- `_halt_in_flight` (`src/salience/base/orchestrator.py`) cancels the creative job in `cycle.data["creative_job_id"]` (or the key the orchestrator already uses) as well as publication, ignoring already-terminal runs the same way.
- A cycle stays `stopped` or ends only after cancellation is requested. The timeline says "The creative step was asked to stop." It does not claim the run stopped until a later read shows a terminal state.
- A held cycle whose creative run is still running can now be ended; ending cancels it.

The workflow only checks its cancel flag between stages. A running provider call finishes its current stage, and the existing `salience.creative.cancel` activity releases unused reservations. This is acceptable, and the guide must say so.

### 2. Per-cycle budget

- When a cycle reaches the creative stage with `max_cycle_spend_micros > 0`, the base creates one `budgets` row for that cycle: same workspace and program, `scope = "base_cycle"`, `name = "base-cycle:{cycle_id}"` (the unique key makes creation idempotent), and `limit_amount` equal to the ceiling converted from micros. The creative run is started with this budget's id, not the goal's.
- Goal-level budget (*my call*): the goal's `creative_budget_id` row is the goal's total allowance, and cycles draw it down through their cycle budgets. "Remaining" means the goal budget's limit minus, across every `base-cycle:*` budget created for that goal's cycles, the actual spend plus active reservations. The cycle budget's limit is `min(ceiling, remaining)`. If remaining is zero, the cycle is held with "The goal's budget is used up." Cycle-budget creation is serialized per goal (an advisory lock keyed by goal id, or one SQL statement) so two cycles cannot both take the remainder. When a cycle ends in any final state, its budget is closed (`status = 'closed'`), and its unspent limit stops counting against the goal.
- After the cycle finishes, the base records the cycle's actual spend in the timeline ("Spent $0.42 of $1.00."), read from the ledger.
- `spend_rule` (*my call*): no estimate exists before the workflow picks a provider, so the rule does not guess one. It becomes: refuse a non-dry-run create when the cycle budget could not be created or has a zero limit. The ledger stays the real guard. The create-gate subject gains `cycle_budget_id` and its limit, so the person sees the exact ceiling. This changes the subject digest for new approvals only.
- Overage (*my call*): a provider settling above its reservation goes to the existing `overage_pending_approval` path in `cost_repository.py`, which is frozen. While runs stay fixture-only this is a documented limit, not something this design closes.
- Ports (planning ruling): budget operations live in their own `BudgetPort` protocol (in-memory and Postgres), not on `BaseStore`, so money code stays in one module. A base-only table `base_cycle_budgets` links each cycle to its budget row, so "every cycle budget of this goal" is a join, not a name parse.

### 3. Rejected claims stay rejected (per claim)

Superseded in part: the evidence gate now checks only the claims of the cycle's own research run; see docs/dev/base-contract.md.

- `DecisionRequest` on `POST /v1/base/approvals/{id}/decision` gains optional `rejected_claim_ids: list[str]`. It is only allowed on an evidence approval. Every id must appear in that approval's subject; otherwise the request gets 422.
- Evidence gate, person decision:
  - `approve` with no `rejected_claim_ids`: unchanged (all listed claims approved).
  - `approve` with `rejected_claim_ids`: the listed claims are marked rejected, the rest approved. If that leaves no approved claim, the request gets 422 ("Approve at least one claim, or reject the request.").
  - `reject` with `rejected_claim_ids`: the listed claims are marked rejected; the others go back to `unverified` (including any an automated reviewer had verified for this request) and are asked again next cycle. The cycle ends `rejected`.
  - `reject` with no ids: the cycle ends `rejected` and no claim is marked. The timeline says "Nothing was marked; the same claims will be asked again."
- Marking a claim rejected sets `verification_status = 'rejected'` and records who, why and when. *Claude's pick:* a new `base_claim_decisions` table (claim id, approval id, decided_by, reason, decided_at; append-only like `base_cycle_events`) in the base-only migration `0068_base_safety` (which also holds `base_cycle_budgets`). This keeps the frozen intelligence tables untouched and exercises goal 6 for real.
- `pending_claims` already selects only `unverified`, so rejected claims are never asked again.
- The intelligence claim merge (`_persist_claim` in `src/salience/workflows/intelligence.py` and the repository reconcile) treats `rejected` like `contradicted`: it wins and sticks, and a later run can never flip it to `verified`.
- If every claim for the program is rejected, the cycle is held with "Every claim for this program was turned down."
- A rejection by a rule or by the AI never marks claims. Only a person's rejection is final.
- The timeline names the claims kept and turned down, by short text (truncated to 80 characters), not ids.

### 4. Crash-orphaned automated approvals

- `_reusable_approval` (`orchestrator.py`): if the reusable approval is `pending` with `approver_kind = "auto"`, call a new `ApprovalService.review_pending(approval, goal)`. It reruns the rules and then the AI on the stored subject and resolves the same row. It does not open a second row.
- The timeline gains no "Waiting for a person" line for auto approvals. That line appears only for `person` or escalated approvals.

### 5. Real counts on re-check

- Claims re-sent for a person check take their `supporting` and `contradicting` counts from the same query `pending_claims` uses, not hard-coded values.

### 6. Base-only migrations (freeze)

`0068_base_safety` (sections 2 and 3) is the first base-only migration and must pass every check below.


- New module constant `BASE_ONLY_MIGRATIONS` lists migration revision ids after `0067_base_contract` that only touch `base_*` tables. Each such migration file also declares `base_only = True`.
- The head checks that currently require an exact head (`scripts/launch-v4-publication-worker.py` ABI map, `publication_recovery_compatibility.py`, `workflows/worker.py`, and the v14 inventory head check in `p1_recovery_rollback.py`) accept a database head `H` when `H == 0067_base_contract`, or when the Alembic chain from `0067_base_contract` to `H` consists only of revisions in `BASE_ONLY_MIGRATIONS`. They treat `H` as v14.
- *Built this way (ruling during implementation):* the lock's authenticated migration inventory still covers every migration file, base-only ones included. Skipping them would admit unauthenticated files into the checked runtime, and every candidate already needs a new lock because the lock pins the package digest. `_migration_graph` is unchanged; graph and database heads are mapped through `frozen_head_for` at the v2 checks. The lock keeps recording `0067_base_contract` as its head. The checked-in development locks did not need rebuilding.
- A unit test walks `migrations/versions`. Every revision after 0067 must be in `BASE_ONLY_MIGRATIONS` (with `base_only = True`), be written only as `op.execute("<plain SQL string>")` calls (checked with `ast`: no f-strings, concatenation, loops or other imports), and touch only tables named `base_*`, or the test fails with the message "a non-base migration after 0067 needs a new rollback verifier". This keeps the fence honest.
- Source-path pinning: the lock's required source paths stay as they are for v14. Base-only migration files are not added to the pinned set.
- `docs/remaining-work.md` "Frozen" section and `docs/dev/routed-publication.md` say that base-only migrations keep v14.

### 7. Panic control

Real-world panic is "something is running or spending and I don't know what or how to stop it". The fix is one obvious action and one plain answer.

- `POST /v1/base/stop-all` (owner only), body `{"workspace_id": ..., "reason": ...}`. In one pass it:
  1. stops every active goal in the workspace (same path as stopping a goal, so new cycles are refused),
  2. ends every non-final cycle (`running`, `waiting` or `held` become `stopped`), cancelling creative and publication work and cancelling pending approvals,
  3. closes each stopped cycle's budget (section 2),
  4. sends one notification ("Everything in this workspace was stopped by owner: <reason>.").
- It is idempotent: a second call reports zero changes. One failure does not abort the rest: each goal is handled on its own, and failures are listed in the response.
- Response and `GET /v1/base/status?workspace_id=...` (owner or reviewer) use the same shape:
  - counts by cycle state,
  - a list of cycles still doing work, each with goal name, stage, state, and a sentence such as "Making the video; asked to stop 2 minutes ago."
  - spend so far today and this cycle, from the ledger,
  - pending approvals waiting on a person,
  - an `all_quiet` boolean: no work in flight and nothing spending.
- A stopped goal can be restarted only by an explicit owner action: a new `POST /v1/base/goals/{id}/start` reactivates it. Nothing restarts on its own after a panic stop.
- The runner does not start new steps for a stopped goal, even when a step was already queued when the stop arrived (it re-reads the goal under the cycle lock before acting).

### 8. Strict typing

- Add `mypy` (pinned to an exact version, like the other dev dependencies) to the `dev` extra, with `[tool.mypy]` config: `strict = true` for `salience.base.*` and `salience.api.routes.base`, and `ignore_missing_imports` only where a dependency has no types.
- A unit test runs mypy on those modules and fails on any error, so the check is part of the normal suite.
- Untyped `dict` payloads in the base (cycle `data`, approval `subject`) get `TypedDict` or pydantic models where they cross a module boundary (the store, the approval service, routes). Internal-only dicts may stay `dict[str, object]`.

## Constraints

- Python 3.13, existing patterns: `ControlPlane` protocol plus in-memory and Temporal implementations, `BaseStore` protocol plus in-memory and Postgres implementations, revision-checked saves, idempotency keys `base:{cycle_id}:{stage}:{attempt}`.
- Fixture mode only; effects stay disabled.
- No new rollback verifier version.
- Tests: unit tests with fakes for each goal; Postgres integration tests for the cycle budget (ceiling and idempotent creation), claim rejection persistence and the merge rule; the migration-walk test. The existing base suites, and the publication recovery floor and deployment boundary tests, must still pass.
- Live drive on the local stack: stop during creative (run ends `cancelled`); reject one claim and start a second cycle (only that claim stays gone); an autonomous goal after a rejection (rejected claims never approved); stop-all with two running goals (both stopped, `status` reports `all_quiet`).
- Modular: each fix lives behind the existing protocols (`ControlPlane`, `BaseStore`, `ApprovalService`); no route or orchestrator code talks to SQL directly.

## Left to the builder

- How the ledger's remaining amount is read, and the per-goal serialization for cycle budget creation.
- Exact timeline wording beyond the sentences given here, keeping the existing plain-language style.
