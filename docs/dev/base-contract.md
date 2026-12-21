# The base contract

The base is the part of Salience every other feature goes through: who is acting, what the goal is, how much the system may decide alone, who approved each step, and a record a person can read. It runs one content cycle from research to publication with nobody touching it, or with a person deciding at each gate, on the same machinery. [Design](../superpowers/specs/2026-12-21-base-contract-design.md) · [Plan](../superpowers/plans/2026-12-21-base-contract.md)

Fixture mode only. Nothing here enables external effects.

## Operating modes

A goal carries one mode. New goals default to `draft`.

| Mode | Runs through | Who answers the gates |
| --- | --- | --- |
| `research_only` | research | nobody is asked |
| `draft` | creative | automated; never publishes |
| `approval` | publication | a person at every gate |
| `sandbox_publish` | publication, only to a target marked `sandbox` | automated |
| `autonomous` | publication | automated |

A goal can force a person onto any single gate with `overrides`, for example `{"create": "person"}`. An override can only tighten.

"Automated" means the safety rules run first and can reject on their own; only then is the AI reviewer asked. If the reviewer errors or is unsure, the request goes to a person. In fixture mode the reviewer is a stand-in that approves and is recorded as `ai:fixture-approver`. Connect a real reviewer before offering `autonomous` outside a fixture.

## Gates

| Gate | Asked when | Approves |
| --- | --- | --- |
| `evidence` | research proposed claims nobody has checked | marking those claims verified |
| `create` | a brief with verified claims exists | creative work for that brief |
| `publish` | a ready package and a publish target exist | publishing that package to that account |

Evidence belongs to the claim, not the cycle. When a later cycle on the same program finds no unchecked claims, a goal whose evidence gate is answered by a person still asks a person to re-check any verified claim that only an automated reviewer (or the research step itself) approved. Those claims are also added to any evidence request a person answers, next to the new claims, and a request an automated reviewer decided is never reused for a person gate. Otherwise the cycle goes on to the brief, and its timeline names who checked the claims, for example "The research claims were already checked by owner."

## What no mode can switch off

- Stopping a goal cancels open requests and starts no further stage.
- Creative work never starts from a brief without a verified claim.
- A spending limit of zero means dry runs only. A real run needs a budget.
- A request to a person expires (default 24 hours). Expiry parks the cycle; it never approves.
- A decision is tied to the exact thing that was shown. If it changed, the decision is refused.
- Every step writes one plain-language line to the cycle's timeline.

## When a stage is refused or fails

The cycle is parked as `held` with the reason, and the owner is notified. The owner can resume it (up to three times per stage) or end it.

- A stage that is still running 15 minutes after it started is held with "The <step> step has not finished after 15 minutes." (a publication that overruns is cancelled first). A step whose earlier run is still going cannot be resumed; if it never stops, end the cycle and start a new one. If the earlier run has succeeded by then, resuming uses its result; otherwise resuming starts the step again under a new attempt.
- If moving a cycle forward fails with an internal error three times in a row, the background runner parks it as `held` ("This cycle hit an internal error and was parked.", with the error in the event detail). One failing cycle never stops the runner from moving the others.
- If the goal's mode is changed so that it no longer reaches the next stage or gate, the cycle ends at the ceiling with "This goal's mode no longer includes this step." before opening that gate or starting that stage. A stage already running is left to finish.

## People

- **Owner:** holds `CONTROL_PLANE_TOKEN`. Can do everything.
- **Reviewer:** invited by the owner with `POST /v1/base/reviewers`. The token is shown once and stored only as a hash. A reviewer can read cycles and decide requests, nothing else.

## API

All routes are under `/v1/base` and take `Authorization: Bearer <token>`.

| Route | Who | Purpose |
| --- | --- | --- |
| `POST /goals` | owner | create a goal for an existing workspace and program |
| `GET /goals/{id}` | any | read it |
| `POST /goals/{id}/mode` | owner | change mode or overrides |
| `POST /goals/{id}/stop` | owner | stop the goal and its cycles |
| `POST /goals/{id}/cycles` | owner | start a cycle |
| `GET /cycles/{id}` | any | state and timeline |
| `POST /cycles/{id}/resume`, `/end` | owner | act on a parked cycle |
| `GET /approvals?status=pending` | any | requests waiting for someone |
| `GET /approvals/{id}` | any | one request, with the `subject_sha256` a decision must echo |
| `POST /approvals/{id}/decision` | any person | `{"action": "approve" or "reject", "reason", "subject_sha256"}` |
| `POST /reviewers` | owner | invite a reviewer |
| `GET /notifications` | owner | what was sent |

Ids are UUIDs: a malformed or unknown id is a 404, and a goal whose workspace, program or budget id is not a UUID, or whose workspace or content program does not exist (or whose program belongs to another workspace), is refused with 422. The base routes exist only when the app has a control token. A decision or a new cycle that was saved is reported as saved even if moving the cycle forward afterwards fails; the runner retries it.

Set `BASE_NOTIFY_WEBHOOK_URL` (https, or http on loopback) to have notifications posted to a webhook as well as logged. Set `BASE_RUNNER_ENABLED=false` to stop the background runner that moves cycles forward.

## Run it on a Mac without Docker

Needs Homebrew `postgresql@17` and `temporal`, and the project installed in `.venv` with Python 3.13 (`uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python -e '.[dev]' greenlet`).

```bash
scripts/dev-local-stack.sh up
```

```bash
.venv/bin/python scripts/drive-base-local.py
```

```bash
scripts/dev-local-stack.sh down
```

`up` starts PostgreSQL, Temporal's dev server, the mock provider, a fixture worker and the API on loopback, migrates the `salience` and `salience_test` databases, and keeps state in `~/.local/share/salience/dev` (created with mode 700; pass another directory as the second argument). PostgreSQL uses password auth (scram-sha-256, user and password `salience`) on loopback only; a data directory made by an older version of the script with trust auth keeps working. `PG_PORT`, `TEMPORAL_PORT`, `MOCK_PORT` and `API_PORT` override the default ports (55432, 7233, 8081, 8000), and `PG_BIN` the PostgreSQL binaries. `down` signals only processes the script started: each pid file records the process start time, and a pid whose process is gone or has a different start time is reported as stale and left alone.

The worker it starts ([dev_local_worker.py](../../scripts/dev_local_worker.py)) skips the container launch lock, so it checks its environment first and exits with code 2 and a one-line reason unless all of these hold:

- `SALIENCE_DEPLOYMENT_MODE` is `fixture`, and `SALIENCE_EFFECTS_ENABLED` is unset or `false`.
- Every host in `DATABASE_URL`, and any `hostaddr`, is `127.0.0.1`, `localhost` or `::1`, and the URL names no `service`. `PGHOST`, `PGHOSTADDR`, `PGSERVICE` and `PGSERVICEFILE` are not set.
- `TEMPORAL_TARGET` and `MOCK_EFFECT_PROVIDER_URL`, and `OBJECT_STORE_ENDPOINT` when set, point at a loopback host.
- `RESEARCH_RSS_FEED_URLS` and `RESEARCH_RSS_SEARCH_URLS` are empty.

`drive-base-local.py` exits 1 unless both cycles end `completed`, and prints which one did not and its last timeline line.

To run the tests against the same services:

```bash
export TEST_DATABASE_URL=postgresql://salience:salience@127.0.0.1:55432/salience_test TEST_TEMPORAL_TARGET=127.0.0.1:7233 SALIENCE_DEPLOYMENT_MODE=fixture
```

```bash
.venv/bin/python -m pytest -q tests/unit/test_base_*.py tests/integration/test_base_*.py
```

## What a real run does today

Recorded on 2026-12-21 against the local stack, one program, spending limit zero, no publish target.

An `approval` goal, with the owner approving each request:

```text
16:10:05  A new cycle started.
16:10:05  The research step started.
16:10:06  Research finished.
16:10:06  Waiting for a person to check the research claims.
16:10:07  The evidence check was approved.
16:10:07  The brief step started.
16:10:08  The brief is written.
16:10:08  Waiting for a person to allow the video to be made.
16:10:09  The go-ahead to create was approved.
16:10:09  The creative step started.
16:10:10  The script passed its checks. Nothing was produced because this goal's spending limit is zero.
```

Then an `autonomous` goal on the same program, with nobody involved:

```text
16:10:11  A new cycle started.
16:10:11  The research step started.
16:10:12  Research finished.
16:10:12  No new claims needed checking.
16:10:12  The brief step started.
16:10:14  The brief is written.
16:10:14  The go-ahead to create was approved.
16:10:14  The creative step started.
16:10:16  The script passed its checks. Nothing was produced because this goal's spending limit is zero.
```

This run was recorded before the evidence-gate wording changed: the "No new claims needed checking." line now names who checked the claims, as described under [Gates](#gates).

### Where a real run stops, and why

- **Creative output.** The fixture API refuses real creative runs ("non-dry-run creative effects require an explicitly enabled worker policy"). That guard is deliberate and the base does not work around it. A goal with a spending limit above zero is parked with that reason.
- **Publication.** With no real creative run there is no ready package, so the publish gate and publication stage have not run against the live stack. They are covered by tests against stand-in pipeline stages and by a database test that the publish approval row matches what the publication stage looks up.
- **Evidence quality.** The research stage's offline sources are untrusted. In fixture mode the stand-in reviewer still approves the claim, which is acceptable only because nothing leaves the machine.

## Not in the base

A user interface, schedules, multiple teams, a real model provider, real platform publishing, and account or budget setup. Each of these sits on top and uses the routes above.
