# Voices, hearing and sound: findings

All pages were read on 2026-12-26 unless another date is given. "Page date" is the date the page itself shows; "undated" means it shows none.
Most pages were read through a tool that summarises them, so copy exact field spellings from the linked page when writing an adapter.
"Certain" = read on the vendor's own page (or, for a leaderboard, on its own live page). "Not certain" = second-hand, an indexed copy, conflicting, or inferred.
No service was called and nothing was listened to. No key was used.

---------------------------------------------------------------------------------------------------
## 0. The short table

| Service | Hindi | Hinglish | Word times | Price | Known before ordering |
|---|---|---|---|---|---|
| ElevenLabs `eleven_v4` | yes | not documented | characters, reported to work | $0.08 / 1,000 chars | yes |
| Gemini `gemini-3.8-flash-tts` | yes | not documented | none documented | $9 / 1M audio tokens, $18 from 2027-01-01 | only estimate |
| Cartesia `sonic-3.6` | yes | yes, documented | words, Hindi not stated | 1 credit / char, $5 = 100K | yes |
| Sarvam `bulbul:v4-flash` | yes | yes, `_enhi_` voices | none documented | INR 2 / 1,000 chars | yes |
| Inworld `inworld-tts-2` | second-hand | not found | words + characters, "every language" | $20 / 1M chars | yes |
| Smallest `lightning_v3.1_pro` | yes | yes (search result of vendor docs) | words, WebSocket, 6 voices | ~$0.195 / 10K chars | yes |
| Azure `MAI-Voice-2.1` | yes, 6 voices | not stated | not found | $22 / 1M chars (search result) | yes |
| Fish `s3-pro` | yes (search result) | not found | advertised | $15 / 1M UTF-8 bytes | yes |

---------------------------------------------------------------------------------------------------
## 1. Independent listening tests

### Voice Arena, Hindi (the most useful source: native Hindi listeners)
- https://voicearena.com/tts-leaderboard/hindi ; method https://voicearena.com/tts-methodology (undated, (c) 2026)
- Method (certain): blind pairs, "which sounds more natural, as though spoken by a real person"; paid panel of native speakers, 100-200 per language at launch; 100 natively written sentences per language. Whether sentences are code-mixed: page does not say.
- Scores (NOT certain that they are today's: the live page gave me an empty table; these are from a search engine's copy, newest entries Oct 2026):
  1 Eleven v4 1114 +-17 | 2 Cartesia Sonic-3.6 1094 +-13 | 3 Gemini 3.8 Flash TTS 1094 +-15 | 4 Gemini 3.1 Flash TTS 1078 +-8 | 5 Gemini 3.8 Flash-Lite TTS 1065 +-15 | 6 Voxtral-mini-tts-3-0 1048 +-20 | 8 Eleven v3 1044 +-8 | 10 Smallest Lightning 3.1 Pro (May build) 1024 | 11 Murf Falcon 2 1021 | 15 Sarvam Bulbul V3 957 +-9
- The first three overlap: their order is not settled.
- Later, real-time models only, from a vendor blog (Gradium, about 2026-12-08, https://gradium.ai/blog/ten-new-languages-dec-2026, search result): Smallest Lightning 3.1 Pro October build 1112, Sonic-3.6 1094, Murf Falcon 2.1 1075.
- Sarvam Bulbul V4 Flash: no independent score found anywhere.

### Voice Arena, Indian English, customer support, real-time view (live table, certain)
- https://voicearena.com/tts-leaderboard/indian-english/customer-support
- Inworld Realtime TTS-2 1088 +-30 | Gemini 3.8 Flash-Lite 1062 | Gemini 3.8 Flash 1045 | Eleven v4 Turbo 1044 | Gnani Timbre v3.0 1020 | Sonic-3.6 987 | Gradium 926 | Fish Drama 3 828. First four overlap. One domain only; `eleven_v4` itself is not in this view.

### Artificial Analysis Speech Arena (live table, certain)
- https://artificialanalysis.ai/text-to-speech/leaderboard (undated, holds Dec 2026 entries). The Hindi bench below notes the public arenas test English only.
- 1 Qwen-Audio-3.1-TTS-Plus 1360 | 2 Voxtral 3.1 TTS 1348 | 3 Fish S3 Pro 1344 | 4 Eleven v4 Turbo 1344 | 5 Eleven v4 1342 | 6 MOSS-TTS-2.0-Pro-Preview 1309 | 7 StepAudio 3 1309 | 8 Lightning V3.1 Pro (Oct) 1301 | 9 Simba 3.5 1300 | 10 Sonic 3.6 1297 | 11 Gemini 3.8 Flash TTS 1288 | 13 Inworld Realtime TTS-2 1277 | 14 Gemini 3.8 Flash-Lite 1270 | 25 Eleven v3 1199
- Places 1-5 are close; small gaps mean little.

### Hindi Voice Bench (GitHub, results 2026-09-26)
- https://github.com/Sanyam35/hindi-voice-bench (README.md, catalog.json, research/closed-providers.md)
- 22 models, 170 clips, 8 lines including Hinglish, whisper, crying, anger, numbers. Scored by an AI listener (Gemini 3.1 Pro), which may favour Google; human votes are not reported. Predates Eleven v4 and Bulbul v4.
- Drama: Gemini 3.8 Flash-Lite best, natural 4.75/5. Sarvam v3: numbers 100%, calm narration 5/5, no acting, weak on romanised Hindi. ElevenLabs v3 heard as flat, though measurements showed range.

### Josh Talks (older generation, search results)
- https://evals.ai.joshtalks.com/blog/category-wise-tts-evaluation : 107 raters, mostly Hindi, ElevenLabs v3 over Bulbul v3 about 62:38.

---------------------------------------------------------------------------------------------------
## 2. Speech services

### ElevenLabs, `eleven_v4` / `eleven_v4_turbo`
- Pages: https://elevenlabs.io/docs/overview/models ; .../capabilities/text-to-speech/eleven-v4 ; .../text-to-speech/best-practices ; .../api-reference/text-to-speech/convert-with-timestamps ; https://elevenlabs.io/pricing/api (all undated). Released 2026-09-28 (search result).
- Request: `POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps`, header `xi-api-key`; body `text`, `model_id`, `language_code`, `voice_settings`, `seed`, `previous_text`, `next_text`, `apply_text_normalization`; query `output_format`. (certain)
- Answer: `audio_base64`, `alignment` and `normalized_alignment` with `characters`, `character_start_times_seconds`, `character_end_times_seconds`. (certain)
- Times with v4: official page does not name models. Developers report it works: https://github.com/robbe1999/chaptercast/pull/19 (Oct 2026), https://github.com/peted70/livekit-avatar/issues/1 (Oct 2026). NOT certain for Devanagari: nobody reported it.
  - Tags like `[laughs]` stay in `alignment` and take their own time: strip them before making words.
  - Last character can end about 80 ms after the audio: clamp to the length.
- Languages 90+; Hindi on the official v4 list (search result). Hinglish: page does not say.
- Control: free-text tags in square brackets, e.g. `[whispering]`, `[laughs]`, `[sighs]`. "Not perfect yet". No SSML, no `<break>`, no `style`, no `speed`. Pauses by ellipsis and punctuation, emphasis by capitals. `stability` lower = livelier. (certain)
- Limit 100,000 characters a request (certain).
- `previous_text`/`next_text`: accepted and not billed on v4, effect on v4 unverified (chaptercast PR).
- Price $0.08 / 1,000 characters v4 and v3; $0.04 v4 Turbo and Flash (certain). Artificial Analysis shows the same for v4.
- Dialogue: `POST /v1/text-to-dialogue/with-timestamps`, `inputs: [{text, voice_id}]`, `model_id` default `eleven_v3`, v4 recommended; all texts together at most 2,000 characters; up to 10 voices on the reference page (the guide says no limit: pages disagree). Answer adds `voice_segments` with `dialogue_input_index`, `start_time_seconds`, `end_time_seconds`, so one recording can be cut back into lines. (certain)
- Also there: `audio_effects.background_noise_id`, `environment_id` (reverb), `distance`; ids from `GET /v1/audio-effects/catalog`; no extra cost. (certain)
- Invented voices: `POST /v1/text-to-voice/design`, `voice_description`, `model_id: eleven_ttv_v4`, `guidance_scale` 2.5-7.5; then `POST /v1/text-to-voice` with `generated_voice_id`. (certain) Price: page does not say.
- Commercial use: needs a paid plan (certain); Starter from $6 a month (search results). Library voices cannot be used through the API on the free tier (certain).
- Cloning: instant and professional; owner of the voice must agree. Rules were not read in full.

### Google Gemini, `gemini-3.8-flash-tts`, `gemini-3.8-flash-lite-tts`
- https://aistudio.google.com/docs/speech-generation (undated), https://aistudio.google.com/docs/pricing, terms https://aistudio.google.com/docs/terms (effective 2026-03-23)
- Request: `POST https://generativelanguage.googleapis.com/v1beta/interactions`; `model`; `input:[{type:"user_input",content:[{type:"text",text,annotations:[{type:"speech_metadata",speaker,style}]}]}]`; `response_format:{type:"audio",mime_type,sample_rate}`; `generation_config.speech_config:[{voice}]`. (certain)
- Hindi: yes (certain). Hinglish: page does not say. Language is detected from the text.
- Control: `style` in plain words per turn; inline `<laugh>`, `<sigh>`, `<breath>`, `<short pause>`, `<long pause>`, about 40. Tags in English even for Hindi text. (certain)
- Two speakers in one call, ready-made voices only. 30 voices + hundreds from `GET /v1beta/voices`; design, replication and remixing exist. (certain)
- Word times: none documented. Needs forced alignment or a hearing service.
- Price per 1M tokens: Flash audio $9, text $0.50, DOUBLE from 2027-01-01 ($18, $1). Flash-Lite $6, then $12. Batch half. (certain)
  - By Google's 25 tokens a second: Flash $0.0135 a minute now, $0.027 from January. The Hindi bench measured 37-41 tokens a second, about $0.022 now. So the price before ordering is an estimate, not a fact.
- Free tier exists on this API; there Google may use the content to improve products, people may read it. Google Cloud says no free quota and calls these models Preview (https://cloud.google.com/text-to-speech/pricing). (certain)
- Commercial: "Google won't claim ownership"; meant for business use. The terms page does not give rules on voice replication or a disclosure duty.

### Google Chirp 3 HD
- $30 / 1M characters after 1M free a month; instant custom voice $60 / 1M (certain, cloud pricing page). Did not appear in the leaderboard rows I read. Hindi and word times: not checked.

### Cartesia, `sonic-3.6`
- https://docs.cartesia.ai/api-reference/tts/bytes , /tts/sse , .../tts-models/latest , https://cartesia.ai/pricing (undated); comparison page dated 2026-12-08
- `POST https://api.cartesia.ai/tts/bytes`, header `Cartesia-Version: 2026-08-14`; `model_id`, `transcript`, `voice`, `locale` (`hi-IN`), `output_format`, `normalization`, `generation_config:{speed 0.6-1.5, volume, emotion}`. (certain)
- Hindi and Hinglish: documented. Allowed: pure Devanagari, Devanagari + English in Latin, or romanised Hindi + English. Not allowed: Devanagari mixed with romanised Hindi. (certain)
- Emotion control is beta; the Hindi bench says English only (not certain).
- Word times: `/tts/sse` with `add_timestamps: true` gives `words`, `start`, `end`. Whether for Hindi: page does not say.
- Price 1 credit a character; Pro $5 a month = 100K credits; commercial use needs a paid plan. (certain)
- Dialogue in one call: not found.

### Sarvam, `bulbul:v4-flash`, `bulbul:v3`
- https://docs.sarvam.ai/api-reference-docs/text-to-speech/convert , .../text-to-speech/best-practices.md , .../voices.md , https://www.sarvam.ai/api-pricing (undated; voices page mentions Dec 2026 voices)
- `POST https://api.sarvam.ai/text-to-speech`, header `api-subscription-key`; `text` (1-2,500), `language_code`, `model`, `speaker`, `pace` 0.5-2, `temperature`, `speech_sample_rate`, `output_audio_codec`, `enable_preprocessing`, `dict_id`. Set `model`: default is still v3. Answer `audios` in base64. (certain)
- Hinglish: 200+ voices, `_enhi_` ones are made for it, e.g. `shubh_enhi_ads`. Hindi in Devanagari, English in Latin; romanised Hindi lowers quality. (certain)
- No SSML, no emotion field (style comes with the voice), no word times documented, no dialogue. (certain that the pages do not document them)
- Price INR 2 / 1,000 characters v4 Flash, INR 3 v3; INR 100 free. (certain) Cloning beta, INR 2.
- Commercial use: the Hindi bench says yes, even on free credit; not seen on Sarvam's own page (not certain).
- Quality of v4 against others: no independent test (certain that I found none).

### Inworld, `inworld-tts-2`, `inworld-tts-2-flash`
- https://docs.inworld.ai/tts/capabilities/timestamps , https://inworld.ai/pricing
- `timestampType: WORD | CHARACTER`, "in every language the model supports"; answer `timestampInfo.wordAlignment`. (certain) Hindi: top tier according to the Hindi bench (not certain).
- $20 / 1M characters on demand, Flash $15; commercial licence listed on the on-demand plan. (certain)
- Best place in the Indian English table above. Best candidate if ElevenLabs disappoints and word times matter.

### Smallest.ai, `lightning_v3.1_pro`
- https://docs.smallest.ai/models/text-to-speech/word-timestamps , https://smallest.ai/pricing
- Word times for `en` and `hi`, only on `wss://api.smallest.ai/waves/v1/tts/live` with `word_timestamps: true`, only voices meher, devansh, kartik, maithili, liam, avery. HTTP ignores the flag. (certain)
- About $0.195 / 10,000 characters; `language: hi` covers mixed Hindi and English (search results). Commercial terms: not found.

### Microsoft Azure, `MAI-Voice-2.1`, `-Flash`
- https://learn.microsoft.com/en-us/azure/ai-services/speech-service/mai-voices (updated 2026-10-01)
- SSML to `https://{region}.tts.speech.microsoft.com/cognitiveservices/v1`. Hindi: hi-IN-Arjun, Dhruv, Kavya, Priya, Grant, Harper; four of them with many styles (excited, sad, whispering...), by `<mstts:express-as style="...">`. Indian English: Dhruv, Priya, `neutral` only. (certain)
- Public preview, no SLA. $22 / 1M, Flash $15 (search result of Microsoft blog). Word times: not found for these voices. Cloning is gated.

### Fish Audio, `s3-pro`
- https://docs.fish.audio/developer-guide/models-pricing/models/s3-pro (search results)
- $15 / 1M UTF-8 BYTES: Devanagari is 3 bytes a letter, so about $0.045 / 1,000 Hindi characters. Several speakers with `<|speaker:0|>`. With-timestamps routes listed. `s3-pro-free`: commercial terms unclear. No Hindi listening test found.

### MiniMax, `speech-2.8-hd` / `-turbo`
- https://platform.minimax.io/docs/guides/pricing-paygo (search result, page about 170 days old)
- $100 / $60 per 1M characters; voice design $3, cloning $1.50 a voice. Hindi listed. Sentence-level times in the async API; word level not found. Licence not found. Not worth its price here.

### Mistral, `voxtral-mini-tts-3-1`
- Launched 2026-12-21 as preview, $13 / 1M characters, inline emotion and pause control (search results). Hindi: not confirmed. Word times: not found. Second in the English arena: look again when out of preview.

### Not usable
- OpenAI: `tts-1`, `tts-1-hd`, `gpt-4o-mini-tts` shut down 2027-01-06; the named replacement `gpt-realtime-2.1-mini` does not run on `/v1/audio/speech` and may not say the text word for word. (certain, https://developers.openai.com/api/docs/deprecations). Do not build on it.
- Hume Octave: service ended 2026-11-13 (search results). PlayAI / PlayHT: ended after Meta bought it (search results, dates disagree).
- Qwen-Audio-3.0-TTS: Hindi not among its languages (Hindi bench); 3.1 not checked.
- Resemble: its pricing page now shows only deepfake detection; speech API price and Hindi not found.
- Murf Falcon 2.1: $0.01 / 1,000 characters (search result); Hindi on the API and word times not confirmed on Murf's pages.
- xAI `grok-tts`: $15 / 1M, Hindi listed, sound tags (Hindi bench only).

---------------------------------------------------------------------------------------------------
## 3. Hearing (speech to text)

### Independent accuracy
- Voice of India, Hindi, 21,020 samples (https://voiceofindia.ai/stt, live table, certain; lower is better): MAI-Transcribe-2.5 2.51% | Saaras v3 2.82% | MAI-Transcribe-2 2.82% | Murf Finch-1 3.56% | Amazon Transcribe 3.58% | Gemini 3.5 Transcribe 3.80% | Scribe v2 4.60% | Scribe v3 4.95% | GPT Transcribe 5.41% | Deepgram Nova 3 streaming 9.47%. Not there: Saaras v4, Gemini Transcribe 1. Page has no Hinglish figures.
- Hinglish conversation, Specific Labs, June 2026 (https://realswe.withspecific.com/benchmarks/speech-to-text, certain): Scribe v2 8.1% | Nova-3 19.3% | Gemini 3.5 Flash 35.0% | MAI-Transcribe 1.5 52.3% | Saarika v2.5 63.6% | whisper-1 94.5%. Older models; differences of script may inflate the bad scores (my inference).
- CoSHE-500 Hinglish, from a competitor's model card (https://huggingface.co/Trelis/tara, search result): Saaras v3 11.25%, Scribe v2 12.40%.
- No independent Hinglish figure for any of the newest models (Scribe v3, Saaras v4, MAI 2.5, Gemini Transcribe 1).
- All of this is phone and street speech. Ours is clean, so errors should be fewer; not measured.

### ElevenLabs Scribe, `scribe_v3`
- `POST https://api.elevenlabs.io/v1/speech-to-text`, multipart: `model_id`, `file`, `language_code`, `secondary_language_codes`, `timestamps_granularity: word|character`, `no_verbatim`, `tag_audio_events`, `diarize`, `keyterms` (+20%), `temperature`, `seed`. Answer `words[]` with `text`, `type`, `start`, `end`, `logprob`. (certain)
- $0.20 an hour (certain). Same key as our voice.

### ElevenLabs forced alignment (word times for a known script)
- `POST https://api.elevenlabs.io/v1/forced-alignment`, multipart `file`, `text`. Answer `words[{text,start,end,loss}]`, `characters[...]`, overall `loss`. Hindi listed. Price as speech to text. (certain) Mixed Hinglish: page does not say.
- `loss` per word is also a cheap hint that a word was not said as written; it is not a transcript, so not proof.
- No other hosted forced-alignment API was looked for in depth.

### Sarvam, `saaras:v4`
- `POST https://api.sarvam.ai/speech-to-text`, multipart: `file`, `model`, `mode: transcribe|verbatim|translit|codemix|translate`, `language_code` or `unknown`, `timestamp_granularity: word`, `keyterms` (50). At most 30 seconds a call, longer by the batch API. (certain)
- `codemix` = English in Latin, Hindi in Devanagari: exactly the form of our script. `verbatim` keeps numbers and fillers as spoken.
- INR 0.49 a minute (certain). Accuracy of v4: only Sarvam's own claims.

### Microsoft, `MAI-Transcribe-2.5`
- https://learn.microsoft.com/en-us/azure/ai-services/speech-service/mai-transcribe (updated 2026-12-16)
- `POST https://{resource}.cognitiveservices.azure.com/speechtotext/transcriptions:transcribe?api-version=2025-10-15`; `definition={"enhancedMode":{"enabled":true,"model":"MAI-Transcribe-2.5","modelOptions":{"timestamps":"word","transcribeStyle":"verbatim"}}}`. Hindi yes; Hinglish named as handled. Region Central India. (certain)
- $0.10 an hour (search result of Microsoft's post); one site says that is a promotion until the end of the year (not certain). Needs an Azure account, the heaviest set-up.

### Google, `gemini-transcribe-1`
- https://aistudio.google.com/docs/transcribe . `POST .../v1beta/interactions`, input `{type:"audio",uri,mime_type}`, `transcription_config:{language_codes, custom_vocabulary, mode:{type:"verbatim",timestamp_granularities:["word"]}}`. Answer: `word_info` annotations with `start_offset`, `end_offset`, `language_code` per word. For Hinglish leave `language_codes` empty. `start_index` counts UTF-8 bytes. (certain)
- About $0.0032 a minute, free tier (certain). No Hindi score for this exact model.

### Others
- OpenAI: `whisper-1` ends 2027-02-26 (certain); `gpt-transcribe` $0.0045 a minute has no word times (search result). Not suitable.
- Deepgram `nova-3`: Hindi yes (certain); weak in the Hindi table.
- AssemblyAI `assemblyai-stt-3-7`: Hindi yes; Hinglish not covered on the page (certain). Price $0.21 an hour (search result).
- Murf `finch_indic_1.0`: Hindi, Indian English, word times, $0.12 an hour (search results); the best streaming score.

---------------------------------------------------------------------------------------------------
## 4. What makes a voice-over sound real

### Writing for the ear
The web sources are mostly vendor blogs without tests; treat as starting points.
- Contractions, short sentences, but of different lengths: equal lengths sound flat (speechma.com, openvidi.com, corereflex.com; search results).
- Pauses: 400-500 ms between sentences, 0.75-1 s after a key point (echovox.in, honify.se; search results).
- Pace: 140-160 words a minute comfortable, above 170 fast, below 110 slow (`tools/pacing.py`, agent-video-toolkit). Made for English; no figure found for Hindi.
- Sarvam's own advice: Hindi in Devanagari, English words in Latin, danda or full stop at the end, few ellipses, never cut in mid sentence.
- Cartesia says "uhm" makes its pace more natural.
- Artificial breaths: sources disagree. Use the voice's own (`<breath>` in Gemini, `[sighs]` in v4), do not paste samples.
- Flatness can be measured: spread of pitch below 2 semitones = flat, 3-4 = normal narration, above 5 = theatrical (`tools/voice_prosody.py`; it uses Praat, plain code, not an AI model).

### Voice chain
Settings found:
- OpenMontage `audio_enhance.py` (AGPL, learn only): `podcast` = high-pass 80 Hz, compressor -18 dB 4:1 5/100 ms; `voice_clarity` = -3 dB at 200 Hz, +3 at 3 kHz, +2 at 5 kHz, compressor -20 dB 2.5:1.
- A skill file (https://github.com/Serennity007/awesome-video-skills): `highpass=f=80`, -3 dB at 300 Hz, +2 dB at 3 kHz, `acompressor=threshold=-20dB:ratio=4:attack=5:release=50:makeup=2`.

My chain, milder, from these. It RAN here on ffmpeg 8.1.1 with generated noise, so the syntax is right; it was NOT judged by ear on speech:

    highpass=f=80,equalizer=f=300:t=q:w=1:g=-2,equalizer=f=3500:t=q:w=1:g=1.5,deesser=i=0.35:m=0.5:f=0.5:s=o,acompressor=threshold=0.1:ratio=3:attack=8:release=120:makeup=1.6

- `deesser` intensity `i` is 0 by default, so it does nothing unless set. `threshold` is linear (0.1 = -20 dB).
- Service voices are often already compressed: start with the high-pass and de-esser and compare.

### Room tone
- Sources: about 30 dB under the voice (relinns.com), or -45 to -50 dB (honify.se); search results.
- Ran here, measures -49.3 dB mean before the final gain:

    anoisesrc=c=brown:r=48000:a=0.02:d=SECONDS:seed=7,highpass=f=60,lowpass=f=6000

- Digital silence between lines is what gives joined speech away; the bed must run without a break under the whole video. That is my reasoning, not a measured result.

### Ducking
- Measured on test tones (https://www.dankdev.com/Blog/ffmpeg-duck-music-under-voice, 2026-09-29): `sidechaincompress=threshold=0.05:ratio=8:attack=10:release=400` lowers music 17 dB; the defaults only 5.6 dB. Music is the first input, voice the second; `apad` the voice; `amix=normalize=0`.
- agent-video-toolkit `addmusic.py` (MIT): music `volume=0.15`, then `threshold=0.03:ratio=8:attack=20:release=400`, `alimiter=limit=0.95`.
- OUR OWN `src/salience/studio/edit/sound.py` already lowers music 12 dB with a 0.25 s ramp that is finished before the first word. That is better than a sidechain, which reacts late. Keep it.

### Loudness
- No official figure from TikTok, Instagram or YouTube was found. Common advice -14 LUFS, true peak -1 dBTP. YouTube turns loud uploads down and leaves quiet ones. TikTok: sources contradict each other. Some advise -9 to -11 LUFS for music. (https://voicefinder.io/en/blog/what-is-lufs, trackgleam.com, upsound.org; search results). Not certain.
- `loudnorm` quietly changes from linear to dynamic when the loudness range is above the target; seen here (`"normalization_type":"dynamic"`). Our measure-and-gain loop avoids this. Keep it.

### Sound effects at cuts and titles
- Placing (purffle-shorts `sfx.py`, MIT): put the LOUDEST point, not the start, on the event: whoosh starts 0.22 s before the cut, pop 4 ms, hit 6 ms. No two whooshes within 1.2 s. Pop for each message, one hit at 0.05 s on a hook. Peak about -6 dBFS before the volume setting. No tested level relative to speech was found; start low.
- Plain code, no licence question. These ran here:
  - whoosh (peak at 0.18 s): `anoisesrc=c=pink:r=48000:a=0.6:d=0.5:seed=3,highpass=f=300,lowpass=f=3500,afade=t=in:d=0.18:curve=exp,afade=t=out:st=0.18:d=0.32:curve=exp`
  - pop: `aevalsrc='0.4*sin(2*PI*(350*t+0.012*1000*(1-exp(-t/0.012))))*exp(-t/0.022)':s=48000:d=0.12`
  - riser (ends on the cut, 1.45 s): `anoisesrc=c=pink:r=48000:a=0.5:d=1.5:seed=4,highpass=f=400,lowpass=f=6000,afade=t=in:d=1.45:curve=exp,afade=t=out:st=1.45:d=0.05`
  - The purffle whoosh also sweeps a band-pass from about 350 to 2,700 Hz; the simple one above does not and will sound plainer.

---------------------------------------------------------------------------------------------------
## 5. Music, ambience and effects

### Made on order
- ElevenLabs effects: `POST /v1/sound-generation`; `text`, `duration_seconds` 0.5-30, `loop` (true for ambience), `prompt_influence` 0-1, `model_id: eleven_text_to_sound_v3` (default is v2, removed 2027-03-01). $0.12 a minute, "royalty-free". (certain) Paid plan needed for commercial use.
- ElevenLabs music: `music_v2_5`, $0.15 a minute (certain); `music_v1` ends 2027-01-31. Monetised YouTube and TikTok allowed from Starter; film, TV, radio, games excluded (third-party reading of terms of 2026-10-09; the official current terms were not found).
- Stability Stable Audio 3.0: 8 credits a generation, about $0.08, up to 6 minutes (credits from Stability's price page via search; value of a credit and licence second-hand).
- Google Lyria 4 $0.10 a song, Lyria 3.5 $0.08, 30 s clip preview $0.04 (certain). Rights as in the Gemini terms above.

### Free libraries
- Openverse: `GET https://api.openverse.org/v1/audio/?q=whoosh&license=cc0&source=freesound&page_size=3` answered without a key: 240 results, with `url` (mp3 preview), `license`, `duration` in ms, `foreign_landing_url`. (certain, I ran it) Do not use `category=sound_effect`: reported empty. Openverse does not guarantee licences: keep the landing page as proof. Its rate limits were not found.
- Freesound: `GET /apiv2/search/?query=...&filter=license:"Creative Commons 0"&fields=id,name,license,previews`; the original file needs OAuth2, previews do not. But its API terms say commercial use of the API is agreed case by case (https://freesound.org/help/tos_api/, certain). So use Openverse, or files fetched by hand.
- Kenney: CC0, no API found. Sonniss GDC: free for use inside works, raw files may not be passed on. Pixabay: own licence, not CC0; whether its API has sound could not be read (page refused). Mixkit: own licence. (search results)

---------------------------------------------------------------------------------------------------
## 6. Repositories

| Repository | Licence | Last push | Learn from |
|---|---|---|---|
| digitalsamba/agent-video-toolkit | MIT | 2026-12-25 | `tools/pick_takes.py`, `voice_prosody.py`, `pacing.py`, `voiceover.py`, `addmusic.py`, `sfx.py` |
| Chamanrajragu/purffle-shorts | MIT | 2026-12-08 | `purffle_shorts/tts.py`, `sfx.py` |
| yanghhu/ai-voiceover-studio | MIT (search result) | not checked | `src/voiceover_studio/studio.py`, `audio.py` |
| harry0703/MoneyPrinterTurbo | MIT | 2026-12-26 | `app/services/voice.py` |
| heygen-com/hyperframes | Apache-2.0 | 2026-12-26 | closed pull request 5702 (v4 with word times), `skills/media-use/audio/scripts/lib/tts.mjs` |
| OpenMontageInc/OpenMontage | AGPL-3.0: LEARN ONLY | 2026-12-24 | `tools/audio/audio_mixer.py`, `audio_enhance.py`, `tts_selector.py` |

- Chunks: one line = one request (purffle). At most 2,000 characters, cut at sentence ends (toolkit, for dialogue). At most 3,000 (voiceover-studio).
- Cache: SHA-256 of engine, voice, language, rate, model, text (purffle: 400 MB, oldest out). voiceover-studio keeps `.timing.json` beside each sound.
- Retry: purffle 3 attempts, never for a missing key. MoneyPrinterTurbo and toolkit: none. (For paid orders our rule of paying at most once is stricter; keep it.)
- Word times: engine's own first, then an aligner with the script as a hint, then pauses found by ffmpeg, then an estimate (purffle). Its aligner is a local model: we would use the ElevenLabs aligner.
- Joining: trim each line to its speech, 0.18 s between lines (purffle).
- Choosing takes: several takes per phrase; score = pitch spread in semitones minus 1 for each 10 words a minute outside 140-170; winner slowed by `atempo`, never below 0.9 (toolkit).
- Mixing: `amix=normalize=0` everywhere; fade before `adelay`, not after (OpenMontage).

---------------------------------------------------------------------------------------------------
## 7. Ranked recommendation

### Voice
1. Hindi AND English first: ElevenLabs `eleven_v4`. First in the Hindi listening test (tied within error), among the top five in English, gives times, price known before the order, dialogue, and we have the adapter. Our `src/salience/studio/tools/elevenlabs.py` still orders `eleven_multilingual_v2`, two generations old, at the same $0.08.
   Fields: `model_id:"eleven_v4"`, `language_code:"hi"`, `voice_settings:{"stability":0.4}` (my starting value; the default is 0.5), text with tags.
   To solve: v4 has no `speed`, the reason our code stays on v2. Fit the length by rewriting the line, then `atempo` within 0.92-1.08 (my limits, not sourced).
2. Second: Gemini `gemini-3.8-flash-tts`. Statistically level in Hindi, a third or less of the price, free tier for trials. No word times, so it needs forced alignment; price only estimated; doubles on 2027-01-01.
3. Third, for Hinglish: Cartesia `sonic-3.6` (documented Hinglish, level in the Hindi test) or Sarvam `bulbul:v4-flash` with `_enhi_` voices (cheapest, made for Hinglish, but no independent test and no times).
Before settling, have a Hindi speaker compare the same 10 Hinglish lines blind. No source tests Hinglish speech with these models.

### Hearing
1. `scribe_v3`: same key, word and character times, $0.20 an hour, works on Linux. Its forerunner was best by far on Hinglish. Plus `/v1/forced-alignment` for times of a known script.
2. `saaras:v4` with `mode:"codemix"` or `"verbatim"`, `timestamp_granularity:"word"`: better on plain Hindi in its previous version, and a checker independent of the voice maker. Clips to 30 s.
3. `MAI-Transcribe-2.5`: best Hindi score of a hosted API, cheapest, but Azure set-up.
Compare after normalising script, numbers and punctuation: a word can come back in the other script and still be right.

### Five cheapest changes, best first
1. Change the model: `"model_id":"eleven_v4"`, add `"language_code"`, turn our `manner` into one tag at the start (`[warm, amused]`), strip `[...]` from `alignment` before captions, clamp the last time to the sound's length. Same price.
2. Write for the ear and for the engine: contractions, sentences of uneven length, Hindi in Devanagari with English words in Latin, ellipsis for a held pause. No cost.
3. Two takes of the opening line only: different `seed`; keep the one with more pitch movement at 140-170 words a minute (English). Doubles the cost of one line.
4. Voice chain and continuous room tone (filters in section 4), placed before our mix. Our 12 dB ducking and loudness loop stay.
5. Whoosh, pop and riser made by ffmpeg, loudest point on the cut, at least 1.2 s apart. Later, richer ones: `/v1/sound-generation`, `model_id:"eleven_text_to_sound_v3"`, `loop:true` for ambience, $0.12 a minute.

### Not verified
- Whether v4 times are right for Devanagari; whether v4 uses `previous_text`; Hinglish quality of any model by ear.
- Today's Hindi table of Voice Arena (live page empty for me).
- Any independent figure for Saaras v4, Bulbul v4, Gemini Transcribe 1; any Hinglish figure for Scribe v3.
- Current official ElevenLabs music terms; Sarvam's own commercial terms; loudness rules of the three platforms.
- The adapter's note that ElevenLabs' ready-made voices end on 2026-12-31 was read in our code, not checked by me. If right, a voice from `/v1/text-to-voice/design` with `eleven_ttv_v4` is needed within days.
