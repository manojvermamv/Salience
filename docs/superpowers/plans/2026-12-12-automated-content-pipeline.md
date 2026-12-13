# Creative pipeline evidence · December 12–13, 2026

These historical checks used synthetic media and disposable services. See
[operator procedures](../../dev/creative-projects.md) and the
[active qualification checklist](../../remaining-work.md).

## Local media and playback

| Rehearsal | Observed result | SHA-256 |
| --- | --- | --- |
| English planting short | 17-second MP4, muted Chromium 151 playback, four-second seek, one caption cue | `ee8125548d65c0a28209b6c17f6ca93fba07543ad9ce7447f4049fac4015afca` |
| Spanish library narration | 28-second WAV, muted Chromium 151 playback, one-second seek | `180efa29db7ace32af2a2147eed88939e4dd30dee0c398ac19b6ce5ae9714cec` |
| Configured workflow | Separate 17-second MP4, muted Ubuntu Chromium playback, four-second seek and captions | `79055c27a392a79215637a16106aea59cd6e40161efc4df2c413a3cb0ba53a8c` |

Browser bytes matched the receipts. Ubuntu regression covered 251 creative,
planning and avatar cases plus two override scenarios. A shot edit retained
the other clip and prior revision. An additional playback check covered pause,
a two-second seek, captions, ranges and download hash. Linux tests exercised
the two-argument renderer, malformed plans, invalid media and ordered Apple
adapter arguments. They did not run an Apple model.

The authenticated loopback fixture analyzed a brief and drafted a plan. After
an establishing-shot edit, four local jobs returned a PCM WAV and three MP4s.
Shot two received the exact revision speech. A disabled worker held speech
until explicit retry. The private API rejected changed request bytes and
delivered the original WAV once. Fixture checks covered recipe mismatches,
unavailable decoders, interruption, cancellation and stale evidence. Executable
and recipe pins leave external weights and child binaries unverified.

FFmpeg produced locally checked YouTube Shorts, Instagram Reels and TikTok
derivatives. Platform acceptance remained `not_run`. Synthetic reviews exercised
the contract only. No live generation, human approval, other device acceptance
or publication was established.

## Original Edge AI trial

The [hosted run](../../v4/validation.md#self-host-reconciliation) stopped at a
plan. Local revision 1 preserved its original byte digest. Preflight exited 1
with `configuration_blocked` for both workers. The Ubuntu proof host had no
detected compute GPU or approved runnable video or speech configuration.
No worker ran, no personal identity was selected and assembly refused missing
slots 1–4. There was no real master or independent review.

The original 35-second trial requires one consistent fictional Maya, four
ordered moving actions, continuous detection as the cable is unplugged,
intelligible English speech, lip sync, matching captions, cleared claims and
rights, illustrative labelling if simulated, playback timestamps and SHA-256.
Qualify the unplug and speaking shots first. Keep the original intent intact.

## December 13 routing, isolation and deployment

- The disposable Temporal rehearsal (baselines `9a05a02`, `7752bbf`, `07896b9`)
  exercised the preview API and worker builder, duplicates, missing capability,
  lost approval, cancellation, process loss and explicit recovery.
- The parent tree matched `459fd94` before integration from `9be019c` through
  that commit to `ea38df0`. The merged regression group passed 400 tests.
  Fresh and populated disposable PostgreSQL migrations, restart and deny-only
  poller checks passed on serial reruns. Concurrent FFmpeg load expired claim
  authority and exceeded a preflight deadline. Retain the original deadlines.
- Historical launcher and rollback evidence used 0065. V13 bound 0066 and
  retained V12 verification. Empty downgrade passed and populated avatar
  downgrade refused. The three inspected cached images lacked the hosted route
  and 0066. These exercises did not qualify an installed release bundle.
- Two signed actors sharing a job UUID across programs could act only in their
  own program. Revocation prevented pickup, mid-encode WAV delivery and later
  reads. A separate eight-job video rehearsal covered a retry, private native
  playback, byte ranges, three exports and denial for the second actor.
- Disposable JWT tests exercised inventory lifecycle, scoped rights and
  revocation. Simulated isolation covered inherited likeness, shot voice
  overrides, duplicate attempts, postflight discard and revoked access.
  Ubuntu refused unprivileged network namespaces and a same-user probe exposed
  sibling files. Twelve synthetic isolation checks included child cleanup.
  Personal execution remains disabled before protected retrieval. Remote
  provider cancellation and recall of downloaded copies were never established.

## Source audit

| Boundary | Inspected implementation and fit |
| --- | --- |
| Salience rights and identity | `LikenessIdentity` and `VoiceIdentity` in `db/models.py` have workspace keys and separate consent links. Job and asset rights links can refer to both identities. `creative/repository.py::asset_rights_context` and `CreativeGovernanceService._authorize_persisted_rights` use persisted likeness and voice status, consent and restrictions. These are rights controls on existing records. This initial audit preceded the 0066 program inventory and protected retrieval tests above. |
| Salience hosted provider | `SynthesiaCreativeProvider.submit` maps reviewed script text and optional voice/avatar handles to POST `/v2/videos`. It needs a configured secret. Status requests poll the returned video ID; the signed download is fetched without the API secret. The adapter returns video bytes and does not expose an editable dialogue stem. Mocked HTTP tests cover these mappings and secret isolation. The original Edge AI request never reached this adapter and the audit found no registration of this adapter in the runtime. A vendor avatar speaking a script is also insufficient evidence for the required hands, object manipulation and cable-unplug sequence. |
| Shotcraft | [Agent skill and shot recipes](https://github.com/Vincentwei1021/video-shotcraft/blob/904cc60a5948149c203b9368ac9e162433e880f4/SKILL.md) and [Remotion commands](https://github.com/Vincentwei1021/video-shotcraft/blob/904cc60a5948149c203b9368ac9e162433e880f4/template/package.json). Reuse the editable shot and overlay design. Composition and supplied voiceover provide no verified motion-model or TTS provider path. Apache-2.0 repository code, with separate Remotion and asset terms. |
| OpenPost and TryPost | [Mediabunny export](https://github.com/getopenpost/openpost/blob/a7d3559307db5c6672e328a4ad912d1228e2f745/apps/web/src/lib/video-editor/media/render-export.ts) feeds mixed recorded/generated input audio to `AudioSampleSource` during export. [TryPost video](https://github.com/trypostit/trypost/blob/6a4ea32b9d5df8a1c8f45e597f5bc0e7be808a09/resources/js/components/app/posts/previews/VideoPreview.vue) plays supplied media with browser-native video. Both are AGPL-3.0 design references for later editing/review needs. |
| Postiz and AgentTube | [Postiz Temporal workflow](https://github.com/gitroomhq/postiz-app/blob/9e77f126677cbd5cb103d6a006382fcc11a373f2/apps/orchestrator/src/workflows/generate.video.workflow.ts) calls the video activity and media service separately from upload normalization. Its [Seedance provider](https://github.com/gitroomhq/postiz-app/blob/9e77f126677cbd5cb103d6a006382fcc11a373f2/libraries/nestjs-libraries/src/videos/seedance/seedance.ts) requires `EVOLINK_API_KEY`, requests joint audio through `generate_audio: true` and polls for a result URL. AGPL-3.0 code and separate vendor terms. [AgentTube generation service](https://github.com/darkzOGx/youtube-automation-agent/blob/33900b02ee17389d39e830b4906d90ca61c54fd8/utils/media-generation-service.js) reads provider configuration, selects through its registry, sets `generateAudio=false` in its default settings, defaults to slideshow and invokes the selected provider's download method after remote completion. [AgentTube provider code](https://github.com/darkzOGx/youtube-automation-agent/blob/33900b02ee17389d39e830b4906d90ca61c54fd8/utils/video-providers.js) exposes native-audio capability and provider-specific authorization, polling and download paths. MIT code, with separate vendor API access and billing. Neither establishes English speech, editable dialogue or lip sync for Salience. |
| Candidate independent AI route | [Piper CLI](https://github.com/OHF-Voice/piper1-gpl/blob/f75591b90419460f8ae6414389ebe313b6cfbe73/docs/CLI.md) can write editable WAV on CPU. Code is GPL-3.0-or-later and the exact English voice needs its own approval. [ComfyUI server](https://github.com/Comfy-Org/ComfyUI/blob/6e6edc6617abd25c22ee730eee65404aa7dd7236/server.py) has prompt submission, history and file retrieval routes. Its [5B motion workflow](https://github.com/Comfy-Org/workflow_templates/blob/9c8a4c6118b70478780197f17be9685503c6d5c5/templates/video_wan2_2_5B_ti2v.json) uses no audio. The [14B sound-driven graph](https://github.com/Comfy-Org/workflow_templates/blob/9c8a4c6118b70478780197f17be9685503c6d5c5/templates/video_wan2_2_14B_s2v.json) takes input audio and a reference and saves video. Sync and continuity with an approved WAV require playback. ComfyUI is GPL-3.0 and the graph bundle is MIT-tagged. Check exact weights, additional assets, available VRAM, disk and sustained duration separately. |
| Candidate joint AV route | [LTX workflow compatibility](https://docs.ltx.io/open-source-model/reference/workflow-asset-compatibility/) documents synchronized generation and audio-conditioned paths. A pinned, recently active model/worker combination, weight terms and hardware for this project have yet to be cleared. Retain this as a reference until it can produce intelligible English, separable speech and a passing lip-sync review. |

The source audit verifies interfaces and documented capabilities. It did not run a generation provider or establish output quality.

The pinned 14B sound-driven graph's unique referenced model files total approximately 23.5 GiB before installation, cache or outputs. The repackaged model cards mark Apache-2.0. Review exact component terms and GPU requirements before adoption. [Pinned 2.2 bundle](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/tree/5df3a4a3ed0628002308022198249dbbbd045d09) · [Pinned text encoder bundle](https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/tree/d6258323e18f14c60d37899da97ca555f3118259)

OpenCode informed configuration and Shotcraft informed editable shot directions
and overlays. No upstream media, Remotion 4.0.484 runtime or AGPL application
code was imported. The Ubuntu FFmpeg build enabled GPL components. Browser
review used native playback with optional Playwright tests. Kdenlive remained
an optional external editor. Recheck terms, maintenance, cost, model and asset
rights before adopting any candidate.
