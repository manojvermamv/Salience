# Self-hosting the Salience development stack

Run the fixture API, worker, mock effect provider, PostgreSQL and Temporal on one Docker host with `scripts/self-host.sh`. External effects and real publication are disabled; use fixture data only. Only the API publishes a port, bound to `127.0.0.1`.

## Requirements

- Bash, Git, Python 3.13 (pip, venv), OpenSSL, tar.
- Docker Engine 28 or newer, with Compose support for `!reset` and `!override`.
- A clean checkout of the commit to run, and a new state directory outside it (existing parent).

## Start and manage

```bash
salience_state_dir="$HOME/.local/share/salience/fixture"
mkdir -p "$(dirname "$salience_state_dir")"
./scripts/self-host.sh up "$salience_state_dir"
./scripts/self-host.sh compose "$salience_state_dir" ps --all
./scripts/self-host.sh compose "$salience_state_dir" logs --tail 100 migrate temporal worker api
./scripts/self-host.sh compose "$salience_state_dir" port api 8000
./scripts/self-host.sh compose "$salience_state_dir" down
```

On a new directory, `up` builds a wheel and image from the checked-out commit, builds the worker launch bundle, generates a PostgreSQL password and bearer token, and starts the stack. Later `up` runs reuse the saved image and settings; use a new directory and port for a different commit. `compose` takes a Compose command (not an option). `down` without `--volumes` keeps the PostgreSQL volume, which holds the Salience and Temporal databases.

The state directory holds the wheel, control bundle, Compose files, `compose-project` and a private `deployment.env`. Keep it private. The API starts only after PostgreSQL is healthy, migrations are done, Temporal has its default namespace and the worker polls both task types.

## Settings

Set before the first `up`; saved in `deployment.env`. Empty uses the Compose default. See also [.env.example](../../.env.example).

| Variable | Default | Purpose |
| --- | --- | --- |
| `SELF_HOST_API_PORT` | `18081` | Host port on `127.0.0.1` |
| `SELF_HOST_ROOT_PATH` | empty | URL prefix such as `/salience` for a proxy that strips it |
| `WORKER_TASK_QUEUE` | `salience-phase-one` | Task queue for API and worker |
| `RESEARCH_RSS_FEED_URLS` | empty | Comma-separated HTTPS feed URLs |
| `RESEARCH_RSS_SEARCH_URLS` | empty | HTTPS search templates; `{topic}`, optional `{language}`, `{region}` |
| `RESEARCH_ALLOWED_DOMAINS` | empty | Exact hostnames allowed for feeds and search |
| `RESEARCH_REQUEST_TIMEOUT_SECONDS` | `15` | Per-request timeout |
| `RESEARCH_MAX_RESPONSE_BYTES` | `1000000` | Maximum response size |

With both URL lists empty, research uses offline fixtures. Only the API container gets `CONTROL_PLANE_TOKEN`. Other settings come from [compose.yaml](../../compose.yaml) and the [single-host overlay](../../deployment/v4/compose.single-host.yaml). The CLI reads `SALIENCE_CONTROL_URL` (include any prefix) and `CONTROL_PLANE_TOKEN`; see [api.md](api.md).

## Verify

- `GET /health/live` returns 200 `{"status":"ok"}`; `/docs` serves the API docs.
- `GET /v1/agents` returns 401 without credentials, 403 with only the bearer token, 200 with the token and `X-Salience-Scopes: control:read`.
- `POST /v1/jobs/dummy` with the token, `X-Salience-Scopes: control:write` and `{"dry_run": true, "idempotency_key": "<unique>"}` returns 202; `GET /v1/jobs/{job_id}` reaches `succeeded`.

[examples/fixture-api.sh](../../examples/fixture-api.sh) runs these calls ([examples](../../examples/README.md)). `scripts/smoke-single-host.sh` runs the full sequence on a throwaway deployment and removes it. For access from another machine see [example-deployment.md](example-deployment.md).

## Back up and limits

Keep together the state directory, the image named by `SELF_HOST_IMAGE` in `deployment.env`, and the PostgreSQL volume `<compose-project>_postgres-data`. For a cold backup, `down` without `--volumes` and copy all three. Restoring on another host is not tested. The image has no FFmpeg or media workers, and the bearer preview cannot authorize signed program jobs ([creative-projects.md](creative-projects.md)).

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Build rejected | Clean checkout; new state path outside it with an existing parent; Python 3.13, Docker, Compose, OpenSSL, tar present |
| "No complete deployment" | Keep the directory for diagnosis; use a new path |
| Saved image missing | The image ID in `deployment.env` must exist; restore from backup |
| API keeps waiting | PostgreSQL health, `migrate` exit status, Temporal namespace, worker logs |
| Port in use | New state directory with another `SELF_HOST_API_PORT` |
| 401 or 403 | Token from this `deployment.env` and the right scope header |
| Proxy loads docs but not schema | Proxy must strip the prefix; `SELF_HOST_ROOT_PATH` must match |
