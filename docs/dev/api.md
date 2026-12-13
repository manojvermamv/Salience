# Fixture API and CLI

On the Docker host, open `/docs` at the address printed by the launcher for interactive documentation or request `/openapi.json` for the schema. Use the port selected at initial setup. When connecting through a reverse proxy, include the configured prefix in the client URL. [Self-hosting](self-hosting.md) · [API assembly](../../src/salience/api/app.py)

## Health and authentication

- `GET /health/live` returns `{"status":"ok"}`. The single-host Compose overlay checks this route.
- `GET /health/ready` returns `{"status":"ready"}` in this fixture. Consult [Compose startup checks](self-hosting.md#start-from-a-clean-checkout) for dependency health.
- On `GET /v1/agents`, include `Authorization: Bearer <fixture-token>` and `X-Salience-Scopes: control:read`. Use the token in your private `deployment.env`. An absent or invalid token returns HTTP 401. A valid token without the required scope returns 403. [Health routes](../../src/salience/api/routes/health.py) · [Scope enforcement](../../src/salience/api/dependencies.py)

A holder of the fixture token can supply either scope in the request header. Treat the token as granting fixture read and write access and share it only with authorized operators. [Scope enforcement](../../src/salience/api/dependencies.py)

The preview token is supplied only to the API container on fresh self-host builds. Optional [project job routes](creative-projects.md#optional-temporal-delivery-for-one-fixture-program) require a separate owner token or [signed program access](creative-projects.md#signed-access-for-multiple-fixture-programs). Under `/v1/creative/programs/{program}/jobs/{job_id}`, use GET for status and POST to `/submit`, `/cancel` or `/resume`. A 202 confirms scheduling. Check for success before requesting `/media/master.mp4` or `/media/captions.vtt` from assembly, or `/media/narration.wav` from audio export.

## Run a dry-run job

Send `POST /v1/jobs/dummy` with the bearer token, the `control:write` scope, and a body with `"dry_run": true` and a unique `"idempotency_key"`. The HTTP 202 response includes the job ID. Poll `GET /v1/jobs/{job_id}` with the `control:read` scope and look for `succeeded`. [Control routes](../../src/salience/api/routes/control.py) · [Runnable Bash examples](../../examples/README.md)

With the project installed in your [Python environment](README.md#install-the-project), you can submit the job and inspect its trace, audit, provenance, and cost fields through the corresponding CLI commands. Replace the idempotency key and job ID with values for your run. Enter the fixture control token at the hidden prompt.

```bash
read -r -p 'Fixture base URL including any proxy prefix: ' SALIENCE_CONTROL_URL
export SALIENCE_CONTROL_URL
read -r -s -p 'Fixture control token: ' CONTROL_PLANE_TOKEN
printf '\n'
export CONTROL_PLANE_TOKEN
content jobs start-dummy --dry-run --idempotency-key YOUR_UNIQUE_KEY
content jobs inspect YOUR_JOB_ID
unset CONTROL_PLANE_TOKEN
```

The installed Python client is available as `salience.sdk.SalienceClient`. Use the OpenAPI schema for the routes available in the running deployment and the [SDK source](../../src/salience/sdk/client.py) for client methods. [CLI command definitions](../../src/salience/cli.py)

For structured video, the [local render workflow](creative-projects.md#run-the-local-handoff) passes a saved shot plan to an operator-selected renderer and records a candidate for review.

## Separate signed fixture controls

The legacy `CreativeProductionRequest@v1` contract and private publishing fixture are separate from project execution. See [governance and recovery](architecture.md#governance-and-recovery). Inspect signed intents through `GET /v1/v4/intents/{intent_id}`, SDK `cycles.inspect_intent` or CLI `cycles intent-inspect` with current `cycles:read`. Read access never restores revoked write authority.

Keep browser text classified as `untrusted_external`. Resolve claim evidence within the brief's workspace and program before using narration. A storyboard or motion-graphics test cannot establish live-action generation.
