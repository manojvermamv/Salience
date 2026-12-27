# Settings

This page lists what you can set, where it is read, and how to see what is in force.

## How to give a setting

Settings are environment variables. Salience reads them when it starts, so restart it after a change.

1. Set it in your terminal.

```bash
export SALIENCE_DEV_LIVE_STUDIO=1
```

2. Restart.

```bash
scripts/dev-local-stack.sh down
```

```bash
scripts/dev-local-stack.sh up
```

With the [always-on service](always-on.md), save the settings instead, then install again. An empty value removes a saved setting.

```bash
scripts/service.sh save-settings
```

```bash
scripts/service.sh install
```

The service saves only the names listed as `SETTINGS` in [service.sh](../../scripts/service.sh). It never saves keys, tokens or passwords.

The file `.env.example` in the project folder lists every setting of this page with an example. No program reads it by itself.

## See what is in force

| Command | Shows |
| --- | --- |
| `scripts/service.sh status` | The service and its saved settings |
| `scripts/dev-local-stack.sh status` | Research, video tools and places of what runs now |
| `content base tools` | Each video tool, and whether it works |
| `content base places` | Each place, and whether it can be used |
| `content model status` | The chosen models and today's spending |
| `content artist status` | Who makes the video and the audio, what is missing, the ear, and today's spending |
| `content research status` | The connected research tools, which are on, and today's calls |

The starting values are in [config.py](../../src/salience/config.py) and [dev-local-stack.sh](../../scripts/dev-local-stack.sh). Lists use commas.

## Research

| Name | What it does |
| --- | --- |
| `SALIENCE_DEV_LIVE_RESEARCH` | `1` lets research use the internet |
| `RESEARCH_RSS_SEARCH_URLS` | Search feeds, with `{topic}` in the address (HTTPS) |
| `RESEARCH_RSS_FEED_URLS` | Fixed news feeds (HTTPS) |
| `RESEARCH_ENCYCLOPEDIAS` | `wikipedia` also asks Wikipedia in the language of the video, after the news. It helps with topics that are seldom in the news, and needs a connected brain |
| `RESEARCH_ALLOWED_DOMAINS` | The sites those feeds may come from. For Wikipedia, add its site for each language, such as `en.wikipedia.org` |
| `RESEARCH_READ_ARTICLES` | `1` reads the articles behind the links; `0` does not |
| `RELEVANCE_JUDGE_COMMAND` | Full path of a program that checks a source is about your topic |
| `CLAIM_JUDGE_COMMAND` | Full path of a program that compares facts between sources |
| `RESEARCH_REQUEST_TIMEOUT_SECONDS` | How long to wait for a site |
| `RESEARCH_MAX_RESPONSE_BYTES` | The largest answer to accept |

[Research tools](research-tools.md) have no setting here. They are connected with `content research`, and are asked only while research is live.

On a Mac, Salience builds the two judges itself when you leave them empty.

## Making videos

| Name | What it does |
| --- | --- |
| `SALIENCE_DEV_LIVE_STUDIO` | `1` allows real footage, music, the voice over the internet and your connected AI |
| `STUDIO_TOOLS` | Choose the tools yourself; `none` turns video making off |
| `STUDIO_FILES_DIR` | Folder for videos |
| `STUDIO_PICTURES_DIR` | Folder for fetched pictures |
| `STUDIO_FFMPEG`, `STUDIO_FFPROBE` | Where FFmpeg and FFprobe are |
| `STUDIO_BROWSER` | The browser that draws scenes and lettering |
| `STUDIO_BROWSER_SANDBOX` | `off` lets a Chrome that Linux denies its sandbox draw all the same. The pages are made here and reach nobody |
| `MODEL_CONNECTIONS_DIR` | Folder for your choices and keys: AI, artists and research tools (see [connect an AI](connect-ai.md) and [research tools](research-tools.md)) |

## Posting

| Name | What it does |
| --- | --- |
| `POSTING_PLACES` | Where Salience can post; `none` turns posting off |
| `OWN_PAGE_DIR` | Folder of your own page |
| `OWN_PAGE_ADDRESS` | Where your own page is reached |

Each network has its own settings: see [connect your places](connect-networks.md).

## Ports, service and notices

| Name | What it does |
| --- | --- |
| `API_PORT`, `PG_PORT`, `TEMPORAL_PORT` | Ports of the parts |
| `PG_BIN` | Folder of the PostgreSQL programs |
| `SERVICE_STATE_DIR` | The folder the service looks after |
| `STACK_PYTHON` | The Python that runs the stack, if not the one in the project's `.venv` |
| `BASE_RUNNER_ENABLED` | `false` keeps the API from running goals in the background. It is on unless set |
| `WORKER_TASK_QUEUE` | The queue the worker takes its work from. The start script sets it; leave it alone |
| `BASE_NOTIFY_WEBHOOK_URL` | Also send notices to this web address. The service does not save it |

## The command line

| Name | What it does |
| --- | --- |
| `CONTROL_PLANE_TOKEN` | Your owner token, needed by `content base` |
| `SALIENCE_CONTROL_URL` | Where the API is, if not the usual port |
| `SALIENCE_CONTROL_SCOPES` | What the older `content` commands may do with the token. The usual is to read and to write |
