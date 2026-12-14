# Self-hosting the Salience development stack

Run the effects-disabled fixture API, worker, mock effect provider, PostgreSQL, and Temporal on one Docker host. The API publishes a loopback port. The other services communicate over the Compose network. Use this stack with fixture data and keep real provider credentials out of it. [Single-host Compose overlay](../../deployment/v4/compose.single-host.yaml)

## Before you start

- Use a host with Bash, Git, Python 3.13 with pip and venv, OpenSSL, tar, and Docker Engine 28 or newer for loopback port isolation. Use Docker Compose with support for the `!reset` and `!override` tags.
- Start from a clean Git checkout of the commit you want to run. The first build needs access to the pinned container images and Python package dependencies.
- Choose a new state directory outside the checkout with an existing parent and an available loopback port.

## Start from a clean checkout

Run from the repository root. The [single-host overlay](../../deployment/v4/compose.single-host.yaml) supplies the default port.

```bash
salience_state_dir="$HOME/.local/share/salience/fixture"
mkdir -p "$(dirname "$salience_state_dir")"
./scripts/self-host.sh up "$salience_state_dir"
./scripts/self-host.sh compose "$salience_state_dir" ps --all
```

The first run builds a wheel and image from the checked-out commit, generates the worker launch bundle from the built image, and saves a Compose project name and generated credentials. The state directory contains the wheel, control bundle, Compose files, and private `deployment.env`. The image lives in Docker's local image store and `deployment.env` records its image ID. Keep the state directory private. [Self-host wrapper](../../scripts/self-host.sh)

Compose waits for healthy PostgreSQL, completed migrations, the Temporal default namespace, and the current worker to poll both workflow and activity tasks before starting the API. If initialization leaves incomplete state, preserve that directory for diagnosis and choose an unused path for a fresh build. If the state is complete and startup fails, inspect `ps --all` and the failing service's logs, then retry `up` with the same state directory. [Single-host Compose overlay](../../deployment/v4/compose.single-host.yaml)

```bash
./scripts/self-host.sh compose "$salience_state_dir" logs --tail 100 migrate temporal worker api
```

## Configure a new state directory

Set these environment variables before the first `up`. The wrapper reuses the values saved in `deployment.env` on later runs. An empty override uses the saved Compose file’s default. The API listens on loopback. When you omit a research limit, the saved [Compose configuration](../../compose.yaml) supplies it. Explicit limits survive restarts.

| Variable | Default | Purpose |
| --- | --- | --- |
| `SELF_HOST_API_PORT` | `18081` | Host port on `127.0.0.1`. |
| `WORKER_TASK_QUEUE` | [Compose default](../../compose.yaml) | Shared by the API and worker. Saved on first launch. |
| `SELF_HOST_ROOT_PATH` | Empty | URL prefix, such as `/salience`, for a reverse proxy that strips the prefix on forwarding. |
| `RESEARCH_RSS_FEED_URLS` | Empty | Comma-separated fixed HTTPS feed URLs. |
| `RESEARCH_RSS_SEARCH_URLS` | Empty | Comma-separated HTTPS search feed templates for structured video research. Use `{topic}` in the query, with optional `{language}` and `{region}`. |
| `RESEARCH_ALLOWED_DOMAINS` | Empty | Comma-separated exact hostnames allowed for RSS feeds and search endpoints. |
| `RESEARCH_REQUEST_TIMEOUT_SECONDS` | `15` | Per-request research timeout in seconds. |
| `RESEARCH_MAX_RESPONSE_BYTES` | `1000000` | Maximum research response size in bytes. |

With both RSS URL lists empty, the worker uses offline research fixtures. Standard niche research requires a fixed feed when RSS is configured. Structured video research filters returned titles and summaries for the requested topic terms. [Worker research configuration](../../src/salience/workflows/worker.py) · [RSS connector](../../src/salience/research/rss.py)

## Application settings

| Setting | Role in the fixture stack |
| --- | --- |
| `CONTROL_PLANE_TOKEN` | Generated bearer token for authorized fixture API callers. |
| `DATABASE_URL` | PostgreSQL connection for the API, worker, and migrations. The Compose overlay builds this URL with the generated PostgreSQL password. |
| `TEMPORAL_TARGET` | Internal Temporal address, `temporal:7233`. |
| `WORKER_TASK_QUEUE` | Queue used for dispatch and polling. See [initial settings](#configure-a-new-state-directory). |
| `MOCK_EFFECT_PROVIDER_URL` | Internal mock effect provider address, `http://mock-effect-provider:8081`. |
| `SALIENCE_DEPLOYMENT_MODE` and `SALIENCE_EFFECTS_ENABLED` | Set to `fixture` and `false` in the single-host overlay. |

The [base Compose file](../../compose.yaml) supplies internal defaults. Its [single-host overlay](../../deployment/v4/compose.single-host.yaml) uses the prebuilt image and private project configuration.

The [.env.example template](../../.env.example) describes process settings for local fixtures and names optional adapter settings. The wrapper and Compose overlay determine which settings reach each service. The wrapper passes its [supported RSS settings](#configure-a-new-state-directory) to the worker. The optional Garage storage profile also requires an existing Garage configuration file at the configured path. [Settings parser](../../src/salience/config.py) · [Base Compose file](../../compose.yaml)

## CLI settings

Set `SALIENCE_CONTROL_URL` to the address of your running fixture, including its URL prefix if you use a reverse proxy. Set `CONTROL_PLANE_TOKEN` from the deployment's private environment. The fixture CLI defaults `SALIENCE_CONTROL_SCOPES` to `control:read,control:write`. [Fixture API and CLI](api.md) · [CLI request code](../../src/salience/cli.py)

Test-managed services use different settings. See the [test service setup](testing.md#test-services).

## Choose the control mode

The wrapper starts the bearer-authenticated preview. Only the API container receives `CONTROL_PLANE_TOKEN` in a new build. The migration process and worker run without it. Keep generated state private and avoid sharing expanded Compose configuration. Existing state keeps its original Compose files, launch lock and image. Use a new state directory for a new build.

For [signed access to several programs](creative-projects.md#signed-access-for-multiple-fixture-programs), configure a separate effects-disabled fixture with the identity issuer, public key, workspace and private program registry. Give the API and workers the same project paths, policies and private Temporal queue. The preview wrapper does not mount these directories or forward registry settings. The preview bearer cannot authorize signed program jobs.

The [image build](../../Dockerfile) does not provision FFmpeg, FFprobe or media workers. Verify these separately on the execution host before attempting media jobs. Check the image migration head and worker lock together. A bundle ending at `0065` lacks the [program inventory migration](../../migrations/versions/0066_avatar_inventory.py). Keep personal execution disabled until the worker boundary is qualified.

## Verify the running stack

Append `/docs` to the address printed by the launcher. Recover the binding with `./scripts/self-host.sh compose "$salience_state_dir" port api 8000`. `GET /health/live` should return HTTP 200 with `{"status":"ok"}`, and `GET /openapi.json` should return the OpenAPI schema. For access from another machine, see the [hosting example](example-deployment.md).

`GET /v1/agents` should return HTTP 401 without credentials, 403 with the bearer token alone, and 200 when the token is accompanied by `X-Salience-Scopes: control:read`. Use the `CONTROL_PLANE_TOKEN` from your private `deployment.env`.

To verify workflow execution, submit `POST /v1/jobs/dummy` with the bearer token, `X-Salience-Scopes: control:write`, and a JSON body containing `"dry_run": true` and a unique `"idempotency_key"`. Expect HTTP 202. Read `GET /v1/jobs/{job_id}` with `control:read` and confirm the job reaches `succeeded`. The disposable smoke script checks this sequence, the migration revision, the worker replacement, and persistence across container recreation. Run it only when you want a separate throwaway deployment that the script removes on exit. [Single-host smoke script](../../scripts/smoke-single-host.sh)

## Restart and preserve data

Use the same state directory to recreate the containers with the saved configuration and image. `down` without `--volumes` preserves the PostgreSQL volume. Keep the same Compose project name and named volume to retain application records and Temporal history.

```bash
./scripts/self-host.sh compose "$salience_state_dir" down
./scripts/self-host.sh up "$salience_state_dir"
```

Reusing a state directory also reuses its saved image. To try a different commit, create a separate fixture deployment with a new state directory and port. [Self-host wrapper](../../scripts/self-host.sh) · [Volume and restart smoke checks](../../scripts/smoke-single-host.sh)

## Back up a fixture deployment

Keep the private state directory, the exact image recorded in `SELF_HOST_IMAGE`, and the full PostgreSQL data volume together. The name of the volume is the saved `compose-project` followed by `_postgres-data`. The volume contains both Salience and Temporal databases, while the state directory contains credentials and the launch bundle for the recorded image. [Base Compose volume and database settings](../../compose.yaml) · [Volume identity check](../../scripts/smoke-single-host.sh)

For a cold backup, take the stack down without `--volumes`, then use your host's backup tooling to capture the PostgreSQL volume, the state directory, and the image. Protect the copy with the same access controls as the original. Check recovery on a separate host or disposable environment with the saved image, state and volume, then confirm the migration revision and read back a known dry-run job. The repository smoke verifies container recreation with the original volume. Backup and restore to a different host require a separate rehearsal. [Single-host smoke script](../../scripts/smoke-single-host.sh)

## Troubleshooting

Use the [startup commands](#start-from-a-clean-checkout) with the original state directory to check service status and logs.

| Symptom | Check |
| --- | --- |
| First build is rejected | Confirm the checkout is clean, the state path is new and outside the checkout, and its parent exists. Check Python 3.13, Docker, Compose, OpenSSL, and tar. |
| The wrapper reports incomplete deployment state | Preserve the original directory. Use a new state path for a fresh initialization. |
| The saved image is unavailable | Check that the exact image ID recorded in `deployment.env` is still present or restore it from your [fixture backup](#back-up-a-fixture-deployment). The existing state uses that image and matching control bundle. |
| The API is still waiting | Check PostgreSQL health, the migration exit status, Temporal default namespace health, and worker logs. The API waits for the current worker to poll both task types. |
| The port is already in use | Check the running local services. Use an unused loopback port when initializing a separate fixture state directory. |
| API responds with 401 or 403 | Verify the token for this state directory and the [route's scope header](api.md#health-and-authentication). |
| Proxy serves docs but fails to load the schema | Verify that the proxy strips the configured prefix on forwarding and that the deployment saved the same prefix in `SELF_HOST_ROOT_PATH`. |
| Pytest reports a PostgreSQL or Temporal connection error | Check that the host can reach the test-managed service addresses or supply both [disposable test endpoints](testing.md#test-services). |

[Wrapper checks](../../scripts/self-host.sh) · [Startup dependencies in Compose](../../deployment/v4/compose.single-host.yaml) · [Prefix example](example-deployment.md#private-vpn-or-tls-reverse-proxy)
