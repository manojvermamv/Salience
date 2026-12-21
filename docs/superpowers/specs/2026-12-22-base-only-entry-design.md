# The base as the only way in

Branch: `feat/base-contract`. Second design from the fresh base audit; the first (safety fixes, panic stop, qualification freeze) is built.

## Why

The owner's goal is one base that every goal runs on, fully automated or human-driven, with everything else on top of it. Today the fixture app still mounts routes that start research, briefs, creative runs, publications, schedules and agent runs directly, with the same token and no goal, gate, budget, timeline or stop. Anything started there is invisible to the panic stop and the status read. The owner decided: remove those routes, and let one-off work run through the base instead. All other choices below were delegated to Claude and are marked *Claude's pick*.

## Goals

1. In the fixture app, nothing starts research, a brief, a creative run, a publication, a schedule or an agent run except the base.
2. One-off work ("research this once", "make one video") runs through the base: one call creates a single-use goal and starts its cycle, with the same gates, budget, timeline, stop and status as any goal.
3. A person can drive the base from the command line (`content base ...`) until a UI exists: create goals and one-off runs, see cycles and timelines, answer approvals (including per-claim rejection), stop, stop everything, and read status.
4. The Python SDK exposes the same base operations, typed; the removed operations are gone from it.
5. Docs and examples show the base path only.
6. A person can find and read what a cycle produced (its research run, brief, creative run, package, publication) and list a workspace's goals and a goal's cycles.

## Non-goals

- The signed-identity (P0) app and its frozen legacy routers (`create_p0_app` passes `legacy_*_router` into `create_app`). They keep working unchanged; merging the v4 goal system with the base is a later decision.
- Base schedules (recurring cycles). Removing the schedule routes leaves no recurring runs until a base schedule design exists; `docs/remaining-work.md` says so.
- Starting a cycle from an existing brief or package (skipping research). One-off runs always start at research. Follow-up if needed.
- A UI.
- Local creative projects (`content creative project ...`, `render-local`, `verify-review`, avatars). They work on local files and are not stage routes.
- Hosted creative project jobs (*Claude's pick*): `hosted_router` (`POST /v1/creative/programs/{program}/jobs/{job_id}/submit|resume`, mounted only with `SALIENCE_PROJECT_ROOT`) and the injected `ProjectJobs` bridge (`POST /v1/creative/project/jobs/{id}/run`). They do start creative work outside the base, so they are an explicit, documented exception to goal 1 for now: they are opt-in, owner-token only, carry their own approval and attestation fields, and serve the separate local-project product. `docs/remaining-work.md` gets "Hosted creative project jobs start work outside the base; bring them under it or retire them." The no-removed-route test lists them as allowed.

## Anti-goals

- A route, CLI command or SDK method that still starts stage work outside the base.
- Breaking the P0 app, provider webhooks, or the single-host smoke check.
- A one-off run that behaves differently from a goal's cycle (different gates, no budget, not visible to stop-all/status).

## Approaches

**Removal: delete, no switch** (owner's pick). Rejected: keeping the routes behind a setting (the bypass would still exist).

**One-off runs: `max_cycles` on the goal plus a one-call route** (*Claude's pick*). `GoalSpec` gains `max_cycles: int | None` (None = unlimited, ≥ 1 otherwise); starting a cycle beyond it is refused. `POST /v1/base/runs` creates a goal with `max_cycles = 1` and starts its cycle. Rejected: a separate "run" entity (duplicates goals, cycles, gates and status); a CLI-only shortcut (a UI would need it in the API).

**Human-driven interface: a `content base` CLI over a typed SDK client** (*Claude's pick*). Rejected: documenting curl calls (error-prone for a person in a hurry, especially stop-all).

## Design

### 1. What is removed from the fixture app

Write routes that start stage work:

| Route | Module |
| --- | --- |
| `POST /v1/intelligence/runs` | `api/routes/intelligence.py` |
| `POST /v1/intelligence/schedules` | `api/routes/intelligence.py` |
| `POST /v1/intelligence/opportunities/{opportunity_id}/briefs` | `api/routes/intelligence.py` |
| `POST /v1/creative/runs` | `api/routes/creative.py` |
| `POST /v1/publications/requests` | `api/routes/publication.py` |
| `POST /v1/publications/schedules` | `api/routes/publication.py` |
| `POST /v1/agents/{agent_id}/runs` | `api/routes/agents.py` |

Kept: every GET (run, brief, lineage, script, asset, package views), provider and publisher webhooks, `POST /v1/publications/runs/{job_id}/cancel` (a stop, never a start), `POST /v1/workspaces` and `POST /v1/workspaces/{workspace_id}/programs` (setup), `POST /v1/jobs/dummy` and job reads (smoke check), `GET /v1/agents` and `GET /v1/agents/{agent_id}`.

`create_app` keeps its `legacy_*_router` parameters so `create_p0_app` is unchanged; when a legacy router is passed it is mounted instead of the fixture router exactly as today.

The `ControlPlane` methods the base uses (`start_intelligence`, `start_content_brief`, `start_creative`, `start_publication`, cancels, reads) stay; only the HTTP routes go. Control-plane methods that only the removed routes used (schedule creation, agent run invocation through the route) stay in place if other code or tests use them, and are otherwise removed — the builder checks each.

### 2. One-off runs

- `GoalSpec.max_cycles: int | None = None`, `ge=1` when set. Stored in the goal spec JSON (no migration).
- `Orchestrator.start_cycle` counts the goal's cycles (`store.list_cycles(goal_id)`); when `max_cycles` is set and reached it refuses with "This goal has used all its cycles." (422 through the existing error mapping).
- `POST /v1/base/runs` (owner): body = the `GoalSpec` fields except `max_cycles` (forced to 1). Response: `{"goal": <goal view>, "cycle": <cycle view>}` with status 202. Same validation as `POST /v1/base/goals`.
- A finished one-off goal stays in the goal list; stop-all and status treat it like any goal (it has no running cycle after it finishes).

### 2a. Video intent (*Claude's pick*: carried, not dropped)

- `GoalSpec.video_intent: VideoIntent | None = None` (the existing `VideoIntent@v1` model from `salience.intelligence.video_intent`), stored in the goal spec JSON.
- The orchestrator's research step passes it to `ControlPlane.start_intelligence(video_intent=...)` (the parameter already exists). Nothing else changes: the brief carries it, and the creative step returns its `production_plan` as today (and, in fixture mode, is refused with `video_intent_production_unavailable`, which the cycle reports as a hold).
- `POST /v1/base/runs`, `content base run --video-intent-json FILE` and the SDK accept it. `docs/dev/creative-projects.md` §10 and the `fixture-api.sh video-brief` example move to the base path; the person reads the production plan from the creative run via the cycle's outputs (2b).

### 2b. Reading what a cycle produced (*Claude's pick*)

- The cycle view (route JSON, SDK model, `content base cycle show`) gains `outputs`: an object with whichever of `research_job_id`, `opportunity_id`, `brief_id`, `creative_job_id`, `ready_package_id`, `publication_job_id` the cycle has recorded. Ids are fine in this structured field; timeline summaries still never carry ids. Each id is usable with the kept GET routes and read CLI commands.
- Timeline entries in the cycle view also gain `detail` (the event detail already stored), so who decided, which claims were kept or turned down, and spend lines are visible.

### 2c. Listing (*Claude's pick*)

- `GET /v1/base/goals?workspace_id=` (owner or reviewer): the workspace's goals, newest first, as goal views; unknown workspace → empty list (this is a browse, not a panic read).
- `GET /v1/base/goals/{goal_id}/cycles` (owner or reviewer): the goal's cycles, newest first, as cycle views without timelines (state, stage, outputs, pending approval).
- SDK methods and CLI commands `content base goals --workspace-id` and `content base goal cycles GOAL_ID`. No paging yet (`docs/remaining-work.md`).

### 2d. Schedules already created (*Claude's pick*)

Removing the schedule routes does not delete Temporal schedules made earlier through them; they would keep starting runs that stop-all and status cannot see. `docs/dev/base-contract.md` gets a short "after upgrading" note: list them with `temporal schedule list --address 127.0.0.1:7233` and delete each with `temporal schedule delete --schedule-id ID`. The local stack keeps Temporal state in `$STATE_DIR/temporal.db`, so this is a one-time step per machine. Runs already started finish on their own (fixture work is offline). No code cleanup command.

### 3. SDK

- New typed client methods on the existing SDK client (`src/salience/sdk/client.py`) for the base: create goal, list goals, get goal, list a goal's cycles, set mode, stop goal, start goal, start cycle, get cycle, resume, end, create one-off run (with optional video intent), list approvals, get approval, decide (with `rejected_claim_ids`), stop-all, status, list notifications, add reviewer. Return types are pydantic models defined next to the existing SDK view models, matching the route JSON.
- Remove the SDK methods whose routes are removed.

### 4. CLI

`content base` with subcommands (all print JSON by default, matching the existing CLI style):

| Command | Does |
| --- | --- |
| `goal create --workspace-id --program-id --niche [--mode] [--max-cycle-spend-micros] [--creative-budget-id] [--max-cycles]` | Create a goal |
| `goals --workspace-id`, `goal show GOAL_ID`, `goal cycles GOAL_ID`, `goal mode GOAL_ID MODE`, `goal stop GOAL_ID`, `goal start GOAL_ID` | Goal operations |
| `run --workspace-id --program-id --niche [--mode] [--video-intent-json FILE] ...` | One-off run |
| `cycle start GOAL_ID`, `cycle show CYCLE_ID`, `cycle resume CYCLE_ID`, `cycle end CYCLE_ID` | Cycle operations; `show` prints the timeline and outputs |
| `approvals [--status]`, `approval show ID`, `approval decide ID --approve/--reject --reason [--reject-claim CLAIM_ID ...]` | Approvals; decide reads the current digest itself |
| `stop-all --workspace-id --reason` | Panic stop |
| `status --workspace-id` | Plain status |
| `notifications`, `reviewer add NAME` | |

Remove CLI commands whose routes are removed: `intelligence start|schedule|brief`, `creative start`, `publication start|schedule`, `agents run`. Keep read/inspect commands.

### 5. Docs, examples, tests

- `docs/dev/api.md` and `docs/dev/base-contract.md`: base routes and CLI; removed routes listed once as removed. `README.md` and `examples/` (`fixture-api.sh`) use the base path. `docs/remaining-work.md`: base schedules, starting from an existing brief, P0 merge.
- Tests that exercise the removed fixture routes are deleted, or rewritten to the base path when they cover behaviour the base still needs; tests that exercise the P0 legacy routers are untouched. A new test asserts the fixture app has no route among the removed ones (method + path), so a reintroduction fails.

## Constraints

- Python 3.13, `mypy --strict` stays clean on `salience.base` and `salience.api.routes.base`; extend the strict override to `salience.sdk.client` and the new CLI module.
- Fixture mode only; effects stay disabled. No migration needed.
- Base regression set and the P0/legacy tests stay green; the single-host smoke path (`/v1/jobs/dummy`) is unchanged.
- Live drive on the local stack: a one-off run through the CLI (with and without video intent), reading its outputs with the kept read commands, an approval through the CLI including a per-claim rejection, `content base goals`/`goal cycles`, `content base stop-all` and `status`; and the removed routes return 404/405.

## Left to the builder

- Exact SDK model names and CLI flag spellings beyond those given.
- Which control-plane helpers become unused and can go.
- Whether to split the read routes into their own modules or keep them in place with the write handlers deleted (prefer deleting handlers in place).
