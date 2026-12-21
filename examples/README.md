# Fixture API examples

Start the [single-host fixture](../docs/dev/self-hosting.md) first. [fixture-api.sh](fixture-api.sh) needs Bash, `curl`, `jq` and `openssl`. It reads the port and bearer token from the state directory's `deployment.env` and calls the API on loopback.

```bash
./examples/fixture-api.sh "$salience_state_dir" dummy
```

Submits a dry-run dummy job with a fresh idempotency key and prints the finished job (`state: "succeeded"`, `dry_run: true`).

```bash
./examples/fixture-api.sh "$salience_state_dir" video-brief
```

Creates a fixture workspace and content program, then submits [video-intent.json](video-intent.json) as a dry-run research run. With both RSS settings empty it uses offline sources. It prints the content brief and its lineage, or a note if the run produced no brief. Review source evidence before relying on any claim.

[render-ltx-mlx.py](render-ltx-mlx.py) is a local Apple Silicon renderer for the creative render contract; see [creative-projects.md](../docs/dev/creative-projects.md).
