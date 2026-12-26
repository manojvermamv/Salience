# Changelog

## Unreleased

- Base contract: goals with operating modes, approval gates, an orchestrator that chains the stages, owner and reviewer roles, notifications, and `/v1/base` routes. See [base contract](docs/dev/base-contract.md).
- Videos from checked facts with tools that can be swapped, texts and threads from the same facts, posting to a page on this computer and to networks, reading and answering comments, a library, a page and tools for agents. See [the whole round](docs/dev/full-loop.md).
- Channels: a goal that finds its own topics, tries forms and times of day, learns from the results and reports once a week. See [a channel that runs itself](docs/dev/full-loop.md#a-channel-that-runs-itself).
- `scripts/service.sh`: the local stack starts with the computer, restarts what died and backs up each day, from a copy of the code. On macOS and Linux. See [always on](docs/dev/always-on.md).
- `content model`: any provider's model can check facts, write and look at pictures, with a limit for each day; or an agent answers in its place. See [connect a model](docs/dev/models.md).
- `drawn-titles` and `drawn-graphic`: captions and plain graphics from the browser, for Linux. What else Linux needs is in [the base contract](docs/dev/base-contract.md#on-linux).
- Captions light the word that is spoken, and headlines come and leave with a movement. What moves them is a tool that can be swapped (`motion`); the built-in one is `moving-titles`. See [lettering that moves](docs/dev/studio-tools.md#lettering-that-moves).
- A shot can follow the one before with a `slide`, a `wipe` or a `zoom`, beside `cut`, `crossfade` and `dip`.
- A scene `chart`: a line over several dates, or five to eight bars, that grow to numbers quoted from the checked words. See [scenes](docs/dev/studio-tools.md#scenes-in-space).
- `content artist`: a video AI or voice service is connected with one key, chosen, limited for each day and tested. Runway, Kling, Google (Gemini Omni), Seedance, Higgsfield and ElevenLabs. Nothing is paid unless a video says what it may cost (`--spend`). See [connect an artist](docs/dev/artists.md).
- `content base story`: a video from your own script, with invented people who speak in the picture. An AI model can write the script (`--write`), and an agent can order it (`start_story`).
- Voices and ears by key: ElevenLabs (its newest model), Google and Sarvam speak, and each can hear, with the time of every word. Hindi is checked word by word. See [a voice that sounds like a person](docs/dev/artists.md#a-voice-that-sounds-like-a-person).
- A video's `sound` is `full` or `plain`: a clearer voice, a quiet room under everything, soft effects where something moves.
- Scripts are written for the ear, and a checker in plain code says what is hard to listen to.
- Posting: Meta's own AI label on Facebook and Instagram, cover moments, five hashtags, TikTok's inbox as a second way, right words about Pinterest's trial access.
- Captions of the kind `pop` for upright videos, one safe area for everything that is read, a check of the first picture, and a note in the plan when a video would look like a slideshow.
- `content base slides`: picture slides from checked facts, for the own page, Bluesky, Mastodon, Telegram, LinkedIn and Facebook. See [slides from checked facts](docs/dev/full-loop.md#slides-from-checked-facts).
- Threads as a place for words and threads of posts.
- From the first real video with the new writer: a written line stays when its source is named by a web address, the source comes behind an opening question and not before it, “five and a half” and “5.5” are heard as one number, and a date in a picture's title no longer makes it a picture of what is spoken of. The eye is told the name of what a picture is said to show, so a man who speaks about a telescope is no picture of the telescope.
- Docker-free local stack: `scripts/dev-local-stack.sh` and `scripts/drive-base-local.py`.
- Fixture control API with dry-run jobs, intelligence, creative and publication runs, and agents.
- Temporal workflows for the research, brief, creative and publication stages, with a worker and PostgreSQL state.
- Revisioned creative projects, pinned provider and worker routes, approved Temporal jobs, hash-bound review and local video export checks.
- Program ownership and versioned avatar records (migration `0066_avatar_inventory`). Personal-media execution stays blocked.
- Single-host self-hosting launcher and a disposable startup smoke test.
- The `content` CLI and the `salience.sdk.SalienceClient` Python client.
