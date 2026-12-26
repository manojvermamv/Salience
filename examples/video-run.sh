#!/usr/bin/env bash
# Ask a running Salience for one video run over its API, wait until it stops moving, and print what it made.
set -euo pipefail

example_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)

if (( $# != 1 )); then
  printf 'Usage: %s STATE_DIR\n' "$0" >&2
  exit 2
fi
salience_state_dir=$1
if [[ ! -r "$salience_state_dir/token" ]]; then
  printf 'No token file in %s. Start Salience first.\n' "$salience_state_dir" >&2
  exit 2
fi
salience_port=${API_PORT:-8000}
salience_token=$(<"$salience_state_dir/token")
if [[ ! "$salience_port" =~ ^[0-9]+$ || -z "$salience_token" ]]; then
  printf 'The port or the token is missing.\n' >&2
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

# Wait until a cycle stops moving: completed, held, waiting, or ended.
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

example_id=$(openssl rand -hex 8)
topic='Container gardening for small balconies'
workspace_id=$(jq -n --arg slug "example-video-$example_id" \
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

# The brief that research wrote carries the wish for the video and the research plan, whatever happens next.
research_job=$(jq -er '.outputs.research_job_id' <<< "$cycle")
research_brief=$(salience_request read "/v1/intelligence/runs/$research_job" |
  jq -r '.output.content_brief_id // empty')
if [[ -z "$research_brief" ]]; then
  printf 'Research wrote no brief; the timeline above says why.\n'
  exit 0
fi
salience_request read "/v1/intelligence/briefs/$research_brief" |
  jq '{research_brief_id: .brief_id, video_intent: .content.video_intent, research_plan: .content.research_plan}'
