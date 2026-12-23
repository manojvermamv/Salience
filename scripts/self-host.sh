#!/usr/bin/env bash
set -euo pipefail

fail() {
  printf '%s\n' "$*" >&2
  exit 1
}

if (( $# < 2 )); then
  fail "Usage: $0 up STATE_DIR | $0 compose STATE_DIR COMMAND [ARGS...]"
fi
action=$1
state_argument=${2%/}
shift 2
case "$action" in
  up) (( $# == 0 )) || fail "up takes only STATE_DIR" ;;
  compose)
    (( $# > 0 )) || fail "compose requires a command"
    [[ $1 != -* ]] || fail "Pass a Compose command before its options"
    ;;
  *) fail "Unknown action: $action" ;;
esac

state_parent=$(cd -- "$(dirname -- "$state_argument")" && pwd -P) ||
  fail "The parent of STATE_DIR must exist"
state_dir="$state_parent/$(basename -- "$state_argument")"
[[ ! -L "$state_dir" ]] || fail "STATE_DIR must be a physical directory"
deployment_env="$state_dir/deployment.env"
project_file="$state_dir/compose-project"
base="compose.yaml"
overlay="deployment/v4/compose.single-host.yaml"

write_env_value() {
  local value=$2
  value=${value//\\/\\\\}
  value=${value//\"/\\\"}
  value=${value//\$/\$\$}
  value=${value//$'\n'/\\n}
  value=${value//$'\r'/\\r}
  printf '%s="%s"\n' "$1" "$value"
}

initialize() (
  root=$(git -C "$(dirname -- "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)
  case "$state_dir/" in
    "$root/"*) fail "Choose a state directory outside the checkout" ;;
  esac
  [[ -z $(git -C "$root" status --porcelain) ]] ||
    fail "Build from a clean checkout so the image and launch bundle match the commit"
  for tool in python3.13 openssl docker tar; do
    command -v "$tool" >/dev/null || fail "Missing required command: $tool"
  done
  docker compose version >/dev/null

  port=${SELF_HOST_API_PORT:-}
  root_path=${SELF_HOST_ROOT_PATH:-}
  if [[ -n "$port" ]]; then
    [[ "$port" =~ ^[1-9][0-9]{0,4}$ ]] && (( port <= 65535 )) ||
      fail "SELF_HOST_API_PORT must be a port from 1 to 65535"
  fi
  [[ -z "$root_path" || "$root_path" =~ ^(/[a-zA-Z0-9._~-]+)+$ ]] ||
    fail "SELF_HOST_ROOT_PATH must be empty or contain slash-separated URL path segments"

  umask 077
  mkdir -- "$state_dir"
  build_dir=$(mktemp -d "$state_dir/build.XXXXXXXX")
  extraction_container=
  cleanup_build() {
    if [[ -n "$extraction_container" ]]; then
      docker rm "$extraction_container" >/dev/null || true
    fi
    rm -rf -- "$build_dir"
  }
  trap cleanup_build EXIT

  project="salience-local-$(openssl rand -hex 8)"
  printf '%s\n' "$project" > "$project_file"
  commit=$(git -C "$root" rev-parse HEAD)

  mkdir "$build_dir/source" "$build_dir/image"
  git -C "$root" archive "$commit" pyproject.toml src | tar -x -C "$build_dir/source"
  git -C "$root" archive "$commit" Dockerfile alembic.ini migrations | tar -x -C "$build_dir/image"
  git -C "$root" archive "$commit" "$base" "$overlay" | tar -x -C "$state_dir"

  python3.13 -m venv "$build_dir/venv"
  python="$build_dir/venv/bin/python"
  "$python" -m pip wheel --no-deps --wheel-dir "$state_dir" "$build_dir/source"
  wheels=("$state_dir"/salience-*.whl)
  [[ ${#wheels[@]} == 1 && -f "${wheels[0]}" ]] || fail "Expected one Salience wheel"
  wheel=${wheels[0]}
  "$python" -m pip install "$wheel"
  cp -- "$wheel" "$build_dir/image/"
  docker build --tag "salience-self-host:$project" --iidfile "$build_dir/image-id" \
    --build-arg "SALIENCE_WHEEL_FILE=${wheel##*/}" "$build_dir/image"
  image_id=$(cat "$build_dir/image-id")

  extraction_container=$(docker create "$image_id")
  runtime="$build_dir/runtime"
  mkdir -p "$runtime/lib/python3.13"
  docker cp "$extraction_container:/usr/local/lib/python3.13/site-packages" "$runtime/lib/python3.13/"
  docker cp "$extraction_container:/usr/local/bin" "$runtime/"
  docker cp -L "$extraction_container:/usr/local/bin/python" "$runtime/python"
  "$python" "$root/scripts/build_publication_worker_launch_lock.py" \
    --application-commit "$commit" --wheel "$wheel" \
    --runtime-root "$runtime/lib/python3.13/site-packages" --interpreter-source "$runtime/python" \
    --lock "$state_dir/launch-lock.json" --independent-digest "$state_dir/launch-lock.sha256" \
    --control-dir "$state_dir/control"

  postgres_password=$(openssl rand -hex 32)
  control_token=$(openssl rand -hex 32)
  {
    printf 'SELF_HOST_IMAGE=%s\n' "$image_id"
    printf 'SELF_HOST_POSTGRES_PASSWORD=%s\n' "$postgres_password"
    printf 'CONTROL_PLANE_TOKEN=%s\n' "$control_token"
    printf 'SELF_HOST_API_PORT=%s\n' "$port"
    printf 'SELF_HOST_ROOT_PATH=%s\n' "$root_path"
    write_env_value WORKER_TASK_QUEUE "${WORKER_TASK_QUEUE:-}"
    write_env_value RESEARCH_RSS_FEED_URLS "${RESEARCH_RSS_FEED_URLS:-}"
    write_env_value RESEARCH_RSS_SEARCH_URLS "${RESEARCH_RSS_SEARCH_URLS:-}"
    write_env_value RESEARCH_ALLOWED_DOMAINS "${RESEARCH_ALLOWED_DOMAINS:-}"
    write_env_value RESEARCH_REQUEST_TIMEOUT_SECONDS "${RESEARCH_REQUEST_TIMEOUT_SECONDS:-}"
    write_env_value RESEARCH_MAX_RESPONSE_BYTES "${RESEARCH_MAX_RESPONSE_BYTES:-}"
    write_env_value RELEVANCE_JUDGE_COMMAND "${RELEVANCE_JUDGE_COMMAND:-}"
    write_env_value CLAIM_JUDGE_COMMAND "${CLAIM_JUDGE_COMMAND:-}"
    write_env_value RESEARCH_READ_ARTICLES "${RESEARCH_READ_ARTICLES:-}"
  } > "$build_dir/deployment.env"
  mv -- "$build_dir/deployment.env" "$deployment_env"
  printf 'Built source %s as image %s\n' "$commit" "$image_id"
)

if [[ ! -e "$state_dir" && "$action" == up ]]; then
  initialize
fi
if [[ ! -f "$deployment_env" || ! -f "$project_file" || ! -f "$state_dir/$base" ||
      ! -f "$state_dir/$overlay" || ! -f "$state_dir/control/launch-v4-publication-worker.py" ||
      ! -f "$state_dir/control/publication-worker-launch-lock.json" ||
      ! -f "$state_dir/control/publication-worker-launch-lock.sha256" ]]; then
  fail "No complete deployment at $state_dir. Preserve this directory and use an unused state path to initialize a fresh deployment."
fi
project=$(cat "$project_file")
[[ "$project" =~ ^salience-local-[0-9a-f]{16}$ ]] || fail "Invalid saved Compose project name"

compose() {
  env -u CONTROL_PLANE_TOKEN -u SELF_HOST_IMAGE -u SELF_HOST_POSTGRES_PASSWORD \
    -u SELF_HOST_API_PORT -u SELF_HOST_ROOT_PATH -u WORKER_TASK_QUEUE -u COMPOSE_PROFILES \
    -u RESEARCH_RSS_FEED_URLS -u RESEARCH_RSS_SEARCH_URLS -u RESEARCH_ALLOWED_DOMAINS \
    -u RESEARCH_REQUEST_TIMEOUT_SECONDS -u RESEARCH_MAX_RESPONSE_BYTES -u RELEVANCE_JUDGE_COMMAND \
    -u CLAIM_JUDGE_COMMAND -u RESEARCH_READ_ARTICLES \
    SELF_HOST_CONTROL_DIR="$state_dir/control" \
    docker compose --project-name "$project" --env-file "$deployment_env" \
    -f "$state_dir/$base" -f "$state_dir/$overlay" --profile application "$@"
}

if [[ "$action" == compose ]]; then
  compose "$@"
else
  compose config --quiet
  compose up -d --wait --wait-timeout 180
  printf 'Salience is listening on http://%s\n' "$(compose port api 8000)"
  root_path=$(sed -n 's/^SELF_HOST_ROOT_PATH=//p' "$deployment_env")
  if [[ -n "$root_path" ]]; then
    printf 'The reverse proxy should strip prefix %s when forwarding requests.\n' "$root_path"
  fi
  printf 'Private deployment configuration is at %s\n' "$deployment_env"
fi
