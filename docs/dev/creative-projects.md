# Local creative projects

A creative project is a private directory (absolute path, outside the checkout, owner-only) holding an editable production plan, rights-attested assets by SHA-256, and numbered revisions. Everything runs through `content creative project ...` (`content` is `salience.cli:main`). Every edit makes a new revision; pass the current one as `--revision`.

Limits:

- Personal-media (avatar) execution is blocked; preflight reports `isolation_blocked`.
- Platform acceptance of exports is not checked; export checks are local only.
- Local exports cannot publish; real publication is disabled.
- Only enabled, approved, zero-cost providers run, and model endpoints must be loopback.
- FFmpeg and media workers are not in the Docker image ([self-hosting.md](self-hosting.md)).
- Reviews record the reviewer by declaration; a human must watch and listen. Open work: [remaining-work.md](../remaining-work.md).

## Worked path

```bash
content creative project plan-schema                # print the plan schema
content creative project validate-plan --plan "$plan"
content creative project --directory "$project" init --plan "$plan"
content creative project --directory "$project" put shot "$clip" --slot 1 --revision 1 \
  --rights "$rights_record" --attested-by "$operator"
content creative project --directory "$project" put speech "$wav" --revision 2 \
  --rights "$rights_record" --attested-by "$operator"
content creative project --directory "$project" put captions "$vtt" --revision 3 \
  --rights "$rights_record" --attested-by "$operator"
```

To change a shot, run `edit-plan --plan "$plan" --revision N`, then `put` a new clip for it. To generate a candidate instead of supplying one (then accept it with `put`):

```bash
content creative project --directory "$project" generate shot --slot 1 --revision "$revision" \
  --config "$policy" --provider "$provider" --request "$request" --output "$candidate"
content creative project --directory "$project" assemble --revision "$revision"
content creative project --directory "$project" serve --revision "$revision"   # play the master
content creative project --directory "$project" review --revision "$revision" \
  --review "$review_json" --reviewer "$reviewer"
content creative project --directory "$project" export instagram-reels \
  --revision "$revision" --output "$new_reel"
```

`assemble` writes `exports/<revision>/master.mp4`, `captions.vtt` and `receipt.json` (1280x720). The review JSON is `VideoReview@v1` (`AudioReview@v1` for audio): `revision_sha256`, `plan_sha256`, `asset_sha256` and `captions_sha256` from the receipt, plus `checks` (`status` pass or fail, with `evidence`), `action_timestamps_ms` and `claims_and_labels_evidence`. The request JSON has `plan_sha256`, `revision`, `provider`, `kind`, `slot`, `prompt` and `approval`.

## Other subcommands

| Command | What it does |
| --- | --- |
| `show` | Print revision and hashes |
| `draft --brief F --planner-executable P --planner-sha256 D` | Draft a plan with an approved planner executable |
| `bind-asset NAME FILE --revision N --rights R --attested-by W` | Bind an approved non-personal generation input |
| `provider-schema`, `providers --config F` | Show the policy schema or effective selections (no model call) |
| `research --config F --brief F` | Summarize a brief with a planning/research provider |
| `preflight-generation --revision N [--mode manual] ...` | Hash-check configured workers without launching them |
| `enqueue ACTION --job-id U --revision N` | Queue `generate`, `assemble`, `export` or `export-audio` |
| `run-job U [--retry] [--reconcile-interrupted]` | Run a queued job once |
| `job-status U`, `cancel-job U` | Inspect or cancel a job |
| `export-audio --revision N --output F` | Write a narration WAV |
| `check-export PROFILE FILE` | Check a file against `youtube-shorts`, `instagram-reels` or `tiktok` |
| `select-avatars --revision N --selection F` | Select program avatars (does not enable generation) |

Avatar inventory: `content creative avatar` (`list`, `inspect`, `create`, `revise`, `revoke`, `authorize`, `media`, each with `--program-id`), `/v1/programs/{program_id}/avatars` routes, and the console at `/creative/avatars`.

## Provider configuration

| Name | Purpose |
| --- | --- |
| Policy JSON (`--config`) | Owner-writable file outside the project: `providers` (`adapter`, `capabilities`, `model`, `enabled`, `approved`, `cost_micros`), `defaults`, `overrides` |
| Registry JSON (`--registry`) | Legacy: `providers` with absolute `executable`, `sha256`, `kinds`, `timeout_seconds` (1-3600) |
| `openai-compatible` adapter | `planning`, `research`; `base_url` is HTTP IPv4 loopback with port and `/v1`; also `timeout_seconds`, `max_input_bytes` |
| `credential_env` | Name of a `SALIENCE_PROVIDER_*` variable holding the key |
| `local-worker` adapter | `footage`, `speech`, `lip_sync`; `max_duration_seconds`, `kinds`, `worker`, approved fictional recipes |
| `--provider NAME` | Pick an allowed provider; there is no fallback |
| `SALIENCE_AVATAR_OBJECT_BUCKET`, `OBJECT_STORE_ENDPOINT` | Avatar media reads |

Example policy: [test_content_project_configured.py](../../tests/unit/test_content_project_configured.py).

## Structured video intent

```bash
content intelligence start --dry-run --workspace-id "$workspace" --program-id "$program" \
  --niche "desk plant care" --idempotency-key "$key" --video-intent-json intent.json
content intelligence resume-brief "$job"   # brief and lineage once the run succeeds
content creative render-local --plan production-plan.json --renderer "$renderer" \
  --output candidate.mp4 --timeout-seconds 3600 > render-receipt.json
content creative verify-review --plan production-plan.json --asset candidate.mp4 \
  --review video-review.json
```

The intent is `VideoIntent@v1` ([video_intent.py](../../src/salience/intelligence/video_intent.py)). The creative workflow returns a `production_plan`; save it as `production-plan.json`. The renderer is a trusted executable taking the plan and an output MP4 path. [render-ltx-mlx.py](../../examples/render-ltx-mlx.py) is an Apple Silicon example (`SALIENCE_LTX_WEIGHTS`, optional `SALIENCE_LTX_DIALOGUE`, `SALIENCE_LTX_REFERENCE`).

## Hosted project jobs

Set on API and worker: `SALIENCE_DEPLOYMENT_MODE=fixture`, `SALIENCE_EFFECTS_ENABLED=false`, the same `TEMPORAL_TARGET` and `WORKER_TASK_QUEUE`. One project uses `SALIENCE_PROJECT_WORKSPACE`, `SALIENCE_PROJECT_PROGRAM`, `SALIENCE_PROJECT_ROOT`, `SALIENCE_PROJECT_POLICY`, `SALIENCE_PROJECT_EXCHANGE` (absolute paths) and, on the API, `SALIENCE_PROJECT_OWNER_TOKEN` (not the control token; send `X-Salience-Scopes`). Several programs use `SALIENCE_PROJECT_REGISTRY` (JSON array of `{program, root, exchange, policy}`), `SALIENCE_WORKSPACE_ID`, `DATABASE_URL` and `SALIENCE_IDENTITY_ISSUER`, `SALIENCE_IDENTITY_AUDIENCE`, `SALIENCE_IDENTITY_PUBLIC_KEY_FILE` with signed bearers.

| Route under `/v1/creative/programs/{program}/jobs` | Purpose |
| --- | --- |
| `GET /{job_id}` | Job record |
| `POST /{job_id}/submit` | Schedule (202); body `dry_run: true`, `approved: true`, `revision_sha256`, `attempts: 0` |
| `POST /{job_id}/resume` | Resume a held or failed attempt |
| `POST /{job_id}/cancel` | Cancel queued work or stop generation |
| `GET /{job_id}/media/{name}` | Verified `master.mp4`, `captions.vtt`, `narration.wav` |

A private `ProjectJobs` bridge ([project_jobs.py](../../src/salience/api/routes/project_jobs.py)) is off by default and injected in code; see [test_content_project_api.py](../../tests/unit/test_content_project_api.py). Signed multi-program access is tested in [test_project_programs.py](../../tests/integration/test_project_programs.py).
