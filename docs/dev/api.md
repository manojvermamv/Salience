# Fixture API and CLI

Request `/openapi.json` on the running API for all routes. `/docs` and `/redoc` are off wherever the base is on, [since their scripts come from the internet](page-and-agents.md#signing-in). Routes are assembled in [app.py](../../src/salience/api/app.py). This page describes the plain fixture app that `create_configured_app` builds by default. Other modes (P0, project registry) mount different routers.

## Authentication

- Fixture routes (`/v1/jobs`, `/v1/workspaces`, `/v1/agents`, `/v1/intelligence`, `/v1/creative`, `/v1/publications`): send `Authorization: Bearer <CONTROL_PLANE_TOKEN>` and `X-Salience-Scopes` with `control:read`, `control:write` or both, comma separated. A wrong or missing token is 401; a missing scope is 403. The caller chooses its own scopes, so treat the token as full read and write access. [Scope check](../../src/salience/api/dependencies.py)
- `/v1/base`: bearer token, or the cookie of [the page](page-and-agents.md#signing-in). The control token is the owner; invited reviewers have their own tokens. See the [base contract](base-contract.md). These routes exist only when the app has a control token.
- Health routes need no token.

## Route groups

| Prefix | Scope | What it does |
| --- | --- | --- |
| `/`, `/page/...` | none | the page itself, without any data, only as `127.0.0.1` or `localhost` |
| `/health/live`, `/health/ready` | none | liveness and readiness |
| `/v1/workspaces`, `/v1/workspaces/{id}/programs` | write | create a workspace and a content program |
| `/v1/jobs/dummy`, `/v1/jobs/{id}` | write / read | start and read a dry-run job |
| `/v1/jobs/{id}/inspection`, `/audit`, `/provenance`, `/costs`, `/trace` | read | inspect a job |
| `/v1/agents`, `/v1/agents/{id}` | read | list and describe fixture agents |
| `/v1/intelligence/runs/{id}` | read | read a research run |
| `/v1/intelligence/briefs/{id}`, `/briefs/{id}/lineage` | read | read a brief |
| `/v1/creative/runs/{id}`, `/script`, `/asset`, `/package` | read | read a creative run and its outputs |
| `/v1/creative/packages/{id}/lineage` | read | package lineage |
| `/v1/creative/providers/{id}/webhooks` | signature | provider webhooks, verified by the provider adapter |
| `/v1/publications/runs/{id}`, `/runs/{id}/cancel` | read / write | read a publication run; cancel it (a stop, never a start) |
| `/v1/publishers/{id}/webhooks` | signature | publisher webhooks |
| `/v1/base/...` | bearer | goals, one-off runs, cycles, approvals, stop-all, status; see the [base contract](base-contract.md) |

Research, briefs, creative runs, publications and agent runs start only through the base. A cycle's `outputs` hold the ids to read them with the GET routes above.

## Removed routes

These start stage work outside the base and no longer exist in the fixture app (the signed-identity P0 app keeps its own legacy routers):

- `POST /v1/intelligence/runs`, `POST /v1/intelligence/schedules`, `POST /v1/intelligence/opportunities/{opportunity_id}/briefs`
- `POST /v1/creative/runs`
- `POST /v1/publications/requests`, `POST /v1/publications/schedules`
- `POST /v1/agents/{agent_id}/runs`

The one exception is hosted creative project jobs (`/v1/creative/programs/{program}/jobs/...`, `/v1/creative/project/...`; see [creative projects](creative-projects.md)). They are opt-in, owner-token only, and start work outside the base.

## Dry-run job

```bash
curl -s -X POST "$BASE/v1/jobs/dummy" -H "Authorization: Bearer $TOKEN" -H 'X-Salience-Scopes: control:write' -H 'Content-Type: application/json' -d '{"dry_run": true, "idempotency_key": "demo-1"}'
```

The 202 response carries a job ID. Poll `GET /v1/jobs/{id}` with `control:read` until it reports `succeeded`. [Runnable examples](../../examples/README.md)

## CLI

`content` ([cli.py](../../src/salience/cli.py)) calls the same API. Set `SALIENCE_CONTROL_URL` (default `http://127.0.0.1:8000`) and `CONTROL_PLANE_TOKEN`; scopes default to `control:read,control:write` (`SALIENCE_CONTROL_SCOPES`).

```bash
content jobs start-dummy --dry-run --idempotency-key demo-1
```

To start work, use `content base` ([base_cli.py](../../src/salience/base_cli.py)): `open` for [the page](page-and-agents.md), `make`, `status` and `stop-all` without any id, `mcp` for an AI agent, `goal create|show|cycles|mode|stop|start`, `goals`, `run`, `cycle start|show|resume|end`, `approvals`, `approval show|decide`, `stop-all`, `status`, `notifications` and `reviewer add`. Every command prints JSON; add `--help` for flags. A worked example is in the [base contract](base-contract.md#driving-the-base-from-the-command-line).

Read commands for what a cycle produced: `intelligence inspect|inspect-brief|resume-brief`, `creative inspect`, `package-lineage`, plus `jobs inspect`, `publication` and `agents`. Run `content <group> --help`. The Python client is `salience.sdk.SalienceClient` ([client.py](../../src/salience/sdk/client.py)); its `base` property is the typed base client ([base.py](../../src/salience/sdk/base.py)).
