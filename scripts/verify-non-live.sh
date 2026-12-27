#!/usr/bin/env bash
# Own a disposable Compose project unless both test endpoints are supplied.
set -euo pipefail
cd "${BASH_SOURCE[0]%/*}/.."
export SALIENCE_DEPLOYMENT_MODE=fixture SALIENCE_EFFECTS_ENABLED=false
for tool in ffmpeg ffprobe; do
  if ! "$tool" -version >/dev/null 2>&1; then
    printf 'Missing or unusable media executable: %s\n' "$tool" >&2
    exit 1
  fi
done
if [[ -z ${TEST_DATABASE_URL:-} || -z ${TEST_TEMPORAL_TARGET:-} ]]; then
  if [[ -n ${TEST_DATABASE_URL:-} || -n ${TEST_TEMPORAL_TARGET:-} ]]; then
    printf 'Supply both disposable test endpoints or neither.\n' >&2
    exit 1
  fi
  uuid=$("${PYTHON_BIN:-python}" -c 'from uuid import uuid4; print(uuid4().hex)')
  [[ $uuid =~ ^[0-9a-f]{32}$ ]] || exit 1
  export COMPOSE_PROJECT_NAME="salience-tests-$uuid" TEST_WITH_DOCKER=1
  trap 'docker compose --project-name "$COMPOSE_PROJECT_NAME" down --volumes || exit 1' EXIT
fi
"${PYTHON_BIN:-python}" -m pytest -p no:cacheprovider --ignore=tests/live -m 'not live' -q -rs
