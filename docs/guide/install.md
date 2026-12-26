# Install and start

This guide takes you from nothing to a running Salience on your own computer, signed in.

Commands here begin with `.venv/bin/content`. The other guides write just `content` for short. Run everything in the Salience folder.

## What you need

- A Mac with [Homebrew](https://brew.sh) and [uv](https://docs.astral.sh/uv/). For Linux, read [On Linux](#on-linux) first.
- For the Mac's own free video tools: Xcode, and macOS 27 with Apple Intelligence turned on.
- Google Chrome, if you want picture slides or moving lettering.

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
uv pip install --python .venv/bin/python -e '.[dev]' greenlet
```

4. Start it. These settings let it read real news and fetch free pictures from the internet.

```bash
SALIENCE_DEV_LIVE_RESEARCH=1 SALIENCE_DEV_LIVE_STUDIO=1 \
RESEARCH_RSS_SEARCH_URLS='https://www.bing.com/news/search?q={topic}&format=rss&setlang={language}' \
RESEARCH_ALLOWED_DOMAINS=www.bing.com \
scripts/dev-local-stack.sh up
```

The first start takes longer, because it builds the Mac's tools. At the end it prints what it can use for research, videos and posting.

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

- Install PostgreSQL 17, the `temporal` program, FFmpeg and uv the way your system does it. `brew` also works.
- Install Google Chrome or Chromium, and a font package such as `fonts-noto`. A Chromium from Snap does not work.
- Linux has no built-in tools that read, write or look. [Connect an AI model](connect-ai.md) after step 3, before you start. Without one, `up` with real news does not start.
- For videos you also need a voice and an "ear" (it checks the spoken words) from a service with a key. See [connect-ai.md](connect-ai.md). These cost money, so order such a video with `--spend`, for example `--spend 0.25` (dollars).
- To use other PostgreSQL programs, set `PG_BIN` to their folder.

## If it does not work

- **A port is already in use:** put another number before `up`, for example `MOCK_PORT=8091`. If you change `API_PORT`, also set `SALIENCE_CONTROL_URL` to the new address before you use `content`.
- **"the topic check cannot run here":** turn on Apple Intelligence. Or start without the three research settings in step 4.
- **"studio: none":** the line says why. Often FFmpeg is missing.
- **A command asks for `CONTROL_PLANE_TOKEN`:** run step 5 again.
- **Anything else:** see [troubleshooting.md](troubleshooting.md). The logs are in `~/.local/share/salience/dev/logs`.

To keep Salience running, also after a restart, see [always-on.md](always-on.md).
