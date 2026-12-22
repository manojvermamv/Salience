# Checked Brief Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The base's brief step re-issues the research run's own brief with its claims as checked, instead of running research again, so video-intent cycles reach the creative step.

**Architecture:** Research runs record their claim ids; a new intelligence function rebuilds a brief from the research run's first brief plus the claims' current statuses; the control plane exposes it as `issue_checked_brief(research_job_id=...)`; the orchestrator calls it synchronously at the brief stage.

**Tech Stack:** Python 3.13, Temporal (temporalio 1.32.0), PostgreSQL/psycopg, pydantic, pytest, mypy 2.5.0.

**Spec:** `docs/superpowers/specs/2026-12-22-checked-brief-design.md`

## Global Constraints

- `mypy --strict` clean on `salience.base.*`, `salience.api.routes.base`, `salience.sdk.base`, `salience.base_cli`, and the new `salience.intelligence.checked_brief` (add it to the strict override and to `tests/unit/test_base_typing.py` paths).
- The intelligence workflow's activity order is unchanged; only the `complete` activity's output and `IntelligenceLoopResult` gain `claim_ids`.
- `claim_ids` is always written in a research run's output (possibly `[]`); only a missing key means a run from before this change.
- Pre-update sentence, exactly: "This cycle's research ran before an update; end the cycle and start a new one."
- Brief-written sentence, exactly: "The brief is written from the checked claims."
- No-verified-claims hold stays exactly: "The brief has no verified claims, so nothing can be written."
- `ControlPlane.start_content_brief` stays (P0 tests reference it); the base never calls it.
- No migration. Frozen publication code, `src/salience/governance/`, P0 code and P0 tests untouched.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Tests need the local stack and `export TEST_DATABASE_URL=postgresql://salience:salience@127.0.0.1:55432/salience_test TEST_TEMPORAL_TARGET=127.0.0.1:7233 SALIENCE_DEPLOYMENT_MODE=fixture`; run `.venv/bin/python -m pytest -q -p no:cacheprovider <paths>`. Base regression set (`tests/unit/test_base_*.py tests/integration/test_base_*.py`) is 365 passed at plan start.

## Review Focus

1. A person rejected one of two claims at the evidence gate: the brief requires only the kept claim and lists the rejected one as prohibited, never required (Task 2 test `test_rejected_claim_is_never_required`).
2. The brief step re-runs after a lost save: same brief id, no duplicate row (Task 2 test `test_issue_checked_brief_is_idempotent`).
3. A research run that proposed no claims (offline video): the cycle holds with the no-verified-claims sentence, not the pre-update sentence (Task 4 test `test_empty_claim_list_holds_without_verified_claims`).
4. A cycle stopped or panicked while at the brief stage: nothing to cancel, no error (Task 4 test `test_stop_at_brief_stage_has_nothing_to_cancel`).
5. A claim id from another program in a research run's output: refused, never pulled into the brief (Task 2 test `test_foreign_claim_id_is_refused`).

---

### Task 1: Research runs record their claim ids

**Files:**
- Modify: `src/salience/workflows/intelligence.py` (`IntelligenceLoopResult`, `complete`, `_result_payload`)
- Test: `tests/unit/test_intelligence_result_payload.py` (create)

**Interfaces:**
- Produces: `IntelligenceLoopResult.claim_ids: tuple[str, ...] = ()`; `complete` sets it to the ids of `payload.get("claims", [])` in order; `_result_payload` always includes `"claim_ids": list(result.claim_ids)`.

- [ ] **Step 1: Write failing tests:** `test_result_payload_always_has_claim_ids` (`_result_payload(IntelligenceLoopResult(state="completed", job_id="j", trace_id="t"))["claim_ids"] == []`); `test_result_payload_keeps_claim_order` (claim_ids `("b","a")` → `["b","a"]`); `test_complete_collects_claim_ids` (call the `complete` activity method with a stub state/store and a payload with `claims=[{"id":"c1"},{"id":"c2"}]`; the stored output's `claim_ids == ["c1","c2"]`) — follow how existing unit tests construct the activities object if one exists; otherwise test `_result_payload` plus a small pure helper `_claim_ids(payload) -> tuple[str, ...]` used by `complete`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Verify** new tests, `tests/e2e/test_phases_5_6_intelligence_loop.py` (replay/output assertions), base regression set.
- [ ] **Step 5: Commit** `Record a research run's claim ids in its output`.

---

### Task 2: Issue a brief from a research run's checked claims

**Files:**
- Create: `src/salience/intelligence/checked_brief.py`
- Modify: `src/salience/intelligence/repository.py` (read methods), `pyproject.toml` (strict override), `tests/unit/test_base_typing.py` (path)
- Test: `tests/integration/test_checked_brief.py` (create)

**Interfaces:**
- Produces in `salience.intelligence.checked_brief`:
  - `class CheckedBriefUnavailable(ValueError)`
  - `async def issue_checked_brief(repository: IntelligenceRepository, *, research_brief_id: str, claim_ids: Sequence[str]) -> str` — loads the first brief, its opportunity and package, and the listed claims (scoped to the brief's program; a claim outside it → `CheckedBriefUnavailable`); assembles with `ContentBriefAssembler().create(...)` using the research run's inputs (topic and `source_references` from the first brief's content as `signal_ids`; opportunity fingerprint derived as `workflows/intelligence.py` `brief` does; explanation "Selected from the deterministic source-grounded opportunity ranking."; risks `["untrusted_external_support"]`; `video_intent` and `research_plan` from the first brief's content) and the claims' **current** status, confidence, text and provenance; records with `record_content_brief`; returns its id. Missing brief/opportunity/package → `CheckedBriefUnavailable`.
- Repository read methods (names are the builder's; follow `_brief_details`/`_opportunity_details`): the brief row by id (with workspace, program, opportunity, package, strategy version, content); the package by id (diversity fingerprint, content); claims by ids within a program (id, fingerprint, text, verification_status, confidence, provenance).

- [ ] **Step 1: Write failing Postgres tests** (seed a real research run the way `tests/integration/test_base_postgres.py` and `test_intelligence_repository.py` do, or create the opportunity/package/claims/first brief directly through the repository): `test_verified_claims_become_required`; `test_rejected_claim_is_never_required` (one verified, one rejected → `required_claims` has only the verified text, `prohibited_claims` has the rejected text, `claim_ids` has only the verified id); `test_unverified_claims_are_prohibited`; `test_issue_checked_brief_is_idempotent` (same id twice, one row); `test_video_intent_and_research_plan_carry_over`; `test_foreign_claim_id_is_refused`; `test_missing_first_brief_is_refused`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Verify** new tests, `tests/integration/test_intelligence_repository.py`, typing test.
- [ ] **Step 5: Commit** `Issue a brief from a research run's checked claims`.

---

### Task 3: Control plane `issue_checked_brief`

**Files:**
- Modify: `src/salience/api/dependencies.py` (protocol, `InMemoryControlPlane`, `TemporalControlPlane`), `tests/support/base_fakes.py` (`FakePipeline`)
- Test: `tests/unit/test_base_control_plane.py`, `tests/integration/test_checked_brief.py`

**Interfaces:**
- Consumes: Task 1 output key `claim_ids`; Task 2 `issue_checked_brief`, `CheckedBriefUnavailable`.
- Produces: `ControlPlane.issue_checked_brief(self, *, research_job_id: str) -> ControlContentBrief`. Reads the research run; unknown run → `KeyError(research_job_id)`; run without `"claim_ids"` in output → `ValueError` with the exact pre-update sentence; no `content_brief_id` → `CheckedBriefUnavailable("The research run wrote no brief.")`.
  - Temporal: calls Task 2's function with its intelligence repository, returns `get_content_brief(id)`.
  - InMemoryControlPlane (no claim statuses): returns a new `ControlContentBrief` copying the research run's brief (same claim ids).
  - FakePipeline: research runs record `claim_ids` = the program's claims in its `InMemoryEvidence` at research time; `issue_checked_brief` returns a brief whose `claim_ids` are those of the research run's claim ids that are verified now (never rejected), recording the call as `("issue_checked_brief", research_job_id)` in `calls`; respects `start_errors["issue_checked_brief"]`.

- [ ] **Step 1: Write failing tests:** fake and in-memory behaviour as above; `test_pre_update_research_run_is_refused` (exact sentence); Temporal-plane integration test calling `issue_checked_brief` on a real research job's output (extend `tests/integration/test_checked_brief.py`).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Verify** new tests, base regression set, typing test.
- [ ] **Step 5: Commit** `Let the control plane issue a checked brief for a research run`.

---

### Task 4: The base brief step uses the checked brief

**Files:**
- Modify: `src/salience/base/orchestrator.py` (`_brief`, `JOB_KEYS` and every lookup), `src/salience/base/panic.py` (JOB_KEYS lookups), `src/salience/api/routes/base.py` (outputs no longer expect `brief_job_id`)
- Modify tests: `tests/unit/test_base_orchestrator.py`, `tests/integration/test_base_api.py`, `tests/integration/test_base_sdk_contract.py`, `tests/e2e/test_base_video_intent.py` (remove the strict xfail; `brief_job_id` → `brief_id`)
- Test: add a non-video Temporal e2e (extend `tests/e2e/test_base_video_intent.py` or a new `tests/e2e/test_base_brief_stage.py`)

**Interfaces:**
- Consumes: Task 3 `ControlPlane.issue_checked_brief`.
- Behaviour: `_brief` calls `issue_checked_brief(research_job_id=data["research_job_id"])`; `ValueError`/`PermissionError` → hold with `_sentence("The brief step could not start", message)`-style text that preserves the exact pre-update sentence (the hold summary must contain it verbatim); `KeyError` → hold "The brief step could not start: a record it needs was not found."; a brief with no `claim_ids` → existing no-verified-claims hold; success → `data["brief_id"]`, stage `create_gate`, summary "The brief is written from the checked claims.". `"brief"` leaves `JOB_KEYS`; `_beyond_mode`, `resume`, `_earlier_run`, `_cancel_run`/halt and `panic.py` use `JOB_KEYS.get(...)`.

- [ ] **Step 1: Write failing tests:** `test_brief_stage_never_starts_a_second_research_run` (`start_content_brief` not in calls; `issue_checked_brief` called with the research job id); `test_brief_uses_research_claims_as_checked` (two claims, person approves one, rejects one → brief claim ids = the kept one); `test_pre_update_research_run_holds_with_its_sentence`; `test_empty_claim_list_holds_without_verified_claims`; `test_lost_save_reissues_the_same_brief`; `test_stop_at_brief_stage_has_nothing_to_cancel`; `test_resume_at_brief_stage_reissues` ; e2e: `tests/e2e/test_base_video_intent.py` creative-step test passes without xfail; `test_ordinary_cycle_runs_research_once` (Temporal: an approval cycle completes and the program has exactly one intelligence job).
- [ ] **Step 2: Run; expect FAIL** (the video e2e currently xfails; removing the marker makes it fail before the change).
- [ ] **Step 3: Implement** and update the tests listed under Files that read `outputs["brief_job_id"]`.
- [ ] **Step 4: Verify:** base regression set; `tests/unit/test_sdk_base.py tests/unit/test_base_cli.py tests/unit/test_fixture_routes.py`; `tests/e2e/test_base_video_intent.py tests/e2e/test_phases_5_6_intelligence_loop.py tests/e2e/test_phase9_governed_publishing.py` and the new e2e; P0/legacy set (`tests/integration/test_v4_legacy_*.py tests/integration/test_v4_native_*.py tests/integration/test_v4_identity_isolation.py tests/integration/test_v4_public_commands.py tests/integration/test_p1_production_routing.py`, 2 known failures); typing test.
- [ ] **Step 5: Commit** `Write the base's brief from the research run's checked claims`.

---

### Task 5: Docs

**Files:**
- Modify: `docs/dev/base-contract.md` (brief step: no second research run; uses the research run's claims as checked; `brief_id` may equal `research_brief_id`; `outputs` no longer has `brief_job_id`), `docs/dev/creative-projects.md` §10 and `examples/README.md` (with configured sources a video-intent run reaches the creative step and its production plan; offline fixtures propose no claims for a video intent, so the cycle holds at the brief), `docs/remaining-work.md` (remove the brief re-research gap), `examples/fixture-api.sh` (prints the creative production plan when present)

- [ ] **Step 1: Update docs;** every command/route mentioned exists; no doc promises a separate brief row.
- [ ] **Step 2: Run `examples/fixture-api.sh video-brief`** against the restarted local stack; record exit code and output.
- [ ] **Step 3: Check links** resolve and grep for `brief_job_id` in docs (none).
- [ ] **Step 4: Commit** `Document the brief written from checked claims`.
