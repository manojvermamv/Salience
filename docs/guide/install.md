# Install and start

This guide takes you from nothing to a running Salience on your own computer, signed in.

Commands here begin with `.venv/bin/content`. The other guides write just `content` for short. Run everything in the Salience folder.

## What you need

- A Mac or a Linux computer. These steps are written for a Mac with [Homebrew](https://brew.sh) and [uv](https://docs.astral.sh/uv/). For Linux, read [On Linux](#on-linux) first.
- Optional, on a Mac only: Xcode, and macOS 27 with Apple Intelligence turned on. Then the Mac's own model, voice and ear work for free.
- Google Chrome. It draws lettering, graphics, scenes and picture slides.

## Steps

1. Install the programs that Salience uses.

```bash
brew install postgresql@17 temporal ffmpeg
```

2. Make a Python environment with the version named in [pyproject.toml](../../pyproject.toml).

```bash
uv venv --python 3.13 .venv
```

3. Install Salience.

```bash
uv pip install --python .venv/bin/python -e '.[dev]'
```

4. Start it. These settings let it read real news and fetch free pictures from the internet.

```bash
SALIENCE_DEV_LIVE_RESEARCH=1 SALIENCE_DEV_LIVE_STUDIO=1 \
RESEARCH_RSS_SEARCH_URLS='https://www.bing.com/news/search?q={topic}&format=rss&setlang={language}' \
RESEARCH_ENCYCLOPEDIAS=wikipedia \
RESEARCH_ALLOWED_DOMAINS=www.bing.com,en.wikipedia.org \
scripts/dev-local-stack.sh up
```

The news search finds what is new. Wikipedia fills in for topics that are always true and seldom in the news; its facts need a connected brain. For videos in another language, add that Wikipedia too, such as `hi.wikipedia.org`.

On a Mac with Xcode the first start takes longer, because it builds the Mac's own tools. At the end it prints what it can use for research, videos and posting.

5. Sign in. `up` made a secret token in a file. This line reads it, without showing it. Run it again in each new terminal.

```bash
export CONTROL_PLANE_TOKEN=$(cat ~/.local/share/salience/dev/token)
```

6. Open the web page. It signs you in by itself.

```bash
.venv/bin/content base open
```

7. Try it. This makes a video, posts it nowhere and costs nothing. It takes some minutes.

```bash
.venv/bin/content base make "How bees find their way home"
```

8. When you want to stop Salience:

```bash
scripts/dev-local-stack.sh down
```

## On Linux

The steps are the same, with these differences. Check [what works today](../../README.md#what-works-today) first.

- Install PostgreSQL, the `temporal` program, FFmpeg and uv the way your system does it. PostgreSQL 17 is best; 16, which some systems ship, also works. `brew` works too.
- Install Google Chrome from its own package, and a font package such as `fonts-noto`. A Chromium from Snap does not work.
- If Chrome was only unpacked into a folder, name it in `STUDIO_BROWSER`. Linux may deny such a copy its sandbox; Salience then says so. Set `STUDIO_BROWSER_SANDBOX=off` to let it draw all the same ([settings](settings.md)).
- To use other PostgreSQL programs, set `PG_BIN` to their folder.

## What is the same on a Mac and on Linux

| Job | Who does it | Same on both |
| --- | --- | --- |
| Lettering, graphics, scenes | The browser | Yes |
| Music under the voice | Calculation | Yes |
| How much moves in a clip | Calculation | Yes |
| Reading, writing, looking, checking facts | A [connected AI model](connect-ai.md), else an agent program that you are signed in to | Yes |
| Voice | A [service with a key](connect-ai.md), else the voice of Microsoft Edge over the internet | Yes |
| The ear that checks the voice | A [service with a key](connect-ai.md) | Yes |
| The last one asked for these jobs | The Mac's own model, voice and ear | Mac only |

So on Linux, connect an AI model or sign in to an agent program after step 3, before you start. Without either, `up` with real news does not start. Without an ear, a video is made and its record says that nobody listened to it.

## If it does not work

- **A port is already in use:** put another number before `up`, for example `TEMPORAL_PORT=7234`. If you change `API_PORT`, also set `SALIENCE_CONTROL_URL` to the new address before you use `content`.
- **"the topic check cannot run here":** turn on Apple Intelligence. Or start without the three research settings in step 4.
- **"studio: none":** the line says why. Often FFmpeg is missing.
- **A command asks for `CONTROL_PLANE_TOKEN`:** run step 5 again.
- **Anything else:** see [troubleshooting.md](troubleshooting.md). The logs are in `~/.local/share/salience/dev/logs`.

To keep Salience running, also after a restart, see [always-on.md](always-on.md).
