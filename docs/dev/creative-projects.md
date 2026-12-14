# Local creative projects

Use [editable projects](#prepare-a-local-project) for shot-by-shot changes or
[structured video intent](#structured-video-intent) for a research brief and
an immutable shot plan. A [standalone renderer](#run-the-local-handoff) can
take the latter plan without changing hosted job state. See the
[December 12–13 fixture results and source credits](../superpowers/plans/2026-12-12-automated-content-pipeline.md)
and [remaining qualifications](../remaining-work.md).

## Prepare a local project

Use the Salience CLI on Ubuntu to prepare AI-generated moving footage and English speech, then assemble rights-cleared shots with a separately editable speech track and timed captions. The same commands work from a shell or an agent. The project's private directory stores the original plan, assets by SHA-256, and numbered revisions. Use an absolute directory outside your source checkout with restrictive permissions.

```bash
content creative project --directory "$project" init --plan "$plan"
content creative project --directory "$project" show
```

Add every planned shot in sequence, the final speech track with `put speech`, and a UTF-8 WebVTT with `put captions`. Each successful edit increments the revision. Supply the current revision on your next edit. Rights records are operator attestations. Keep the actual releases and provenance as evidence. Retain the original captured source files separately. Salience trims from the start of each submitted clip and refuses a clip too short for its planned slot. Trim or select the intended action in your editor before intake. The master replaces source audio with the submitted speech mix.

```bash
content creative project --directory "$project" assemble --revision "$revision"
content creative project --directory "$project" serve --revision "$revision"
```

Assembly writes `exports/<revision>/master.mp4`, `captions.vtt` and `receipt.json`. It creates a 1280×720, 30 FPS H.264/AAC review master, fully decodes it, and records hashes. Later revisions reuse compatible normalized shots. When the immediately previous revision has a verified master and its shots, effects, selection and speech are unchanged, Salience copies the exact MP4 and regenerates only the caption file and receipt. The new revision needs its own review. Use an editor on Windows or Linux when you need finer timeline control, then put replacements into a new revision. A 9:16 delivery crop is a separate edit. Preserve hands, cable and demonstration screen when reframing.

Open the URL printed by `serve` through host loopback or an authorized private tunnel. The random URL is a short-lived access capability. Keep it private. The page uses native controls and WebVTT. It serves only the selected revision's verified media and captions. Windows, Linux, Android Chrome and real iOS Safari require separate playback evidence.

## Record a review

Provide `VideoReview@v1` JSON. Its `revision_sha256`, `plan_sha256`, `asset_sha256` and `captions_sha256` must come from the assembly receipt. Include `checks`, mapping each required check name to an object with `status` (`pass` or `fail`) and its `evidence`. Include `action_timestamps_ms`, mapping shot numbers to observed playback milliseconds, and `claims_and_labels_evidence` covering claim lineage, brands and any illustrative label. An action coverage pass requires an observed timestamp in every shot with a required action. A failed review can report missing actions. The command records the local reviewer's declared identity and the exact artifacts. An independent human must watch and listen to the video.

```bash
content creative project --directory "$project" review --revision "$revision" \
  --review "$review_json" --reviewer "$reviewer"
```

## Configure providers by capability

Use an operator-owned JSON policy for the local workflow. Keep it outside
the project and make it writable only by the owner. Run these commands to
inspect the schema and the effective selections. Discovery never calls a model.

```bash
content creative project provider-schema
content creative project providers --config "$policy"
content creative project research --config "$policy" --brief "$brief"
content creative project --directory "$project" draft --config "$policy" --brief "$brief"
```

The [executable fixture example](../../tests/unit/test_content_project_configured.py)
builds a complete policy with a local model endpoint and three synthetic media
workers. Run it with `pytest tests/unit/test_content_project_configured.py` in
the configured test environment. It generates test patterns and tones. The
[model routing tests](../../tests/unit/test_content_project_model_routes.py)
show an authorized model override.

- Register named entries under `providers`. Each entry declares `adapter`,
  `capabilities`, `model`, `enabled`, `approved` and `cost_micros`. Only explicitly
  enabled, approved, zero-cost registrations can run. Use immutable model IDs.
- Map each capability to a name in `defaults`. Put additional allowed names
  in the corresponding list in `overrides`. Pass `--provider NAME` to select one.
  No automatic fallback runs. Changing a pinned job requires a new job ID.
- `openai-compatible` supports `planning` and `research`. Set `base_url` to
  the HTTP IPv4 loopback endpoint with an explicit port and the path `/v1`.
  Set `credential_env` to the name of a dedicated `SALIENCE_PROVIDER_` environment
  variable. Keep its value outside configuration and briefs. Set
  `timeout_seconds` and `max_input_bytes` to bound the call, including the schema.
  The endpoint must return the exact selected model and JSON content.
  Research summarizes the brief and identifies questions. It does no source
  retrieval or claim verification. Drafting records hashes and invocation
  metadata in the initial project revision.
- `local-worker` supports `footage`, `speech` and `lip_sync`. Set
  `max_duration_seconds` and put the existing executable registration in
  `worker`. Include only approved fictional recipes for that model.
  Set `kinds` to include `shot` for footage or lip sync and `speech` for WAV.
  An exact `speech_sha256` in a shot recipe selects lip sync and stages that
  revision's approved speech. If unavailable, the job waits for this capability.
  The adapter checks decoded frame changes and duration. Humans must still
  verify the action, speech, sync and rights.
- An available entry has local configuration and credential presence or a
  verified executable digest. The operator must independently verify service
  cost, data handling and the underlying weights. A loopback server or trusted
  worker can itself call external services. Only approve offline, zero-cost
  implementations here. Configured workers reject personal identity inputs.

Use `generate` with `--config` in place of the legacy registry, or pin a queued
request with the following commands. Use the same provider selection on both
commands. Keep the reviewed request byte-identical between submissions.

```bash
content creative project --directory "$project" enqueue generate --job-id "$job" \
  --kind speech --revision "$revision" --config "$policy" --request "$request"
content creative project --directory "$project" run-job "$job" \
  --config "$policy" --request "$request" --output "$candidate_wav"
```

For footage use `--kind shot --slot N` and an MP4 output. Configured generation
pins provider, model, registration hash, worker hash and request hash. You can
enqueue without configuration and bind these on first resolved execution.
If the selected provider is missing during configured enqueue, Salience saves
an unavailable job and pins the request digest. Restore the approved provider,
then use `run-job UUID --retry` with the original configuration arguments and
request. The held job cannot switch to legacy execution. Use a new job for
changed request bytes. Use `job-status` to inspect the result. Use `cancel-job UUID` for queued jobs,
held jobs or running generation. Running workers must acknowledge cancellation.
Completed deliveries remain successful. Keep the explicit acceptance and
review steps below. Planning or editing does not require media workers.

### Optional private API

A trusted operator can inject `ProjectJobs(project, config, exchange, read_token=...)`
from `salience.api.routes.project_jobs` into `create_app(project_jobs=..., control_token=...)`.
Use one private project per app and a separate owner-only absolute exchange
directory. Place the exact reviewed request at `<job-id>.json` there. Only
generation jobs pinned by the operator are visible. The server writes candidates
as `<job-id>.wav` or `<job-id>.mp4`. The caller cannot supply paths or choose a
new worker. See the [API fixture](../../tests/unit/test_content_project_api.py).

Use GET under `/v1/creative/project` for `/providers` and `/jobs/{job_id}`.
POST to `/jobs/{job_id}/run`, `/run?retry=true` under the same job, or
`/jobs/{job_id}/cancel`. Execution waits for the bounded worker. Keep the
control bearer with the operator. That token can request both `control:read`
and `control:write` via `X-Salience-Scopes`. Give observers only the distinct
optional read bearer. This bridge is disabled by default and separate from
hosted creative runs, JWT qualification and Temporal scheduling.

## Generation preflight

```bash
content creative project --directory "$project" preflight-generation \
  --revision "$revision" --registry "$registry" \
  --shot-provider "$shot_worker" --speech-provider "$speech_worker"
```

AI mode is the default. The preflight independently checks the configured shot and speech workers against the registry and hashes their executables without launching them. A `workers_pinned` receipt confirms configuration integrity. Generation remains `not_run`. Approve exact models, English voice rights, hardware and any service costs separately, and qualify motion, intelligibility and lip sync with actual playback. For footage of a presenter such as fictional Maya, use a consistent fictional reference and an approved synthetic voice. Use the [personal avatar inventory](#personal-avatar-inventory) for explicit program-scoped selections.

For optional recorded or uploaded inputs, use `preflight-generation --revision "$revision" --mode manual` and submit the cleared media through `project put`. Make the switch explicitly when an AI configuration is blocked.

```bash
content creative project --directory "$project" put shot "$clip" --slot 1 --revision "$revision" \
  --rights "$rights_record" --attested-by "$operator"
```

`project generate` is an operator-side command for a trusted, approved local executable. The CLI receives an operator-owned registry, reviewed request, current or retained revision, provider name and output path. Treat a local executable as software running with the operator's permissions. This local tool trusts the caller and the operator-owned registry. Giving an agent that same OS account and unrestricted shell access also gives it the ability to change the registry. Keep unattended agents under separate permissions and have an operator execute approved generation requests. Digest pinning and a minimal environment add integrity checks. Use only separately approved model, voice, assets and offline tool configurations. Operator acceptance is required before using `project put` on the resulting candidate.

The registry has a `providers` object keyed by name. Each entry declares `executable` (absolute path), `sha256`, `kinds` (shot or speech), and `timeout_seconds` (1–3600). The reviewed request declares `plan_sha256` (original plan file hash from `show`), `revision`, `provider`, `kind`, `slot` (shot number or null for speech), `prompt`, and `approval` with `operator` and `reference`. Generation passes the exact request JSON and a private output path as two arguments to a staged copy of the executable. Worker wrappers should reference local tools and models with approved paths. Keep its JSON receipt with the candidate rights evidence.

Fictional generation requests use a `generation_recipe` object with `contract_version: "FictionalGenerationRecipe@v1"`, `language` matching the plan, `model`, `approval_ref`, an `identity` with `kind: "fictional"` and a `handle`, and a `voice` with `kind: "synthetic"` and a `handle`. Put the exact approved recipe in the worker's `approved_recipes` list in the operator registry. These workers require a matching recipe before launch. Only legacy plans can use the untyped request format with a worker that has no recipe list.

An audio-conditioned shot can add `speech_sha256` to its request recipe for the speech in that revision. Keep this per-shot digest out of the registry. The worker can read the verified audio as `speech-input` in its private working directory. Receipts record the recipe digest. The operator must verify that worker configuration resolves the approved fictional identity and voice, and review the output before accepting it.

```bash
content creative project --directory "$project" generate shot --slot 1 \
  --revision "$revision" --provider "$provider" --registry "$registry" \
  --request "$reviewed_request" --output "$candidate"
```

## Export a video

Create a local derivative from a verified assembly receipt. The exporter fits the full frame into a 1080×1920 canvas, keeps captions as a sidecar, and checks the derivative before saving it. Use a new output path outside the project directory.

```bash
content creative project --directory "$project" export instagram-reels \
  --revision "$revision" --output "$new_reel"
```

```bash
content creative project check-export youtube-shorts shorts.mp4
content creative project check-export instagram-reels reels.mp4
content creative project check-export tiktok tiktok.mp4
```

The Ubuntu-only presets check each file separately. Account eligibility and platform ingestion require separate evidence. The review master is landscape. Export and inspect destination-specific files before running the checks. The Reels encoder targets 128 kbps AAC. The local check accepts lower measured averages for quiet content and leaves platform acceptance untested. The video bitrate check also uses the measured stream average. Keep the actual platform acceptance status separate.

## Draft and revise a brief-specific plan

Use `content creative project plan-schema` with your planning agent or editor.
Create a JSON document with the brief, outcome format, timeline, spoken lines,
captions and worker-neutral instructions. Run `validate-plan --plan FILE` before
initializing the project. The schema supports full video, short video, one shot
and audio narration. Choose approved workers and permitted uses separately.

An application can call `draft_editable_plan(brief, gateway=approved_gateway)`
with an operator-approved model endpoint, data transfer and spend. The service
pins the brief, profile, duration, language, format and intent. Wrap the gateway
with `RecordedModelGateway` for invocation evidence. The CLI accepts the resulting
JSON. Model invocation is covered by a mocked gateway, and the CLI validates
supplied drafts without calling a live model.

Submit a human-edited copy with `project edit-plan --revision N --plan FILE`.
Salience retains the earlier plan and revision. A changed shot needs a new clip.
Unchanged slots retain their source hashes. Changed dialogue or captions require
updated tracks. Use `put`, `assemble`, `serve`, `review` and `export` on the intended
revision. Use `export-audio --revision N --output FILE.wav` for audio narration.

## Draft and run a local job

Use `project draft --brief FILE --planner-executable ABSOLUTE_PATH
--planner-sha256 DIGEST` to submit a private brief to an operator-approved
planner. The executable takes two arguments, a staged JSON request and a path
for the editable plan result. The brief pins identity-free intent and output
format. The planner can propose scenes, motion, dialogue, captions, text
overlays, transitions and named asset requirements. Its output cannot choose
provider credentials, consent, or spending authority. A human can also prepare
a plan with the published schema.

Submit `project enqueue ACTION --job-id UUID --revision N`. For generation, add
`--kind shot --slot N` or `--kind speech`. For a destination export, add
`--profile PROFILE`. The queue records the exact project revision separately
from operator configuration. Call `project run-job UUID` to execute a single
job, and `project job-status UUID` for its state. Generation takes the existing
registry, provider, reviewed request and output options. Export requires an
output. A blocked or failed job returns a JSON status and safe reason. Use
`--retry` after addressing it. An interrupted attempt also requires
`--reconcile-interrupted` after checking for any effects. Successful jobs do not
run again under the same ID. New edits use new job IDs.

Accept generated candidates through `project put` before queueing assembly.
Assembly supports hard cuts, crossfades, dips to black and timed text. The
operator environment needs FFmpeg drawtext and a suitable font for overlays.
Effects center on the cut, rounded to 30 fps. Crossfades hold the edge frames
during overlap to preserve shot timing. Allow at least two frames per effect
and keep intervals separate. A changed effect rebuilds the master using
compatible cached shots. Review the transition and any overlay in playback.

## Bind generation inputs

Only plans declaring named asset requirements need this step. Plan and edit
without media. Bind each approved non-personal source before its worker runs.

```bash
content creative project --directory "$project" bind-asset "$input_id" "$file" \
  --revision "$revision" --rights "$rights_record" --attested-by "$operator"
```

The plan declares an ID, kind and description. Use a single PNG or JPEG for
`image`, a clip for `video`, or an audio track for `audio`. A shot's `asset_ids`
route those inputs only to the listed shots. Unassigned visual requirements
apply to all shots and unassigned audio goes to the speech worker. This supplies
generation references. It does not automatically composite a logo or mix music.

Approve each kind in the registry's `approved_input_kinds`. Use the hashes from
`show` to set the reviewed request's `input_sha256` map for exactly the required
IDs. The worker gets `inputs.json` keyed by ID with kind, SHA-256 and private
relative path. Whole files include metadata and any embedded tracks. Clear
those rights and strip sensitive metadata before binding. Personal references
must use the separate inventory. Salience cannot recognize a person in an
arbitrary external file.

A changed binding clears dependent media. Replacing speech also clears clips
generated against that speech digest. Accept pending candidates before changing
the plan. Salience rejects known stale or misrouted candidates in the project.
For conflicting receipts on identical bytes at the same revision and slot,
inspect the first receipt before proceeding. Preserve the original evidence.

## Review an audio export

For an editable audio project, supply a complete mix matching the planned
duration within one frame at 30 fps. Use `project export-audio` to create a
private `exports/<revision>/narration.wav` and a separate delivery copy.
Restart `serve` after export if the server was previewing the source track.
Listen to the WAV and compare its displayed hash with the receipt.

Use the same `review` command with `contract_version` set to `AudioReview@v1`.
Copy `plan_sha256`, `revision_sha256` and `asset_sha256` from the audio receipt.
Provide `audio_and_language` and `rights` under `checks`, each with `status`
(`pass` or `fail`) and written `evidence`. Missing checks leave the review
incomplete. Review records identify the local reviewer by declaration.

## Personal avatar inventory

In the authenticated control plane, open `/creative/avatars` or use
`content creative avatar`. An administrator binds an active authenticated identity
to the program using `avatar_program_owners`. Grant `avatars:read` and
`avatars:write` as appropriate. The owner creates a versioned avatar from existing
protected program assets and workspace likeness and voice identity records. The
application role uses `public.avatar_lock_program_owner(uuid,uuid,uuid)` without
write access to the owner binding. See the migration and integration tests for
the precise SQL privilege boundaries.

The media read path uses a private object bucket named by
`SALIENCE_AVATAR_OBJECT_BUCKET` and the explicitly configured
`OBJECT_STORE_ENDPOINT`. Use a dedicated read-only service credential through the
object client credential chain. Inventory responses expose opaque IDs and digests.
Program media and credentials remain outside project JSON. An owner can inspect,
revise, and revoke each role independently.

Use `project select-avatars --revision N --selection FILE` with a `program_id`,
`channel` (`video`, `short`, or `audio`), `territory`, optional
`commercial_use`, and a `selection` object. Supply `selection.format`
(`full`, `short`, `audio`), exact `artifact_id` and `revision` references for
any opted-in `defaults.likeness` and `defaults.voice`, and optional
`shot_overrides` with a `sequence`. Omit an override field to inherit. Set it to
null to clear that role. Use `put speech --slot N` for a shot with a voice override.
Platform derivatives also require the corresponding export profile in consent.

### Personal worker isolation

Personal generation is disabled. The configured route refuses personal inputs.
The local registry path checks authorization and stops before fetching protected
bytes, even if the network namespace probe succeeds. An executable digest,
`local_avatar_inputs` and an `avatar_attempt_id` do not grant isolation.
Ordinary fictional generation still requires trusted, operator-approved workers.

- A private network namespace leaves the worker with the launching user's file
  access. A clean environment and private working directory cannot prevent
  reads of sibling files, local sockets or process data.
- A disposable non-root container can restrict mounts, processes and networking.
  Fixture checks covered a read-only root, no host project mounts, loopback only
  and no Docker socket. This does not qualify a media worker. Giving the worker
  access to the container daemon would defeat this boundary.
- A dedicated disposable VM could isolate the kernel too. This option is
  untested and requires a separate trusted launcher.

Before enabling personal generation, qualify a pinned worker with only approved
read-only inputs and a bounded output area. Verify host file, socket, credential
and network denial, resource limits, cleanup of descendants after cancellation,
and rejection of stale or revoked inputs on retry and release. Keep the existing
role and revision checks. An interrupted attempt ID stays reserved. Revocation
blocks later protected reuse and delivery while preserving historical metadata.
Operators must handle copies already downloaded outside Salience.

## Structured video intent

On the effects-disabled fixture, keep the research topic in `niche` (1–160
characters). Send a separate `video_intent` to `POST /v1/intelligence/runs`
or `IntelligenceClient.start(video_intent=intent, ...)`. The authenticated
legacy fixture accepts it alongside the governed goal and cycle request.
Save this [example intent](../../src/salience/intelligence/video_intent.py)
as `intent.json`.

```json
{
  "contract_version": "VideoIntent@v1",
  "objective": "Show an office worker checking soil before watering a desk plant",
  "visual_style": "live_action_style",
  "audience": "desk plant owners",
  "language": "en",
  "region": "GB",
  "duration_seconds": 35,
  "required_actions": ["Show Maya speaking and checking the soil", "Show water draining"],
  "requires_subject_motion": true,
  "allow_still_fallback": false
}
```

Use the [fixture URL and token](api.md#run-a-dry-run-job). Starting a run
requires write access. To resume an existing job, skip the first command.

```bash
content intelligence start --dry-run --workspace-id "$workspace" --program-id "$program" \
  --niche "desk plant care" --idempotency-key "$key" --video-intent-json intent.json
SALIENCE_CONTROL_SCOPES=control:read content intelligence inspect "$job"
SALIENCE_CONTROL_SCOPES=control:read content intelligence resume-brief "$job"
```

Poll `GET /v1/intelligence/runs/{job_id}` with `inspect`. A running job can
have empty output. Wait for outer `state=succeeded`, then read
`output.content_brief_id` even if `output.state=completed`. The brief uses
`brief_id`. The read-only `resume-brief` fetches the brief and lineage.
Compare `brief.content.video_intent` with the submitted intent, including
ordered actions, timing and motion requirements.

Structured connectors receive the topic, audience, locale and questions.
Topic-only connectors report that limitation. Offline fixtures cannot establish
localized live retrieval. Empty results yield `video_research_no_findings`.
Check the selected opportunity's observations, evidence IDs, source and fetch
lineage against this run. Review proposed claims against exact excerpts before
narration. A research title or queued proposal grants no claim approval.

The [creative workflow](../../src/salience/workflows/creative.py) returns
`production_plan` with `video_intent_production_unavailable` before writing a
script, allocating budget or submitting to a provider. Save that object alone
as `production-plan.json`. A storyboard cannot demonstrate subject motion.

## Run the local handoff

On the render host, use Salience with Python 3.13 and `ffprobe` on `PATH`.
Choose a trusted executable that runs with the operator's permissions. It
receives the exact staged plan and a private output MP4 path as two positional
arguments. It must finish writing video and audio before exiting. Keep the
renderer version, model, rights and dialogue approvals with the receipt.

```bash
content creative render-local --plan production-plan.json --renderer "$renderer" \
  --output candidate.mp4 --timeout-seconds 3600 > render-receipt.json
```

Use a new output file. Adjust the positive timeout to the hardware.
`review_pending` means [inspection](../../src/salience/creative/local_video.py)
found MP4 video and audio within 0.25 seconds of the requested duration.
Before running `verify-review`, have an independent reviewer watch and listen
to the exact file. Record action timestamps, within-shot motion, continuity,
dialogue, language, claims, labels and rights in the evidence.

The [standalone review](../../src/salience/creative/production_review.py)
accepts only `contract_version` (`VideoReview@v1`), `plan_sha256` (canonical
JSON), `asset_sha256` (exact bytes) and `checks`. Use receipt hashes and give
each `required_review_checks` entry a `status` of `pass` or `fail` and written
`evidence`. Verification checks hashes and completeness. Human review determines
whether the evidence supports each result. For an assembled project, use the
[revision and captions review](#record-a-review).

```bash
content creative verify-review --plan production-plan.json --asset candidate.mp4 \
  --review video-review.json
```

### Optional Apple Silicon example

The [LTX MLX adapter](../../examples/render-ltx-mlx.py) requires Apple Silicon,
the local [LTX MLX CLI](https://github.com/dgrauet/ltx-2-mlx), FFmpeg and an
approved local weights pack with any required text encoder cached. It uses
offline Hugging Face mode and assembles trimmed shots in plan order.
Use absolute paths. The optional dialogue JSON maps shot numbers to approved
lines. Unspecified shots request ambient sound only. Set `SALIENCE_LTX_REFERENCE`
for an approved character image and retain its rights evidence.

```bash
SALIENCE_LTX_WEIGHTS=/path/to/weights SALIENCE_LTX_DIALOGUE=/path/to/dialogue.json \
  content creative render-local --plan production-plan.json \
    --renderer ./examples/render-ltx-mlx.py --output candidate.mp4
```

## Optional Temporal delivery for one fixture program

Use the configured preview API and fixture worker together on one private filesystem. This is an additive route. Existing `/v1/creative/runs` requests still follow their original workflow. The new route does not turn a denied legacy run into a generation request. Keep the queue private and use a single operator. P0 JWT tenancy and production dispatch are outside this interface.

Set `SALIENCE_DEPLOYMENT_MODE=fixture` and `SALIENCE_EFFECTS_ENABLED=false`. Configure the same `TEMPORAL_TARGET`, `WORKER_TASK_QUEUE`, `SALIENCE_PROJECT_WORKSPACE` and `SALIENCE_PROJECT_PROGRAM` UUID bindings on both sides. Set `SALIENCE_PROJECT_ROOT` to the existing private project, `SALIENCE_PROJECT_POLICY` to the provider configuration and `SALIENCE_PROJECT_EXCHANGE` to a private directory outside the project. Use canonical absolute paths on both sides. Every poller on the queue needs the same registration. First startup binds the root to the workspace and program in `.host-owner`. A different binding is refused.

Give only the API a dedicated `SALIENCE_PROJECT_OWNER_TOKEN` distinct from `CONTROL_PLANE_TOKEN`. Use it as a bearer with `X-Salience-Scopes` set to `control:read` or `control:write` as appropriate. The owner has both privileges. This header indicates intent and cannot grant another caller access. Keep bearer values out of project files, logs and URLs.

1. Draft and edit locally. Enqueue the chosen revision with the CLI. For generation, pin the approved zero-cost route and place the exact reviewed request in the exchange as `<job-id>.json`. If no provider could be pinned at enqueue, inspect or cancel the held job and enqueue a new one after operator review.
2. GET `/v1/creative/programs/{program}/jobs/{job_id}`. Check the action, revision and route. POST to that path plus `/submit` with JSON fields `dry_run` and `approved` both true, `revision_sha256` from the record and `attempts` zero. A 202 acknowledges scheduling. Poll the job for the actual result. Repeat the identical request after uncertain delivery.
3. POST `/cancel` to cancel queued work or request a running generation stop. A delivered receipt wins the race. Running assembly and export cannot be stopped this way. POST `/resume` with the same fields and the latest attempt count after a held or failed attempt. Inspect outputs before setting `reconcile` true for an interrupted operation. Interrupted cancellation requires local reconciliation. Never switch routes on retry.
4. Inspect generated candidates in the exchange and attest rights with `put` before assembly. After assembly, authenticated GET requests to `/media/master.mp4` and `/media/captions.vtt` under the job path verify receipt hashes and support byte ranges. Use the native local review player and record review against the exact revision as described above. Local exports cannot publish.

See the [delivery tests](../../tests/unit/test_content_project_hosted.py) and [full fixture](../../tests/unit/test_content_project_configured.py). Set `DISPOSABLE_PROJECT_TEMPORAL` only to a disposable server for the integration cases. Never use a production namespace for these checks.

## Signed access for multiple fixture programs

Use this option for several programs within one workspace. The configured API switches to the authenticated JWT control plane. The single-owner bearer configuration above stays available separately. Use the same effects-disabled fixture mode, database, private Temporal queue and trusted filesystem for the API and all queue workers.

- Set `SALIENCE_WORKSPACE_ID`, `DATABASE_URL`, `TEMPORAL_TARGET` and `WORKER_TASK_QUEUE` explicitly. Configure the API's `SALIENCE_IDENTITY_ISSUER`, `SALIENCE_IDENTITY_AUDIENCE` and `SALIENCE_IDENTITY_PUBLIC_KEY_FILE` for RS256. Keep existing worker startup and launch-lock requirements.
- Set `SALIENCE_PROJECT_REGISTRY` to an absolute path to an operator-owned JSON array. Each entry contains exactly `program` (UUID), `root` (initialized private project), `exchange` (private handoff directory) and `policy` (provider configuration file). Use absolute canonical paths. No root or exchange may overlap another. Keep the registry and policies outside those directories. Omit the single-project environment settings and owner token.
- Provision the identity, active program ownership and unexpired `control:read` or `control:write` grants in PostgreSQL. Migration 0066 supplies the ownership records. Restricted database roles need access to the identity and grant records and permission to execute `p0_lock_identity` and `avatar_lock_program_owner`. The API also records access events. Do not let applicants grant themselves ownership.
- Use the job endpoints above with a signed bearer. Header-supplied scopes cannot grant access. The approval binds workspace, program, subject, job, revision, attempt and route. Workers check current grants before execution and artifact handoff. Explicit authorization denial stops automatic delivery. Check status before resubmitting or resuming after restoring access.
- For a successful audio export, GET `/media/narration.wav` under the job path. Media reads verify receipt hashes and current access. Revocation cannot recall bytes already received.

The [two-program integration test](../../tests/integration/test_project_programs.py) exercises signed access, revocation, retries and WAV delivery. Each program uses a separately configured private project. Planning, editing and rights intake still use the local operator workflow. All executables must be trusted because this process shares the operator's filesystem privileges.

### Isolation rehearsal

A selected personal role makes generation preflight report `isolation_blocked` even when worker hashes match. On a disposable Linux Docker host with cgroup v2, run `python3 scripts/probe-personal-worker-isolation.py --image <full-local-image-id>` with a trusted cached Python image. The [probe](../../scripts/probe-personal-worker-isolation.py) checks synthetic input access, filesystem and process isolation, resource limits and child cleanup. It cannot qualify a real media worker or enable personal execution.
