# Automated content pipeline implementation plan

Use Salience's `content creative project` CLI for both people and agents. Keep the creative workflow, publisher and hosted control plane intact. Start on Ubuntu with file-backed project revisions locked by a local operator, existing plan contracts, and installed FFmpeg. A private loopback browser review uses the same CLI-owned revisions and receipts. Preserve the original Edge AI plan and its exact digest.

| Slice | Entry point and changes | Acceptance and saved evidence |
| --- | --- | --- |
| 1. Intake | `project init`, `project put`, `project show`. Add a private local store for immutable plan bytes, content-addressed media, shot slots, and revisioned speech and cues. Reuse VideoProductionPlan and FFprobe. Rights are operator attestations with a reference and identity. Validate media, protected paths and expected revisions. | CLI round trip plus negative tests for rights, incorrect media, invalid slot, stale edits and digest changes. Save revision references and file hashes. |
| 2. Optional generation | `project generate` selects an operator-configured local executable by name and asset kind. Reuse the existing bounded local subprocess pattern. Use a reviewed prompt and provenance receipt, then enter the same ingest path when an operator accepts the result. | Test absent approval, mismatched executable digest, timeout or failure, and successful synthetic handoff. Save invocation pin and candidate hash. Actual GPU footage and synthetic speech licensing require separate approval. |
| 3. Assembly | `project assemble` consumes a revision. Normalize and cache each shot with installed FFmpeg. Join the clips, mux the speech track, write VTT with MediaEngine, decode video and audio, then hash both outputs. | Test normal and incomplete revisions, stale or corrupt assets, 35-second timing and reuse after caption edits. Save the receipts and subprocess outcomes. |
| 4. Playback and review | `project serve` provides private loopback native video and captions with byte ranges. Human edits enter through `project put` or an external editor. `project review` uses the existing review verifier and binds captions too. | Test HTML, byte ranges, unsafe paths, review hash binding, and stale/corrupt outputs. Record browser playback separately from independent content review. |
| 5. Destination exports | `project check-export` checks an existing local file against separately versioned YouTube Shorts, Reels and TikTok project presets. No platform requests. | Verify dimensions, video and audio format, cadence, duration and size as applicable. Include negative cases and per-file hash/check receipts. |

## Reuse and constraints

- Ship no new Python or system dependency. Use installed FFmpeg and FFprobe as subprocesses, whose Ubuntu build enables GPL components. Use the existing FastAPI/Starlette stack for byte ranges and browser-native HTML video with WebVTT. Keep test Playwright optional.
- Borrow Shotcraft's editable shot lanes as a design reference. Its Apache-2.0 terms do not cover Remotion, bundled tracks or assets. Keep its Remotion 4.0.484 renderer out of this pipeline. No AGPL application code is copied. Use Kdenlive only as an optional external human editor. Piper and ComfyUI remain optional approved workers with separately reviewed model, voice and asset rights. Recheck current default-branch activity and licences before any dependency adoption.
- Fixture media proves plumbing. The final Edge AI review requires actual 35-second moving footage with one fictional Maya, the four ordered actions, English speech and captions, illustrative labelling if simulated, cleared rights and claims, timestamps and hashes. Windows, Linux, Android and iOS playback are separate observations. Keep untested platforms and all publication gates explicit.
- No installation, provisioning, spending, hosted rerender or publication. Use isolated temporary project directories and preserve existing work.

## Verification checkpoint

- [x] Exercised private intake, revision conflicts, generation candidate handoff, FFmpeg assembly, playback endpoints, review checks and three local profile checks with synthetic sources on Ubuntu.
- [x] Exercised native playback, pause, a two-second seek, caption loading, byte ranges and download hash in Ubuntu Chromium.
- [ ] Run a real footage and speech generation backend after approving its executable, model, hardware, licence and any services. Manual intake and assembly can proceed when source media and their rights records arrive.
- [ ] Complete the original Edge AI render and independent playback review. CLI intake verified the original byte digest and correctly refused assembly with slots 1–4 absent. No real output or review exists.
- [ ] Verify exact real output on Windows, Linux, Android and iOS. The Ubuntu fixture result does not qualify those devices or platform ingestion. Publishing remains outside this plan.

## Local destination derivative

Add `project export PROFILE --revision REVISION --output FILE`. Reuse the verified assembly receipt, existing FFmpeg, and `check-export`. Fit the source frame into a 1080×1920 canvas without cropping the required actions, encode a profile candidate, and fully validate its bytes before writing a new file. Record the profile, source/master and caption hashes, and candidate hash. Keep captions as a sidecar and require playback inspection of the derivative. Test the CLI with synthetic source footage, a passing profile and refusal to overwrite.
