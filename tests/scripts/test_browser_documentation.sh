#!/usr/bin/env bash
set -euo pipefail

root_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root_dir"

for document in docs/dev/testing.md; do
  if ! grep -F 'bash scripts/verify-browser-evidence.sh' "$document" >/dev/null; then
    printf 'missing browser verifier command in %s\n' "$document" >&2
    exit 1
  fi
  if grep -F 'bash scripts/verify-browser-evidence.sh --install' "$document" >/dev/null; then
    printf 'obsolete browser provisioning command remains in %s\n' "$document" >&2
    exit 1
  fi
done
for document in docs/dev/testing.md; do
  if ! grep -F 'artifacts/browser-evidence/' "$document" >/dev/null; then
    printf 'missing browser evidence path in %s\n' "$document" >&2
    exit 1
  fi
done
for document in docs/dev/api.md docs/dev/testing.md; do
  if ! grep -F 'untrusted_external' "$document" >/dev/null; then
    printf 'missing untrusted evidence policy in %s\n' "$document" >&2
    exit 1
  fi
done
if grep -F 'no browser binary/live-browser smoke was installed' docs/dev/architecture.md >/dev/null; then
  printf 'obsolete browser limitation remains in docs/dev/architecture.md\n' >&2
  exit 1
fi
