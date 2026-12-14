# Single-host Salience development deployment

For a fresh fixture deployment, start with the [self-hosting guide](../../docs/dev/self-hosting.md). The manual procedure below records the image and worker launch bundle steps.

This procedure runs the fixture API, mock worker, PostgreSQL and Temporal on one Docker host. The API binds to loopback and the other services use the Compose network. Publication work uses fixture providers. Keep real provider credentials out of the project. The [routed worker runbook](../../docs/superpowers/plans/2026-12-01-p1-routed-deployment-wiring.md) covers the separately scoped qualification route.

## Build the image and launch bundle

Start from a clean checkout of the commit to deploy. Use Git, Python 3.13 with pip and venv, OpenSSL, Docker Engine 28.0.0 or later for loopback isolation, and Docker Compose with support for `!reset` and `!override`. Run the commands from the repository root in Bash. Use an operator-owned directory outside the repository for the generated files. [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/)

```bash
umask 077
mkdir -p "$HOME/.local/share/salience"
deployment=$(mktemp -d "$HOME/.local/share/salience/dev.XXXXXX")
commit=$(git rev-parse HEAD)
image_tag="salience-self-host:${commit:0:12}"

git archive "$commit" pyproject.toml src | tar -x -C "$deployment"
python3.13 -m venv "$deployment/venv"
"$deployment/venv/bin/python" -m pip wheel --no-deps --wheel-dir "$deployment" "$deployment"
wheel=$(basename "$deployment"/salience-*.whl)
"$deployment/venv/bin/python" -m pip install "$deployment/$wheel"

mkdir "$deployment/image"
git archive "$commit" Dockerfile alembic.ini migrations | tar -x -C "$deployment/image"
cp "$deployment/$wheel" "$deployment/image/"
docker build --tag "$image_tag" --build-arg "SALIENCE_WHEEL_FILE=$wheel" "$deployment/image"
image_id=$(docker image inspect "$image_tag" --format '{{.Id}}')
```

Use the exact installed files to build the worker launch bundle.

```bash
(
  set -e
  container=$(docker create "$image_id")
  trap 'docker rm "$container" >/dev/null' EXIT
  mkdir -p "$deployment/runtime/lib/python3.13"
  docker cp "$container:/usr/local/lib/python3.13/site-packages" "$deployment/runtime/lib/python3.13/"
  docker cp "$container:/usr/local/bin" "$deployment/runtime/"
  docker cp -L "$container:/usr/local/bin/python" "$deployment/runtime/python"
  "$deployment/venv/bin/python" scripts/build_publication_worker_launch_lock.py \
    --application-commit "$commit" \
    --wheel "$deployment/$wheel" \
    --runtime-root "$deployment/runtime/lib/python3.13/site-packages" \
    --interpreter-source "$deployment/runtime/python" \
    --lock "$deployment/launch-lock.json" \
    --independent-digest "$deployment/launch-lock.sha256" \
    --control-dir "$deployment/control"
)
sha256sum "$deployment/$wheel" "$deployment/control/"*
printf 'Source %s\nImage %s\n' "$commit" "$image_id"
```

Archive the image or record its registry digest with the matching bundle and wheel for another host to use the same bytes. Fresh builds can resolve different dependency versions and produce different image digests.

## Configure and start

Generate credentials once for the Compose project. The bearer token grants fixture administration and belongs only with authorized operators. The PostgreSQL credential is local to this project and shared by its fixture services. Keep `deployment.env` private. The command array clears the corresponding shell variables so Compose uses this project's file. Use `config --quiet` to avoid printing interpolated credentials.

```bash
(
  umask 077
  set -o noclobber
  {
    printf 'SELF_HOST_IMAGE=%s\n' "$image_id"
    printf 'SELF_HOST_CONTROL_DIR=%s/control\n' "$deployment"
    printf 'SELF_HOST_POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 32)"
    printf 'CONTROL_PLANE_TOKEN=%s\n' "$(openssl rand -hex 32)"
    printf 'SELF_HOST_API_PORT=18081\nSELF_HOST_ROOT_PATH=\n'
  } > "$deployment/deployment.env"
)

compose=(env -u CONTROL_PLANE_TOKEN -u SELF_HOST_IMAGE -u SELF_HOST_CONTROL_DIR
  -u SELF_HOST_POSTGRES_PASSWORD -u SELF_HOST_API_PORT -u SELF_HOST_ROOT_PATH -u COMPOSE_PROFILES
  docker compose --project-name salience-local --env-file "$deployment/deployment.env"
  -f compose.yaml -f deployment/v4/compose.single-host.yaml --profile application)
"${compose[@]}" config --quiet
"${compose[@]}" up -d --wait --wait-timeout 180
"${compose[@]}" ps --all
```

For source-driven research on the private fixture API, configure comma-separated HTTPS feed URLs in `RESEARCH_RSS_FEED_URLS` and their exact hostnames in `RESEARCH_ALLOWED_DOMAINS` before starting the worker. The optional `RESEARCH_REQUEST_TIMEOUT_SECONDS` and `RESEARCH_MAX_RESPONSE_BYTES` settings bound each fetch. Configured RSS finds items by topic within those feeds. Structured requests can also query operator-configured RSS search endpoints through `RESEARCH_RSS_SEARCH_URLS`. Use `{topic}` in the URL query and optionally `{language}` and `{region}`. Search endpoint hosts must appear in the same allowlist. When both URL lists are empty the worker uses offline fixtures. Niche-only requests use fixed feeds and require at least one when a search connector is configured. Treat returned excerpts as unverified until the relevant claims are reviewed.

The API starts after migrations succeed, Temporal registers the default namespace, and the current worker polls both task types. A failed dependency keeps the API from starting. Use `"${compose[@]}" ps --all` and the failing service's logs to diagnose startup.

Use an unused project name and loopback port for another deployment on the same host. Use [the local API docs](http://127.0.0.1:18081/docs) with the defaults. For access through a TLS reverse proxy, set `SELF_HOST_ROOT_PATH=/salience`, and strip that prefix when proxying to loopback. The following Nginx location goes inside the TLS virtual host.

```nginx
location /salience/ {
    proxy_pass http://127.0.0.1:18081/;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

## Verify and restart

- Check that only the API publishes a host port. Check `/docs`, `/openapi.json` and `/health/live` at the configured URL, then call `GET /v1/agents`. Expect 401 without credentials, 403 with the bearer token alone, and 200 with the bearer token and `X-Salience-Scopes: control:read`.
- Query `alembic_version` from PostgreSQL and compare it to the image's migration head. Use `temporal task-queue describe` inside the Temporal service with `--address temporal:7233 --namespace default --task-queue salience-phase-one --task-queue-type workflow`, then repeat with `activity`. Check that each reports the current worker's identity.
- Submit a dry-run dummy job through `POST /v1/jobs/dummy` with the write scope, `dry_run=true`, and a unique `idempotency_key`. Wait for `GET /v1/jobs/{job_id}` to report `succeeded` and record the job ID. Recreate the services with `"${compose[@]}" down` followed by `"${compose[@]}" up -d --wait --wait-timeout 180`. Confirm the same completed job and migration revision, and confirm the replacement worker polls both task types.

Keep the Compose project name and its named PostgreSQL volume when recreating containers. PostgreSQL stores both application records and Temporal history. Keep the same deployment environment on restart. To rotate the database password, coordinate the PostgreSQL role update with the application and Temporal configuration before restarting.
