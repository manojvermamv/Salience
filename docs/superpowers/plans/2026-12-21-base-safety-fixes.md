# Base Safety Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the base contract safe to run unattended or by hand: stop really stops, spending has a hard per-cycle ceiling, rejected claims stay rejected, crashes don't strand automated goals, a panic stop exists, and the base package is strictly typed — while freezing the publication qualification code.

**Architecture:** Every fix sits behind an existing or new protocol (`ControlPlane`, `BaseStore`, `EvidencePort`, new `BudgetPort`) with in-memory and Postgres implementations; the orchestrator and routes never touch SQL. New base tables arrive in one base-only migration `0068_base_safety`, which the frozen publication code accepts as rollback verifier v14.

**Tech Stack:** Python 3.13, FastAPI, pydantic 2.12.5, psycopg 3, Temporal (temporalio 1.32.0), Alembic, pytest + pytest-asyncio, mypy 2.5.0.

**Spec:** `docs/superpowers/specs/2026-12-21-base-safety-fixes-design.md`

## Global Constraints

- After Task 1, `mypy --strict` on `salience.base` and `salience.api.routes.base` reports zero errors; `tests/unit/test_base_typing.py` enforces it and every later task keeps it green.
- No SQL outside `src/salience/base/postgres*.py`. Routes call the runtime; the orchestrator calls protocols.
- Every timeline summary is a plain sentence ending in "." and contains no UUID (existing `assert_clean_summaries` helper).
- Fixture mode only; `SALIENCE_EFFECTS_ENABLED` stays false. No new rollback verifier version: `salience.p1-recovery-rollback-verifier.v14` stays the last.
- Every migration after `0067_base_contract` must be base-only (touches only `base_*` tables).
- Idempotency keys stay `base:{cycle_id}:{stage}:{attempt}`.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Test commands need the local stack (`scripts/dev-local-stack.sh up`) and:
  `export TEST_DATABASE_URL=postgresql://salience:salience@127.0.0.1:55432/salience_test TEST_TEMPORAL_TARGET=127.0.0.1:7233 SALIENCE_DEPLOYMENT_MODE=fixture`
  Run tests with `.venv/bin/python -m pytest -q -p no:cacheprovider <paths>`. After adding a migration, migrate the test DB: `DATABASE_URL=$TEST_DATABASE_URL .venv/bin/alembic upgrade head`.
- The venv has no pip; install with `uv pip install --python .venv/bin/python <pkg>==<ver>`.
- Base regression set that must stay green after every task: `tests/unit/test_base_*.py tests/integration/test_base_*.py`.

## Review Focus

1. Stop-all while a cycle is mid-step in the runner: the queued step must not start new work for the stopped goal (Task 8 test `test_stop_all_during_runner_step_starts_nothing`).
2. A person rejecting claims, then the intelligence pipeline re-computing the same claim as verified: it must stay rejected (Task 3 test `test_rejected_claim_survives_recomputed_verification`).
3. Two cycles of one goal reaching the create gate together with a remainder for only one: the second is held, never both funded (Task 7 test `test_concurrent_cycle_budgets_never_exceed_goal_budget`).
4. A decision listing a claim id that is not in the request, or rejecting every claim with `approve`: a 422 with a plain message, nothing recorded (Task 5 tests `test_unknown_rejected_claim_id_is_refused`, `test_approve_with_every_claim_rejected_is_refused`).
5. Ending a held cycle whose creative run is still running: cancellation is requested and the run ends `cancelled` (Task 2 test `test_end_held_cycle_cancels_running_creative`).

---

### Task 1: Strict typing for the base

**Files:**
- Modify: `pyproject.toml` (dev extra, `[tool.mypy]`)
- Modify: all of `src/salience/base/*.py`, `src/salience/api/routes/base.py`
- Create: `src/salience/base/payloads.py`
- Create: `tests/unit/test_base_typing.py`

**Interfaces:**
- Produces: `salience.base.payloads` TypedDicts used across later tasks:
  - `ClaimView(TypedDict)`: `claim_id: str`, `text: str`, `supporting: int`, `contradicting: int`, `previously_reviewed_by: NotRequired[str | None]`
  - `VerifiedClaim(TypedDict)`: `claim_id: str`, `text: str`, `reviewed_by: str | None`
  - `CycleData = dict[str, Any]`, `Subject = dict[str, Any]`, `Detail = dict[str, Any]` (type aliases)
- `EvidencePort.pending_claims -> list[ClaimView]`, `verified_claims -> list[VerifiedClaim]`.

- [ ] **Step 1: Install and configure.** `uv pip install --python .venv/bin/python mypy==2.5.0`. Add `"mypy==2.5.0"` to the `dev` extra. Add to `pyproject.toml`:

```toml
[tool.mypy]
python_version = "3.13"
plugins = ["pydantic.mypy"]
mypy_path = "src"
follow_imports = "silent"

[[tool.mypy.overrides]]
module = ["salience.base.*", "salience.api.routes.base"]
strict = true
```

- [ ] **Step 2: Write the failing test** `tests/unit/test_base_typing.py::test_base_package_is_strictly_typed`: runs `[sys.executable, "-m", "mypy", "src/salience/base", "src/salience/api/routes/base.py"]` from the repo root, asserts `returncode == 0`, and prints stdout on failure.

- [ ] **Step 3: Run it; expect FAIL** with about 119 errors (mostly `type-arg`, `untyped-decorator`).

- [ ] **Step 4: Fix every error without `# type: ignore`** (one allowed only for a third-party stub gap, with the reason inline). Type the routes' `_errors` decorator with `ParamSpec`/`TypeVar`. Use the payload types at module boundaries (store, evidence port, approval service, routes); internal dicts may be `dict[str, Any]`. No behaviour change.

- [ ] **Step 5: Verify.** The typing test passes; the base regression set passes.

- [ ] **Step 6: Commit** `Type the base package strictly and enforce it with mypy`.

---

### Task 2: Stop cancels creative work

**Files:**
- Modify: `src/salience/api/dependencies.py` (protocol, `InMemoryControlPlane`, `TemporalControlPlane`)
- Modify: `src/salience/base/orchestrator.py`
- Modify: `tests/support/base_fakes.py`
- Test: `tests/unit/test_base_orchestrator.py`, `tests/unit/test_control_plane_cancel_creative.py` (create)

**Interfaces:**
- Produces: `ControlPlane.cancel_creative(self, job_id: str) -> ControlCreativeRun | None`. In memory: set state `cancelled` if not terminal, return the run (None if unknown). Temporal: signal `CreativeProductionWorkflow.request_cancellation` on the creative workflow handle, mirroring `cancel_publication` (around line 868), then return the current run.
- Produces: orchestrator cycle data keys `halt_requested_at: str` (ISO time, set when cancellation of a running creative or publication job is requested) and `halted_stage: Stage`.

- [ ] **Step 1: Write failing tests** in `tests/unit/test_base_orchestrator.py`:
  - `test_end_cycle_cancels_running_creative`: stall the creative stage (`pipeline.stall.add("creative")`), end the cycle; assert the fake recorded `cancel_creative`, the creative run state is `cancelled`, the cycle is `stopped`, and an event summary equals `"The creative step was asked to stop."`.
  - `test_stop_goal_cancels_running_creative`: same via `stop_goal` and one `advance`.
  - `test_end_held_cycle_cancels_running_creative`: hold the cycle at creative past `STAGE_DEADLINE_SECONDS` with the run still running, then `end`; assert cancellation requested and state `stopped`.
  - `test_creative_deadline_requests_cancellation`: past the deadline, the held step also cancels the creative run (as publication already does).
  - `test_halt_ignores_finished_creative`: a succeeded creative run is not cancelled.
  In `tests/unit/test_control_plane_cancel_creative.py`: `test_in_memory_cancel_creative_marks_cancelled_once` (second call returns the same cancelled run; unknown id returns None).

- [ ] **Step 2: Run; expect FAIL** (`cancel_creative` missing).

- [ ] **Step 3: Implement.** Add the protocol method and both implementations. Add `FakePipeline.cancel_creative` recording `("cancel_creative", job_id)` in `calls`. In the orchestrator, generalise `_cancel_publication` into `_cancel_run(stage: Literal["creative","publication"], job_id: str | None) -> bool` (True when a cancel was requested) and call it for both jobs from `_halt_in_flight` and from the deadline branch in `_pending_or_failed`. When it returns True, set `halt_requested_at`/`halted_stage` in the saved data and add the event `"The creative step was asked to stop."` (or `"The publishing step was asked to stop."`). Never say the run stopped.

- [ ] **Step 4: Verify** new tests and the base regression set pass; typing test green.

- [ ] **Step 5: Commit** `Cancel running creative work when a cycle stops or ends`.

---

### Task 3: Base-only migration and qualification freeze

**Files:**
- Create: `migrations/versions/0068_base_safety.py`
- Create: `src/salience/db/base_only_migrations.py`
- Modify: `scripts/launch-v4-publication-worker.py`, `src/salience/cycles/publication_recovery_compatibility.py`, `src/salience/workflows/worker.py`, `src/salience/cycles/p1_recovery_rollback.py`
- Modify: `src/salience/workflows/intelligence.py` (`merge_claim_status`, `reconcile_claim_status`), `src/salience/intelligence/repository.py` (`update_claim_status` guard)
- Test: `tests/unit/test_base_only_migrations.py` (create), `tests/integration/test_v4_publication_recovery_floor.py`, `tests/unit/test_v4_deployment_boundary.py`, `tests/unit/test_intelligence_claim_merge.py` (create)
- Docs: `docs/remaining-work.md` (Frozen section), `docs/dev/routed-publication.md` (pins table)

**Interfaces:**
- Produces: `salience.db.base_only_migrations`:
  - `FROZEN_HEAD: Final = "0067_base_contract"`
  - `BASE_ONLY_MIGRATIONS: Final[frozenset[str]] = frozenset({"0068_base_safety"})`
  - `def frozen_head_for(head: str, parents: Mapping[str, str | None]) -> str | None` — returns `FROZEN_HEAD` when `head == FROZEN_HEAD` or when walking `parents` from `head` reaches `FROZEN_HEAD` through revisions that are all in `BASE_ONLY_MIGRATIONS`; returns `head` unchanged when `head` is not after 0067; returns `None` when a non-base revision lies between `head` and 0067.
- Produces tables (used by Tasks 4 and 6):
  - `base_claim_decisions(id uuid pk default gen_random_uuid(), approval_id uuid not null, claim_id uuid not null, decision text not null check (decision in ('rejected')), decided_by text not null, reason text not null, decided_at timestamptz not null default now(), unique (approval_id, claim_id))`, append-only by the same trigger pattern as `base_cycle_events`.
  - `base_cycle_budgets(cycle_id uuid pk references base_cycles(id), goal_id uuid not null references base_goals(id), budget_id uuid not null references budgets(id), limit_micros bigint not null check (limit_micros >= 0), created_at timestamptz not null default now())`.
- Produces: claim status `rejected` in `merge_claim_status`: if `"rejected" in (stored, computed)` return `"rejected"` (checked before `contradicted`); `reconcile_claim_status` never writes over a stored `rejected`; `update_claim_status` SQL guard also refuses to overwrite `rejected` with anything.

- [ ] **Step 1: Write failing tests.**
  - `tests/unit/test_base_only_migrations.py::test_every_migration_after_0067_is_base_only`: walk `migrations/versions/*.py`, build the revision → down_revision map; for every revision after `0067_base_contract`, assert it is in `BASE_ONLY_MIGRATIONS`, its module has `base_only = True`, and every `CREATE TABLE|ALTER TABLE|DROP TABLE|CREATE TRIGGER ... ON|CREATE INDEX ... ON` target in its source matches `^base_`; the failure message is `"a non-base migration after 0067 needs a new rollback verifier"`.
  - `test_frozen_head_for`: `frozen_head_for("0067_base_contract", m) == "0067_base_contract"`; `frozen_head_for("0068_base_safety", m) == "0067_base_contract"`; a synthetic `"0069_other"` whose parent is `0068_base_safety` and is not in the set → `None`; `"0066_avatar_inventory"` → `"0066_avatar_inventory"`.
  - In `test_v4_publication_recovery_floor.py` and `test_v4_deployment_boundary.py`: the database at head `0068_base_safety` is accepted as v14; a synthetic non-base migration after 0068 is refused (update the existing synthetic-migration helpers; their synthetic revision ids must not collide with `0068_base_safety`).
  - `tests/unit/test_intelligence_claim_merge.py`: `merge_claim_status("rejected", "verified") == "rejected"`, `merge_claim_status("verified", "rejected") == "rejected"`, `merge_claim_status("rejected", "contradicted") == "rejected"`; and (with a fake repository) `test_rejected_claim_survives_recomputed_verification`: `reconcile_claim_status` with stored `rejected`, computed `verified` returns `("rejected", <stored confidence>)` and writes nothing.

- [ ] **Step 2: Run; expect FAIL.**

- [ ] **Step 3: Implement the migration** (`revision = "0068_base_safety"`, `down_revision = "0067_base_contract"`, `base_only = True`, full downgrade), then migrate the test DB.

- [ ] **Step 4: Implement the freeze.** Wherever the four frozen files compare the database or lock head with a version map, map the observed head through `frozen_head_for` first (`None` → refuse with the existing error). Make the lock's migration/config inventory comparison and `_migration_graph` ignore files whose revision is in `BASE_ONLY_MIGRATIONS`. If the launcher's isolated preflight or source pinning refuses the new `salience/db/base_only_migrations.py` import, add that path to the v14 required source set (this is the only pinning change allowed). Rebuild a checked-in lock under `deployment/v4/` only if a test proves it stale; otherwise leave them.

- [ ] **Step 5: Implement the claim merge changes.**

- [ ] **Step 6: Verify:** new tests; `tests/integration/test_v4_publication_recovery_floor.py tests/unit/test_v4_deployment_boundary.py tests/integration/test_p1_claimed_successor_send_service.py tests/integration/test_v4_migrations.py tests/integration/test_intelligence_repository.py`; base regression set; typing test. Failures must match the known pre-existing set (`test_mock_gateway_can_close_exact_predecessor_after_temporal_claim[successor-real-reply-loss]`, `test_0051_downgrade_raises_without_schema_or_alembic_version_change`, two `test_publication_deployment.py` tests); the two `test_v4_migrations.py` clean-tree tests need a committed tree, so re-run them after the commit.

- [ ] **Step 7: Update the two docs** (base-only migrations keep v14), **commit** `Add base-only migration 0068 and let the frozen publication code accept it as v14`.

---

### Task 4: Per-claim rejection — data layer

**Files:**
- Modify: `src/salience/base/store.py` (`BaseStore`, `InMemoryBaseStore`, `EvidencePort`, `InMemoryEvidence`)
- Modify: `src/salience/base/postgres.py` (`PostgresBaseStore`, `PostgresEvidence`)
- Test: `tests/unit/test_base_store.py`, `tests/integration/test_base_postgres.py`

**Interfaces:**
- Consumes: `base_claim_decisions` (Task 3); `ClaimView` (Task 1).
- Produces:
  - `BaseStore.resolve_approval(self, approval_id: str, *, status: ApprovalStatus, decided_by: str, reason: str, rejected_claim_ids: Sequence[str] = ()) -> Approval` — rows for `rejected_claim_ids` are written in the same transaction as the status change (Postgres) or atomically (in memory).
  - `BaseStore.rejected_claim_ids(self, approval_id: str) -> list[str]` (sorted).
  - `EvidencePort.reject_claims(self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]) -> int` — sets `verification_status = 'rejected'` for listed claims of that program not already rejected; idempotent.
  - `EvidencePort.unverify_claims(self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]) -> int` — `verified` → `unverified` only; never touches `rejected` or `contradicted`.
  - `EvidencePort.claim_counts(self, workspace_id: str, content_program_id: str, claim_ids: Sequence[str]) -> dict[str, tuple[int, int]]` — real (supporting, contradicting) per claim id, same counting as `pending_claims`.
  - `EvidencePort.any_rejected(self, workspace_id: str, content_program_id: str) -> bool`.
  - `verify_claims` must never verify a `rejected` claim (Postgres guard already limits to `unverified|verified`; in-memory must match).

- [ ] **Step 1: Write failing tests** (in-memory in `test_base_store.py`, Postgres in `test_base_postgres.py`, same names): `test_resolve_with_rejected_claims_records_them`, `test_rejected_claim_ids_empty_when_none`, `test_reject_claims_is_idempotent_and_hides_from_pending`, `test_verify_never_overrides_rejected`, `test_unverify_returns_verified_to_pending_only`, `test_claim_counts_match_pending_counts`, Postgres only: `test_claim_decisions_are_append_only` (UPDATE and DELETE raise).

- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** both stores.
- [ ] **Step 4: Verify** new tests, base regression set, typing test.
- [ ] **Step 5: Commit** `Record per-claim rejections and let the evidence port reject and unverify claims`.

---

### Task 5: Per-claim rejection — decisions, orchestrator, route; real counts

**Files:**
- Modify: `src/salience/base/approvals.py` (`ApprovalService.decide`)
- Modify: `src/salience/base/orchestrator.py` (`_on_decision`, `_open_gate`, `_automated`)
- Modify: `src/salience/api/routes/base.py` (`DecisionRequest`, `decide`)
- Test: `tests/unit/test_base_approvals.py`, `tests/unit/test_base_orchestrator.py`, `tests/integration/test_base_api.py`

**Interfaces:**
- Consumes: Task 4 store and evidence methods.
- Produces: `ApprovalService.decide(self, approval_id: str, *, actor: Actor, action: Literal["approve","reject"], reason: str, subject_sha256: str, rejected_claim_ids: Sequence[str] = ()) -> Approval`. Validation (raise `ValueError`, routes map to 422): ids given on a non-evidence gate → `"Only an evidence request can reject single claims."`; an id not in the subject → `"A rejected claim is not part of this request."`; `approve` rejecting every subject claim → `"Approve at least one claim, or reject the request."`; duplicates are collapsed.
- `DecisionRequest.rejected_claim_ids: list[str] = []`.

Behaviour in `_on_decision` for an evidence gate decided by a person (`decided_by` is `owner` or `reviewer:*`):
- approved: `reject_claims(rejected)`, `verify_claims(subject ids − rejected)`, move on. Summary: `"The evidence check was approved; {k} claims kept, {r} turned down."` when `r > 0`, else unchanged.
- rejected with ids: `reject_claims(rejected)`, `unverify_claims(subject ids − rejected)`, state `rejected`, summary from `_sentence("The evidence check was turned down", reason)`; detail lists `kept` and `turned_down` as claim texts truncated to 80 characters.
- rejected without ids: state `rejected`, nothing marked; an extra event `"Nothing was marked; the same claims will be asked again."`.
- Rule or AI rejections never call `reject_claims`.
- `_open_gate`: when pending and verified claims are both empty and `any_rejected` is true, hold with `"Every claim for this program was turned down."`
- `_automated` takes real counts from `claim_counts` instead of `1`/`0`.

- [ ] **Step 1: Write failing tests:** `test_unknown_rejected_claim_id_is_refused`, `test_approve_with_every_claim_rejected_is_refused`, `test_rejected_ids_on_create_gate_are_refused` (approvals); `test_approve_with_some_claims_rejected_marks_only_those`, `test_reject_with_ids_unverifies_the_rest`, `test_reject_without_ids_marks_nothing`, `test_rejected_claim_not_asked_next_cycle`, `test_autonomous_goal_never_approves_a_person_rejected_claim`, `test_all_claims_rejected_holds_cycle`, `test_recheck_carries_real_counts` (orchestrator); `test_decision_route_accepts_rejected_claim_ids` and `test_decision_route_422_on_unknown_claim` (API).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Verify** new tests, base regression set (`test_base_api_postgres.py` included), typing test.
- [ ] **Step 5: Commit** `Let a person reject single claims and keep them rejected`.

---

### Task 6: Re-review crash-orphaned automated approvals

**Files:**
- Modify: `src/salience/base/approvals.py`, `src/salience/base/orchestrator.py`
- Test: `tests/unit/test_base_approvals.py`, `tests/unit/test_base_orchestrator.py`

**Interfaces:**
- Produces: `ApprovalService.review_pending(self, approval: Approval, goal: Goal) -> Approval` — for a `pending` approval with `approver_kind == "auto"`: run the gate's rules then the AI on `approval.subject` and resolve **that** row (same outcomes and `decided_by` labels as `open`); for anything else return the approval unchanged. Shares one private helper with `open` so rules/AI logic exists once.

- [ ] **Step 1: Write failing tests:** `test_review_pending_resolves_the_same_row` (approvals: no second row created); `test_orphaned_auto_approval_is_reviewed_not_waited_on` (orchestrator: create a pending auto approval for the cycle's gate with the matching digest — simulating a crash after `create_approval` — then advance; the cycle moves on, no `"Waiting for a person"` event, exactly one approval row for the gate); `test_escalated_approval_still_waits_for_person`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** In `_open_gate`, after `_reusable_approval`, call `review_pending` when the reused row is pending and auto. Emit the waiting event only when the final approval is pending and (`approver_kind == "person"` or it was escalated).
- [ ] **Step 4: Verify;** **Step 5: Commit** `Re-review automated approvals left pending by a crash`.

---

### Task 7: Per-cycle budget

**Files:**
- Create: `src/salience/base/budgets.py` (protocol, value types, in-memory)
- Create: `src/salience/base/postgres_budgets.py`
- Modify: `src/salience/base/orchestrator.py`, `src/salience/base/approvals.py` (`spend_rule`), `src/salience/base/runtime.py`
- Test: `tests/unit/test_base_budgets.py` (create), `tests/unit/test_base_orchestrator.py`, `tests/integration/test_base_budgets_postgres.py` (create)

**Interfaces:**
- Consumes: `base_cycle_budgets` (Task 3), `budgets`/`budget_reservations`/`cost_ledger_entries` (existing; read only except inserting and closing cycle budget rows).
- Produces in `salience.base.budgets`:
  - `@dataclass(frozen=True) class CycleBudget: cycle_id: str; budget_id: str; limit_micros: int`
  - `@dataclass(frozen=True) class Spend: limit_micros: int; committed_micros: int`
  - `class GoalBudgetUsedUp(Exception)`
  - `class BudgetPort(Protocol)`:
    - `async def open_cycle_budget(self, *, goal: Goal, cycle_id: str) -> CycleBudget` — idempotent per cycle; limit `min(goal.spec.max_cycle_spend_micros, remaining)`; raises `GoalBudgetUsedUp` when remaining is 0. Remaining = goal budget limit − committed on the goal budget itself − Σ closed cycle budgets' committed − Σ open cycle budgets' `max(limit, committed)` for that goal. Postgres: one transaction with `SELECT ... FROM budgets WHERE id = goal budget FOR UPDATE` to serialise per goal; inserts the `budgets` row (`scope='base_cycle'`, `name='base-cycle:{cycle_id}'`, `limit_amount` from micros at 6 decimals, workspace and program from the goal) and the `base_cycle_budgets` row.
    - `async def cycle_spend(self, cycle_id: str) -> Spend | None`
    - `async def close_finished(self) -> int` — sets `status='closed'` on active cycle budgets whose cycle is in a final state; returns how many.
    - `async def workspace_spend(self, workspace_id: str, since: datetime) -> int` — committed micros across cycle budgets created since `since`.
  - `InMemoryBudgets(goal_limits: Mapping[str, int])` keyed by goal budget id, with `record_spend(cycle_id, micros)` for tests.
- `Orchestrator.__init__` gains `budgets: BudgetPort`; runtimes build `InMemoryBudgets({})` / `PostgresBudgets(database_url)`.

Behaviour:
- At the create gate with `max_cycle_spend_micros > 0`: open the cycle budget before building the subject; on `GoalBudgetUsedUp` hold with `"The goal's budget is used up."`. Subject adds `cycle_budget_id` and `cycle_limit_micros`; cycle data stores `cycle_budget_id`.
- Creative start uses `data["cycle_budget_id"]` when present, else the goal's budget (dry runs).
- `spend_rule`: refuse when `subject["dry_run"] is False` and (`cycle_budget_id` missing or `cycle_limit_micros <= 0`): `"This cycle has no spending allowance."`
- After creative succeeds with a cycle budget, the stage event appends `" Spent ${committed:.2f} of ${limit:.2f}."` (micros → dollars) and detail carries `spent_micros`/`limit_micros`.
- `tick()` calls `budgets.close_finished()` each pass (guarded like `expire_due`).

- [ ] **Step 1: Write failing tests:** unit — `test_open_cycle_budget_is_idempotent`, `test_cycle_limit_is_capped_by_goal_remaining`, `test_used_up_goal_budget_raises`, `test_close_finished_closes_only_final_cycles`; orchestrator — `test_create_gate_subject_carries_cycle_ceiling`, `test_used_up_goal_budget_holds_cycle`, `test_creative_starts_with_cycle_budget`, `test_spend_rule_refuses_missing_allowance`, `test_spend_line_after_creative`; Postgres — `test_postgres_cycle_budget_limits_and_idempotency`, `test_concurrent_cycle_budgets_never_exceed_goal_budget` (two `asyncio.gather` opens with remainder for one: one succeeds, one raises), `test_closed_budget_refuses_reservation` (via `CostReservationRepository.reserve_for_effect` raising `BudgetExceeded`).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Verify** new tests, base regression set, typing test.
- [ ] **Step 5: Commit** `Enforce the per-cycle spending ceiling with a cycle budget`.

---

### Task 8: Panic stop and status

**Files:**
- Modify: `src/salience/base/store.py`, `src/salience/base/postgres.py` (`list_goals`, `reactivate_goal`)
- Create: `src/salience/base/panic.py`
- Modify: `src/salience/base/runtime.py` (expose the panic service), `src/salience/api/routes/base.py`
- Test: `tests/unit/test_base_panic.py` (create), `tests/integration/test_base_api.py`, `tests/integration/test_base_api_postgres.py`

**Interfaces:**
- Consumes: `Orchestrator.stop_goal`, `Orchestrator.end`, `BudgetPort.close_finished`, `BudgetPort.workspace_spend`, `ControlPlane.get_creative/get_publication`.
- Produces:
  - `BaseStore.list_goals(self, workspace_id: str) -> list[Goal]`; `BaseStore.reactivate_goal(self, goal_id: str) -> Goal`.
  - `salience.base.panic`:
    - `@dataclass(frozen=True) class StopAllResult: goals_stopped: int; cycles_stopped: int; failures: list[str]` (failures are plain sentences, no ids)
    - `@dataclass(frozen=True) class WorkingCycle: cycle_id: str; goal_niche: str; stage: Stage; state: CycleState; sentence: str; spent_micros: int | None`
    - `@dataclass(frozen=True) class WorkspaceStatus: counts: dict[str, int]; working: list[WorkingCycle]; spent_today_micros: int; waiting_on_person: int; all_quiet: bool`
    - `class PanicService` with `async def stop_all(self, workspace_id: str, actor: Actor, reason: str) -> StopAllResult` and `async def status(self, workspace_id: str) -> WorkspaceStatus`.
  - Routes: `POST /v1/base/stop-all` (owner; body `{"workspace_id", "reason"}` with non-empty reason) → `{"stopped": StopAllResult, "status": WorkspaceStatus}`; `GET /v1/base/status?workspace_id=` (owner or reviewer) → `WorkspaceStatus`; `POST /v1/base/goals/{goal_id}/start` (owner) → reactivates a stopped goal.

Behaviour:
- `stop_all`: for each goal of the workspace, `stop_goal` if active; for each of its cycles in `running|waiting|held`, `orchestrator.end` (cancels work, cancels approvals). Each goal in its own `try`; failures collected as `"One goal could not be stopped: {reason}."` Then `close_finished`, then one notification `"Everything in this workspace was stopped by owner: {reason}."` (use the store's notification path through a cycle-less event; add `BaseStore.add_notification(workspace_id, kind, summary)` if no cycle-less path exists). A second call changes nothing and reports zeros.
- `status`: `working` = cycles in `running|waiting|held` plus `stopped` cycles with `halt_requested_at` in the last 24 hours whose job is still non-terminal per the control plane; sentence examples: `"Making the video; asked to stop 2 minutes ago."`, `"Waiting for a person to check the research claims."` `all_quiet` is true when `working` is empty.
- Starting a cycle on a stopped goal stays refused until `/start`.

- [ ] **Step 1: Write failing tests:** `test_stop_all_stops_every_goal_and_cycle`, `test_stop_all_is_idempotent`, `test_stop_all_continues_past_one_failure`, `test_stop_all_during_runner_step_starts_nothing` (start a cycle, take the cycle lock via a slow fake step, call stop_all concurrently; after both finish, no new control-plane start call happened after the stop), `test_status_reports_cancelling_creative_until_terminal`, `test_status_all_quiet`, `test_reactivated_goal_accepts_new_cycles`; API — `test_stop_all_route_owner_only`, `test_status_route_for_reviewer`, `test_stop_all_requires_reason`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Verify** new tests, base regression set, typing test.
- [ ] **Step 5: Update `docs/dev/base-contract.md`** (panic stop, status, per-claim decisions, cycle budget, stop now cancels creative work between stages) and `docs/remaining-work.md` (remove fixed items). **Commit** `Add a workspace-wide panic stop and a plain status read`.
