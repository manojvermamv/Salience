# Fixture API examples

Start the [single-host fixture](../docs/dev/self-hosting.md) first. [fixture-api.sh](fixture-api.sh) needs Bash, `curl`, `jq` and `openssl`. It reads the port and bearer token from the state directory's `deployment.env` and calls the API on loopback. For the Docker-free stack, pass `~/.local/share/salience/dev`: the script then reads its `token` file and uses port 8000 (`API_PORT` overrides).

```bash
./examples/fixture-api.sh "$salience_state_dir" dummy
```

Submits a dry-run dummy job with a fresh idempotency key and prints the finished job (`state: "succeeded"`, `dry_run: true`).

```bash
./examples/fixture-api.sh "$salience_state_dir" video-brief
```

Creates a fixture workspace and content program, then starts a one-off base run (`POST /v1/base/runs`, mode `draft`, spending limit zero) carrying [video-intent.json](video-intent.json). It waits for the cycle to stop moving and prints its state, outputs and timeline, then the research run's brief (from `outputs.research_job_id`, its `output.content_brief_id`), which carries the `video_intent` and its `research_plan`. If the cycle reached the creative step it also prints the creative run's `production_plan`.

With RSS sources configured ([self-hosting](../docs/dev/self-hosting.md)), research uses only sources that the program named by `RELEVANCE_JUDGE_COMMAND` says are about the topic; without that setting it uses none and the cycle is held at research. The cycle reaches the creative step only when research finds claims and at least one is verified. There the creative step refuses (`video_intent_production_unavailable`) and the cycle is held with "The production plan is ready; this stack cannot yet check rendered shots against the video's intent, so it made no video."; the creative run returns the `production_plan`. Offline limit: with both RSS settings empty (so on the Docker-free stack unless [live research is turned on](../docs/dev/base-contract.md#run-it-on-a-mac-without-docker)), research proposes no claims for a video intent, so expect the cycle to be held at the evidence gate ("This cycle's research source cannot search for a video's topic, so there was no text to draft claims from.") and the script to say there is no production plan yet. Review source evidence before relying on any claim.

[render-ltx-mlx.py](render-ltx-mlx.py) is a local Apple Silicon renderer for the creative render contract; see [creative-projects.md](../docs/dev/creative-projects.md).
