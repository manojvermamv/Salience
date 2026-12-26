# Sound, craft and posting that hold up in the real world

## What the owner said

1. The voice still sounds like text-to-speech.
2. Many built-in tools may work only on a Mac.
3. Look at what works today in open projects and on the networks, take the best, replace what is weaker, and build what is needed for real, animated and any other kind of video, audio and posts.

## What was found

Three research reports are kept beside this design: [voices and sound](../../research/2026-12-26-voices-and-sound.md), [open video projects](../../research/2026-12-26-video-projects.md) and [posting](../../research/2026-12-26-posting.md). Each marks what is certain. In short:

- **The owner is right about the voice.** The only free voice is macOS's own speech. Nothing free sounds human. Services by key do: ElevenLabs v4 came first in a blind Hindi test with native listeners, Google's speech model is level with the second and far cheaper, Sarvam has voices made for Hinglish.
- **The owner is right about the Mac.** The only ear is macOS's, and it knows English only. So Linux makes no video at all, and a Mac cannot check Hindi. Services by key hear Hindi and give the time of every word.
- **Our way of drawing is the right one.** The strongest living projects draw with a page in headless Chrome and FFmpeg, as we do. None that was read checks claims against sources as we do. Our gaps are sound (no room tone, no effects, an unpolished voice), script craft (hooks, structure, pace), captions (ours are long lines; shorts use two to five large words) and a safe area that ignores TikTok's buttons.
- **Posting has new rules.** Since 2 December 2026 Meta stops recommending realistic AI video, pictures or sound without its own label; our sentence in the text is not that label. An unaudited TikTok app posts only privately, so the owner's inbox is the realistic way. We send no covers. Picture carousels are the best-supported kind of post on LinkedIn and Instagram, and we cannot make them.
- **No technique is proven to raise views.** One study of 158 clips found that subject and first moment went with views, and cut rate and styled captions did not. So we build what makes a video sound and read well, promise nothing, and go on learning from our own numbers.

## Rules that stay

- No AI model is downloaded or run here. A service is reached with a key that the owner types in a terminal, or the work is plain code (FFmpeg, a browser).
- Nothing is paid without a price that was agreed to, and never above the day's limit. An order that may have been accepted is never sent again by itself.
- Every fact has a source. Nothing goes outside without the owner's yes.
- macOS and Linux. What is new is built for both from the start.
- GPL, AGPL and source-available code is learned from and never copied. MIT, Apache and BSD ideas are written anew in our own code, with the source named in the commit.

## Ways that were weighed

**A free voice for every system.** The only ones without a model are formant voices such as eSpeak, which sound worse than macOS. Not taken as an answer to "it sounds like a machine"; the Mac's voice stays as the free one.

**Local open voices (Kokoro, Chatterbox and their like).** Some sound good. They are models that run here, which the owner ruled out. Whoever wants one can plug it in as a program in `STUDIO_TOOLS`; nothing of it is built in.

**One speech service.** ElevenLabs alone would do, and we have its adapter. But it is the dearest, Google's is level in Hindi at a fraction, and only Sarvam vouches for Hinglish. Each is one small adapter behind the contract we have, so three are built and the owner chooses, as with the video artists.

**A new render engine (Remotion, HyperFrames, Motion Canvas).** Remotion's licence is not free for companies. HyperFrames is Apache and close to what we have, but brings Node, GSAP (whose licence forbids competing animation tools) and a second stage. We keep our stage and take the ideas: checks of our own pages, parts that appear on their word.

**Everything at once.** Too much to test well. Three waves, each usable by itself, the owner's two complaints first.

## Wave 1: sound that is real, on both systems

### 1a. Voices and ears by key

- **ElevenLabs voice** orders `eleven_v4` through `/with-timestamps`, with `language_code`, and turns the order's `manner` into one tag such as `[warm]`. Tags are taken out of the times before words are made, and the last time is held inside the sound. The model can be set (`ELEVENLABS_VOICE_MODEL`), so that an account without v4 keeps working.
- **Google voice** `gemini-voice` (`gemini-3.8-flash-tts`, the same key as Google's video). It gives no word times. Its price is an estimate by tokens, so the plan names the most that it can be, with the higher price from 1 January 2027.
- **Sarvam voice** `sarvam-voice` (`bulbul:v4-flash`), service `sarvam`. Hindi in Devanagari and English in Latin letters, as its maker asks. Priced in rupees; counted in dollars at a rate written in the file, rounded up.
- **Ears** `elevenlabs-ear` (`scribe_v3`), `gemini-ear` (`gemini-transcribe-1`), `sarvam-ear` (`saaras:v4`, mode `codemix`; a sound longer than its 30 seconds is cut at pauses and the times are put together again). Each answers with the text and, new in the contract, the time of every word (`EarAnswer.words`, `Limits.word_times` for an ear).
- **Word times for every voice.** Where a voice gives none and an ear here does, the studio takes the times from the ear's answer, which it asks for anyway to check the words. So captions light the right word whichever voice spoke. The same is done for a clip in which people speak: the words are timed from the clip's own sound.
- **Choosing.** `content artist use elevenlabs/voice`, `google/voice`, `sarvam/voice`, and `.../hearing` for an ear. `content artist status` says who films, speaks, plays and hears.
- **What it costs.** A voice is paid as every artist is: only for a video that says what it may cost (`--spend`), at a price in the plan. A 25-second video is one to three cents. An ear is a check and no part of the video, and costs a hundredth of a cent for a video. It is treated as the connected model is: used whenever the owner chose it, never asked about, counted against the artists' limit of the day.
- **Linux** makes videos once a voice and an ear are chosen. The guides say so.

### 1b. The mix (plain FFmpeg, the same on both systems)

A new setting `sound`: `plain` (as today) or `full`. New videos have `full`; a video stored before the setting loads as `plain`, keeps its recipes, and an earlier yes still counts, as was done for `captions` and `titles`.

- **Voice chain** on every spoken line: high-pass at 80 Hz, a little less at 300 Hz, a little more at 3.5 kHz, a de-esser, a mild compressor. Length and loudness target do not change.
- **Room tone** under the whole video, about 50 dB down, so that the gaps between lines are not digital silence.
- **Effects with a cause**, made by code and never fetched: a soft whoosh whose loudest point is on a slide, wipe or zoom; a pop when the headline comes in. No two whooshes within 1.2 seconds, none under a spoken word louder than the word. Few of them.
- Our ducking and our loudness loop stay: they lower the music before the first word, which a side-chain cannot.

## Wave 2: craft

- **Scripts for the ear and the first second.** The writer is given rules that the best projects share: a hook in the first sentence that the claims pay off, short sentences of different lengths, contractions, one thought in a line, "but" or "so" between beats, an end after the payoff, Hinglish in the two scripts. A checker in plain Python flags pace, a late hook, stock phrases and a number without a claim, and the writer is asked once more with what it found. Facts stay as strict as they are.
- **Short captions** as a third kind beside `lines` and `words`: `pop`, two to five large words, the spoken one lit and a little larger. The default for upright videos.
- **Safe area** with the column of buttons on the right in TikTok, Reels and Shorts.
- **The first frame** is looked at by the eye as its own question: something to see at once, and no empty or dark opening.
- **A warning before money is spent** when a plan would look like a slideshow: the same layout again and again, shots without anything new.

## Wave 3: posting

- **Small and urgent:** Meta's real AI label on Facebook and Instagram; TikTok's two brand fields, the error `invalid_param`, a cover moment on TikTok and Instagram; at most five tags on Instagram and three to five on TikTok; right words about access (YouTube, Pinterest trial) in the guides.
- **TikTok inbox** as a second way of the same place: the video goes to the owner's drafts, and the caption is shown to copy.
- **Carousels**: a new kind of post from the same checked facts. One claim on a slide, the sources on the last, drawn on our stage at 1080 by 1350. First to places that take a file: own page, LinkedIn as a document, Facebook, Bluesky, Mastodon, Telegram, Pinterest.
- **Threads** as a place, words first.
- Later, each when the owner wants it: a public address for files (opens Instagram pictures), polls, X with its price shown, content credentials, talking-head services, more free footage with Pexels and Pixabay keys, ready graphic parts, long video to clips.

## Order and who builds

Wave 1 first, since it answers what the owner said. 1a, 1b and the small posting fixes touch different files, so three helpers build them side by side, each in its own worktree, test-first, against stand-ins built from each service's own pages. Then they are joined, the whole suite is run, the service is installed anew, and wave 2 and the rest of wave 3 follow the same way.

## Not proven by this

How any voice sounds: nobody here has heard one, since no key was used. The owner's ear decides, and trying one costs cents. Real accounts on any network. A real Linux computer.
