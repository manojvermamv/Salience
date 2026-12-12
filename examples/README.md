# Fixture API examples

Start the [single-host fixture](../docs/dev/self-hosting.md). These examples use Bash, `curl`, `jq`, and `openssl`. The [runner](fixture-api.sh) reads the fixture port and bearer token from the supplied state directory and calls the API on host loopback.

## Run a dry-run dummy job

```bash
./examples/fixture-api.sh "$salience_state_dir" dummy
```

The runner submits a dry-run dummy job with a fresh idempotency key. It prints the saved job with `state: "succeeded"` and `dry_run: true`.

## Research a topic and read its content brief

```bash
./examples/fixture-api.sh "$salience_state_dir" video-brief
```

The runner creates a fixture workspace and content program, then submits the [sample video intent](video-intent.json) with `dry_run: true`. The fixture uses offline sources when both RSS URL settings are empty. It prints the persisted brief and lineage when a brief was created. If the run completed without a brief, it prints that result.

The job's top-level `state` is the polling status. Read `output.content_brief_id` on success and fetch both the brief and its lineage. Review source evidence before using any research claims.
