#!/usr/bin/env bash
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)

if (( $# != 2 )); then
  printf 'Usage: %s STATE_DIR dummy|video-brief\n' "$0" >&2
  exit 2
fi
salience_state_dir=$1
example=$2
if [[ ! -r "$salience_state_dir/deployment.env" ]]; then
  printf 'A running fixture state directory with deployment.env is required.\n' >&2
  exit 2
fi
salience_port=$(sed -n 's/^SELF_HOST_API_PORT=//p' "$salience_state_dir/deployment.env")
salience_token=$(sed -n 's/^CONTROL_PLANE_TOKEN=//p' "$salience_state_dir/deployment.env")
if [[ ! "$salience_port" =~ ^[0-9]+$ || -z "$salience_token" ]]; then
  printf 'The fixture port or bearer token is missing.\n' >&2
  exit 2
fi
salience_api="http://127.0.0.1:$salience_port"

salience_request() {
  local scope=$1 path=$2
  shift 2
  curl --fail-with-body --silent --show-error --max-time 10 --noproxy '*' \
    --header @<(printf 'Authorization: Bearer %s\n' "$salience_token") \
    --header "X-Salience-Scopes: control:$scope" "$@" "$salience_api$path"
}

salience_wait() {
  local path=$1 job state=unknown attempt
  for ((attempt = 0; attempt < 60; attempt++)); do
    job=$(salience_request read "$path") || return 1
    state=$(jq -er '.state' <<< "$job") || return 1
    case "$state" in
      succeeded) printf '%s\n' "$job"; return 0 ;;
      failed|denied|cancelled) printf '%s\n' "$job" >&2; return 1 ;;
    esac
    sleep 1
  done
  printf 'Timed out waiting for %s (last state %s)\n' "$path" "$state" >&2
  return 1
}

case "$example" in
  dummy)
    job_id=$(jq -n --arg key "fixture-dummy-$(openssl rand -hex 8)" \
        '{dry_run: true, idempotency_key: $key}' |
      salience_request write /v1/jobs/dummy --json @- | jq -er '.job_id')
    salience_wait "/v1/jobs/$job_id" | jq -e 'select(.dry_run == true)'
    ;;
  video-brief)
    example_id=$(openssl rand -hex 8)
    topic='Container gardening for small balconies'
    workspace_id=$(jq -n --arg slug "fixture-video-$example_id" \
        '{slug: $slug, display_name: "Video example workspace"}' |
      salience_request write /v1/workspaces --json @- | jq -er '.workspace_id')
    program_id=$(jq -n --arg topic "$topic" \
        '{slug: "balcony-gardening", name: "Balcony gardening", niche: $topic}' |
      salience_request write "/v1/workspaces/$workspace_id/programs" --json @- |
      jq -er '.content_program_id')

    job_id=$(jq -n --arg workspace "$workspace_id" --arg program "$program_id" \
        --arg topic "$topic" --arg key "fixture-video-$example_id" \
        --slurpfile intent "$example_dir/video-intent.json" \
        '{workspace_id: $workspace, content_program_id: $program, niche: $topic,
          dry_run: true, idempotency_key: $key, video_intent: $intent[0]}' |
      salience_request write /v1/intelligence/runs --json @- | jq -er '.job_id')
    run=$(salience_wait "/v1/intelligence/runs/$job_id")
    brief_id=$(jq -r '.output.content_brief_id // empty' <<< "$run")
    if [[ -z "$brief_id" ]]; then
      jq . <<< "$run"
      printf 'This run completed without a content brief.\n'
      exit 0
    fi
    salience_request read "/v1/intelligence/briefs/$brief_id" | jq .
    salience_request read "/v1/intelligence/briefs/$brief_id/lineage" | jq .
    ;;
  *)
    printf 'Unknown example: %s\n' "$example" >&2
    exit 2
    ;;
esac
