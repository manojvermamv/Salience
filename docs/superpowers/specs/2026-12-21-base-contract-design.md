# Salience base contract — design

**Date:** 2026-12-21 · **Branch:** `feat/base-contract` · **Status:** approved in conversation by the owner; builder calls are marked "my call".

## Intent and why

Salience should run a whole content cycle with nobody touching it, or with a person deciding at each step, on the same machinery. People stop trusting autonomous systems when they are surprised, cannot stop them, cannot see why something happened, or are nagged for approvals that do not matter. The base exists so that every later feature inherits one answer to "who decided this, and could a person have decided it instead?"

"The base" is six things: identity and roles, goal, operating mode, approval, orchestration, and the record (events, stop, notifications). Creative projects, avatars, platform adapters, scheduling, learning, experiments and any UI are built on top and must go through these six.

## What exists today (verified on a local stack, 2026-12-21)

- Research, brief, creative and publication are separate Temporal workflows, each started by its own API call through the `ControlPlane` protocol (`src/salience/api/dependencies.py`). Nothing chains them.
- Operating modes appear only in the blueprint. Approval differs per stage: goal baseline is human-only, the creative package is stamped `approved` by code, publication needs an `approval_requests` row that only tests create.
- On a live fixture stack a research run succeeds and creates a brief, but the creative stage is always denied (`missing_claim_links,missing_evidence_links`). Claims are always stored `unverified`, nothing can review them, and the brief is written before any review could happen. Tests pass because they seed briefs directly.
- Notifications exist only as interfaces plus a fixture sink. Identity is a bearer token with a scopes header; there is no owner or reviewer.
- The worker refuses to start outside its container launch lock, so there is no way to run the stack for development on a plain machine.

## Goals

1. One approval request type used at every gate, answerable by a person, a rule, or an AI reviewer, recorded the same way.
2. An operating mode on the goal that decides which kind of approver may answer each gate and how far a cycle may go.
3. One orchestrator that carries a cycle through every stage and pauses only on an open approval.
4. An evidence gate so a real research run can legitimately feed the creative stage.
5. One owner plus optional invited reviewers.
6. A notification outbox with one real channel.
7. Every base action reachable through the API, so a UI can be built on top without new back-end concepts.
8. A documented way to run the fixture stack on a developer machine without Docker.

## Non-goals

A user interface; schedules and cadence (a scheduler calls "start cycle" later); multiple teams or tenants; a real model provider; real platform publishing; changes to the V4 cycle, P1 recovery or qualification machinery; splitting the existing branch.

## Anti-goals

- A mode that silently skips a safety rule.
- An AI reviewer that can approve something a rule rejected, or approve its own proposal without that being visible in the record.
- A cycle that waits forever, or that acts after its approval expired.
- An event a person cannot understand without reading code.

## Constraints

- Reuse PostgreSQL, Temporal, FastAPI and the existing `ControlPlane`. No new services or dependencies.
- Reuse the canonical `approval_requests` table; the publication stage already reads it.
- Fixture mode only; external effects stay disabled. Additive migration `0067`.
- Existing tests must keep passing.

## Approaches considered

**A. Step machine in PostgreSQL that drives the existing `ControlPlane` (chosen, my call).** A cycle row holds its stage and data; `advance(cycle_id)` is idempotent and re-entrant; each stage is already a durable Temporal workflow with its own idempotency key. Works identically against the in-memory and Temporal control planes, so it is testable without services and demonstrable on localhost. Trade-off: a second, small orchestration layer beside Temporal.

**B. A parent Temporal workflow that runs the stages as children and waits on approval signals.** Closest to the blueprint's "Temporal owns orchestration". Trade-off: the stage workflows are started through API-side bookkeeping (`CanonicalJobStore`, idempotency rows) that a parent workflow would have to duplicate or refactor, and it cannot run against the in-memory control plane. Right destination later; too invasive for the base slice.

**C. A client-side script that calls the stage APIs in order.** Cheapest. Rejected: no durable state, no approvals, nothing for a UI to read.

The owner handed over the how; A is built so that B can replace the runner later without changing the API or the records.

## Design

### Roles

- **Owner:** whoever holds `CONTROL_PLANE_TOKEN`. Can do everything.
- **Reviewer:** invited by the owner (`base_members` row, random token shown once, stored as SHA-256). Can read cycles and decide approvals. Cannot create goals, change mode, stop, or invite.
- Automated approvers are recorded as actors `rule:<name>` and `ai:<reviewer id>`.

### Gates

| Gate | Asked when | What is approved |
| --- | --- | --- |
| `evidence` | research produced claims | marking the listed claims as verified |
| `create` | a brief with verified claims exists | spending on creative work for that brief |
| `publish` | a ready package exists and a publish target is set | publishing that package to that account |

Starting a cycle is itself an owner action and is recorded as such; it is not a separate request. A denied or failed stage is not a gate either: see "When a stage is denied or fails".

### Operating modes

| Mode | Runs through | Who may answer gates |
| --- | --- | --- |
| `research_only` | research | nobody is asked; the cycle ends with proposed claims |
| `draft` | creative (ready package) | automated; never publishes |
| `approval` | publish | a person at every gate |
| `sandbox_publish` | publish, only to a target with `sandbox: true` | automated |
| `autonomous` | publish | automated |

New goals default to `draft`. A goal may carry per-gate overrides, and an override may only tighten (`auto` → `person`), never loosen.

"Automated" means: rules run first; if any rule rejects, the request is rejected and the AI reviewer is not consulted. If rules pass, the AI reviewer gives `approve`, `reject` or `escalate` with a reason. `escalate`, an error, or malformed output turns the request into a person request and notifies the owner. In fixture mode the AI reviewer is a labelled fixture that approves; a real model sits behind the same `AIReviewer` protocol (my call: no real provider is wired here).

### When a stage is denied or fails

The cycle is parked as `held` with the stage's own reason in plain words and the owner is notified. A held cycle waits on nothing timed. The owner may `resume` it (the stage runs again under a new attempt number) or `end` it. Each stage may be resumed at most three times.

### Rules no mode can switch off

- **Stop:** a stopped goal creates no requests and starts no stages; open requests are cancelled.
- **Evidence:** creative work never starts without at least one verified claim on the brief.
- **Spend:** a goal has `max_cycle_spend_micros` (default 0). With 0, creative runs are dry runs.
- **Expiry:** a person request expires after `approval_ttl_seconds` (default 86400). Expiry puts the cycle on hold; it never approves.
- **Binding:** a decision applies to the exact request and subject digest; a changed subject needs a new request.
- **Record:** every transition appends an event with a one-sentence plain-language summary.

### Orchestrator

Stages: `research → evidence gate → brief → create gate → creative → publish gate → publication → done`. Terminal states: `completed`, `ended_at_ceiling` (mode limit reached), `held` (expired approval, or a denied or failed stage; resumable by the owner), `rejected`, `stopped`, `failed`.

`advance(cycle_id)` reads the cycle under a row lock, does at most one stage step, appends events, and returns. A runner task in the API process calls it for runnable cycles every few seconds; deciding an approval calls it immediately. Stage calls use idempotency keys derived from the cycle id and stage, so a crash between "started" and "recorded" repeats safely.

### Evidence gate inside the pipeline (two small changes to existing code)

1. Approving the `evidence` gate sets the listed claims to `verified` and records who reviewed them in the claim's provenance.
2. The claims activity returns each claim's stored status, so a reviewed claim counts on the next run.
3. A brief built with verified claims gets its own key (the existing key plus a digest of the verified claim ids), so it is a new immutable brief instead of the frozen claim-less one. My call: key suffix rather than a version bump, because versions cannot be assigned deterministically inside an activity.

The orchestrator then runs the brief stage again and uses the brief that carries claims.

### Notifications

`base_notifications` outbox written in the same transaction as the event that causes it (request opened for a person, request expired, cycle held, cycle finished). The runner delivers with bounded retries. Channels: `log` (always) and `webhook` (`BASE_NOTIFY_WEBHOOK_URL`, https or loopback http only). Payloads carry ids and summaries, never tokens.

### API (`/v1/base`)

`POST /goals` · `GET /goals/{id}` · `POST /goals/{id}/mode` · `POST /goals/{id}/stop` · `POST /goals/{id}/cycles` · `GET /cycles/{id}` (state plus timeline) · `POST /cycles/{id}/resume` · `POST /cycles/{id}/end` · `GET /approvals?status=` · `GET /approvals/{id}` · `POST /approvals/{id}/decision` · `POST /reviewers` · `GET /notifications`.

Owner authenticates with the control token; reviewers with their own token.

### Storage

Migration `0067_base_contract`: `base_goals`, `base_cycles`, `base_cycle_events` (append-only), `base_members`, `base_notifications`. Approvals live in `approval_requests` with `request_context.schema_version = "salience.base-approval.v1"`; the `publish` gate writes the row the publication stage already expects. Every store has an in-memory twin.

### Local development stack

`scripts/dev-local-stack.sh up|down|status` starts PostgreSQL and Temporal's dev server on loopback, runs migrations, and starts the mock provider, a fixture worker and the API. `scripts/dev_local_worker.py` registers the same workflows as the container worker without the launch lock; it refuses to run unless the mode is `fixture` and every endpoint is loopback.

## Testing

- Unit: mode policy table, tighten-only overrides, rule-before-AI ordering, escalation, expiry, stop, digest binding, orchestrator end to end against the in-memory control plane in every mode.
- Integration (PostgreSQL): migration, stores, approval rows, claim verification, brief key change.
- API: every route, owner versus reviewer permissions.
- Live: `scripts/drive-base-local.py` runs an `autonomous` cycle and an `approval` cycle against the local stack and prints each timeline.

## Calls made after the builder check (mine, not the owner's)

1. A goal references an existing workspace, content program, creative budget and publisher account; it creates none of them. Connecting accounts is setup that sits on top. `sandbox` is a flag the owner sets on the goal's publish target.
2. The second brief run uses the existing "brief for a selected opportunity" call; the orchestrator uses whichever brief id that run returns. The earlier claim-less brief is left as it is.
3. Base approval rows are not tagged with the P1 effect-approval schema, so the P1 database guard ignores them and the base never uses the production publication path. Statuses: `pending`, `approved`, `rejected`, `expired`, `cancelled`. Expiry time, gate, cycle and subject digest live in `request_context`.
4. Base routes are mounted only on the plain fixture app. The owner needs no scopes header there. Reviewer tokens are not offered when the signed-identity boundary is active. Decisions record `owner` or `reviewer:<name>`.
5. With `max_cycle_spend_micros` above 0 the creative run is a real run and must carry the goal's `creative_budget_id`; the existing budget tables do the reserving. The base only refuses a real run without a budget.
6. One API process runs the runner. `advance` saves with a revision check, so a second runner loses the race harmlessly. Tests call the tick directly.
7. Stop lets a stage already running finish, starts nothing new, cancels open requests, and cancels an in-flight publication through the existing cancel call.
8. Evidence under automation: a rule requires at least one supporting evidence link and no contradicting link per claim; then the AI reviewer decides. In fixture mode that reviewer is a labelled stand-in that approves, and the record says `ai:fixture-approver`. This is acceptable only because nothing leaves the machine in fixture mode; a real deployment needs a real reviewer before `autonomous` is offered.
9. `research_only` ends as `ended_at_ceiling`. A mode change applies to gates opened afterwards.
10. `base_cycle_events` is append-only by trigger. Every base table carries `workspace_id`.

## Left to the builder

Module layout inside `src/salience/base/`, exact SQL, runner interval, event wording, and how far the live publish step can go with fixture accounts (report honestly where it stops).
