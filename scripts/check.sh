#!/usr/bin/env bash
# Checks a change before it is called done: the unit test files that you name, the import rule, and the types of every
# package in which a file was changed and not yet committed. It is quiet when all is well and shows only what failed.
#
# Usage: scripts/check.sh [tests/unit/test_one.py tests/unit/test_two.py ...]
# Optional env: CHECK_SINCE (a commit; files changed since then count too), PYTHON_BIN (default .venv/bin/python).
set -uo pipefail
cd "${BASH_SOURCE[0]%/*}/.."
PYTHON="${PYTHON_BIN:-.venv/bin/python}"
# Unit tests need neither PostgreSQL nor Temporal.
export TEST_DATABASE_URL="${TEST_DATABASE_URL:-none}" TEST_TEMPORAL_TARGET="${TEST_TEMPORAL_TARGET:-none}"

for file in "$@"; do
  [ -f "$file" ] || { echo "no such test file: $file" >&2; exit 2; }
done

changed() {
  git status --porcelain --untracked-files=all | cut -c4- | sed 's/.* -> //'
  if [ -n "${CHECK_SINCE:-}" ]; then git diff --name-only "$CHECK_SINCE"; fi
}

# A package's folder, or a module that stands beside the packages.
touched="$(changed | sed -n 's#^\(src/salience/[^/]*\)/.*\.py$#\1#p; s#^\(src/salience/[^/]*\.py\)$#\1#p' | sort -u)"
types=()
for one in $touched; do [ -e "$one" ] && types+=("$one"); done

failed=0
step() {
  local name="$1" output
  shift
  if ! output="$("$@" 2>&1)"; then
    failed=1
    echo "FAILED: $name"
    echo "$output" | tail -n 40
  fi
}

step "tests" "$PYTHON" -m pytest -q --show-capture=no -p no:cacheprovider tests/unit/test_import_directions.py "$@"
if [ "${#types[@]}" -gt 0 ]; then step "types of ${types[*]}" "$PYTHON" -m mypy "${types[@]}"; fi

if [ "$failed" = 0 ]; then
  echo "ok: $(($# + 1)) test files, types of ${types[*]:-no package, since none changed}"
fi
exit "$failed"
