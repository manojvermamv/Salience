# Local creative projects

Use the Salience CLI on Ubuntu to assemble rights-cleared moving footage with a separate speech track and timed captions. The same commands work from a shell or an agent. The project's private directory stores the original plan, assets by SHA-256, and numbered revisions. Use an absolute directory outside your source checkout with restrictive permissions.

```bash
content creative project --directory "$project" init --plan "$plan"
content creative project --directory "$project" put shot "$clip" --slot 1 --revision 1 \
  --rights "$rights_record" --attested-by "$operator"
content creative project --directory "$project" show
```

Add every planned shot in sequence, the final speech track with `put speech`, and a UTF-8 WebVTT with `put captions`. Each successful edit increments the revision. Supply the current revision on your next edit. Rights records are operator attestations. Keep the actual releases and provenance as evidence. Retain the original captured source files separately. Salience trims from the start of each submitted clip and refuses a clip too short for its planned slot. Trim or select the intended action in your editor before intake. The master replaces source audio with the submitted speech mix.

```bash
content creative project --directory "$project" assemble --revision "$revision"
content creative project --directory "$project" serve --revision "$revision"
```

Assembly writes `exports/<revision>/master.mp4`, `captions.vtt` and `receipt.json`. It creates a 1280×720, 30 FPS H.264/AAC review master, fully decodes it, and records hashes. Later revisions reuse compatible normalized shots. When the immediately previous revision has a verified master and its shots and speech are unchanged, Salience copies the exact MP4 and regenerates only the caption file and receipt. The new revision needs its own review. Use an editor on Windows or Linux when you need finer timeline control, then put replacements into a new revision. A 9:16 delivery crop is a separate edit. Preserve hands, cable and demonstration screen when reframing.

Open the URL printed by `serve` through host loopback or an authorized private tunnel. The random URL is a short-lived access capability. Keep it private. The page uses native controls and WebVTT. It serves only the selected revision's verified media and captions. Windows, Linux, Android Chrome and real iOS Safari require separate playback evidence.

## Record a review

Provide `VideoReview@v1` JSON. Its `revision_sha256`, `plan_sha256`, `asset_sha256` and `captions_sha256` must come from the assembly receipt. Include `checks`, mapping each required check name to an object with `status` (`pass` or `fail`) and its `evidence`. Include `action_timestamps_ms`, mapping shot numbers to observed playback milliseconds, and `claims_and_labels_evidence` covering claim lineage, brands and any illustrative label. An action coverage pass requires an observed timestamp in every shot with a required action. A failed review can report missing actions. The command records the local reviewer's declared identity and the exact artifacts. An independent human must watch and listen to the video.

```bash
content creative project --directory "$project" review --revision "$revision" \
  --review "$review_json" --reviewer "$reviewer"
```

## Optional generation and export checks

`project generate` is an operator-side command for a trusted, approved local executable. The CLI receives an operator-owned registry, reviewed request, current or retained revision, provider name and output path. Treat a local executable as software running with the operator's permissions. This local tool trusts the caller and the operator-owned registry. Giving an agent that same OS account and unrestricted shell access also gives it the ability to change the registry. Keep unattended agents under separate permissions and have an operator execute approved generation requests. Digest pinning and a minimal environment add integrity checks. Use only separately approved model, voice, assets and offline tool configurations. Operator acceptance is required before using `project put` on the resulting candidate.

The registry has a `providers` object keyed by name. Each entry declares `executable` (absolute path), `sha256`, `kinds` (shot or speech), and `timeout_seconds` (1–3600). The reviewed request declares `plan_sha256` (original plan file hash from `show`), `revision`, `provider`, `kind`, `slot` (shot number or null for speech), `prompt`, and `approval` with `operator` and `reference`. Generation passes the exact request JSON and a private output path as two arguments to a staged copy of the executable. Worker wrappers should reference local tools and models with approved paths. Keep its JSON receipt with the candidate rights evidence.

```bash
content creative project --directory "$project" generate shot --slot 1 \
  --revision "$revision" --provider "$provider" --registry "$registry" \
  --request "$reviewed_request" --output "$candidate"
```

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

See the [implementation and qualification plan](../superpowers/plans/2026-12-12-automated-content-pipeline.md).
