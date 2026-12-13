#!/usr/bin/env bash
# Run from the checkout with a disposable Compose project or isolated test endpoints.
set -euo pipefail
cd "${BASH_SOURCE[0]%/*}/.."
export SALIENCE_DEPLOYMENT_MODE=fixture SALIENCE_EFFECTS_ENABLED=false
for tool in ffmpeg ffprobe; do
  if ! "$tool" -version >/dev/null 2>&1; then
    printf 'Missing or unusable media executable: %s\n' "$tool" >&2
    exit 1
  fi
done
exec "${PYTHON_BIN:-python}" -m pytest -p no:cacheprovider --ignore=tests/live -m 'not live' -q -rs
