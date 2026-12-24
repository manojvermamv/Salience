# Local creative projects

A creative project is a private directory (absolute path, outside the checkout, owner-only) holding the original plan, rights-attested assets stored by SHA-256, and numbered revisions. Everything runs through `content creative project ...` (`content` is `salience.cli:main`), from a shell or an agent. Every successful edit makes a new revision; pass the current one as `--revision`.

Two ways in:

- **Editable project**: shot-by-shot plan, clips, speech, captions, assembly and review (sections 1-8).
- **Structured video intent**: a research brief and an immutable shot plan rendered by a standalone renderer (sections 9-10).

Hosted delivery through Temporal is in sections 11-12.

Limits on this branch:

- Personal-media (avatar) generation is blocked; preflight reports `isolation_blocked`.
- Export checks are local only; platform acceptance is not tested. Local exports cannot publish.
- Only enabled, approved, zero-cost providers run; model endpoints must be loopback.
- FFmpeg and media workers are not in the Docker image ([self-hosting.md](self-hosting.md)).
- Reviews record the reviewer by declaration. A human must watch and listen. Open work: [remaining-work.md](../remaining-work.md).

## 1. Plan and create the project

```bash
content creative project plan-schema                 # schema for a planning agent or editor
content creative project validate-plan --plan "$plan"
content creative project --directory "$project" init --plan "$plan"
content creative project --directory "$project" show  # revision and hashes
```

The plan holds the brief, outcome format (full video, short video, one shot or audio narration), timeline, spoken lines, captions and worker-neutral instructions. It can also propose scenes, motion, text overlays, transitions and named asset requirements. It cannot choose credentials, consent or spending.

To draft with an approved planner executable instead (it receives a staged JSON request and an output path):

```bash
content creative project --directory "$project" draft --brief "$brief" \
  --planner-executable "$planner" --planner-sha256 "$digest"
```

In code, `draft_editable_plan(brief, gateway=approved_gateway)` drafts through an approved model endpoint; wrap the gateway in `RecordedModelGateway` to keep invocation evidence.

To revise, submit a human-edited copy. Earlier plans and revisions are kept. Changed shots need new clips; unchanged slots keep their hashes; changed dialogue or captions need new tracks.

```bash
content creative project --directory "$project" edit-plan --revision "$revision" --plan "$edited"
```

## 2. Add media

Add every planned shot in order, the final speech mix and a UTF-8 WebVTT file. Rights records are operator attestations: keep the real releases, provenance and original captures separately.

```bash
content creative project --directory "$project" put shot "$clip" --slot 1 --revision "$revision" \
  --rights "$rights_record" --attested-by "$operator"
content creative project --directory "$project" put speech "$wav" --revision "$revision" \
  --rights "$rights_record" --attested-by "$operator"
content creative project --directory "$project" put captions "$vtt" --revision "$revision" \
  --rights "$rights_record" --attested-by "$operator"
```

Salience trims from the start of each clip and refuses a clip too short for its slot, so trim to the intended action first. The master replaces source audio with the speech mix. For a shot with a voice override, use `put speech --slot N`.

## 3. Assemble, play and review

```bash
content creative project --directory "$project" assemble --revision "$revision"
content creative project --directory "$project" serve --revision "$revision"
```

`assemble` writes `exports/<revision>/master.mp4`, `captions.vtt` and `receipt.json`: a 1280x720, 30 fps H.264/AAC master that is fully decoded and hashed. Later revisions reuse compatible shots; if only captions changed since the previous verified revision, the MP4 is copied and only captions and receipt are rebuilt (the new revision still needs its own review). Transitions supported: hard cut, crossfade, dip to black, timed text (needs FFmpeg drawtext and a font). Effects center on the cut at 30 fps; allow at least two frames each and keep them apart.

`serve` prints a random, short-lived URL. Keep it private and open it on loopback or a private tunnel. It serves only that revision's verified media. Playback on Windows, Linux, Android Chrome and iOS Safari needs its own evidence.

Record a review with `VideoReview@v1` JSON:

| Field | Content |
| --- | --- |
| `revision_sha256`, `plan_sha256`, `asset_sha256`, `captions_sha256` | Copied from the assembly receipt |
| `checks` | Each required check name maps to `status` (`pass` or `fail`) and written `evidence` |
| `action_timestamps_ms` | Shot number to observed playback millisecond; every shot with a required action needs one to pass |
| `claims_and_labels_evidence` | Claim lineage, brands, illustrative labels |

```bash
content creative project --directory "$project" review --revision "$revision" \
  --review "$review_json" --reviewer "$reviewer"
```

## 4. Audio-only projects

Supply a complete mix matching the planned duration within one frame at 30 fps, then:

```bash
content creative project --directory "$project" export-audio --revision "$revision" --output "$wav"
```

This writes a private `exports/<revision>/narration.wav` plus your delivery copy. Restart `serve` if it was playing the source track. Listen and compare the hash with the receipt. Review with `contract_version: "AudioReview@v1"`, `plan_sha256`, `revision_sha256` and `asset_sha256` from the audio receipt, and `checks` for `audio_and_language` and `rights`.

## 5. Export for a platform

```bash
content creative project --directory "$project" export instagram-reels \
  --revision "$revision" --output "$new_reel"
content creative project check-export youtube-shorts shorts.mp4
content creative project check-export instagram-reels reels.mp4
content creative project check-export tiktok tiktok.mp4
```

Export fits the full landscape frame into 1080x1920, keeps captions as a sidecar and checks the result before saving. Use a new output path outside the project. A real 9:16 crop is a separate edit. The checks run on Ubuntu, use measured average bitrates, and say nothing about account eligibility or platform ingestion.

## 6. Configure providers

Keep the policy JSON outside the project, writable only by the owner. Discovery never calls a model.

```bash
content creative project provider-schema
content creative project providers --config "$policy"
content creative project research --config "$policy" --brief "$brief"
content creative project --directory "$project" draft --config "$policy" --brief "$brief"
```

- `providers`: named entries with `adapter`, `capabilities`, `model` (immutable ID), `enabled`, `approved`, `cost_micros`. Only enabled, approved, zero-cost entries run.
- `defaults` maps each capability to a name; `overrides` lists other allowed names. `--provider NAME` picks one. There is no fallback, and changing a pinned job needs a new job ID.
- `openai-compatible` (`planning`, `research`): `base_url` is HTTP IPv4 loopback with explicit port and path `/v1`; `credential_env` names a `SALIENCE_PROVIDER_*` variable (keep the value out of files and briefs); `timeout_seconds` and `max_input_bytes` bound the call. The endpoint must return the exact model and JSON. Research summarizes and raises questions; it does not fetch sources or verify claims.
- `local-worker` (`footage`, `speech`, `lip_sync`): `max_duration_seconds`, the executable registration in `worker`, `kinds` (`shot`, `speech`) and approved fictional recipes. A shot recipe with `speech_sha256` selects lip sync with that revision's speech. The adapter checks frame changes and duration; humans still check action, speech, sync and rights.

You still verify each service's cost, data handling and weights yourself: a loopback server can call out. Workers reject personal identity inputs. Full example policy: [test_content_project_configured.py](../../tests/unit/test_content_project_configured.py); model override: [test_content_project_model_routes.py](../../tests/unit/test_content_project_model_routes.py).

## 7. Generate candidates

Check workers first. AI mode is the default; preflight hashes the configured executables without running them. `workers_pinned` confirms configuration only; generation stays `not_run`. Use `--mode manual` to switch explicitly to recorded or uploaded media.

```bash
content creative project --directory "$project" preflight-generation \
  --revision "$revision" --registry "$registry" \
  --shot-provider "$shot_worker" --speech-provider "$speech_worker"
```

Generate one candidate (with `--config` and a policy, or `--registry` for the legacy registry), then accept it with `put`:

```bash
content creative project --directory "$project" generate shot --slot 1 \
  --revision "$revision" --provider "$provider" --config "$policy" \
  --request "$reviewed_request" --output "$candidate"
```

- Legacy registry: `providers` keyed by name, each with absolute `executable`, `sha256`, `kinds`, `timeout_seconds` (1-3600), and optionally `approved_recipes` and `approved_input_kinds`.
- Reviewed request: `plan_sha256` (from `show`), `revision`, `provider`, `kind`, `slot` (null for speech), `prompt`, `approval` (`operator`, `reference`). The worker gets the exact request and a private output path as two arguments.
- Fictional recipe: `generation_recipe` with `contract_version: "FictionalGenerationRecipe@v1"`, `language`, `model`, `approval_ref`, `identity` (`kind: "fictional"`, `handle`), `voice` (`kind: "synthetic"`, `handle`). It must match an entry in the worker's `approved_recipes`. Adding `speech_sha256` gives the worker the verified audio as `speech-input`.

Generation runs a local executable with your OS permissions. An agent with the same account and a shell can change the registry, so keep unattended agents under separate permissions and have an operator run approved requests.

## 8. Queue jobs and bind inputs

```bash
content creative project --directory "$project" enqueue generate --job-id "$job" \
  --kind speech --revision "$revision" --config "$policy" --request "$request"
content creative project --directory "$project" run-job "$job" \
  --config "$policy" --request "$request" --output "$candidate_wav"
content creative project --directory "$project" job-status "$job"
content creative project --directory "$project" cancel-job "$job"
```

`enqueue` actions: `generate` (`--kind shot --slot N` or `--kind speech`), `assemble`, `export` (`--profile`), `export-audio`. Use the same provider selection and byte-identical request on enqueue and run. Configured jobs pin provider, model, registration, worker and request hashes. If the provider is missing at enqueue, the job is saved as unavailable; restore it and use `run-job "$job" --retry` with the same arguments. After an interrupted attempt, check for effects, then add `--reconcile-interrupted`. Successful jobs never rerun under the same ID; changed requests need a new job.

Plans with named asset requirements need each non-personal input bound before its worker runs:

```bash
content creative project --directory "$project" bind-asset "$input_id" "$file" \
  --revision "$revision" --rights "$rights_record" --attested-by "$operator"
```

Use one PNG or JPEG for `image`, a clip for `video`, a track for `audio`. A shot's `asset_ids` routes inputs to it; unassigned visual inputs go to all shots and unassigned audio to the speech worker. Approve each kind in `approved_input_kinds` and list exact hashes in the request's `input_sha256`. The worker gets `inputs.json`. Strip sensitive metadata first. A changed binding clears dependent media, and replacing speech clears clips generated against it.

## 9. Avatars (inventory only)

The control plane serves `/creative/avatars`, `/v1/programs/{program_id}/avatars` and `content creative avatar` (`list`, `inspect`, `create`, `revise`, `revoke`, `authorize`, `media`, each with `--program-id`). An administrator binds an identity to the program in `avatar_program_owners` and grants `avatars:read` / `avatars:write`. Media reads use the private bucket `SALIENCE_AVATAR_OBJECT_BUCKET` at `OBJECT_STORE_ENDPOINT` with a read-only credential.

```bash
content creative project --directory "$project" select-avatars --revision "$revision" --selection "$file"
```

The selection has `program_id`, `channel` (`video`, `short`, `audio`), `territory`, optional `commercial_use`, and `selection` with `format`, `defaults.likeness` / `defaults.voice` (`artifact_id`, `revision`) and optional `shot_overrides` by `sequence` (omit to inherit, null to clear).

Personal generation stays disabled: preflight reports `isolation_blocked`, and the registry path stops before fetching protected bytes. Enabling it would first need a qualified isolated worker (container or VM) with only read-only approved inputs, verified file, socket, credential and network denial, resource limits, cleanup after cancellation, and rejection of stale or revoked inputs.

## 10. Structured video intent and local render

This section is about a stack without tools that make videos. Start the Mac stack with `STUDIO_TOOLS=none` to follow it there. With the tools and with footage (`SALIENCE_DEV_LIVE_STUDIO=1`) the same command ends in a finished video, and with the tools but without footage the cycle is held at the brief step: see [videos](base-contract.md#videos).

On the effects-disabled fixture, send the topic as `niche` (1-160 characters) plus a separate `VideoIntent@v1` (see [video-intent.json](../../examples/video-intent.json) and [video_intent.py](../../src/salience/intelligence/video_intent.py)) through a one-off base run. It needs the owner token (`CONTROL_PLANE_TOKEN`); see [api.md](api.md) for URL and token and the [base contract](base-contract.md#driving-the-base-from-the-command-line) for the commands.

```bash
cycle=$(content base run --workspace-id "$workspace" --program-id "$program" \
  --niche "desk plant care" --mode draft --max-cycle-spend-micros 0 \
  --video-intent-json intent.json | jq -r .cycle.cycle_id)
content base cycle show "$cycle" | jq '{state, stage, outputs, timeline: [.timeline[].summary]}'
research_job=$(content base cycle show "$cycle" | jq -r .outputs.research_job_id)
content intelligence resume-brief "$research_job"
creative_job=$(content base cycle show "$cycle" | jq -r '.outputs.creative_job_id // empty')
[ -n "$creative_job" ] && content creative inspect "$creative_job"
```

`cycle show` prints the cycle's `outputs` once each step has run: `research_job_id` and `research_brief_id` for research, `brief_id` for the brief stage, `creative_job_id` for the creative run. `resume-brief` returns the research run's brief and lineage; compare `brief.content.video_intent` with what you sent and read its `research_plan`. The brief stage does not research again: `brief_id` is written from the research run's claims as checked, with the same intent and research plan, and can equal `research_brief_id` ([the brief step](base-contract.md#the-brief-step)); read it with `content intelligence inspect-brief BRIEF_ID`. Empty research gives `video_research_no_findings`, and the cycle is held at research with "Research found nothing for this topic, so there were no claims to check." Check the opportunity's evidence and lineage, and review claims against exact excerpts before narration.

With RSS sources configured ([self-hosting](self-hosting.md)), research uses only the sources that a judge reading for meaning says are about the topic, given the `niche` and the intent's `objective`; it needs `RELEVANCE_JUDGE_COMMAND` ([the topic check](self-hosting.md#the-topic-check)), and without it uses none. It proposes claims from those sources' excerpts, the evidence gate checks them, and the brief requires the verified ones. The cycle reaches the creative step only when research finds claims and at least one is verified; otherwise it is held earlier with the reason on its timeline: at research when research finds nothing, no source can be read, none is about the topic, or the topic check is not set up or failed, at the evidence gate when it proposes no claims or none can be used. At the creative step, it refuses (`video_intent_production_unavailable`) and the cycle is held with "The production plan is ready; this stack cannot yet check rendered shots against the video's intent, so it made no video." (the code is in the held event's detail). The refusal comes before any script, budget or provider call, and the creative run returns the `production_plan`. Read that plan from the creative run (`content creative inspect "$creative_job"` or `GET /v1/creative/runs/{job_id}`) and save the `production_plan` object as `production-plan.json`.

Offline fixture sources (both RSS settings empty) propose no claims for a video intent, so the evidence gate has nothing of this cycle's to check, whatever other claims the program has, and the cycle is held there with "This cycle's research source cannot search for a video's topic, so there was no text to draft claims from." `$creative_job` is empty. The Docker-free stack is offline unless [live research is turned on](base-contract.md#run-it-on-a-mac-without-docker).

Render it on a host with Python 3.13 and `ffprobe`. The renderer is a trusted executable taking the plan and an output MP4 path:

```bash
content creative render-local --plan production-plan.json --renderer "$renderer" \
  --output candidate.mp4 --timeout-seconds 3600 > render-receipt.json
content creative verify-review --plan production-plan.json --asset candidate.mp4 \
  --review video-review.json
```

`review_pending` means the file has video and audio within 0.25 s of the planned duration. An independent reviewer then watches and listens. The review has `contract_version: "VideoReview@v1"`, `plan_sha256`, `asset_sha256` and `checks` for each `required_review_checks` entry. `verify-review` checks hashes and completeness only.

Apple Silicon example: [render-ltx-mlx.py](../../examples/render-ltx-mlx.py) (needs the LTX MLX CLI, FFmpeg and approved local weights; `SALIENCE_LTX_WEIGHTS`, optional `SALIENCE_LTX_DIALOGUE`, `SALIENCE_LTX_REFERENCE`).

## 11. Hosted delivery for one program

This is the one place creative work starts outside the base: hosted project jobs are opt-in, owner-token only and carry their own approval fields (see [remaining work](../remaining-work.md)). They never turn a denied run into generation. API and worker share one private filesystem and set the same values:

`SALIENCE_DEPLOYMENT_MODE=fixture`, `SALIENCE_EFFECTS_ENABLED=false`, `TEMPORAL_TARGET`, `WORKER_TASK_QUEUE`, `SALIENCE_PROJECT_WORKSPACE`, `SALIENCE_PROJECT_PROGRAM`, `SALIENCE_PROJECT_ROOT`, `SALIENCE_PROJECT_POLICY`, `SALIENCE_PROJECT_EXCHANGE` (absolute canonical paths; exchange outside the project).

The first start binds the root to the workspace and program in `.host-owner`; a different binding is refused. The API alone gets `SALIENCE_PROJECT_OWNER_TOKEN` (not the control token), sent as a bearer with `X-Salience-Scopes`.

1. Enqueue the revision with the CLI. For generation, pin the approved provider and put the reviewed request in the exchange as `<job-id>.json`.
2. `GET /v1/creative/programs/{program}/jobs/{job_id}` and check action, revision and route. `POST .../submit` with `dry_run: true`, `approved: true`, `revision_sha256` and `attempts: 0`. A 202 only means scheduled; poll the job. Repeat the identical request after an uncertain reply.
3. `POST .../cancel` stops queued work or running generation (not assembly or export). `POST .../resume` with the latest attempt count after a held or failed attempt; set `reconcile: true` only after inspecting an interrupted operation. Never switch routes on retry.
4. Accept candidates from the exchange with `put`. After assembly, `GET .../media/master.mp4` and `.../media/captions.vtt` (hash-checked, byte ranges) and review as in section 3.

Tests: [test_content_project_hosted.py](../../tests/unit/test_content_project_hosted.py). Set `DISPOSABLE_PROJECT_TEMPORAL` only to a throwaway server.

A private `ProjectJobs` bridge ([project_jobs.py](../../src/salience/api/routes/project_jobs.py)) can also be injected in code: `create_app(project_jobs=ProjectJobs(project, config, exchange, read_token=...), control_token=...)`. It is off by default, exposes `GET /v1/creative/project/providers`, `GET /jobs/{job_id}`, `POST /jobs/{job_id}/run` (`?retry=true`) and `/cancel`, and gives observers only the read token. See [test_content_project_api.py](../../tests/unit/test_content_project_api.py).

## 12. Signed access for several programs

The API switches to the JWT control plane. Set `SALIENCE_WORKSPACE_ID`, `DATABASE_URL`, `TEMPORAL_TARGET`, `WORKER_TASK_QUEUE`, and on the API `SALIENCE_IDENTITY_ISSUER`, `SALIENCE_IDENTITY_AUDIENCE`, `SALIENCE_IDENTITY_PUBLIC_KEY_FILE` (RS256). Replace the single-project settings and owner token with `SALIENCE_PROJECT_REGISTRY`: an owner-held JSON array of `{program, root, exchange, policy}` with absolute, non-overlapping paths.

Provision identities, program ownership and unexpired `control:read` / `control:write` grants in PostgreSQL; restricted roles need execute on `p0_lock_identity` and `avatar_lock_program_owner`. Never let applicants grant themselves ownership. Use the routes in section 11 with a signed bearer; headers cannot grant scopes. Workers recheck grants before execution and handoff, and an authorization denial stops delivery. Audio exports are at `.../media/narration.wav`. Revocation cannot recall bytes already downloaded. Tested in [test_project_programs.py](../../tests/integration/test_project_programs.py).
