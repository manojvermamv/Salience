# Fixture API examples

Start the [single-host fixture](../docs/dev/self-hosting.md) first. [fixture-api.sh](fixture-api.sh) needs Bash, `curl`, `jq` and `openssl`. It reads the port and bearer token from the state directory's `deployment.env` and calls the API on loopback. For the Docker-free stack, pass `~/.local/share/salience/dev`: the script then reads its `token` file and uses port 8000 (`API_PORT` overrides).

```bash
./examples/fixture-api.sh "$salience_state_dir" dummy
```

Submits a dry-run dummy job with a fresh idempotency key and prints the finished job (`state: "succeeded"`, `dry_run: true`).

```bash
./examples/fixture-api.sh "$salience_state_dir" video-brief
```

Creates a fixture workspace and content program, then starts a one-off base run (`POST /v1/base/runs`, mode `draft`, spending limit zero) carrying [video-intent.json](video-intent.json). It waits for the cycle to stop moving and prints its state, outputs and timeline, then the content brief and its lineage if there is one. With both RSS settings empty research uses offline sources, which find nothing for a video intent, so expect the cycle to be held with a timeline sentence saying why and the script to say no brief was produced. Review source evidence before relying on any claim.

[render-ltx-mlx.py](render-ltx-mlx.py) is a local Apple Silicon renderer for the creative render contract; see [creative-projects.md](../docs/dev/creative-projects.md).
