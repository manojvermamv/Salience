# Fixture API and CLI

Open `/docs` on the running API for interactive documentation, or request `/openapi.json`. Routes are assembled in [app.py](../../src/salience/api/app.py). This page describes the plain fixture app that `create_configured_app` builds by default. Other modes (P0, project registry) mount different routers.

## Authentication

- Fixture routes (`/v1/jobs`, `/v1/workspaces`, `/v1/agents`, `/v1/intelligence`, `/v1/creative`, `/v1/publications`): send `Authorization: Bearer <CONTROL_PLANE_TOKEN>` and `X-Salience-Scopes` with `control:read`, `control:write` or both, comma separated. A wrong or missing token is 401; a missing scope is 403. The caller chooses its own scopes, so treat the token as full read and write access. [Scope check](../../src/salience/api/dependencies.py)
- `/v1/base`: bearer token only. The control token is the owner; invited reviewers have their own tokens. See the [base contract](base-contract.md). These routes exist only when the app has a control token.
- Health routes need no token.

## Route groups

| Prefix | Scope | What it does |
| --- | --- | --- |
| `/health/live`, `/health/ready` | none | liveness and readiness |
| `/v1/workspaces`, `/v1/workspaces/{id}/programs` | write | create a workspace and a content program |
| `/v1/jobs/dummy`, `/v1/jobs/{id}` | write / read | start and read a dry-run job |
| `/v1/jobs/{id}/inspection`, `/audit`, `/provenance`, `/costs`, `/trace` | read | inspect a job |
| `/v1/agents`, `/v1/agents/{id}`, `/v1/agents/{id}/runs` | read / write | list, describe and run fixture agents |
| `/v1/intelligence/runs`, `/runs/{id}` | write / read | start and read a research run |
| `/v1/intelligence/schedules` | write | create a research schedule |
| `/v1/intelligence/opportunities/{id}/briefs`, `/briefs/{id}`, `/briefs/{id}/lineage` | write / read | create and read briefs |
| `/v1/creative/runs`, `/runs/{id}`, `/script`, `/asset`, `/package` | write / read | start a creative run and read its outputs |
| `/v1/creative/packages/{id}/lineage` | read | package lineage |
| `/v1/creative/providers/{id}/webhooks` | signature | provider webhooks, verified by the provider adapter |
| `/v1/publications/requests`, `/schedules`, `/runs/{id}`, `/runs/{id}/cancel` | write / read | governed publication |
| `/v1/publishers/{id}/webhooks` | signature | publisher webhooks |
| `/v1/base/...` | bearer | goals, cycles, approvals; see the [base contract](base-contract.md) |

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

Other groups: `jobs inspect`, `intelligence`, `creative`, `publication`, `agents` and `cycles`. Run `content <group> --help`. The Python client is `salience.sdk.SalienceClient` ([client.py](../../src/salience/sdk/client.py)).
