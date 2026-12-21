# Base Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One orchestrator carries a Salience content cycle through research, evidence review, brief, creative and publication, pausing only where the goal's operating mode requires a person.

**Architecture:** A new package `src/salience/base/` holds pure policy, an approval service, an in-memory and a PostgreSQL store, and a step-machine orchestrator that drives the existing `ControlPlane` protocol. A FastAPI router exposes it under `/v1/base`. Two small edits in the intelligence workflow let reviewed claims reach a brief.

**Tech Stack:** Python 3.13, FastAPI, pydantic 2, psycopg 3 (sync, called through `asyncio.to_thread`), Alembic, pytest + pytest-asyncio. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-21-base-contract-design.md`

## Global Constraints

- Fixture mode only; no external effects; no new dependencies; additive migration `0067_base_contract` with `down_revision = "0066_avatar_inventory"`.
- Approvals live in the existing `approval_requests` table with `request_context.schema_version = "salience.base-approval.v1"`. Never write the P1 tag `salience.p1-effect-approval.v1`.
- Modes: `research_only`, `draft`, `approval`, `sandbox_publish`, `autonomous`. Default `draft`. Gates: `evidence`, `create`, `publish`.
- Overrides may only tighten (`"person"`). Rules run before the AI reviewer. Expiry never approves.
- Every event has a one-sentence plain-language `summary` (no ids, no code names).
- Existing tests keep passing. Do not edit files under `docs/v4/`, `src/salience/cycles/`, or existing migrations.
- Run tests with the local services:
  `export TEST_DATABASE_URL=postgresql://salience:salience@127.0.0.1:55432/salience_test TEST_TEMPORAL_TARGET=127.0.0.1:7233 SALIENCE_DEPLOYMENT_MODE=fixture` then `.venv/bin/python -m pytest -q <paths>`.
- Commit after each task with `git add -- <paths> && git commit -m "<msg>" -- <paths>`; end messages with `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`. Never `git add -A` (an untracked `.claude/` folder must stay untracked).

## Review Focus

1. A decision posted for a request whose subject changed, or posted twice: second and stale decisions are refused (409), state unchanged. (Task 2, Task 4)
2. A person request that expires while the cycle is waiting: cycle becomes `held`, nothing downstream runs, owner is notified. (Task 3)
3. A goal stopped while a request is open or a stage is running: request cancelled, no further stage starts. (Task 3)
4. A stage that never reaches a terminal state (stays `running`): `advance` is a no-op that neither duplicates the stage nor burns attempts. (Task 3)
5. A reviewer token used on owner-only routes, and an unknown token: 403 and 401. (Task 4)

---

## File structure

| File | Responsibility |
| --- | --- |
| `src/salience/base/__init__.py` | package marker |
| `src/salience/base/contracts.py` | data types shared by every base module |
| `src/salience/base/policy.py` | pure mode and gate rules |
| `src/salience/base/store.py` | `BaseStore` and `EvidencePort` protocols, in-memory implementations |
| `src/salience/base/approvals.py` | `ApprovalService`, rules, `AIReviewer` |
| `src/salience/base/notifications.py` | notifiers and outbox delivery |
| `src/salience/base/orchestrator.py` | cycle step machine |
| `src/salience/base/postgres.py` | PostgreSQL `BaseStore` and `EvidencePort` |
| `src/salience/base/runtime.py` | wiring: build a `BaseRuntime`, background runner |
| `src/salience/api/routes/base.py` | `/v1/base` router and auth |
| `migrations/versions/0067_base_contract.py` | tables |
| `tests/support/base_fakes.py` | `FakePipeline` control plane for tests |
| `scripts/dev-local-stack.sh`, `scripts/dev_local_worker.py`, `scripts/drive-base-local.py` | local stack and live drive |

---

### Task 1: Contracts and policy

**Files:** Create `src/salience/base/__init__.py`, `src/salience/base/contracts.py`, `src/salience/base/policy.py`. Test `tests/unit/test_base_policy.py`.

**Interfaces — Produces:**

```python
# contracts.py
Mode = Literal["research_only", "draft", "approval", "sandbox_publish", "autonomous"]
Gate = Literal["evidence", "create", "publish"]
Stage = Literal["research", "evidence_gate", "brief", "create_gate", "creative", "publish_gate", "publication"]
STAGES: tuple[Stage, ...]            # in the order above
CycleState = Literal["running", "waiting", "completed", "ended_at_ceiling", "held", "rejected", "stopped", "failed"]
TERMINAL_STATES = frozenset({"completed", "ended_at_ceiling", "rejected", "stopped", "failed"})
ApproverKind = Literal["person", "auto"]
ApprovalStatus = Literal["pending", "approved", "rejected", "expired", "cancelled"]

class PublishTarget(BaseModel):      # frozen, extra="forbid"
    publisher_account_id: str; budget_id: str
    platform: str = "fixture"; destination: str = "fixture://account"
    locale: str = "en"; territory: str = "global"; visibility: str = "private"
    capability_profile_version: int = 1; sandbox: bool = True

class GoalSpec(BaseModel):           # frozen, extra="forbid"
    workspace_id: str; content_program_id: str; niche: str  # niche 1..500 chars
    mode: Mode = "draft"
    overrides: dict[Gate, Literal["person"]] = {}
    max_cycle_spend_micros: int = 0  # ge=0
    creative_budget_id: str | None = None
    approval_ttl_seconds: int = 86400  # ge=60, le=2592000
    target_profile_key: str = "fixture-short"; target_profile_version: int = 1
    publish: PublishTarget | None = None
    # validator: max_cycle_spend_micros > 0 requires creative_budget_id

@dataclass(frozen=True) class Actor: kind: Literal["owner","reviewer","rule","ai"]; name: str = ""
    # .label -> "owner" | "reviewer:<name>" | "rule:<name>" | "ai:<name>"; .is_person -> kind in owner/reviewer
@dataclass(frozen=True) class Goal: goal_id: str; spec: GoalSpec; stopped: bool; revision: int
@dataclass(frozen=True) class Cycle: cycle_id: str; goal_id: str; state: CycleState; stage: Stage; data: dict; revision: int; pending_approval_id: str | None = None
@dataclass(frozen=True) class Event: cycle_id: str; seq: int; at: datetime; kind: str; summary: str; detail: dict
@dataclass(frozen=True) class Approval: approval_id: str; workspace_id: str; cycle_id: str; gate: Gate; status: ApprovalStatus; approver_kind: ApproverKind; subject: dict; subject_sha256: str; summary: str; expires_at: datetime; decided_by: str | None = None; decided_at: datetime | None = None; reason: str | None = None
def subject_digest(subject: dict) -> str   # sha256 hex of json.dumps(subject, sort_keys=True, separators=(",", ":"))

# policy.py
def last_stage(mode: Mode) -> Stage        # research_only->"research", draft->"creative", others->"publication"
def approver_for(mode: Mode, gate: Gate, overrides: Mapping[Gate, str]) -> ApproverKind | None
    # research_only -> None for every gate; approval -> "person"; draft/sandbox_publish/autonomous -> "auto" unless overrides[gate]=="person"; draft -> None for "publish"
def publish_block_reason(spec: GoalSpec) -> str | None
    # None when publishing is allowed. Sentences (exact): no target -> "No publishing account is set on this goal."; draft/research_only -> "This goal's mode does not publish."; sandbox_publish with sandbox False -> "Sandbox mode only publishes to a sandbox account."
```

- [ ] **Step 1:** Write `tests/unit/test_base_policy.py`: a parametrized table test over all 5 modes × 3 gates asserting the `approver_for` values above; `last_stage` per mode; an override `{"create": "person"}` turns `autonomous` create into `"person"` and leaves evidence `"auto"`; `GoalSpec(overrides={"create": "auto"})` raises `ValidationError`; `GoalSpec(max_cycle_spend_micros=1)` without `creative_budget_id` raises; default mode is `"draft"`; `subject_digest` is stable across key order; the three `publish_block_reason` sentences; `Actor("reviewer","ana").label == "reviewer:ana"`.
- [ ] **Step 2:** Run it; expect import failure.
- [ ] **Step 3:** Implement both modules.
- [ ] **Step 4:** Run; expect all pass.
- [ ] **Step 5:** Commit `Add base contracts and mode policy`.

### Task 2: Store, approvals, notifications (in memory)

**Files:** Create `src/salience/base/store.py`, `approvals.py`, `notifications.py`. Test `tests/unit/test_base_approvals.py`, `tests/unit/test_base_notifications.py`.

**Interfaces — Consumes:** Task 1 types. **Produces:**

```python
# store.py
class Conflict(Exception): ...
class NotFound(KeyError): ...
@dataclass(frozen=True) class NewEvent: kind: str; summary: str; detail: dict = field(default_factory=dict); notify: bool = False
@dataclass(frozen=True) class Notification: notification_id: str; workspace_id: str; cycle_id: str | None; kind: str; summary: str; detail: dict; created_at: datetime; delivered_at: datetime | None; attempts: int

class BaseStore(Protocol):   # all methods async
    create_goal(spec: GoalSpec) -> Goal
    get_goal(goal_id: str) -> Goal                       # NotFound
    set_mode(goal_id: str, mode: Mode, overrides: dict) -> Goal
    stop_goal(goal_id: str) -> Goal                      # idempotent
    create_cycle(goal_id: str, events: Sequence[NewEvent]) -> Cycle   # state "running", stage "research", data {"attempts": {}}
    get_cycle(cycle_id: str) -> Cycle
    save_cycle(cycle: Cycle, events: Sequence[NewEvent]) -> Cycle     # compares cycle.revision with stored, raises Conflict, stores revision+1; appends events; each event with notify=True also enqueues a Notification with the same kind/summary/detail
    list_active_cycles() -> list[Cycle]                  # state in {"running","waiting"}
    list_cycles(goal_id: str) -> list[Cycle]
    list_events(cycle_id: str) -> list[Event]
    create_approval(*, workspace_id, cycle_id, gate, approver_kind, subject, summary, expires_at) -> Approval   # status "pending"
    get_approval(approval_id: str) -> Approval
    list_approvals(status: ApprovalStatus | None = None) -> list[Approval]
    resolve_approval(approval_id: str, *, status: ApprovalStatus, decided_by: str, reason: str) -> Approval   # only from "pending", else Conflict
    escalate_approval(approval_id: str) -> Approval      # approver_kind -> "person", still pending
    list_due_approvals(now: datetime) -> list[Approval]  # pending and expires_at <= now
    add_member(name: str, token_sha256: str) -> str      # Conflict on duplicate name
    find_member(token_sha256: str) -> str | None
    list_notifications(undelivered_only: bool = False) -> list[Notification]
    mark_notification(notification_id: str, *, delivered: bool) -> None   # increments attempts

class EvidencePort(Protocol):   # async
    pending_claims(workspace_id: str, content_program_id: str) -> list[dict]
        # each {"claim_id": str, "text": str, "supporting": int, "contradicting": int}; only claims with verification_status "unverified"
    verify_claims(workspace_id: str, content_program_id: str, claim_ids: Sequence[str], reviewed_by: str) -> int

class InMemoryBaseStore: ...     # implements BaseStore; constructor takes clock: Callable[[], datetime] = utcnow
class InMemoryEvidence:          # implements EvidencePort; .add(workspace_id, program_id, text, supporting=1, contradicting=0) -> claim_id; .verified -> set[str]

# approvals.py
@dataclass(frozen=True) class AIVerdict: verdict: Literal["approve","reject","escalate"]; reason: str
class AIReviewer(Protocol): reviewer_id: str; async def review(self, gate: Gate, subject: dict, summary: str) -> AIVerdict
class FixtureAIReviewer: reviewer_id = "fixture-approver"   # always approve, reason "Fixture reviewer: no real model is connected."
Rule = Callable[[GoalSpec, dict], str | None]              # returns a rejection sentence or None
def evidence_rule(spec, subject) -> str | None    # every subject["claims"] item needs supporting >= 1 and contradicting == 0; empty list rejects. Sentence: "A claim has no supporting source, or a source contradicts it."
def spend_rule(spec, subject) -> str | None       # subject["dry_run"] is False and spec.creative_budget_id is None -> "A real creative run needs a budget."
def publish_rule(spec, subject) -> str | None     # returns policy.publish_block_reason(spec)
DEFAULT_RULES: dict[Gate, tuple[Rule, ...]] = {"evidence": (evidence_rule,), "create": (spend_rule,), "publish": (publish_rule,)}

class ApprovalService:
    def __init__(self, store: BaseStore, *, ai: AIReviewer, rules: Mapping[Gate, Sequence[Rule]] = DEFAULT_RULES, clock=utcnow)
    async def open(self, goal: Goal, cycle_id: str, gate: Gate, subject: dict, summary: str) -> Approval
        # kind = policy.approver_for(...); raises ValueError if None.
        # Rules always run first, in every mode: a rejection resolves the request as rejected by "rule:<function name>".
        # kind "auto": ask ai; approve -> approved by "ai:<id>"; reject -> rejected; escalate, exception, or anything else -> escalate_approval (stays pending for a person).
        # kind "person": stays pending.
    async def decide(self, approval_id: str, *, actor: Actor, action: Literal["approve","reject"], reason: str, subject_sha256: str) -> Approval
        # actor must be a person (PermissionError otherwise); digest mismatch -> Conflict; expired-by-clock -> resolves as expired and raises Conflict; non-pending -> Conflict; reason required (ValueError when blank)
    async def expire_due(self) -> list[Approval]
    async def cancel(self, approval_id: str, reason: str) -> Approval   # no-op returning current when not pending

# notifications.py
class Notifier(Protocol): async def send(self, notification: Notification) -> None
class LogNotifier: ...                         # logging.getLogger("salience.base.notify").info
class WebhookNotifier:                         # __init__(url, *, client: httpx.AsyncClient | None = None); ValueError unless https:// or http://127.0.0.1 / http://localhost; POSTs JSON {"id","kind","summary","cycle_id","detail"}; raises on non-2xx
MAX_ATTEMPTS = 5
async def deliver_pending(store: BaseStore, notifiers: Sequence[Notifier]) -> int   # for each undelivered with attempts < MAX_ATTEMPTS: send to all; mark delivered True only if every notifier succeeded; returns delivered count
```

- [ ] **Step 1:** Write `tests/unit/test_base_approvals.py` (pytest-asyncio, `InMemoryBaseStore` with a controllable clock). Tests: autonomous evidence request with one supported claim → `approved`, `decided_by == "ai:fixture-approver"`; a contradicted claim → `rejected`, `decided_by == "rule:evidence_rule"`, and a spy AI reviewer was never called; AI returning `escalate` → `pending` with `approver_kind == "person"`; AI raising → same; `approval` mode → `pending`/`person` and the rule still rejects a contradicted claim; `decide` by owner approves and records `decided_by == "owner"`; second `decide` raises `Conflict`; wrong digest raises `Conflict` and leaves it pending; `Actor("ai","x")` raises `PermissionError`; blank reason raises `ValueError`; after advancing the clock past `expires_at`, `decide` raises `Conflict` and status is `expired`; `expire_due` returns it once; `research_only` `open` raises `ValueError`.
- [ ] **Step 2:** Write `tests/unit/test_base_notifications.py`: `save_cycle` with `NewEvent(notify=True)` enqueues one notification; `deliver_pending` with a failing notifier leaves it undelivered with `attempts == 1` and stops retrying after 5; `WebhookNotifier("http://example.com/x")` raises `ValueError`; with an `httpx.MockTransport` client it posts the JSON shape above.
- [ ] **Step 3:** Run both; expect import failures.
- [ ] **Step 4:** Implement the three modules.
- [ ] **Step 5:** Run; expect all pass. Commit `Add base store, approval service and notifications`.

### Task 3: Orchestrator

**Files:** Create `src/salience/base/orchestrator.py`, `tests/support/base_fakes.py`. Test `tests/unit/test_base_orchestrator.py`.

**Interfaces — Consumes:** Tasks 1–2; `ControlPlane`, `InMemoryControlPlane`, `ControlContentBrief` from `salience.api.dependencies`. **Produces:**

```python
class Orchestrator:
    def __init__(self, *, store: BaseStore, control: ControlPlane, approvals: ApprovalService, evidence: EvidencePort)
    async def start_cycle(self, goal_id: str, actor: Actor) -> Cycle     # PermissionError unless owner; ValueError("goal is stopped")
    async def advance(self, cycle_id: str) -> Cycle                       # at most one step; Conflict from save is swallowed and the fresh cycle returned
    async def run_until_blocked(self, cycle_id: str, max_steps: int = 40) -> Cycle   # advance until state != "running" or a step changes nothing
    async def tick(self) -> int                                           # expire_due, then run_until_blocked for every active cycle; returns cycles touched
    async def resume(self, cycle_id: str, actor: Actor) -> Cycle          # owner only; only from "held"; ValueError after 3 resumes of the same stage
    async def end(self, cycle_id: str, actor: Actor) -> Cycle             # owner only; non-terminal -> "stopped"
    async def stop_goal(self, goal_id: str, actor: Actor) -> Goal         # owner only
MAX_RESUMES = 3
```

Step rules for `advance` (cycle `data` keys in backticks):

1. Terminal or `held` → return unchanged. Goal stopped → cancel `pending_approval_id`, cancel an in-flight publication (`control.cancel_publication(data["publication_job_id"])`), state `stopped`.
2. `waiting`: read the approval. `pending` → unchanged. `approved` → apply the gate effect, move to the next stage, state `running`. `rejected` → state `rejected`. `expired` → state `held`. `cancelled` → state `stopped`.
3. `running`, by stage. Idempotency key for every control call: `f"base:{cycle_id}:{stage}:{attempt}"` where `attempt = data["attempts"].get(stage, 0)`.
   - `research`: if no `research_job_id`, `control.start_intelligence(workspace_id, content_program_id, niche, dry_run=True, idempotency_key=key)` and store the job id. Else `get_intelligence`: `running`/`queued` → unchanged; `succeeded` → store `opportunity_id` (first of `output["opportunity_ids"]`) and `first_brief_id` (`output.get("content_brief_id")`); no opportunity → `held` "Research found nothing worth making."; other states → `held` with `output.get("denial_reason")`. If `last_stage(mode) == "research"` → `ended_at_ceiling`. Else stage `evidence_gate`.
   - `evidence_gate`: `claims = evidence.pending_claims(...)`. Empty → `held` "Research produced no claims that could be checked.". Else `approvals.open(goal, cycle_id, "evidence", {"claims": claims}, summary)`; store `pending_approval_id`; `pending` → state `waiting`; resolved → handle as rule 2 in the same step. Effect on approval: `evidence.verify_claims(..., [c["claim_id"] ...], approval.decided_by)`.
   - `brief`: start `control.start_content_brief(opportunity_id=..., content_program_id=..., idempotency_key=key, dry_run=True)`, poll with `get_intelligence`; on success `brief_id = output["content_brief_id"]`; `control.get_content_brief(brief_id)`; if it has no `claim_ids` → `held` "The brief has no verified claims, so nothing can be written.". Else stage `create_gate`.
   - `create_gate`: subject `{"brief_id", "dry_run": spec.max_cycle_spend_micros == 0, "max_cycle_spend_micros"}`; no effect on approval beyond advancing.
   - `creative`: `control.start_creative(workspace_id, content_program_id, brief_id, idempotency_key=key, target_profile_key, target_profile_version, dry_run=<as above>, budget_id=spec.creative_budget_id)`; poll `get_creative`; `denied`/`failed` → `held` with the denial reason; `succeeded` → store `ready_package_id`. If `last_stage(mode) == "creative"` → `ended_at_ceiling`. If no `ready_package_id` → `completed` "The script passed its checks. Nothing was produced because this goal's spending limit is zero.". If `publish_block_reason(spec)` → `completed` with that sentence. Else stage `publish_gate`.
   - `publish_gate`: subject = `{"ready_package_id", "publisher_account_id", "platform", "destination", "locale", "territory", "visibility", "capability_profile_version"}` from the target (exactly these keys, so the stored row satisfies the publication stage's lookup).
   - `publication`: `control.start_publication(workspace_id, content_program_id, ready_package_id, publisher_account_id, publication_approval_request_id=<publish approval id>, budget_id=target.budget_id, idempotency_key=key, platform..capability_profile_version)`; poll `get_publication`; `succeeded` → `completed` "Published."; `denied`/`failed`/`cancelled` → `held` with the reason.
4. Every state or stage change appends one `NewEvent`; `notify=True` for: a request left pending for a person, `held`, `rejected`, and every terminal state.
5. `resume`: increments `data["attempts"][stage]`, clears that stage's job id and `pending_approval_id`, state `running`. A cycle held at a gate re-opens the gate.

`tests/support/base_fakes.py` — `FakePipeline(InMemoryControlPlane)`: `start_intelligence` returns a succeeded run whose output adds `opportunity_ids: ["opp-1"]` and `content_brief_id`; it registers a `ControlContentBrief` whose `claim_ids` are the ids currently in `evidence.verified` (constructor takes the `InMemoryEvidence`). `start_creative` output adds `ready_package_id` (`None` when `dry_run`). `start_publication` returns state `succeeded`. Attributes `creative_state: str = "succeeded"`, `creative_denial: str | None`, `stall: set[str]` (stage names whose runs stay `running`), and `calls: list[tuple[str, str]]` of (method, idempotency_key).

- [ ] **Step 1:** Write `tests/unit/test_base_orchestrator.py` with a `build(mode, **spec)` helper (in-memory store, `FakePipeline`, one supported claim seeded, `FixtureAIReviewer`). Tests:
  - `autonomous` with a publish target and `max_cycle_spend_micros=1, creative_budget_id="b"`: `start_cycle` + `run_until_blocked` → `completed`; no approval was ever `pending`; three approvals exist, all decided by `ai:fixture-approver`; `calls` contains exactly one `start_publication`.
  - `approval` with the same spec: stops `waiting` at `evidence`; owner `decide` approve + `run_until_blocked` → `waiting` at `create`; then `publish`; then `completed`. Every approval `decided_by == "owner"`.
  - `research_only` → `ended_at_ceiling`, no approvals, only `start_intelligence` called.
  - `draft` → `ended_at_ceiling` after creative; no `start_publication`.
  - default spend (0) in `autonomous` → `completed` with the zero-spend sentence in the last event summary.
  - `sandbox_publish` with `sandbox=False` → `completed` with the sandbox sentence; no `start_publication`.
  - no seeded claims → `held`, summary mentions "no claims".
  - reject at `create` in `approval` → `rejected`; nothing after is called.
  - expiry: `approval` mode, advance clock past ttl, `tick()` → `held`; a notification exists; `resume` by owner re-opens the evidence gate with a new approval id.
  - stop while waiting: `stop_goal` then `tick()` → `stopped`, approval `cancelled`.
  - stall: `stall={"creative"}`; calling `advance` five times leaves one `start_creative` in `calls` and state `running`.
  - creative denied (`creative_state="denied"`, `creative_denial="x"`) → `held`; `resume` four times: the fourth raises `ValueError`; each resume used a different idempotency key.
  - reviewer `start_cycle` raises `PermissionError`.
  - every event summary ends with "." and contains no UUID (regex).
- [ ] **Step 2:** Run; expect import failure. **Step 3:** Implement. **Step 4:** Run; all pass.
- [ ] **Step 5:** Commit `Add base cycle orchestrator`.

### Task 4: API, runtime and runner

**Files:** Create `src/salience/base/runtime.py`, `src/salience/api/routes/base.py`. Modify `src/salience/api/app.py` (`create_app` gains `base_runtime: BaseRuntime | None = None`; when `None` it builds `in_memory_runtime(app.state.control_plane)`; always `app.state.base = runtime` and `app.include_router(base.router)`). Test `tests/integration/test_base_api.py`.

**Interfaces — Produces:**

```python
# runtime.py
@dataclass class BaseRuntime: store: BaseStore; orchestrator: Orchestrator; approvals: ApprovalService; notifiers: Sequence[Notifier]
def in_memory_runtime(control: ControlPlane, *, evidence: EvidencePort | None = None, clock=utcnow) -> BaseRuntime
async def run_forever(runtime: BaseRuntime, interval_seconds: float = 2.0) -> None   # loop: orchestrator.tick(); deliver_pending(); sleep; log and continue on exceptions
```

Routes (prefix `/v1/base`, tag `base`). Auth dependency `actor(request) -> Actor`: `Authorization: Bearer <t>`; `t == app.state.control_token` → owner; else `store.find_member(sha256(t).hexdigest())` → reviewer; else 401. `owner_only` → 403 for reviewers. Error mapping: `NotFound` → 404, `Conflict` → 409, `PermissionError` → 403, `ValueError`/`ValidationError` → 422.

| Route | Who | Body → Response |
| --- | --- | --- |
| `POST /goals` | owner | `GoalSpec` → 201 `{goal_id, spec, stopped}` |
| `GET /goals/{id}` | any | same shape |
| `POST /goals/{id}/mode` | owner | `{mode, overrides?}` → goal |
| `POST /goals/{id}/stop` | owner | → goal; then `orchestrator.tick()` |
| `POST /goals/{id}/cycles` | owner | → 202 cycle view (after `run_until_blocked`) |
| `GET /cycles/{id}` | any | cycle view `{cycle_id, goal_id, state, stage, pending_approval_id, timeline: [{at, kind, summary}]}` |
| `POST /cycles/{id}/resume`, `/end` | owner | → cycle view |
| `GET /approvals?status=` | any | `[approval view]` (`approval_id, cycle_id, gate, status, approver_kind, summary, subject, subject_sha256, expires_at, decided_by, reason`) |
| `GET /approvals/{id}` | any | approval view |
| `POST /approvals/{id}/decision` | any person | `{action, reason, subject_sha256}` → approval view; then `run_until_blocked(cycle_id)` |
| `POST /reviewers` | owner | `{name}` → 201 `{name, token}`; token is `secrets.token_urlsafe(32)`, stored only as SHA-256 |
| `GET /notifications` | owner | list |

- [ ] **Step 1:** Write `tests/integration/test_base_api.py` using `fastapi.testclient.TestClient(create_app(control_token="t", base_runtime=in_memory_runtime(FakePipeline(evidence), evidence=evidence)))` (seed the workspace/program in the fake and one supported claim). Tests: create goal defaults to `draft`; an `approval` goal walks evidence → create → publish through the HTTP routes to `completed` and the timeline has at least 7 entries; `autonomous` goal's cycle is `completed` in the response to `POST /cycles`; stale digest → 409; deciding twice → 409; unknown token → 401; reviewer token can decide but gets 403 on `POST /goals`, `/mode`, `/stop`, `/reviewers`; `POST /reviewers` twice with one name → 409; the reviewer's decision shows `decided_by == "reviewer:<name>"`; `overrides: {"create": "auto"}` → 422; unknown cycle → 404; existing route `GET /health/live` still 200.
- [ ] **Step 2:** Run; fails. **Step 3:** Implement. **Step 4:** Run this file plus `tests/integration/test_control_api.py`; all pass.
- [ ] **Step 5:** Commit `Add base API and runtime`.

### Task 5: PostgreSQL store, evidence port and migration

**Files:** Create `migrations/versions/0067_base_contract.py`, `src/salience/base/postgres.py`. Modify `src/salience/base/runtime.py` (add `postgres_runtime(control, database_url, *, webhook_url=None) -> BaseRuntime`), `src/salience/api/app.py` (`create_configured_app`'s final plain-fixture branch passes `base_runtime=postgres_runtime(...)` with `BASE_NOTIFY_WEBHOOK_URL`, and starts `run_forever` from a FastAPI lifespan unless `BASE_RUNNER_ENABLED == "false"`). Test `tests/integration/test_base_postgres.py`.

**Interfaces — Produces:** `PostgresBaseStore(database_url: str)` and `PostgresEvidence(database_url: str)` implementing the Task 2 protocols. Accept `postgresql+asyncpg://` URLs by rewriting to `postgresql://`.

Tables (all with `id uuid primary key default gen_random_uuid()`, `workspace_id uuid not null references workspaces(id)`, `created_at timestamptz default now()`):
- `base_goals(spec jsonb not null, stopped boolean not null default false, revision int not null default 1)`
- `base_cycles(goal_id uuid references base_goals, state text, stage text, data jsonb, revision int, pending_approval_id uuid null)`
- `base_cycle_events(cycle_id uuid references base_cycles, seq int, kind text, summary text, detail jsonb, unique(cycle_id, seq))` plus a trigger rejecting `UPDATE`/`DELETE`
- `base_members(name text, token_sha256 text unique, unique(workspace_id, name))`. The owner has one workspace per goal; `add_member` takes the workspace from the first goal, or raises `ValueError("create a goal first")`. My call.
- `base_notifications(cycle_id uuid null, kind text, summary text, detail jsonb, delivered_at timestamptz null, attempts int default 0)`

Approvals map onto `approval_requests`: `effect_type` is `"publication"` for gate `publish`, else `"base." + gate`; `requested_by = "base-orchestrator"`; `status` as is; `request_context = {**subject, "schema_version": "salience.base-approval.v1", "base": {"cycle_id", "gate", "approver_kind", "summary", "subject_sha256", "expires_at"}}`. Read back `subject` as the context minus `schema_version` and `base`. `save_cycle` uses `UPDATE ... WHERE id = %s AND revision = %s` and raises `Conflict` on zero rows; events and notifications go in the same transaction.

`PostgresEvidence.pending_claims`: claims of the program with `verification_status = 'unverified'`, counting `claim_evidence` rows by `relation`. `verify_claims`: `UPDATE claims SET verification_status = 'verified', confidence = 0.8, provenance = provenance || jsonb_build_object('reviewed_by', %s, 'reviewed_at', now())` limited to the given ids, workspace and program.

- [ ] **Step 1:** Write `tests/integration/test_base_postgres.py` (uses `TEST_DATABASE_URL`; create a workspace and program with direct SQL, following `tests/integration/test_intelligence_repository.py`). Tests: goal round-trip; `save_cycle` with a stale revision raises `Conflict`; events come back in `seq` order and `UPDATE base_cycle_events` raises; a notify event creates a notification; approval create → resolve → second resolve raises `Conflict`; a `publish` approval row has `effect_type = 'publication'` and `request_context @> '{"ready_package_id": ...}'`; `list_due_approvals`; members; `pending_claims`/`verify_claims` against a claim inserted with one supporting `claim_evidence` row; the whole orchestrator test "approval mode walks to completed" from Task 3 run against `PostgresBaseStore` + `FakePipeline` + `InMemoryEvidence`.
- [ ] **Step 2:** Write the migration; run `DATABASE_URL=postgresql+asyncpg://salience:salience@127.0.0.1:55432/salience_test .venv/bin/python -m alembic upgrade head`; expect it to end at `0067_base_contract`. Check `alembic downgrade 0066_avatar_inventory` then `upgrade head` both succeed.
- [ ] **Step 3:** Implement `postgres.py`, `postgres_runtime`, the app wiring. **Step 4:** Run this file, `tests/integration/test_base_api.py`, `tests/integration/test_migrations.py`; all pass.
- [ ] **Step 5:** Commit `Add PostgreSQL base store and migration 0067`.

### Task 6: Let reviewed claims reach a brief

**Files:** Modify `src/salience/workflows/intelligence.py` (`_persist_claim`), `src/salience/intelligence/repository.py` (add `async def claim_status(self, claim_id: str) -> tuple[str, float]`), `src/salience/intelligence/briefs.py` (`ContentBriefAssembler.create`). Test `tests/unit/test_base_evidence_brief.py`, plus one test added to `tests/integration/test_intelligence_repository.py`.

- [ ] **Step 1:** Write unit tests for `ContentBriefAssembler.create`: with no verified claims the `brief_key` equals today's value `sha256(f"{program_id}:{opportunity_id}:{package_id}")[:32]` (compute it in the test); with verified claims the key differs, is 32 hex chars, is the same regardless of claim order, and `provenance["supersedes_brief_key"]` equals the claim-less key. Key formula: `sha256(f"{program_id}:{opportunity_id}:{package_id}:{','.join(sorted(verified_claim_ids))}")[:32]`.
- [ ] **Step 2:** Add an integration test: `record_claim` an unverified claim, set it verified with SQL, `record_claim` the same fingerprint again as unverified, then `claim_status(claim_id) == ("verified", 0.8)`.
- [ ] **Step 3:** Run; both fail. **Step 4:** Implement: `_persist_claim` returns `verification_status` and `confidence` from `claim_status` instead of from the proposal. **Step 5:** Run these plus `tests/unit -k "brief or intelligence or claim"` and `tests/integration/test_intelligence_repository.py tests/integration/test_content_brief_repository.py tests/integration/test_intelligence_control_api.py`; all pass.
- [ ] **Step 6:** Commit `Let reviewed claims reach a new brief`.

### Task 7: Local stack, live drive, docs

**Files:** Create `scripts/dev-local-stack.sh`, `scripts/dev_local_worker.py`, `scripts/drive-base-local.py`, `docs/dev/base-contract.md`. Modify `docs/dev/README.md` (one link).

- [ ] **Step 1:** `scripts/dev_local_worker.py`: build the same worker as `salience.workflows.worker.run_worker` (states and `build_deployable_worker`, without `project_host`) but without the launch-lock check. Exit with a clear message unless `SALIENCE_DEPLOYMENT_MODE == "fixture"` and the hosts of `DATABASE_URL`, `TEMPORAL_TARGET` and `MOCK_EFFECT_PROVIDER_URL` are all `127.0.0.1` or `localhost`.
- [ ] **Step 2:** `scripts/dev-local-stack.sh up|down|status [STATE_DIR]` (default `$HOME/.local/share/salience/dev`): `up` initialises and starts PostgreSQL 17 (`/opt/homebrew/opt/postgresql@17/bin`, port 55432, TCP loopback only, `unix_socket_directories=''`, `LC_ALL=en_US.UTF-8`), creates role password and databases `salience` and `salience_test`, migrates both, starts `temporal server start-dev --ip 127.0.0.1 --port 7233 --headless`, the mock provider on 8081, the dev worker, and the API on 8000 with a generated `CONTROL_PLANE_TOKEN` saved to `STATE_DIR/token` (mode 600). Pid files per process; `down` stops only those pids. Idempotent.
- [ ] **Step 3:** `scripts/drive-base-local.py STATE_DIR`: creates a workspace and program through the API, then runs one `autonomous` goal and one `approval` goal (approving each gate as owner), polling `GET /v1/base/cycles/{id}` until not `running`/`waiting` or 180 s. Prints each timeline and exits non-zero only on HTTP errors or timeout.
- [ ] **Step 4:** Bring the stack up with the script, run the drive, and paste the two timelines into `docs/dev/base-contract.md` under "What a real run does today", together with: the modes table, the gates, the routes, and how to start the stack.
- [ ] **Step 5:** Run the full base test set and the earlier sample; commit `Add local dev stack, live drive and base contract guide`.
