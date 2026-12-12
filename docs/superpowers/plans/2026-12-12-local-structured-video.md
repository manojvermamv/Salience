# Local structured video rendering

Use the existing Ubuntu server for the Edge AI render. Keep the Salience API and its publication controls independent of the rendering platform and its choice of model or editor.

## Implementation and qualification

- [x] Verify the immutable shot plan with the same checks used by the review verifier. Provide a local CLI that passes the exact plan to an explicitly selected executable, with a private staging directory and a bounded wait. Keep output separate from hosted creative job state.
- [x] Inspect the candidate with the existing media engine and check MP4, video, audio and requested duration. Retain a plan and asset digest plus the outstanding semantic checks. Preserve existing files on failure and keep actual footage review separate.
- [x] Run the executable handoff on Linux with synthetic test media, including failures for malformed plans and invalid media.
- [ ] Run the same command on Ubuntu with an approved motion-capable renderer. Record the executable or model and version, model and media rights, exact input plan, and output MP4. Keep English speech and matching captions within the reviewed claim lineage and label a simulated demonstration as illustrative.
- [ ] Independently watch the exact file. Record timestamps for the ordered actions and check within-shot subject motion, continuity, speech and language, and rights. Use `content creative verify-review` to verify the review's association with the plan and file. Keep the Ubuntu trial pending until these artifacts exist.

The first real trial is the existing Edge AI video intent. Use its original four actions and 35-second duration without replacing them with a revised prompt or still-image storyboard. The fixture and hosted creative job keep their existing denial. The local command does not call a provider or publication endpoint.

## Run the local handoff

Use the production plan from the creative job output. On the render workstation, install the Salience package with Python 3.13 and make `ffprobe` available on `PATH`. Supply a trusted executable that accepts two positional arguments, the exact plan file and an output MP4 path, and returns only after it has finished writing the video. The executable can wrap an installed local model or editor. The renderer owns shot generation, voice or recorded audio, and editing. It receives the exact intent in the plan and must apply the approved claim and rights inputs.

```bash
content creative render-local \
  --plan /path/to/production-plan.json \
  --renderer /path/to/local-renderer \
  --output /path/to/candidate.mp4 > render-receipt.json
```

Use a new output path and adjust `--timeout-seconds` for the actual hardware. This runs the selected executable with the operator's permissions. The receipt records media properties, the canonical plan and asset digests, and the outstanding review checks. `review_pending` means the file passed container, stream, and duration checks. Action coverage, natural motion, continuity, speech, claims, and rights require playback and evidence from the actual file.

```bash
content creative verify-review \
  --plan /path/to/production-plan.json \
  --asset /path/to/candidate.mp4 \
  --review /path/to/video-review.json
```

## Optional Apple Silicon example

The optional [LTX MLX adapter](../../../examples/render-ltx-mlx.py) uses the locally installed [LTX MLX CLI](https://github.com/dgrauet/ltx-2-mlx). Use an entitlement-approved weights pack already stored on the workstation and pre-cache its text encoder if required by that pack. The adapter uses offline Hugging Face mode. It generates a moving clip with audio for each shot in order, trims to the planned duration, and assembles the MP4 with FFmpeg. A single reference image can guide motion generation for consistency. The generated video still needs independent review.

Set `SALIENCE_LTX_WEIGHTS` to an absolute model-pack directory. Set `SALIENCE_LTX_DIALOGUE` to the absolute path of a JSON object mapping shot numbers to reviewed dialogue strings for the speaking shots. Without dialogue the adapter asks for ambient audio and no speech. Set `SALIENCE_LTX_REFERENCE` to an absolute path to an approved character reference if the shot sequence needs it. Keep the source of the dialogue and the reference's rights evidence with the review.

```bash
SALIENCE_LTX_WEIGHTS=/path/to/weights SALIENCE_LTX_DIALOGUE=/path/to/dialogue.json \
  content creative render-local --plan /path/to/production-plan.json \
    --renderer ./examples/render-ltx-mlx.py --output /path/to/candidate.mp4
```

The Linux verification exercises the adapter's ordered arguments and the Salience renderer handoff. This example requires Apple Silicon and is outside the Ubuntu trial. On Ubuntu, FFmpeg and the storyboard renderer support media assembly and animated cards. The storyboard does not provide live-action-style subject motion or speech. The Edge AI render awaits an approved Linux motion renderer with its model or rights-cleared source footage and speech. The original plan and the playback requirements remain in force.
