# Fixture API examples

Run these Bash examples from the repository root after starting the single-host fixture stack. They use `curl`, `jq`, and `openssl` and call the API on the Docker host's loopback interface. The video example uses offline research when both RSS URL settings are empty. [Self-hosting guide](../docs/dev/self-hosting.md)

## Connect to the fixture API

Set `salience_state_dir` to the directory you passed to `scripts/self-host.sh`. The API port and bearer token come from its private `deployment.env`. Each request includes the scope for its operation.

```bash
salience_state_dir="$HOME/.local/share/salience/fixture"
salience_port=$(sed -n 's/^SELF_HOST_API_PORT=//p' "$salience_state_dir/deployment.env")
salience_token=$(sed -n 's/^CONTROL_PLANE_TOKEN=//p' "$salience_state_dir/deployment.env")
salience_api="http://127.0.0.1:$salience_port"

salience_request() {
  local scope=$1 path=$2
  shift 2
  curl --fail-with-body --silent --show-error --max-time 10 --noproxy '*' \
    --header @<(printf 'Authorization: Bearer %s\n' "$salience_token") \
    --header "X-Salience-Scopes: control:$scope" "$@" "$salience_api$path"
}

salience_wait() {
  local path=$1 job state attempt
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
```

## Run a dry-run dummy job

Submitting the job returns HTTP 202 and a `job_id`. A completed readback shows `state: "succeeded"` and `dry_run: true`.

```bash
(
  set -euo pipefail
  job_id=$(jq -n --arg key "fixture-dummy-$(openssl rand -hex 8)" \
      '{dry_run: true, idempotency_key: $key}' |
    salience_request write /v1/jobs/dummy --json @- | jq -er '.job_id')
  salience_wait "/v1/jobs/$job_id" | jq -e 'select(.dry_run == true)'
)
```

## Research a topic and read its content brief

Create a fixture workspace and content program, then submit a dry-run intelligence request with the [video intent](video-intent.json). The example uses an urban gardening topic. The fixture worker can produce a brief with a research plan and source lineage.

```bash
(
  set -euo pipefail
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
      --slurpfile intent examples/video-intent.json \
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
)
```

Use the top-level `state` when polling. In a successful response, the nested `output.state` can be `completed`. Read both the brief and its lineage before using research claims. The output of this example is a brief for review.
