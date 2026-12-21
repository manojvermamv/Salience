# Base-Only Entry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the base the only way to start stage work in the fixture app, with one-off runs, readable cycle outputs, list routes, a typed SDK and a `content base` CLI.

**Architecture:** Extend the base contract (`GoalSpec.max_cycles`, `GoalSpec.video_intent`, cycle outputs, list routes, `POST /v1/base/runs`), add a typed SDK client and a CLI over it, then delete the direct stage write routes and their SDK/CLI/test surface. The P0 app keeps its frozen legacy routers through `create_app`'s `legacy_*_router` parameters.

**Tech Stack:** Python 3.13, FastAPI, pydantic 2.12.5, httpx, argparse, Temporal, PostgreSQL, pytest, mypy 2.5.0.

**Spec:** `docs/superpowers/specs/2026-12-22-base-only-entry-design.md`

## Global Constraints

- `mypy --strict` clean on `salience.base.*`, `salience.api.routes.base`, and the new `salience.sdk.base` and `salience.base_cli` modules (add both to the strict override in `pyproject.toml`; `tests/unit/test_base_typing.py` covers them).
- Removed fixture routes (method, path), exactly: `POST /v1/intelligence/runs`, `POST /v1/intelligence/schedules`, `POST /v1/intelligence/opportunities/{opportunity_id}/briefs`, `POST /v1/creative/runs`, `POST /v1/publications/requests`, `POST /v1/publications/schedules`, `POST /v1/agents/{agent_id}/runs`.
- Allowed exceptions (stay): every GET; provider/publisher webhooks; `POST /v1/publications/runs/{job_id}/cancel`; `POST /v1/workspaces`; `POST /v1/workspaces/{workspace_id}/programs`; `POST /v1/jobs/dummy`; hosted project routes (`/v1/creative/programs/{program}/jobs/...`, `/v1/creative/project/...`).
- `create_p0_app` and every test of the P0 legacy routers stay unchanged and green.
- Sentence for a used-up one-off goal: "This goal has used all its cycles."
- Timeline summaries never carry ids; ids appear only in structured fields (`outputs`, `detail`).
- Fixture mode only; effects stay disabled; no migration.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Tests need the local stack and `export TEST_DATABASE_URL=postgresql://salience:salience@127.0.0.1:55432/salience_test TEST_TEMPORAL_TARGET=127.0.0.1:7233 SALIENCE_DEPLOYMENT_MODE=fixture`; run `.venv/bin/python -m pytest -q -p no:cacheprovider <paths>`. Base regression set: `tests/unit/test_base_*.py tests/integration/test_base_*.py` (321 passed with the focused extras at plan start).

## Review Focus

1. Two concurrent cycle starts on a one-off goal: exactly one cycle is created (Task 1 test `test_concurrent_starts_respect_max_cycles` on Postgres).
2. Goals stored before this change (spec JSON without `max_cycles`/`video_intent`) still load and run (Task 1 test `test_goal_without_new_fields_loads`).
3. `content base approval decide` when the request changed after it was read: a plain error and non-zero exit, no traceback (Task 4 test `test_decide_conflict_is_a_plain_error`).
4. `content base ...` with no `CONTROL_PLANE_TOKEN`: a plain error naming the variable (Task 4 test `test_missing_token_is_a_plain_error`).
5. A `research_only` one-off run: its outputs carry `research_job_id` and `opportunity_id` so the person can read the research (Task 2 test `test_research_only_run_exposes_research_outputs`).

---

### Task 1: Goal fields and cycle limit

**Files:**
- Modify: `src/salience/base/contracts.py`, `src/salience/base/orchestrator.py`, `src/salience/base/store.py`, `src/salience/base/postgres.py`
- Test: `tests/unit/test_base_orchestrator.py`, `tests/unit/test_base_store.py`, `tests/integration/test_base_postgres.py`

**Interfaces:**
- Produces: `GoalSpec.max_cycles: int | None = Field(default=None, ge=1)`; `GoalSpec.video_intent: VideoIntent | None = None` (`from salience.intelligence.video_intent import VideoIntent`).
- Produces: `class CycleLimitReached(ValueError)` in `salience.base.store`, message "This goal has used all its cycles." `BaseStore.create_cycle` raises it when the goal's `max_cycles` is set and the goal already has that many cycles; Postgres checks and inserts in one transaction holding `SELECT ... FROM base_goals WHERE id = %s FOR UPDATE`.
- The research step passes `video_intent=goal.spec.video_intent.model_dump(mode="json") if set else None` to `ControlPlane.start_intelligence`.

- [ ] **Step 1: Write failing tests:** `test_max_cycles_refuses_extra_cycle` (in-memory: `max_cycles=1`, second `start_cycle` raises `CycleLimitReached` with the exact sentence); `test_concurrent_starts_respect_max_cycles` (Postgres: two `asyncio.gather` `create_cycle` calls on a `max_cycles=1` goal → one cycle, one `CycleLimitReached`); `test_goal_without_new_fields_loads` (Postgres: insert/patch a `base_goals.spec` JSON without the new keys, `get_goal` returns `max_cycles is None` and `video_intent is None`); `test_research_passes_video_intent` (FakePipeline records the `video_intent` it received equals the goal's intent dumped as JSON); `test_video_intent_round_trips` (in-memory and Postgres store the spec and return an equal `VideoIntent`).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** Store the new fields in the existing spec JSON (no migration). Extend `FakePipeline.start_intelligence` to record `video_intent`.
- [ ] **Step 4: Verify** new tests, base regression set, typing test.
- [ ] **Step 5: Commit** `Let a goal carry a cycle limit and a video intent`.

---

### Task 2: One-off runs, cycle outputs and list routes

**Files:**
- Modify: `src/salience/api/routes/base.py`, `src/salience/base/payloads.py` (only if an output type is needed)
- Test: `tests/integration/test_base_api.py`, `tests/integration/test_base_api_postgres.py`

**Interfaces:**
- Consumes: Task 1 fields and `CycleLimitReached` (a `ValueError`, so the existing `_errors` wrapper returns 422 with its message).
- Produces route JSON used by Tasks 3–4:
  - Cycle view adds `"outputs": {k: v}` for whichever of `research_job_id`, `opportunity_id`, `brief_id`, `creative_job_id`, `ready_package_id`, `publication_job_id` are present in cycle data; timeline entries add `"detail"` (the stored event detail).
  - `POST /v1/base/runs` (owner) — body: `GoalSpec` fields without `max_cycles` (`extra="forbid"`; a `max_cycles` key is 422); creates the goal with `max_cycles=1`, starts and advances its cycle like `POST /goals/{id}/cycles`; 202 → `{"goal": <goal view>, "cycle": <cycle view>}`.
  - `GET /v1/base/goals?workspace_id=` (owner or reviewer) → list of goal views, newest first; malformed id 422; unknown workspace `[]`.
  - `GET /v1/base/goals/{goal_id}/cycles` (owner or reviewer) → list of cycle views without `timeline`, newest first; unknown/malformed goal 404.

- [ ] **Step 1: Write failing tests:** `test_one_off_run_creates_single_use_goal` (202; `goal.spec.max_cycles == 1`; a second `POST /goals/{id}/cycles` → 422 "This goal has used all its cycles."); `test_run_body_rejects_max_cycles`; `test_research_only_run_exposes_research_outputs` (mode `research_only` → cycle `ended_at_ceiling`, `outputs` has `research_job_id` and `opportunity_id`); `test_cycle_view_carries_outputs_and_detail` (after the brief stage: `outputs.brief_id` present; a decided gate's timeline entry has `detail.decided_by`); `test_list_goals_newest_first_and_unknown_workspace_empty`; `test_list_goal_cycles`; `test_list_routes_allow_reviewer`; Postgres: `test_one_off_run_on_postgres`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** in `routes/base.py`; keep handlers thin (store and orchestrator calls only).
- [ ] **Step 4: Verify** new tests, base regression set, typing test.
- [ ] **Step 5: Commit** `Add one-off runs, cycle outputs and list routes to the base API`.

---

### Task 3: Typed SDK client for the base

**Files:**
- Create: `src/salience/sdk/base.py`
- Modify: `src/salience/sdk/client.py` (`SalienceClient` gains `.base`), `pyproject.toml` (strict override adds `salience.sdk.base`)
- Test: `tests/unit/test_sdk_base.py` (create)

**Interfaces:**
- Consumes: Task 2 route JSON.
- Produces in `salience.sdk.base` (pydantic models mirroring route JSON, `extra="ignore"`): `GoalView(goal_id: str, spec: dict[str, Any], stopped: bool)`, `TimelineEntry(at: str, kind: str, summary: str, detail: dict[str, Any] = {})`, `CycleView(cycle_id, goal_id, state, stage, pending_approval_id: str | None, outputs: dict[str, str] = {}, timeline: list[TimelineEntry] = [])`, `RunView(goal: GoalView, cycle: CycleView)`, `ApprovalView` (fields of `_approval_view`), `StopAllView`, `StatusView` (fields of `WorkspaceStatus` JSON), `NotificationView`, `ReviewerView(name, token)`.
- `class BaseApiError(Exception)` with `status_code: int` and `message: str` (the response `detail`), raised for any non-2xx.
- `@dataclass class BaseClient(base_url: str, token: str)` with methods: `create_goal(spec: dict[str, Any]) -> GoalView`, `list_goals(workspace_id: str) -> list[GoalView]`, `get_goal(goal_id) -> GoalView`, `goal_cycles(goal_id) -> list[CycleView]`, `set_mode(goal_id, mode, overrides: dict[str, str] | None = None) -> GoalView`, `stop_goal(goal_id) -> GoalView`, `start_goal(goal_id) -> GoalView`, `start_cycle(goal_id) -> CycleView`, `get_cycle(cycle_id) -> CycleView`, `resume_cycle(cycle_id) -> CycleView`, `end_cycle(cycle_id) -> CycleView`, `run(spec: dict[str, Any]) -> RunView`, `list_approvals(status: str | None = None) -> list[ApprovalView]`, `get_approval(approval_id) -> ApprovalView`, `decide(approval_id, *, action: Literal["approve","reject"], reason: str, subject_sha256: str, rejected_claim_ids: Sequence[str] = ()) -> ApprovalView`, `stop_all(workspace_id, reason) -> StopAllView`, `status(workspace_id) -> StatusView`, `notifications() -> list[NotificationView]`, `add_reviewer(name) -> ReviewerView`. Requests send only `Authorization: Bearer <token>`.

- [ ] **Step 1: Write failing tests** following the pattern in `tests/unit/test_sdk.py` (how it intercepts httpx): one test per method asserting method, path, body and parsed model; `test_non_2xx_raises_base_api_error_with_detail` (409 → `BaseApiError(status_code=409, message=<detail>)`).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Verify** new tests, `tests/unit/test_sdk.py`, typing test.
- [ ] **Step 5: Commit** `Add a typed SDK client for the base`.

---

### Task 4: `content base` CLI

**Files:**
- Create: `src/salience/base_cli.py`
- Modify: `src/salience/cli.py` (register `base`, dispatch like the avatar/project subcommands), `pyproject.toml` (strict override adds `salience.base_cli`)
- Test: `tests/unit/test_base_cli.py` (create)

**Interfaces:**
- Consumes: Task 3 `BaseClient`, `BaseApiError`.
- Produces: `add_base_parser(parser: argparse.ArgumentParser) -> None` and `run_base_command(parsed: argparse.Namespace, client: BaseClient | None = None) -> object` (returns JSON-serialisable output; `cli.main` prints it like other commands). URL from `SALIENCE_CONTROL_URL` (default `http://127.0.0.1:8000`), token from `CONTROL_PLANE_TOKEN`.
- Commands and flags exactly as the design's CLI table (section 4). `approval decide ID (--approve | --reject) --reason TEXT [--reject-claim CLAIM_ID ...]` reads the approval first and sends its current `subject_sha256`. `run` and `goal create` accept `--video-intent-json FILE` (parsed and validated as `VideoIntent` before sending) and `--max-cycles` (goal create only).
- Errors: `BaseApiError` → `parser.error(f"{status_code}: {message}")`; missing token → `parser.error("Set CONTROL_PLANE_TOKEN to the owner or reviewer token.")`.

- [ ] **Step 1: Write failing tests** with a fake `BaseClient`: one per command asserting the client call and output; `test_decide_reads_digest_then_decides` (calls `get_approval` then `decide` with that digest and `rejected_claim_ids`); `test_decide_conflict_is_a_plain_error` (fake raises `BaseApiError(409, "The request changed since it was read.")` → `SystemExit(2)`, stderr has the message, no traceback); `test_missing_token_is_a_plain_error`; `test_run_reads_video_intent_file` (invalid file → plain error).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Verify** new tests, `tests/unit/test_cli.py`, typing test.
- [ ] **Step 5: Commit** `Add the content base CLI`.

---

### Task 5: Remove the direct stage write routes

**Files:**
- Modify: `src/salience/api/routes/intelligence.py`, `creative.py`, `publication.py`, `agents.py` (delete the seven write handlers and request models only they use); `src/salience/api/app.py` (no change to the `legacy_*_router` parameters); `src/salience/sdk/client.py` (delete `IntelligenceClient.start/schedule/brief`, `CreativeClient.start`, `PublicationClient.start/schedule`, `AgentsClient.run` and models only they use; keep reads and every P0 legacy client); `src/salience/cli.py` (delete `intelligence start|schedule|brief`, `creative start`, `publication start|schedule`, `agents run`)
- Delete or rewrite tests: `tests/integration/test_agent_api.py`, `test_creative_control_api.py`, `test_intelligence_control_api.py`, `test_publication_control_api.py`, `tests/unit/test_cli.py`, `tests/unit/test_sdk.py` (remove cases for removed operations, keep the rest); `tests/e2e/test_phases_5_6_intelligence_loop.py` and `tests/e2e/test_phase9_governed_publishing.py` (start work through the `ControlPlane` methods in-process instead of the deleted HTTP routes; keep every workflow assertion). Leave every test of `create_p0_app`/legacy routers untouched.
- Create: `tests/unit/test_fixture_routes.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `test_fixture_app_has_no_direct_stage_writes` — builds the fixture app (`create_app` with a token and `InMemoryControlPlane`, and once via `create_configured_app` in fixture mode if it can be built without services) and asserts none of the seven (method, path) pairs from Global Constraints is a route; `test_fixture_app_keeps_allowed_routes` asserts the allowed exceptions that are mounted by default still exist (webhooks, cancel, workspaces, programs, dummy job, GETs).

- [ ] **Step 1: Write the two route tests; run; expect FAIL** on the first.
- [ ] **Step 2: Delete handlers, SDK methods, CLI commands;** remove control-plane helpers only the deleted routes used (check every caller; keep anything P0, the base, or tests of the workflows use).
- [ ] **Step 3: Fix the test suite** as listed above. A deleted test must only have covered a deleted route; anything covering workflow behaviour is rewritten to the `ControlPlane` path.
- [ ] **Step 4: Verify:** route tests; base regression set; `tests/integration/test_v4_legacy_*.py tests/integration/test_v4_native_*.py tests/integration/test_v4_identity_isolation.py tests/integration/test_v4_public_commands.py tests/integration/test_p1_production_routing.py`; the two rewritten e2e files; `tests/unit/test_cli.py tests/unit/test_sdk.py`; typing test. Compare failures against the pre-task run of the same files (record it first): no new failures.
- [ ] **Step 5: Commit** `Remove the routes that started stage work outside the base`.

---

### Task 6: Docs and examples

**Files:**
- Modify: `docs/dev/api.md`, `docs/dev/base-contract.md`, `docs/dev/creative-projects.md` (§10 via `content base run --video-intent-json` and reading the production plan from the cycle's `outputs.creative_job_id`), `docs/remaining-work.md`, `README.md`, `examples/fixture-api.sh`, `examples/README.md`, `scripts/drive-base-local.py` (unchanged unless it used a removed route)
- Test: `tests/unit/test_docs_links.py` if one exists; otherwise the controller's link check

**Interfaces:**
- Consumes: Tasks 1–5.

- [ ] **Step 1: Update docs:** base CLI usage (one worked example: create workspace/program, `content base run`, `content base cycle show`, `content base approval decide --reject-claim`, `content base stop-all`, `content base status`); the removed routes listed once as removed; the "after upgrading" Temporal schedule cleanup (`temporal schedule list --address 127.0.0.1:7233`, `temporal schedule delete --schedule-id ID`); hosted creative project jobs as the documented exception; `remaining-work.md` adds base schedules, starting from an existing brief, list paging, P0 merge, and "Hosted creative project jobs start work outside the base; bring them under it or retire them."
- [ ] **Step 2: Update `examples/fixture-api.sh`** so every command it runs exists (run it against the local stack: every subcommand exits 0).
- [ ] **Step 3: Verify** no Markdown link points at a missing file, and no doc mentions a removed route except the one "removed" list.
- [ ] **Step 4: Commit** `Document the base as the only way to start work`.
