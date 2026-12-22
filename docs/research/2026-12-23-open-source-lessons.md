# What to learn from open-source projects

Checked 2026-12-22 and 23. Nothing here is copied or added as a dependency; these are ideas to build our own way.

How far to trust this: releases, licences and issues were read on the projects' own pages, and the findings the ranked list depends on were opened a second time. Named production users could rarely be confirmed, and star counts are not treated as evidence. Prices marked (third party) are not from the maker's own page.

No project studied was shown to run unattended reliably from idea to published post. Several have open issues showing the opposite.

## Ranked: the best ideas, most useful first

| # | Idea | Where it goes | How it moves the base forward |
| --- | --- | --- | --- |
| 1 | **A tool must answer "can you, how exactly, and for how much?" for free, before anything starts.** The result is checked against that answer. | Creative tools, costs | A new voice or video maker is one plug-in. No surprise spend, and no surprise that it could not do what was asked. |
| 2 | **Write down the intent before a paid or public action, save the provider's job number, and never repeat an action whose outcome is unknown.** Ask the provider instead. | Creative tools, publishing | Work continues after a crash with no double charge and no double post. |
| 3 | **Keep every take with the exact recipe that made it.** A shot is out of date when its recipe changed, not when someone remembers. | Creative production | Redo one shot, keep the rest, never pay for the same thing twice. |
| 4 | **A quote counts only if it is found word for word in the stored source text, and five copies of one press release count as one source.** | Research | Every sentence can be traced. Nothing invented reaches a script. |
| 5 | **Check each finished shot: it plays, it really moves, and it shows what was asked.** | Creative production | Lets a goal run with nobody watching without shipping bad video. |
| 6 | **Hold the worst-case price before the call, settle after, and treat an unknown price as "no", never as zero.** | Costs | A cap that holds when many things run at once. |
| 7 | **A yes covers exactly what was shown, once, until it expires.** Any change needs a new yes. | Safety | No surprise posts, and no question asked twice. |
| 8 | **Tell "still working" from "stuck", sort failures by what to do next, and pause with everything kept.** | Orchestration | No silent stalls. Automatic goals recover by themselves; others ask one clear question. |
| 9 | **Compare posts only at the same age, and say "not enough results yet".** | Analytics | The system learns from real results instead of noise. |
| 10 | **Check a post against each platform's dated rules at draft, at approval and just before sending.** | Publishing | Problems show up while they can still be fixed. |

### The best way to plug in creative tools

One small contract, the same for every maker of shots, voices and music:

1. **Card**: what the tool can make, its limits (length, size, references, seed, camera), how it charges, how far it can be cancelled, how long results stay available, and the names of the secrets it needs.
2. **Check** (free): is it usable now?
3. **Plan** (free): "yes, with exactly these settings, for at most this much" or "no, because". What it would ignore is said here, not after paying.
4. **Start** with a key that is the same on every retry; it returns a job number that is saved at once.
5. **Look**: working, done, failed, cancelled or unknown, with what was charged.
6. **Cancel**: cancelled, only asked, or too late.

The base owns waiting, retrying, money, files and choosing. The plug-in only talks to its service. Every plug-in must pass the same test suite before a goal may use it unattended. Sources: Terraform (plan before apply), Vercel AI SDK (start and status), fal (what cancel really means), Airbyte (free questions, shared tests), Home Assistant (trust levels).

## Research and fact-checking

**Local Deep Research**: research agent with scheduled topics. [Link](https://github.com/LearningCircuit/local-deep-research), MIT.
- Take: every instruction a person leaves for a run ends as used or refused with a reason, so nothing is ignored in silence.
- Wrong: ["verbatim" quotes that are not in the article](https://github.com/LearningCircuit/local-deep-research/issues/11268); [a cited brief when every page had failed to load](https://github.com/LearningCircuit/local-deep-research/issues/11346).
- Call: adapt, and check quotes in code.

**GPT Researcher**: topic to report. [Link](https://github.com/assafelovic/gpt-researcher), Apache-2.0.
- Take: no sources means no writing; a page counts only if it returned real text.
- Wrong: [pages that failed to load listed as references](https://github.com/assafelovic/gpt-researcher/issues/2552).
- Call: adapt the two guards, skip the report writer.

**trafilatura**: gets the main text out of web pages. [Link](https://github.com/adbar/trafilatura), Apache-2.0.
- Take: a text fingerprint that shows when two articles are copies; polite reading (robots.txt, size limits, waiting when told to).
- Wrong: it extracts, it does not judge.
- Call: adapt both.

**Loki, SAFE, MiniCheck**: claim checkers. [Loki](https://github.com/Libr-AI/OpenFactVerification) MIT, [SAFE](https://github.com/google-deepmind/long-form-factuality) Apache-2.0, [MiniCheck](https://github.com/Liyan06/MiniCheck) Apache-2.0 code with separate model terms.
- Take: split text into claims that stand alone, then answer supports, contradicts or not enough, per source.
- Wrong: none counts independent sources, and copies vote as if separate. Loki and SAFE have been quiet since 2024.
- Call: adapt the steps, skip the scoring.

**changedetection.io**: watches pages. [Link](https://github.com/dgtlmoon/changedetection.io), Apache-2.0.
- Take: each source keeps its last error and a failure count, and raises an alarm after several.
- Wrong: page rules break in bulk after upgrades.
- Call: adapt.

**TrendRadar**: finds trends from ranked headlines. [Link](https://github.com/sansan0/TrendRadar), GPL-3.0.
- Take: a trend score you can explain: rank, repeat sightings and time near the top.
- Wrong: measures popularity, not truth.
- Call: adapt the idea only.

## Agent orchestration

**LangGraph**: agent flows with checkpoints. [Link](https://github.com/langchain-ai/langgraph), MIT.
- Take: two clocks per step: a hard limit, and an idle limit that any sign of progress resets.
- Wrong: [resuming can repeat an action that already happened](https://github.com/langchain-ai/langgraph/issues/9185).
- Call: adapt the clocks. Temporal, which we use, resumes better.

**Microsoft Agent Framework**: manager-led agents. [Link](https://github.com/microsoft/agent-framework), MIT.
- Take: a stall score that rises on no progress and falls on progress, with a limit on new plans, then a person is asked.
- Wrong: [stopping at a limit looks like a finished answer](https://github.com/microsoft/agent-framework/issues/10071).
- Call: adapt, with "stopped at a limit" as its own status.

**OpenHands SDK**: coding agent. [Link](https://github.com/OpenHands/software-agent-sdk), MIT.
- Take: rules that spot repeating work without asking a model.
- Wrong: [failed helpers reported as success](https://github.com/OpenHands/software-agent-sdk/issues/6488).
- Call: adapt.

**Pydantic AI**: agent framework. [Link](https://github.com/pydantic/pydantic-ai), MIT.
- Take: "started" with no result means "may have happened": check before going on.
- Wrong: [a step's time limit shorter than its work starts a second copy](https://github.com/pydantic/pydantic-ai/issues/19641).
- Call: adopt the rule.

**Trigger.dev**: background tasks. [Link](https://github.com/triggerdotdev/trigger.dev), Apache-2.0.
- Take: a question is a saved record with a fixed key. Asking again returns the same question, or its answer.
- Wrong: no deadline unless you set one; [finished work shown as running for hours](https://github.com/triggerdotdev/trigger.dev/issues/5060).
- Call: adopt, always with a deadline.

**DBOS and Restate**: durable steps. [DBOS](https://github.com/dbos-inc/dbos-transact-py) MIT, [Restate](https://github.com/restatedev/restate) BSL 1.1.
- Take: continue from step N without redoing the earlier ones; when retries run out, pause instead of giving up.
- Wrong: default limits are short for slow AI calls.
- Call: adapt both on top of Temporal.

## Creative production

**ArcReel**: script to shots to video. [Link](https://github.com/ArcReel/ArcReel), AGPL-3.0 with extra terms.
- Take: save the provider's job number and only ever fetch it after a restart; every result is a kept version; a late result never replaces your newer choice.
- Wrong: [unwritten shots were sent and billed](https://github.com/ArcReel/ArcReel/issues/4069); its cost estimate never blocks.
- Call: adapt. The best job model found; ours adds a hard cap.

**ViMax**: idea to multi-shot video. [Link](https://github.com/HKUDS/ViMax), MIT.
- Take: the same character from shot to shot by reusing fixed reference pictures; choose between cheap still candidates before paying for motion.
- Wrong: a redo overwrites the earlier take, and finished clips are not checked.
- Call: adapt.

**OpenMontage**: agent-run video pipelines. [Link](https://github.com/OpenMontageInc/OpenMontage), AGPL-3.0.
- Take: check the file before showing it, including "was this really video and not a slideshow?"
- Wrong: [approvals and budgets live in the prompt and get skipped](https://github.com/OpenMontageInc/OpenMontage/issues/1078).
- Call: adapt, enforced in code.

**MoneyPrinterTurbo**: topic to short video. [Link](https://github.com/harry0703/MoneyPrinterTurbo), MIT.
- Take: a paid request that may have arrived is never sent again by itself.
- Wrong: [a job sat for hours with no error and no way to stop it](https://github.com/harry0703/MoneyPrinterTurbo/issues/1342).
- Call: adapt the rule.

**ComfyUI**: node editor for image and video models. [Link](https://github.com/Comfy-Org/ComfyUI), GPL-3.0.
- Take: redo only the steps whose inputs changed; show the price before running.
- Wrong: [stuck jobs that cannot be cancelled](https://github.com/Comfy-Org/ComfyUI/issues/3670).
- Call: adapt the idea; it could later be one plug-in.

**OpenTimelineIO**: a format for cut lists. [Link](https://github.com/AcademySoftwareFoundation/OpenTimelineIO), Apache-2.0.
- Take: a clip holds several takes and one pointer to the chosen one; positions are worked out, never stored.
- Wrong: says nothing about sound, captions or rendering.
- Call: adapt the shape.

**Remotion**: video from code. [Link](https://github.com/remotion-dev/remotion), free only for individuals, non-profits and companies of up to 3 people.
- Take: render each piece separately, join without re-encoding, mix the sound once.
- Wrong: [a render sat idle for 70 minutes and lost its finished frames](https://github.com/remotion-dev/remotion/issues/11864).
- Call: adapt, with a watchdog on every step.

**Kokoro, WhisperX, VideoLingo**: speech, word timing, dubbing. [Kokoro](https://github.com/hexgrad/kokoro) Apache-2.0, [WhisperX](https://github.com/m-bain/whisperX) BSD-2, [VideoLingo](https://github.com/Huanshere/VideoLingo) Apache-2.0.
- Take: a voice is a fixed file, so it cannot drift; captions come from the known script and the voice's own word times; make speech fit by shortening words first and changing speed only a little.
- Wrong: VideoLingo can cut off the end of a line that does not fit.
- Call: adapt. Ours says "did not fit" and never cuts words.

**LiveKit Agents and Pipecat**: live voice, many providers. [LiveKit](https://github.com/livekit/agents) Apache-2.0, [Pipecat](https://github.com/pipecat-ai/pipecat) BSD-2.
- Take: a provider is healthy when sound comes out, not when a connection is open.
- Wrong: [a retry replays speech already heard](https://github.com/livekit/agents/issues/8984).
- Call: adapt.

### Hosted makers worth a plug-in

| Service | What you control | Price per minute of output | Good to know |
| --- | --- | --- | --- |
| [Higgsfield](https://docs.higgsfield.ai/docs/llms.txt) | One API to many video models; first and last frame, reference pictures, trained characters, camera controls | Not shown in its docs; it has a price estimate call | Repeat-safe start key; cancel only while queued; failed jobs not charged; files kept 7 days |
| [Runway](https://docs.dev.runwayml.com/guides/pricing/) | First and last frame or references; seed gives similar, not identical | $7.20 (gen4.5) | 1 job at a time and 50 a day at first; no refund once running |
| [Google Veo](https://cloud.google.com/vertex-ai/generative-ai/pricing) | First and last frame, up to 3 references, sound | $3 to $24 | Seed only guides |
| [Kling](https://kling.ai/document-api/pricing/base/video.md) | Motion control, sound | $5 to $14 | Files deleted after 30 days |
| [fal](https://fal.ai/docs/documentation/model-apis/pricing) | Per model | Per model | Pays only for successful output |
| [ElevenLabs](https://elevenlabs.io/pricing/api) | Voice, speed on some models, letter-level timing, effects, music | About $0.08 for speech, $0.15 for music | Repeats are close, not identical |

OpenAI's Sora API was shut down in September 2026 (third party). No hosted maker promises the same result twice, so the kept file is the truth, not the seed.

Dates to act on: ElevenLabs' [default voices stop on 31 December 2026](https://elevenlabs.io/docs/help-center/product/voices/my-voices/what-are-default-voices), and OpenAI's [speech models stop on 6 January 2027](https://developers.openai.com/api/docs/deprecations).

## Publishing and analytics

**TryPost**: scheduler. [Link](https://github.com/trypostit/trypost), AGPL-3.0.
- Take: save every handle a platform gives before the next call; test connections an hour before a post is due.
- Wrong: [a live post shown as failed](https://github.com/trypostit/trypost/issues/537).
- Call: adapt. The clearest failure handling found.

**BrightBean Studio**: scheduler for several clients. [Link](https://github.com/brightbeanxyz/brightbean-studio), AGPL-3.0.
- Take: "delivered" is not "published"; collect numbers often while a post is new and rarely later.
- Wrong: [the same content published twice](https://github.com/brightbeanxyz/brightbean-studio/issues/227).
- Call: adapt.

**Postiz**: the largest open scheduler. [Link](https://github.com/gitroomhq/postiz-app), AGPL-3.0.
- Take: mark a post "about to send" and confirm it before sending.
- Wrong: [one post published four times in 17 seconds](https://github.com/gitroomhq/postiz-app/issues/2375).
- Call: adapt the handshake.

**GrowthBook and PostHog**: experiments. [GrowthBook](https://github.com/growthbook/growthbook) open core, [PostHog docs](https://posthog.com/docs/experiments/sample-size-running-time).
- Take: no verdict before a minimum amount of data.
- Wrong for us: built for thousands of users, while one post is one result.
- Call: adapt the discipline, skip the software.

## Model routing and cost control

**LiteLLM**: gateway to many models. [Link](https://github.com/BerriAI/litellm), MIT with a paid part.
- Take: hold the worst case before the call and settle after it; rest a failing route for a while.
- Wrong: [a budget passed by parallel calls](https://github.com/BerriAI/litellm/issues/34732); [spend recorded as $0 when a price is missing](https://github.com/BerriAI/litellm/issues/47908).
- Call: adapt. Its bug list is our test list.

**OpenRouter**: hosted router. [Link](https://openrouter.ai/docs), closed.
- Take: a price ceiling and a list of allowed routes; a refusal says which limit was hit and what to do.
- Wrong: switching to another route is on by default.
- Call: adapt.

**TensorZero**: gateway, [archived in June 2026](https://github.com/tensorzero/tensorzero), Apache-2.0.
- Take: an unknown price is charged as expensive, not free.
- Call: adapt the rule, do not use the software.

**Bifrost**: gateway. [Link](https://github.com/maximhq/bifrost), Apache-2.0.
- Wrong: [30 parallel calls passed a budget meant for 10](https://github.com/maximhq/bifrost/issues/7870), closed without a fix.
- Call: skip.

**Langfuse**: tracing and cost reports. [Link](https://github.com/langfuse/langfuse), MIT core.
- Take: a cost is frozen when it is recorded, so history never changes.
- Wrong: it reports, it does not stop.
- Call: adapt the recording rule.

## Safety and control

**OpenClaw**: self-hosted agent. [Link](https://github.com/openclaw/openclaw), MIT.
- Take: a yes covers one exact action; standing permission ends when the job changes.
- Wrong: [stop left programs running](https://github.com/openclaw/openclaw/issues/3949).
- Call: adapt.

**Microsoft Agent Governance Toolkit**: approvals and policy. [Link](https://github.com/microsoft/agent-governance-toolkit), MIT.
- Take: people and AI are recorded as different kinds of approver, and an AI can never fill a person's place.
- Wrong: [after a crash it cannot say whether an approved action ran](https://github.com/microsoft/agent-governance-toolkit/issues/4617).
- Call: adapt, and record "unknown".

**CaMeL** (Google DeepMind): protection from instructions hidden in web text. [Link](https://github.com/google-research/camel-prompt-injection), Apache-2.0.
- Take: the part that plans never reads web text, and values from the web are marked and checked before any action.
- Wrong: research code; misleading summaries are out of its scope.
- Call: adapt the idea.

**OpenAI Agents SDK**: pause and approve. [Docs](https://openai.github.io/openai-agents-python/human_in_the_loop/), MIT.
- Take: a pause is saved data that can wait for days.
- Wrong: [an approved payment ran twice after a crash](https://github.com/openai/openai-agents-python/issues/5409).
- Call: adapt with idea 2 above.

## Looked at and left out

Chatterbox (retired), F5-TTS and MusicGen (non-commercial models), Coqui XTTS (quiet since 2024), Fish Speech (own licence), LangChain Open Deep Research (archived), social-auto-upload (browser automation that gets blocked), Mixpost, STORM, Envoy AI Gateway, OpenMeter, Cordum, HumanLayer's old SDK. CrewAI, Mastra, Inngest, Dify, n8n, Letta and Hatchet were not studied closely enough to judge.

Not confirmed: TikTok's limits (its pages did not load), Higgsfield's prices, and most services' rules for charging failed jobs.
