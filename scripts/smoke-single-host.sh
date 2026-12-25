#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
wrapper="$root/scripts/self-host.sh"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/salience-single-host-smoke.XXXXXXXX")
state="$scratch/deployment state"

compose() {
  "$wrapper" compose "$state" "$@"
}

cleanup() {
  status=$?
  trap - EXIT
  if [[ -f "$state/deployment.env" ]]; then
    if ! compose down --volumes --remove-orphans; then
      printf 'Smoke cleanup failed. Deployment state is at %s\n' "$state" >&2
      exit 1
    fi
  fi
  if [[ -f "$state/compose-project" ]]; then
    tag="salience-self-host:$(cat "$state/compose-project")"
    if docker image inspect "$tag" >/dev/null 2>&1; then
      if ! docker image rm "$tag" >/dev/null; then
        printf 'Smoke image cleanup failed. Deployment state is at %s\n' "$state" >&2
        exit 1
      fi
    fi
  fi
  rm -rf -- "$scratch"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

port=$(python3.13 - <<'PY'
import socket

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
)
export SELF_HOST_API_PORT="$port"
export SELF_HOST_ROOT_PATH=/salience-fixture
# Reserved names give the worker valid configuration without requesting external content.
export RESEARCH_RSS_FEED_URLS="https://feed.example.invalid/atom?literal=\${SMOKE}&value='a\"b #c'\\"
export RESEARCH_RSS_SEARCH_URLS='https://search.example.invalid/feed?q={topic}'
export RESEARCH_ALLOWED_DOMAINS='feed.example.invalid,search.example.invalid'
export RESEARCH_REQUEST_TIMEOUT_SECONDS=7 RESEARCH_MAX_RESPONSE_BYTES=800000
# No such programs are in the image. The smoke starts no research, so they are never run.
export RELEVANCE_JUDGE_COMMAND='/opt/smoke/relevance judge'
export CLAIM_JUDGE_COMMAND='/opt/smoke/claim judge' RESEARCH_READ_ARTICLES=1

read_research='
import json
import os

print(json.dumps({key: value for key, value in os.environ.items()
                  if key in {"RESEARCH_RSS_FEED_URLS", "RESEARCH_RSS_SEARCH_URLS",
                             "RESEARCH_ALLOWED_DOMAINS", "RESEARCH_REQUEST_TIMEOUT_SECONDS",
                             "RESEARCH_MAX_RESPONSE_BYTES", "RELEVANCE_JUDGE_COMMAND",
                             "CLAIM_JUDGE_COMMAND", "RESEARCH_READ_ARTICLES"}}, sort_keys=True))
'
expected_research=$(python3.13 -c "$read_research")
verify_research() {
  [[ $(compose exec -T worker python -c "$read_research") == "$expected_research" ]]
  printf 'Worker retained the saved research configuration\n'
}

verify_migrations() {
  local revision head library
  revision=$(compose exec -T postgres psql -U salience -d salience -Atqc \
    'SELECT version_num FROM alembic_version')
  library=$(compose exec -T api python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
  [[ "$library" = /* ]]
  head=$(compose exec -T api alembic -c "$library/alembic.ini" heads)
  [[ -n "$revision" && "$head" == "$revision (head)" ]]
  printf 'Database matches image migration head %s\n' "$revision" >&2
  printf '%s\n' "$revision"
}

postgres_volume() {
  docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' \
    "$(compose ps -q postgres)"
}

verify_api() {
  python3.13 - "$state/deployment.env" "$scratch/job-id" "$port" "$1" <<'PY'
import json
from pathlib import Path
import sys
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

env_file, job_file, port, action = sys.argv[1:]
env = dict(line.split("=", 1) for line in Path(env_file).read_text().splitlines())
token = env["CONTROL_PLANE_TOKEN"]
base_url = f"http://127.0.0.1:{port}"
opener = build_opener(ProxyHandler({}))


def request(path, expected=200, *, authenticated=True, scope="control:read", payload=None):
    headers = {"Authorization": f"Bearer {token}"} if authenticated else {}
    if scope:
        headers["X-Salience-Scopes"] = scope
    data = json.dumps(payload).encode() if payload is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    try:
        with opener.open(Request(f"{base_url}{path}", data=data, headers=headers), timeout=5) as reply:
            status, body = reply.status, reply.read()
    except HTTPError as error:
        status, body = error.code, b""
    if status != expected:
        raise RuntimeError(f"{path} returned HTTP {status}, expected {expected}")
    return body


assert json.loads(request("/health/live", authenticated=False, scope=None))["status"] == "ok"
request("/docs", 404, authenticated=False, scope=None)  # its scripts come from the internet, so it is off with the base
root_path = env["SELF_HOST_ROOT_PATH"]
schema = json.loads(request("/openapi.json", authenticated=False, scope=None))
assert "/v1/jobs/dummy" in schema["paths"]
assert {"url": root_path} in schema["servers"]
request("/v1/agents", 401, authenticated=False, scope=None)
request("/v1/agents", 403, scope=None)
request("/v1/agents")

saved_job = Path(job_file)
if action == "start":
    job = json.loads(request(
        "/v1/jobs/dummy", 202, scope="control:write",
        payload={"dry_run": True, "idempotency_key": f"single-host-smoke-{uuid4()}"},
    ))
    job_id = job["job_id"]
    for _ in range(60):
        job = json.loads(request(f"/v1/jobs/{job_id}"))
        if job["state"] == "succeeded":
            break
        time.sleep(1)
    else:
        raise RuntimeError(f"Dummy job ended in state {job['state']!r} or timed out")
    saved_job.write_text(job_id)
else:
    job_id = saved_job.read_text()
    job = json.loads(request(f"/v1/jobs/{job_id}"))

assert job["job_id"] == job_id and job["dry_run"] is True and job["state"] == "succeeded"
print(f"{action}: dry-run job {job_id} succeeded")
PY
}

if "$wrapper" compose "$state" --project-name unrelated ps; then
  printf 'Unexpectedly accepted a Compose project override\n' >&2
  exit 1
fi
"$wrapper" up "$state"
verify_research
worker=$(compose ps -q worker)
[[ -n "$worker" ]]
revision=$(verify_migrations)
volume=$(postgres_volume)
[[ "$volume" == "$(cat "$state/compose-project")_postgres-data" ]]
verify_api start
compose down
export RESEARCH_RSS_FEED_URLS=http://ignored.invalid RESEARCH_RSS_SEARCH_URLS=
export RESEARCH_ALLOWED_DOMAINS= RESEARCH_REQUEST_TIMEOUT_SECONDS=1 RESEARCH_MAX_RESPONSE_BYTES=1
export RELEVANCE_JUDGE_COMMAND=/opt/ignored/judge
export CLAIM_JUDGE_COMMAND=/opt/ignored/judge RESEARCH_READ_ARTICLES=0
"$wrapper" up "$state"
verify_research
replacement=$(compose ps -q worker)
[[ -n "$replacement" && "$replacement" != "$worker" ]]
[[ $(verify_migrations) == "$revision" ]]
[[ $(postgres_volume) == "$volume" ]]
verify_api recreate
