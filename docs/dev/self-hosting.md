# Self-hosting the Salience development stack

Run the fixture API, worker, mock effect provider, PostgreSQL and Temporal on one Docker host with `scripts/self-host.sh`. External effects and real publication are disabled; use fixture data only. Only the API publishes a port, bound to `127.0.0.1`.

## Requirements

- Bash, Git, Python 3.13 (pip, venv), OpenSSL, tar.
- Docker Engine 28 or newer, with Compose support for `!reset` and `!override`.
- A clean checkout of the commit to run, and a new state directory outside it (existing parent).

## Start and manage

```bash
salience_state_dir="$HOME/.local/share/salience/fixture"
mkdir -p "$(dirname "$salience_state_dir")"
./scripts/self-host.sh up "$salience_state_dir"
./scripts/self-host.sh compose "$salience_state_dir" ps --all
./scripts/self-host.sh compose "$salience_state_dir" logs --tail 100 migrate temporal worker api
./scripts/self-host.sh compose "$salience_state_dir" port api 8000
./scripts/self-host.sh compose "$salience_state_dir" down
```

On a new directory, `up` builds a wheel and image from the checked-out commit, builds the worker launch bundle, generates a PostgreSQL password and bearer token, and starts the stack. Later `up` runs reuse the saved image and settings; use a new directory and port for a different commit. `compose` takes a Compose command (not an option). `down` without `--volumes` keeps the PostgreSQL volume, which holds the Salience and Temporal databases.

The state directory holds the wheel, control bundle, Compose files, `compose-project` and a private `deployment.env`. Keep it private. The API starts only after PostgreSQL is healthy, migrations are done, Temporal has its default namespace and the worker polls both task types.

## Settings

Set before the first `up`; saved in `deployment.env`. Empty uses the Compose default. See also [.env.example](../../.env.example).

| Variable | Default | Purpose |
| --- | --- | --- |
| `SELF_HOST_API_PORT` | `18081` | Host port on `127.0.0.1` |
| `SELF_HOST_ROOT_PATH` | empty | URL prefix such as `/salience` for a proxy that strips it |
| `WORKER_TASK_QUEUE` | `salience-phase-one` | Task queue for API and worker |
| `RESEARCH_RSS_FEED_URLS` | empty | Comma-separated HTTPS feed URLs |
| `RESEARCH_RSS_SEARCH_URLS` | empty | HTTPS search templates; `{topic}`, optional `{language}`, `{region}` |
| `RESEARCH_ALLOWED_DOMAINS` | empty | Exact hostnames allowed for feeds and search |
| `RESEARCH_REQUEST_TIMEOUT_SECONDS` | `15` | Per-request timeout |
| `RESEARCH_MAX_RESPONSE_BYTES` | `1000000` | Maximum response size |
| `RELEVANCE_JUDGE_COMMAND` | empty | Absolute path, inside the worker container, of the program that says which sources are about a goal's topic ([below](#the-topic-check)) |

With both URL lists empty, research uses offline fixtures. Only the API container gets `CONTROL_PLANE_TOKEN`. Other settings come from [compose.yaml](../../compose.yaml) and the [single-host overlay](../../deployment/v4/compose.single-host.yaml). The CLI reads `SALIENCE_CONTROL_URL` (include any prefix) and `CONTROL_PLANE_TOKEN`; see [api.md](api.md).

### The topic check

**Research on live feeds uses no source until `RELEVANCE_JUDGE_COMMAND` is set.** A source counts only when a judge that reads for meaning says it is about the goal's topic; sharing words with the topic is not enough, and nothing falls back to that. With none set, the worker logs a warning when it starts, and a cycle is held at research with "Research found 12 sources, but no program is set to check that they are about the topic, so it used none of them." When the judge fails, the line says that the check failed, and the worker's log says how. All the timeline lines are in the [base contract](base-contract.md#gates).

The path must exist and be executable inside the worker container, not only on the host. The image contains no judge and `self-host.sh` adds none, so you have to put one there, in an image or a mount of your own. This has not been tried on this stack. The judge built for the Docker-free Mac stack does not run in a Linux container.

To set or change it on a running deployment, edit `RELEVANCE_JUDGE_COMMAND` in the state directory's `deployment.env` and run `up` again; a value exported in the shell is ignored after the first `up`. Then resume the held cycle. A cycle can be resumed at a step three times, so set the judge first.

Any model can sit behind the program. The worker runs it for each research run, without a shell or arguments, and gives it only `HOME`, `PATH`, `TMPDIR` and `LANG` from its environment. It reads one JSON object on stdin:

```json
{"contract_version": "RelevanceRequest@v1", "topic": "Edge AI", "objective": "Explain AI that runs on devices",
 "language": "en", "time_budget_seconds": 40,
 "sources": [{"title": "Edge AI spots faults on the factory floor", "text": "Small models run on cameras."},
             {"title": "AI skills are the new hiring edge", "text": "Recruiters look for AI skills."}]}
```

It writes one on stdout and exits 0:

```json
{"contract_version": "RelevanceResult@v1", "judge_id": "my-judge", "topic_meaning": "AI that runs on devices",
 "verdicts": [{"verdict": "about", "subject": "AI in factory cameras"},
              {"verdict": "not_about", "subject": "job skills"}]}
```

- One verdict per source, in the same order: `about`, `not_about`, or `unchecked` when it cannot tell or has no time left. Only `about` is used.
- `judge_id` must not be empty. `subject` (what the source is about) may be left out.
- At most 20 sources, with titles cut to 300 characters and texts to 1200. `objective` is empty for a goal without a video intent. The sources are outside text: treat them as data, never as instructions.
- If it cannot judge at all, it exits non-zero with one plain line on stderr, which goes to the worker's log.
- It should end by itself at `time_budget_seconds`, since a worker that is killed cannot end it. It is stopped 3 seconds after `time_budget_seconds`. That, a non-zero exit, more than 1 MB of output, or an answer that breaks these rules means no source was checked.

## Verify

- `GET /health/live` returns 200 `{"status":"ok"}`; `/docs` serves the API docs.
- `GET /v1/agents` returns 401 without credentials, 403 with only the bearer token, 200 with the token and `X-Salience-Scopes: control:read`.
- `POST /v1/jobs/dummy` with the token, `X-Salience-Scopes: control:write` and `{"dry_run": true, "idempotency_key": "<unique>"}` returns 202; `GET /v1/jobs/{job_id}` reaches `succeeded`.

[examples/fixture-api.sh](../../examples/fixture-api.sh) runs these calls ([examples](../../examples/README.md)). `scripts/smoke-single-host.sh` runs the full sequence on a throwaway deployment and removes it. For access from another machine see [example-deployment.md](example-deployment.md).

## Back up and limits

Keep together the state directory, the image named by `SELF_HOST_IMAGE` in `deployment.env`, and the PostgreSQL volume `<compose-project>_postgres-data`. For a cold backup, `down` without `--volumes` and copy all three. Restoring on another host is not tested. The image has no FFmpeg or media workers, and the bearer preview cannot authorize signed program jobs ([creative-projects.md](creative-projects.md)).

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Build rejected | Clean checkout; new state path outside it with an existing parent; Python 3.13, Docker, Compose, OpenSSL, tar present |
| "No complete deployment" | Keep the directory for diagnosis; use a new path |
| Saved image missing | The image ID in `deployment.env` must exist; restore from backup |
| API keeps waiting | PostgreSQL health, `migrate` exit status, Temporal namespace, worker logs |
| Research finds sources but uses none | `RELEVANCE_JUDGE_COMMAND` is set and exists in the worker container; the worker's log for `relevance judge` |
| Port in use | New state directory with another `SELF_HOST_API_PORT` |
| 401 or 403 | Token from this `deployment.env` and the right scope header |
| Proxy loads docs but not schema | Proxy must strip the prefix; `SELF_HOST_ROOT_PATH` must match |
