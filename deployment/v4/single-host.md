# Single-host Salience development deployment

The fixture API, worker, mock effect provider, PostgreSQL and Temporal run on one Docker host. The API binds to loopback; the other services use the Compose network. Publication uses fixture providers, and real provider credentials do not belong here.

Use `scripts/self-host.sh` for this; see the [self-hosting guide](../../docs/dev/self-hosting.md). It automates the steps below.

## What the wrapper does

1. Builds a wheel and Docker image from the committed `pyproject.toml`, `src`, `Dockerfile`, `alembic.ini` and `migrations`.
2. Copies the installed files out of the image and runs `scripts/build_publication_worker_launch_lock.py` to produce the worker launch lock and control bundle.
3. Writes `deployment.env` with the image ID, generated PostgreSQL password and bearer token, port, root path and research settings.
4. Runs Docker Compose with [compose.yaml](../../compose.yaml) and [compose.single-host.yaml](compose.single-host.yaml) and the `application` profile:

```bash
docker compose --project-name salience-local --env-file deployment.env \
  -f compose.yaml -f deployment/v4/compose.single-host.yaml --profile application \
  up -d --wait --wait-timeout 180
```

The overlay needs `SELF_HOST_IMAGE`, `SELF_HOST_POSTGRES_PASSWORD`, `CONTROL_PLANE_TOKEN` and `SELF_HOST_CONTROL_DIR` (absolute path to the control bundle, mounted read-only into the worker). `SELF_HOST_API_PORT` defaults to `18081` and `SELF_HOST_ROOT_PATH` to empty. Use `docker compose ... config --quiet` to validate without printing credentials.

## Startup order

The API waits for completed migrations, a Temporal default namespace and a worker whose pollers cover both workflow and activity tasks on the task queue. A failed dependency keeps the API down; read `ps --all` and that service's logs.

## Reverse proxy

With `SELF_HOST_ROOT_PATH=/salience`, the proxy must strip the prefix:

```nginx
location /salience/ {
    proxy_pass http://127.0.0.1:18081/;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

## Verify and restart

- Only the API publishes a host port.
- `/health/live` returns 200; `GET /v1/agents` returns 401 without credentials, 403 with the token alone, and 200 with `X-Salience-Scopes: control:read`.
- A dry-run `POST /v1/jobs/dummy` reaches `succeeded` at `GET /v1/jobs/{job_id}`.
- After `down` and `up -d --wait`, the same job and migration revision remain. Keep the Compose project name and the named PostgreSQL volume; it stores both application records and Temporal history.

## Other files in this folder

- `compose.routed-publication.yaml`, the `publication-worker-launch-lock-v2-development.*` and `publication-worker-launch-lock.json` files, the `local_qualification_*.py` scripts and the `qualification-*.sql` files support the separately scoped routed-publication qualification, not the fixture stack. Procedure: [routed publication runbook](../../docs/dev/routed-publication.md).
- [qualification-aws](qualification-aws/README.md) holds the optional Terraform module.
