#!/usr/bin/env bash
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)

if (( $# != 2 )); then
  printf 'Usage: %s STATE_DIR dummy|video-brief\n' "$0" >&2
  exit 2
fi
salience_state_dir=$1
example=$2
if [[ -r "$salience_state_dir/deployment.env" ]]; then
  salience_port=$(sed -n 's/^SELF_HOST_API_PORT=//p' "$salience_state_dir/deployment.env")
  salience_token=$(sed -n 's/^CONTROL_PLANE_TOKEN=//p' "$salience_state_dir/deployment.env")
elif [[ -r "$salience_state_dir/token" ]]; then
  # Local stack from scripts/dev-local-stack.sh: token file, API on API_PORT (default 8000).
  salience_port=${API_PORT:-8000}
  salience_token=$(<"$salience_state_dir/token")
else
  printf 'A running fixture state directory with deployment.env (or the local stack token file) is required.\n' >&2
  exit 2
fi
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

# Wait until a base cycle stops moving: completed, held, waiting, or ended.
salience_wait_cycle() {
  local cycle_id=$1 cycle state=unknown attempt
  for ((attempt = 0; attempt < 90; attempt++)); do
    cycle=$(salience_request read "/v1/base/cycles/$cycle_id") || return 1
    state=$(jq -er '.state' <<< "$cycle") || return 1
    case "$state" in
      running) sleep 1 ;;
      *) printf '%s\n' "$cycle"; return 0 ;;
    esac
  done
  printf 'Timed out waiting for cycle %s\n' "$cycle_id" >&2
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

    run=$(jq -n --arg workspace "$workspace_id" --arg program "$program_id" \
        --arg topic "$topic" --slurpfile intent "$example_dir/video-intent.json" \
        '{workspace_id: $workspace, content_program_id: $program, niche: $topic,
          mode: "draft", max_cycle_spend_micros: 0, video_intent: $intent[0]}' |
      salience_request write /v1/base/runs --json @-)
    cycle_id=$(jq -er '.cycle.cycle_id' <<< "$run")
    cycle=$(salience_wait_cycle "$cycle_id")
    jq '{state, stage, outputs, timeline: [.timeline[].summary]}' <<< "$cycle"

    # The research run's brief carries the video intent and the research plan, whatever happens next.
    research_job=$(jq -er '.outputs.research_job_id' <<< "$cycle")
    research_brief=$(salience_request read "/v1/intelligence/runs/$research_job" |
      jq -r '.output.content_brief_id // empty')
    if [[ -z "$research_brief" ]]; then
      printf 'Research wrote no brief; the timeline above says why.\n'
      exit 0
    fi
    salience_request read "/v1/intelligence/briefs/$research_brief" |
      jq '{research_brief_id: .brief_id, video_intent: .content.video_intent, research_plan: .content.research_plan}'

    # Only a cycle that got past the brief stage has a creative run; it holds with the production plan.
    creative_job=$(jq -r '.outputs.creative_job_id // empty' <<< "$cycle")
    if [[ -z "$creative_job" ]]; then
      printf 'The cycle did not reach the creative step, so there is no production plan yet.\n'
      exit 0
    fi
    salience_request read "/v1/creative/runs/$creative_job" |
      jq '{state, denial_reason: .output.denial_reason, production_plan: .output.production_plan}'
    ;;
  *)
    printf 'Unknown example: %s\n' "$example" >&2
    exit 2
    ;;
esac
