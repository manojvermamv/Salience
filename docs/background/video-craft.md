# Open video projects: what is alive, how they work, what to port

Research of 2026-12-26. "Certain" = I read the file or the API answer myself. "Not certain" = second hand, a project's own claim, or inferred. Long files were read in their first part only, large ones by their function names. Nothing was cloned, installed or run; no key was used; **I did not watch a single video these projects make**, so every word about quality rests on their code, rules and own tests.

Push dates, stars and licence labels come from the GitHub API today (certain). Star counts are not proof of use or quality. "Alive" = pushed after 2026-11-20; older ones are marked. GitHub's search shows only the most starred matches per question, so small new projects will be missing.

## 1. The projects

### Topic or script to video

| Project | Last push | Stars | Licence (GitHub's label) | What it is |
|---|---|---|---|---|
| [harry0703/MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo) | 2026-12-26 | 150,896 | MIT | Topic, script, stock footage by keyword, voice, captions, music. Python, MoviePy. DEEP |
| [gyoridavid/short-video-maker](https://github.com/gyoridavid/short-video-maker) | 2026-12-01 | 1,550 | MIT | Scenes with text and search words; Pexels, local voice, Remotion render; REST and MCP. DEEP (short) |
| [OpenMontageInc/OpenMontage](https://github.com/OpenMontageInc/OpenMontage) | 2026-12-24 | 91,148 | AGPL-3.0 | 12 agent-run pipelines, about 200 tools, cost and quality gates. DEEP (learn only) |
| [openfilm/openfilm](https://github.com/openfilm/openfilm) | 2026-12-26 | 11,346 | MIT | Turns a coding agent into a video agent, with cut, canvas, film, avatar and sound plugins |
| [Chamanrajragu/purffle-shorts](https://github.com/Chamanrajragu/purffle-shorts) | 2026-12-08 | 168 | MIT | Faceless shorts in Python, any model |
| [IgorShadurin/app.yumcut.com](https://github.com/IgorShadurin/app.yumcut.com) | 2026-11-21 | 923 | own terms, read before use | Prompt to vertical video service |
| [darkzOGx/youtube-automation-agent](https://github.com/darkzOGx/youtube-automation-agent) | 2026-12-21 | 5,835 | MIT | Topic or article to narrated YouTube video |
| [YILS-LIN/short-video-factory](https://github.com/YILS-LIN/short-video-factory) | 2026-12-25 | 6,552 | AGPL-3.0 | Desktop tool, bulk product and general shorts |
| [digitalsamba/agent-video-toolkit](https://github.com/digitalsamba/agent-video-toolkit) | 2026-12-25 | 3,164 | MIT | Script, voice, music, clips and render for coding agents |
| [Agents365-ai/video-podcast-maker](https://github.com/Agents365-ai/video-podcast-maker) | 2026-12-13 | 1,765 | MIT | Topic to narrated explainer |
| [konlu/story-studio](https://github.com/konlu/story-studio) | 2026-12-15 | 1,894 | own terms, read before use | Topic to a CapCut (Jianying) draft, agent skill |
| [HeyChengC/vibe-knowledge-film](https://github.com/HeyChengC/vibe-knowledge-film) | 2026-12-02 | 2,126 | own terms, read before use | Chinese knowledge shorts skill: takes hits apart, storyboard, voice, effects |
| [FujiwaraChoki/MoneyPrinterV2](https://github.com/FujiwaraChoki/MoneyPrinterV2) | 2026-12-25 | 32,781 | AGPL-3.0 | Automated Shorts and posting |

### Drawn by code (HTML, three.js), and render engines

| Project | Last push | Stars | Licence (GitHub's label) | What it is |
|---|---|---|---|---|
| [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes) | 2026-12-26 | 114,132 | Apache-2.0 | HTML to video engine, 400+ ready parts, linter, checks, craft guides. DEEP |
| [doorlessai/explainer-video](https://github.com/doorlessai/explainer-video) | 2026-12-26 | 6,585 | MIT | 133 styles in three.js and canvas, readability check, effects made in numpy. DEEP |
| [doorlessai/stickman-video-director](https://github.com/doorlessai/stickman-video-director) | 2026-12-26 | 14,172 | MIT | Stick figure and whiteboard stories in 20 styles |
| [lumtekvn/lumreels](https://github.com/lumtekvn/lumreels) | 2026-12-23 | 1,012 | MIT | 160+ styles as text files, a model codes each scene, synthesised music. DEEP (short) |
| [nexu-io/openmotion](https://github.com/nexu-io/openmotion) | 2026-12-26 | 20,974 | Apache-2.0 | Rebuilds a reference video as editable HTML with your brand; template library |
| [nexu-io/html-video](https://github.com/nexu-io/html-video) | 2026-12-23 | 5,071 | Apache-2.0 | HTML to MP4 with exchangeable engines, article or repo as input |
| [Vincentwei1021/video-shotcraft](https://github.com/Vincentwei1021/video-shotcraft) | 2026-12-24 | 29,115 | Apache-2.0 | 124 shot recipe cards for product promos (Remotion) |
| [Vincentwei1021/video-talkcraft](https://github.com/Vincentwei1021/video-talkcraft) | 2026-12-23 | 2,981 | own terms, read before use | Voice-led explainers in motion design |
| [Vincentwei1021/anything2explainer](https://github.com/Vincentwei1021/anything2explainer) | 2026-12-23 | 4,295 | own terms, read before use | Topic to a narrated black-canvas explainer |
| [artemnovitckii/claude-animation-skills](https://github.com/artemnovitckii/claude-animation-skills) | 2026-12-14 | 3,973 | MIT | 16 animation looks for reels |
| [iart-ai/motion-skills](https://github.com/iart-ai/motion-skills) | 2026-12-09 | 3,742 | MIT | 56 motion graphics skills |
| [bangtutorial/bang-motion](https://github.com/bangtutorial/bang-motion) | 2026-12-23 | 3,984 | MIT | Openers, kinetic type, seven explainer styles |
| [Leonxlnx/cinetic](https://github.com/Leonxlnx/cinetic) | 2026-12-19 | 13,345 | MIT | Launch films from code |
| [remotion-dev/remotion](https://github.com/remotion-dev/remotion) | 2026-12-25 | 81,611 | own terms, read before use | React to video. Source-available: free for individuals and firms of up to 3 people |
| [remotion-dev/skills](https://github.com/remotion-dev/skills) | 2026-12-21 | 10,277 | none shown | Remotion's own agent skills; no licence shown |
| [remotion-dev/template-audiogram](https://github.com/remotion-dev/template-audiogram) | 2026-12-21 | 283 | none shown | Podcast audiogram template; no licence shown |
| [Remocn/remocn](https://github.com/Remocn/remocn) | 2026-12-25 | 2,338 | MIT | Ready animations for Remotion |
| [dmtrKovalenko/fframes](https://github.com/dmtrKovalenko/fframes) | 2026-12-26 | 7,831 | MIT | Fast video renderer |
| [0xS4N4TG/kinetograph](https://github.com/0xS4N4TG/kinetograph) | 2026-12-24 | 588 | Apache-2.0 | Fast video engine for agents |
| [jkjkil4/JAnim](https://github.com/jkjkil4/JAnim) | 2026-12-15 | 288 | MIT | Python animation engine |
| [motion-canvas/motion-canvas](https://github.com/motion-canvas/motion-canvas) | 2026-07-02 | 21,670 | MIT | OLDER, still a reference for code animation |
| [midrender/revideo](https://github.com/midrender/revideo) | 2026-07-15 | 4,316 | MIT | OLDER; moved from redotvideo |
| [diffusionstudio/core](https://github.com/diffusionstudio/core) | 2025-11-18 | 1,257 | MPL-2.0 | OLDER; browser compositor (WebCodecs), MPL |
| [mifi/editly](https://github.com/mifi/editly) | 2025-05-12 | 5,692 | MIT | OLD; declarative ffmpeg editing |
| [tnfe/FFCreator](https://github.com/tnfe/FFCreator) | 2024-12-19 | 3,160 | MIT | OLD; node video maker |
| [Zulko/moviepy](https://github.com/Zulko/moviepy) | 2026-08-26 | 15,432 | MIT | OLDER, still the Python reference |
| [FolhaSP/mosaico](https://github.com/FolhaSP/mosaico) | 2025-12-03 | 18 | GPL-3.0 | OLD; Python, GPL |
| [excalimate/excalimate](https://github.com/excalimate/excalimate) | 2026-12-23 | 168 | MIT | Animates Excalidraw drawings (whiteboard) |
| [jaisurya-dev-art/rigby2d](https://github.com/jaisurya-dev-art/rigby2d) | 2026-12-24 | 735 | Apache-2.0 | 2D bone animation with lip-sync, browser and desktop |

### Long video to shorts, podcast clips

| Project | Last push | Stars | Licence (GitHub's label) | What it is |
|---|---|---|---|---|
| [zhouxiaoka/autoclip](https://github.com/zhouxiaoka/autoclip) | 2026-12-26 | 25,124 | MIT | Finds moments, titles, HTML caption templates; own study of what gets views. DEEP |
| [mutonby/openshorts](https://github.com/mutonby/openshorts) | 2026-12-26 | 10,855 | MIT | Moments, reframing, split layouts, hooks, avatar ads. DEEP |
| [Anil-matcha/AI-Youtube-Shorts-Generator](https://github.com/Anil-matcha/AI-Youtube-Shorts-Generator) | 2026-12-18 | 6,881 | MIT | Highlights to 9:16 (moved from SamurAIGPT) |
| [haziqahmedqasmi/PeakCut](https://github.com/haziqahmedqasmi/PeakCut) | 2026-12-22 | 2,399 | MIT | Clips from long videos and streams with your key |
| [iamajmeena/neonclipping](https://github.com/iamajmeena/neonclipping) | 2026-12-06 | 3,812 | AGPL-3.0 | Audio-first clipping |
| [NaufalRizqullah/opensource-clipping](https://github.com/NaufalRizqullah/opensource-clipping) | 2026-12-26 | 675 | MIT | Face tracking, karaoke captions |
| [xixihhhh/hotclip](https://github.com/xixihhhh/hotclip) | 2026-12-26 | 623 | AGPL-3.0 | Chinese live-stream clipping |
| [ColinGPT9/clips-studio](https://github.com/ColinGPT9/clips-studio) | 2026-12-26 | 932 | Apache-2.0 | Local clipper with HyperFrames effects |
| [jipraks/yt-short-clipper](https://github.com/jipraks/yt-short-clipper) | 2026-11-26 | 1,151 | MIT | Windows desktop clipper |
| [louisedesadeleer/clipify](https://github.com/louisedesadeleer/clipify) | 2026-12-04 | 752 | MIT | Clipping skill for Claude Code |
| [AgriciDaniel/claude-shorts](https://github.com/AgriciDaniel/claude-shorts) | 2026-12-23 | 991 | MIT | Long to short skill, Remotion captions |
| [nmbrthirteen/podcli](https://github.com/nmbrthirteen/podcli) | 2026-12-14 | 102 | AGPL-3.0 | Podcast clipper, CLI and MCP |

### Editing footage; editors

| Project | Last push | Stars | Licence (GitHub's label) | What it is |
|---|---|---|---|---|
| [kajisho5/ffmpeg-skill](https://github.com/kajisho5/ffmpeg-skill) | 2026-12-26 | 18,776 | MIT | One call edits: captions, pauses, reframing, checks. DEEP |
| [WyattBlue/auto-editor](https://github.com/WyattBlue/auto-editor) | 2026-12-26 | 6,611 | Unlicense | Cuts silence and stillness; public domain |
| [ryansimmpson/reels-edit](https://github.com/ryansimmpson/reels-edit) | 2026-12-25 | 90 | MIT | 32 named editing styles (written for a Mac) |
| [petergyang/video-short](https://github.com/petergyang/video-short) | 2026-12-25 | 261 | MIT | Raw recording to short, with a review page |
| [kurbaitaev/ghost-editor](https://github.com/kurbaitaev/ghost-editor) | 2026-12-21 | 1,620 | MIT | Editing skill |
| [veedstudio/open-edit](https://github.com/veedstudio/open-edit) | 2026-12-14 | 1,896 | Apache-2.0 | Agent-run subtitles, motion graphics and edit |
| [linyqh/NarratoAI](https://github.com/linyqh/NarratoAI) | 2026-10-24 | 12,236 | MIT | OLDER (October); narrates and cuts existing video |
| [OpenCut-app/OpenCut](https://github.com/OpenCut-app/OpenCut) | 2026-09-24 | 101,112 | MIT | OLDER (September); CapCut-like editor |
| [ncounterspecialist/twick](https://github.com/ncounterspecialist/twick) | 2026-06-04 | 551 | own terms, read before use | OLDER; React editor SDK |
| [0xsline/OpenChatCut](https://github.com/0xsline/OpenChatCut) | 2026-12-25 | 3,813 | AGPL-3.0 | Editor by conversation |
| [pireel/pireel](https://github.com/pireel/pireel) | 2026-12-18 | 1,615 | AGPL-3.0 | Editor an agent can drive |
| [ronak-create/FableCut](https://github.com/ronak-create/FableCut) | 2026-12-26 | 872 | MIT | Browser editor over a JSON timeline |
| [WeftCut/WeftCut](https://github.com/WeftCut/WeftCut) | 2026-12-26 | 847 | MIT | Editor driven over MCP |
| [Orkas-AI/Orkas-VideoStudio](https://github.com/Orkas-AI/Orkas-VideoStudio) | 2026-12-25 | 805 | MIT | Editor for coding agents |
| [Vibha-Ramprakash/claude-video-effects](https://github.com/Vibha-Ramprakash/claude-video-effects) | 2026-12-04 | 1,726 | own terms, read before use | 56 effects for talking heads, text behind the person |

### Ads, products, remakes, avatars

| Project | Last push | Stars | Licence (GitHub's label) | What it is |
|---|---|---|---|---|
| [vargHQ/skills](https://github.com/vargHQ/skills) | 2026-12-21 | 133 | MIT | 83 skills: script, captions, overlays, sound, judging, ads. Few stars, best craft detail. DEEP |
| [hypit-ai/hypit](https://github.com/hypit-ai/hypit) | 2026-12-24 | 33,564 | own terms, read before use | Clones a video as a workflow anchored to words. DEEP (learn only) |
| [PopostAI/popost](https://github.com/PopostAI/popost) | 2026-12-24 | 11,452 | own terms, read before use | Remakes viral videos and image posts |
| [JuneYaooo/rea-video](https://github.com/JuneYaooo/rea-video) | 2026-12-25 | 21,961 | Apache-2.0 | Takes a video apart shot by shot into VIDEO.md |
| [Anil-matcha/Open-AI-UGC](https://github.com/Anil-matcha/Open-AI-UGC) | 2026-11-30 | 521 | MIT | UGC ads with AI actors through hosted models |
| [xixihhhh/clipforge](https://github.com/xixihhhh/clipforge) | 2026-12-26 | 1,767 | AGPL-3.0 | Product picture to selling video (Chinese) |
| [TheMattBerman/scrollclaw](https://github.com/TheMattBerman/scrollclaw) | 2026-12-07 | 73 | MIT | UGC with a deliberately unpolished look |
| [heygen-com/skills](https://github.com/heygen-com/skills) | 2026-12-08 | 625 | MIT | Avatar and video through HeyGen's service |
| [heygen-com/heygen-cli](https://github.com/heygen-com/heygen-cli) | 2026-12-25 | 202 | Apache-2.0 | HeyGen command line |
| [feicaiclub/ai-avatar-skill](https://github.com/feicaiclub/ai-avatar-skill) | 2026-12-08 | 109 | MIT | Photo and script to a talking head by hosted models |
| [blotato/contentskills](https://github.com/blotato/contentskills) | 2026-12-26 | 1,185 | MIT | Scripts, edits, posting |

### Stories with a cast (short drama)

| Project | Last push | Stars | Licence (GitHub's label) | What it is |
|---|---|---|---|---|
| [HKUDS/ViMax](https://github.com/HKUDS/ViMax) | 2026-12-25 | 13,677 | MIT | Script, storyboard, cast, frames, clips. DEEP |
| [HBAI-Ltd/Toonflow-app](https://github.com/HBAI-Ltd/Toonflow-app) | 2026-12-19 | 25,296 | MIT | Short drama platform |
| [chatfire-AI/huobao-drama](https://github.com/chatfire-AI/huobao-drama) | 2026-12-18 | 18,667 | own terms, read before use | One sentence to a short drama |
| [ArcReel/ArcReel](https://github.com/ArcReel/ArcReel) | 2026-12-26 | 7,831 | AGPL-3.0 | Novel or script to video with a stable cast |
| [Forget-C/Jellyfish](https://github.com/Forget-C/Jellyfish) | 2026-12-24 | 7,791 | Apache-2.0 | Script breakdown, shots, cast |
| [zenstory-ai/drama-skills](https://github.com/zenstory-ai/drama-skills) | 2026-12-25 | 6,295 | MIT | Skills for scripts, shots and prompts |
| [alibaba/lumenx](https://github.com/alibaba/lumenx) | 2026-12-20 | 1,575 | MIT | Novel to motion comic |

### Sound

| Project | Last push | Stars | Licence (GitHub's label) | What it is |
|---|---|---|---|---|
| [Leonxlnx/earshot](https://github.com/Leonxlnx/earshot) | 2026-12-19 | 7,878 | MIT | 922 sound effects made by code on the CPU, in Python, no model in the base install. DEEP (short) |

### References that are standing still

| Project | Last push | Stars | Licence (GitHub's label) | What it is |
|---|---|---|---|---|
| [RayVentura/ShortGPT](https://github.com/RayVentura/ShortGPT) | 2025-02-10 | 8,294 | MIT | OLD (February 2025) |
| [alecm20/story-flicks](https://github.com/alecm20/story-flicks) | 2025-03-12 | 2,623 | none shown | OLD (March 2025); no licence shown |
| [ATH-MaaS/Pixelle-Video](https://github.com/ATH-MaaS/Pixelle-Video) | 2026-06-14 | 31,113 | Apache-2.0 | OLDER (June); moved from AIDC-AI. HTML templates in three sizes. DEEP (short) |

### Lists

| Project | Last push | Stars | Licence (GitHub's label) | What it is |
|---|---|---|---|---|
| [zhuyansen/awesome-claude-video-skills](https://github.com/zhuyansen/awesome-claude-video-skills) | 2026-12-25 | 4,303 | own terms, read before use | Repositories by type; tested 16 of them on one brief |
Names from the brief: SamurAIGPT/AI-Youtube-Shorts-Generator, AIDC-AI/Pixelle-Video, redotvideo/revideo and calesthio/OpenMontage now live at the addresses in the table. Not alive any more: ShortGPT, story-flicks, editly, FFCreator, Mosaico, Diffusion Studio core.

## 2. Deep dives

### 2.1 HyperFrames (heygen-com/hyperframes, Apache-2.0)
The biggest open engine built on our own idea: a page whose picture depends only on the time, photographed frame by frame by headless Chrome, then ffmpeg. Certain unless marked.
1. **Story**: `skills/hyperframes/references/story.md`. Three story ideas in words before anything is built, each pairing a device ("a number lands", "the result first") with a form ("one continuous take", "match cuts"). Beats as shares: hook 8 %, tension 12 %, reveal 8 %, proof 40 %, payoff 20 %, claim 8 %, end card 8 %. "frame 0 is the thumbnail: never black, never a logo alone."
2. **Vertical**: `references/types/vertical.md`. Words and product stay in x 120-888, y 288-1248 on 1080x1920, x at most 780 below y 840 (TikTok's buttons). Shots 1-2 s, a new beat every 2-4 s. Numbers in code: `packages/core/src/safeAreas.ts`, test: `packages/cli/src/utils/safeZones.ts`.
3. **Pace** (`references/film.md`): voice about 2.2 words a second; at most about 19 words in a scene. "Everything on screen in the first quarter of a scene, then frozen, reads as a slideshow": show each part when the voice names it.
4. **Captions** (`references/captions.md`, `skills/media-use/audio/references/captions/motion.md`): groups of 2-3 words (high energy), 3-5 (talk), 4-6 (calm); break at a pause of 150 ms; one group at a time; lit word grows 3 % (calm) to 15 % (loud); emphasis words get a stronger move, marker stroke or circle. 17 caption parts under `registry/components/caption-*` (kinetic-slam, pill-karaoke, emoji-pop, highlight, clip-wipe and others).
5. **Motion** (`references/motion.md`): fast moves 0.3-0.6 s; exits 40-50 % shorter than entrances; words 60-120 ms apart; a landed title stands still. It lists what looks generated: everything fading and sliding up, titles that keep creeping, the same ease everywhere.
6. **Sound** (`references/sound.md`): a table of which effect belongs to which event (click, whoosh, key tick, pop, one riser per film); the effect's first strong moment lands one frame after the picture; hits 3-6 dB over the music; the same whoosh on every cut "is the most common tell". 18 sounds in `skills/media-use/audio/assets/sfx/` are under Pixabay's licence, not Apache.
7. **Checks**: `packages/lint/src/rules/`, `packages/cli/src/utils/checkPipeline.ts`, described in `references/review.md`: line shown too briefly, more than 3 s without change, text under 2.6 % of the short side, empty first frame, silent film, blank gap between cuts, outside the safe zone. Then sheets for the eye: each scene at start and middle, each cut from -0.2 to +0.2 s, and the frames at phone width (360 px).
8. **Parts**: about 250 components and 200 blocks under `registry/` (chat threads, comment cards, count-up, lower thirds, maps, bar chart race, whiteboard-ink, vox-annotate, split screens, shader transitions). The one I opened loads GSAP 3.14.2 from a CDN; I did not read GSAP's licence.
9. **Render**: Node 22 + Chrome + ffmpeg (`packages/engine/src/services/frameCapture.ts`, `parallelCoordinator.ts`); BeginFrame capture with a screenshot fallback; Docker file `packages/cli/src/docker/Dockerfile.render` (Debian, Noto fonts, a pinned headless shell also for Linux arm64). A third-party test measured 23.5 minutes for a 15 s film made by an agent (whole job, not the render; not certain). I did not measure speed.

### 2.2 varg skills (vargHQ/skills, MIT)
83 skills; the paid generation runs on their service, but the rules, presets and Python checkers do not need it. The best written-down craft I found. Certain.
- **Script**: `video-script/SKILL.md`. A facts file is the only source of numbers; one table (time, spoken, on screen, picture, sound); ten hooks, keep three; "BUT or THEREFORE between beats", never "and then"; six structures (but/therefore, question ladder, problem-agitate-solve, result first, misconception first, what is/what could be); 150 words a minute; end right after the payoff. `references/social.md`: hook templates, say in the first 3 s what the ending will be, a second hook at 20-25 s.
- **Script checker**: `video-script/scripts/check_script.py`, standard library only: words against time per beat, hook ends by 3 s, reading time 0.33 s a word, numbers not found in the facts file, weak openers, about 35 machine-sounding phrases.
- **Captions**: `caption-styles/references/_shared-caption-craft.md` plus 17 looks as JSON in `caption-styles/assets/presets/`. Phrase mode (5-12 words) for long talk, group mode (2-5 words, 80-96 px of 1920) for shorts, single word (110-150 px) only for hooks and punchlines; light the word 1-2 frames early; contrast 4.5:1. `active-word-pop`: Montserrat 900, 88 px, 10 px black edge, active word #4DA3FF at 112 % settling to 106 %. It cites a study that word-by-word display holds the eye on the text about 90 % of the time (not certain, source not opened).
- **Overlays**: `social-overlays/` (comment callout, review card, call-to-action pill, follow prompt, notification), `references/platform-safe-zones.md`. Rule there: no invented reviews, comments or counts.
- **Sound**: `video-sound/scripts/sound.py` (standard library + ffmpeg; librosa only for beats): cue sheet, music down in 4 frames and up in 24, gaps under 0.6 s bridged, music split at 300 Hz and 4 kHz and ducked 35/100/65 %; then measures loudness, voice over music, effects within one frame of their moment, dead air, mono.
- **Judge**: `media-judge/references/checks.md`, `scripts/mj_frames.py`, `mj_motion.py`, `mj_audio.py`, `thresholds.json`: repeated and glitch frames, flashing, labels sliding off, jiggling digits, compression bands after upload. Its text checks use RapidOCR and its face checks YuNet/SFace: those are local models, so not for us.
- **Free material**: `video-asset-sources/references/tested-queries.md`: key-free queries that its authors ran on 2026-11-03 (Mixkit, Coverr, Internet Archive with licence filter, Incompetech, Freesound CC0), and `traps.md`.

### 2.3 AutoClip (zhouxiaoka/autoclip, MIT)
Long video to clips; Python backend, Docker files present. Certain.
- **Pipeline**: `backend/pipeline/editorial_v2/`: speaker turns and pauses are written into the transcript (`discourse_index_parts/`), a model picks complete stories (`prompts.py`), quotes are found again word for word so line numbers cannot drift (`quote_aligner.py`), the ending is checked for being closed (`closure_verifier_parts/`), and the first 3 s are scored: question, contradiction or number up, greetings and fillers down (`hook_scorer.py`). Never only the question without the answer.
- **Looks**: `templates-catalog/*/template.yaml` + `template.js`: a page drawn over the clip, with places for hook and subtitle, safe area and layout as data. Line breaking for Chinese, Japanese, Korean, Arabic: `backend/services/studio/caption_layout.py`.
- **Its own study**: `docs/research/2026-10-what-drives-views/article-en.md`: 158 public clips, compared only inside one account. Same template, 2.8 million views and 6 thousand. A face or a visible event in the first 1.5 s did better (7 of 8 high clips, 2 of 6 low ones); titles naming a person and a concrete act did better; **cut rate, zooms, styled captions and effects were the same in hits and flops**. The authors call it a small snapshot without tests of their own. This is the most honest evidence I found, and it argues against spending most of our work on effects.

### 2.4 OpenShorts (mutonby/openshorts, MIT)
FastAPI, ffmpeg, Remotion for some overlays, Docker; the GPU path is optional. Certain.
- Moments: `clip_selection.py` (windows, shortlist, cut snapped to words). Layout: `layout_picker.py` asks a seeing model one closed question about 12 frames 1024 px wide; the notes in `docs/architecture/layouts-and-reframing.md` say asking for a measurement never worked.
- Hook rewritten from what is seen, not only from what is said: `hook_grounding.py`. Hook placed where it covers the least face, never on captions: `hook_placement.py` (faces by a local model).
- Punch-in: `punch_in.py`: to 1.12, 0.25 s in, 1.3 s held, 0.55 s out, at least 18 s apart; every 7 s was "a twitch".
- Avatar ads: `saasshorts.py`: five fixed parts (actor, b-roll, actor, b-roll, actor), 20-25 s; ElevenLabs voice, then Kling Avatar v2 on fal, or a cheap way: MiniMax clip + VEED lip-sync ("~$0.39 vs ~$1.69" in its own comment).
- Captions `remotion/src/compositions/Subtitles.tsx`: pop to 1.25, box behind the word, or glow.

### 2.5 MoneyPrinterTurbo (harry0703/MoneyPrinterTurbo, MIT)
The most starred one. Python 3.11+, MoviePy, Docker, three systems. Certain.
- Script prompt (`app/services/llm.py`, `DEFAULT_SCRIPT_SYSTEM_PROMPT`) is eight plain rules without hook, beats or pace: **weaker than ours**. Search words: 1-3 words each, always with the main subject, in script order when `match_materials_to_script` is on.
- Footage: `app/services/material.py`, `_download_videos_by_script_order`: one candidate per topic per round, so the first topic cannot eat all the time; a failed download is replaced in the same place. `app/services/video.py`, `_prioritize_unique_source_clips`: every source once before any returns. No model looks at whether a clip fits.
- Captions are pictures of text placed by MoviePy, with a damped spring; music picked at random at volume 0.2, or generated.
- To learn from: breadth of suppliers, one-button use. Not its craft.

### 2.6 explainer-video (doorlessai/explainer-video, MIT)
Also page + Chrome + ffmpeg. `docs/ARCHITECTURE.md`. Certain.
- 133 folders in `styles/`, each with `STYLE.md` (camera and graphics second by second), `style.json` and a running demo: Vox, Kurzgesagt, 3Blue1Brown manner and so on. It copies recognisable channels: take the technique, not a channel's look and name.
- Runtime: `core/runtime/stage.js`, `cinema.js`, `sketch-fx.js`, `primitives.js`. three.js like ours.
- `core/render/readcheck.mjs`: the page itself reports the boxes of its texts, so edges, overlaps and brightness are measured **without any model**, in both shapes (from the architecture page; I did not open the script itself).
- `core/audio/synth_audio.py`: 14 effects and 6 beds in numpy; `mix_master.py`: music -9 dB under voice, -14 LUFS.
- Skill text: change the focus or camera every 3.5-5 s.

### 2.7 ffmpeg-skill (kajisho5/ffmpeg-skill, MIT)
Rust program over ffmpeg, all three systems. Certain.
- `crates/editing/src/pages.rs`: a caption page ends where a speaker breathes, two lines of about equal length, a page likes 3.2 s.
- `crates/editing/src/pace.rs`: pauses over 0.5 s become 0.22 s inside a sentence and 0.34 s between sentences; never cuts into a word.
- `crates/editing/src/camera.rs`: the 9:16 window stands still while the face is well inside and jumps only where the picture cuts.
- One picture "before and after" beside every result, and a list of checks. Faces, voice detection and Whisper are bundled local models: take the logic, not those.

### 2.8 ViMax (HKUDS/ViMax, MIT)
Stories with a cast, through hosted models. Certain.
- Flow (`pipelines/script2video_pipeline.py`): cast, portraits front/side/back, storyboard, split of each shot into first frame, last frame and motion, shots grouped by camera, frames, clips.
- `agents/storyboard_artist.py`: use an existing camera position before inventing one; at most one line per person per shot; each shot described on its own, with who faces where; in the motion text people are named by looks, not by name.
- `agents/reference_image_selector.py`: at most 8 references, same camera first, newest first, one view per person. `agents/best_image_selector.py`: several candidates, a seeing model picks by person, place, then text.

### 2.9 OpenMontage (AGPL-3.0: learn only)
- Pipelines as data: `pipeline_defs/*.yaml` (explainer, avatar, clip factory, podcast, screen demo, documentary and others). Certain.
- `lib/slideshow_risk.py`: before making anything, scores the plan 0-5 for repetition, decoration, motion without reason, shots without intent, too much text. `lib/variation_checker.py`: same shot size in over half the scenes, three in a row, empty words. `lib/delivery_promise.py`: a video promised as moving may not quietly become stills (at least 70 % real motion). Certain.
- 17 footage sources in `tools/video/stock_sources/` (Library of Congress, National Archives, ESA, JAXA, NOAA, Internet Archive...). Certain.
- `skills/creative/short-form.md` gives retention figures; I could not trace them. Not certain.

### 2.10 Shorter looks
- **short-video-maker** (MIT): `src/short-creator/`, 12 music moods, a scene = text + 2-3 one-word searches, caption pages by width and pause (`src/components/utils.ts`), Docker. Picks footage at random among those long enough. Certain.
- **Hypit** (Apache with added conditions: no hosted service, no paid redistribution: learn only): everything hangs on words, not seconds; one text can have a shown and a spoken form (`API` / `A P I`): `skills/hypit/references/creation/script-and-time.md`. Format guides for street interview, ranking list, two-person podcast in `references/playbooks/formats/` (seen in the tree, not read). Its video-cloning side copies other people's videos: not for us.
- **LumReels** (MIT): `templates/guidance*/` style texts, `engine/audio/music.mjs` music by code, `engine/fontcheck.mjs`. Partly read.
- **earshot** (MIT): Python 3.10+, 922 effects rendered by code with numpy, no model in the base install, about 350 MB (README, not run). Its listening extra is a local model: leave that out. `docs/launch-video-sound.md`, `docs/motion-sfx-study.md` hold measurements (not read).
- **reels-edit** (MIT): 32 named styles; README says it needs a Mac and the Xcode tools, so only its style texts serve us.
- **Pixelle-Video** (Apache, June): one HTML template per look and shape in `templates/1080x1920/` and `1080x1080/`, photographed with Playwright (`pixelle_video/services/frame_html.py`); good model for user-made templates. Still pictures with narration.

## 3. Formats

| Format | Who does it best in the open | Building blocks | For us |
|---|---|---|---|
| Talking head, lip-sync | OpenShorts `saasshorts.py`; OpenMontage `tools/avatar/` | portrait + voice + hosted avatar, b-roll between | missing in the studio |
| Kinetic type | HyperFrames `registry/components/`, varg `kinetic-type-art/` (listed, not read) | page + word times | partly there (titles, captions) |
| Whiteboard, stick figure | HyperFrames `whiteboard-ink`; stickman-video-director; Excalimate | SVG strokes drawn in order | missing; small, all code |
| 2D characters | rigby2d (Apache; README only), OpenMontage `tools/character/` | layered drawing, bones, mouth shapes | missing; large |
| Screen recording style | HyperFrames `browser-device-stage`, `cursor-zoom-follow`, `chat-thread`, `code-typing` | page screenshots, drawn cursor, zoom | missing |
| Split screen, reaction | OpenShorts layouts; reels-edit `video-on-top-reaction`, `split-screen-whiteboard` | ffmpeg crop + stack, captions on the seam | missing; small |
| Memes with text | no strong living project found | big text above a clip or picture | missing; small; mind the rights of the picture |
| Carousel to video | no dedicated project found; HyperFrames `carousel-*`, `page-slide` | our cards + slide move + music | mostly there |
| Podcast to clips | AutoClip, OpenShorts | transcript, moments, reframing | missing; large |
| Two-person podcast, invented | varg `varg-podcast-video/SKILL.md` | empty set, master shot, close-ups from it, 5 s lines of about 12 words | stories can carry it |
| Product ad, user-made style | varg `ai-ugc-ad-video/`, `product-video-hooks/`; ClipForge (AGPL, not read) | picture of the maker + product picture, short spoken shots | missing |
| Ranking, list | Hypit example; HyperFrames `bar-chart-race` | numbered cards | small |

An invented person may show a product and state facts, but may not say "I used it": varg's skill cites the US rule against invented testimonials, and platforms want such videos labelled (their reading; not checked at the source).

### Talking people by key (prices without tax; check before building)

| Service | Call | Price | How sure |
|---|---|---|---|
| HeyGen, photo + own audio | `POST https://api.heygen.com/v3/videos`, `"type":"image"`, 720p/1080p | about $2.31 a minute (Avatar IV), $7.20 (Avatar V twin) | call certain; price from third parties |
| HeyGen lip-sync | `POST /v3/lipsyncs`, mode speed or precision | about $2 or $4 a minute | call certain; price old, third party |
| Kling avatar, lip-sync | `/v1/videos/avatar/image2video`; `/v1/videos/identify-face`, then `/v1/videos/advanced-lip-sync` | about $0.056/s (720p), $0.112/s (1080p); lip-sync $0.07 per 5 s | paths read in OpenMontage's adapter; prices third party |
| Sync | `/v2/generate` (models lipsync-2, lipsync-2-pro, sync-3) | $0.04-0.05, $0.067-0.083, $0.107-0.133 per s at 25 fps, plus a plan | certain (official page); plan fee third party |
| Hedra | `POST https://api.hedra.com/v3/models/{model}`, `GET /jobs/{id}/status`, **free `/estimate` call** | about $0.025-0.0625/s (Character-3) | calls certain; price third party |
| D-ID | talks, clips, expressives (V4), scenes | about $1 a minute by plan | endpoints seen in its index; price third party |
| Runway | `act_two` $0.05/s; `gwm1_avatars` avatar videos 1 credit per 3 s | about $0.20 a minute | price certain (official page); the call for avatar videos not found |
| VEED on fal | `veed/lipsync` | about $0.40 a minute | certain (page) |

Hedra's and HeyGen's estimate calls fit our "plan a price" step well. Fastest start: Kling, since we hold that adapter.

## 4. The same on macOS and Linux

| Need | Use | Why |
|---|---|---|
| Text and graphics | headless Chrome, as now | All strong living projects draw so. Ship the fonts with us: system fonts differ. Linux arm64 has no Chrome for Testing build; HyperFrames takes Playwright's headless shell (certain, its Dockerfile) |
| Plain captions as a fallback | ffmpeg with libass (`ass` filter, `\kf` for karaoke) | Fast, but not every ffmpeg has it: ask `ffmpeg -filters` |
| Stills without a browser | Pillow or Skia | I found no deep-dive project that needs Skia |
| Looking at pictures | a model by key, 12 frames at 1024 px, closed questions | OpenShorts measured this; cheap |
| Reading text in our own graphics | ask the page for its text boxes (`readcheck.mjs` way) | No model, no Mac text recognition |
| Faces | the same seeing model, asked for boxes on a few frames | Not certain: OpenShorts warns that measurements by such a model were poor; test first |
| Transcription | a service by key with word times (ElevenLabs is already connected) | Local Whisper is out by our rule |
| Encoding | libx264, hardware only if present | MoneyPrinterTurbo tries, then falls back |

## 5. What we should port, ranked
I looked at our studio code to judge the size (certain): shots last about 4, 5 or 6 s (`script.py`, `_SHOT_SECONDS`), captions are up to two lines of 32 letters staying up to 6 s (`edit/captions.py`), no sound effects or lip-sync exist in the studio, and our side margin is 6 % on both sides (`tools/three_scene.py`, `side_of`).

| # | Idea | Where | Licence | Work |
|---|---|---|---|---|
| 1 | **A real script plan**: ten hooks, keep three; one of six structures; but/therefore between beats; the end promised in 3 s; stop after the payoff. Plus the checker for pace, hook, unsourced numbers, stock phrases. Today our writer knows only pace and three kinds of opening. | varg `video-script/SKILL.md`, `references/social.md`, `scripts/check_script.py` | MIT | medium |
| 2 | **The first second as its own gate**: a face, a result or an event in frame 0, few words, readable on mute; title names a who and a concrete act or number. Our eye can judge it. | AutoClip study and `hook_scorer.py`; HyperFrames `types/vertical.md`; OpenShorts `hook_grounding.py` | MIT, Apache | small |
| 3 | **Something new every 2-3 s**, tied to the word that names it: parts of a graphic appear on their word, a new shot or a push instead of one 4-6 s picture. Not faster cutting for its own sake (see 2.3). | HyperFrames `film.md`, `motion.md`; Hypit's word anchors (learn) | Apache | medium |
| 4 | **Short caption groups**: 2-5 words, large, lit word popping, one emphasis word in colour, break at breaths; 4-6 looks as data. Keep today's two-line form for long talk and accessibility. | varg `caption-styles/`; ffmpeg-skill `pages.rs`; HyperFrames `caption-*` | MIT, Apache | small to medium |
| 5 | **Sound effects with a cause**: a cue sheet from events we already know (cut, card, number, click), few of them; effects made by code. | varg `video-sound/scripts/sound.py`, `references/sfx.md`; earshot; explainer-video `synth_audio.py` | MIT | medium |
| 6 | **Checks of our own pages without a model**: page reports its text boxes; overlap, edge, size, contrast, reading time, 3 s without change, empty first frame; TikTok's button column added to our safe area. One sheet for our eye: scenes, cuts, phone width. | explainer-video `readcheck.mjs`; HyperFrames `safeAreas.ts`, `checkPipeline.ts` | MIT, Apache | medium (safe area alone: small) |
| 7 | **A library of ready parts** drawn on our stage: chat, comment card, count-up, lower third, map, before/after, whiteboard, browser window, text behind. Start with 10-15, rewritten for our canvas, or run HyperFrames itself behind our tool contract. | HyperFrames `registry/` | Apache (check GSAP and each asset) | large; running it as an extra tool: medium |
| 8 | **More free footage, better spread**: Pexels and Pixabay with free keys, Internet Archive with licence filter; one candidate per topic per round; no source twice while others remain. | varg `video-asset-sources/`; MoneyPrinterTurbo `material.py`, `video.py` | MIT (each source has its own terms) | small |
| 9 | **Talking head by key**: a lip-sync/avatar tool behind our contract, Kling first, then HeyGen or Hedra. Opens presenter, ad and podcast formats. | OpenShorts `saasshorts.py`; section 3 | MIT | medium |
| 10 | **Looks as files**: one text per look (palette, type, camera, timing, sound) plus a demo, so a channel keeps one style. | explainer-video `styles/*/STYLE.md`; AutoClip `template.yaml` | MIT | medium |
| 11 | **Split screen and punch-in**: two pictures stacked, captions on the seam; push to 1.12, rarely. | OpenShorts `punch_in.py`, layouts | MIT | small |
| 12 | **Slideshow warning before money is spent**: count repeated layouts, shot sizes, shots without purpose, share of text. | idea from OpenMontage `lib/slideshow_risk.py`: write our own | AGPL, do not copy | small |
| 13 | **Better music bed**: duck the voice band most, lighter below and above; down in 4 frames, up in 24. Ours ducks 12 dB over 0.25 s. | varg `video-sound/references/mix.md` | MIT | small |
| 14 | **Stories**: group shots by camera, first and last frame, pick references by camera, choose best of several. Compare with ours first; I did not read our story code in full. | ViMax `agents/` | MIT | medium |
| 15 | **Long video to clips** | AutoClip `editorial_v2/`, ffmpeg-skill `pace.rs`, `camera.rs` | MIT | large |

**Replace of ours**: the 4-6 s shot rule (3), the two-line caption as the default for shorts (4), the bare music-under-voice sound (5), the equal side margins (6). **Keep**: checked facts (none of the projects I read checks claims against sources as we do; not certain for those I did not read), the tool contract with prices, frame-exact browser drawing.

## 6. What I could not verify
- How good the results look or sound; I watched and ran nothing.
- Render speeds; no comparable figures found.
- Whether any technique raises views. AutoClip's study says mostly not; OpenMontage's retention figures have no source I could open.
- Current prices of HeyGen, Hedra, D-ID and Kling at the source (behind sign-in, or missing from the page as I got it).
- Runway's call for finished avatar videos.
- Licence files of projects marked "own terms", except Hypit and Remotion, which I read in part. Files marked "listed", "seen in the tree" or "not read" above.
- Best open project for memes and for carousels turned into video: none found, which does not prove there is none.

## Sources beyond the repositories
- https://docs.dev.runwayml.com/guides/pricing/
- https://sync.so/docs/models/lipsync
- https://developers.heygen.com/docs/image-to-video.md , https://developers.heygen.com/docs/reference/create-lipsync.md
- https://www.hedra.com/docs/pages/developer/v3/model-jobs.md
- https://docs.d-id.com/llms.txt
- https://fal.ai/models/veed/lipsync
- Search summaries only, pages not opened: https://adsgen.ai/blog/heygen-api-pricing (HeyGen), https://lokeshkapoor.com/blog/hedra-pricing (Hedra), https://aipresso.com/blog/d-id-pricing (D-ID), https://themusic.tech/company/kling and https://kling.ai/document-api/pricing/base/video (Kling)
