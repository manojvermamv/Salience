# Salience

**Salience runs your social media from start to finish, and asks you before anything goes public.**

Give it a topic, such as "beekeeping". It reads the news, checks the facts, makes videos and posts, publishes them after your yes, and learns what works.

![Status: early](https://img.shields.io/badge/status-early_development-orange) ![Python 3.13](https://img.shields.io/badge/python-3.13-blue) ![Runs on macOS, Linux in progress](https://img.shields.io/badge/runs_on-macOS_%7C_Linux_in_progress-lightgrey)

[What it does](#what-it-does) · [How it is built](#how-it-is-built) · [Get started](#get-started) · [What works today](#what-works-today) · [Roadmap](#roadmap) · [Guides](#guides)

> [!NOTE]
> Salience is young. It works on your own computer today. Posting to real social networks is built, but has not been tried with real accounts yet.

## What it does

1. **Finds a topic.** From your ideas, the news, and questions people ask under your posts.
2. **Checks the facts.** It reads articles and uses only what they really say.
3. **Makes the content.** A short video, a post, a thread, or picture slides, with sources and credits.
4. **Asks you.** You see exactly what would go out, and say yes or no.
5. **Publishes it.** On your own page, or on the networks you connect.
6. **Learns.** It compares results, and makes more of what does well.

You can use it on a web page, in the terminal, or through an AI agent. All three follow the same rules.

### What you can count on

- **Nothing goes to a social network without your yes.** You can also allow some posts ahead of time, within limits you set.
- **Every fact has a source.** What no source says is not told.
- **No surprise bills.** Nothing paid is used until you connect it and say what a video may cost. There is a limit for each day too.
- **One command stops everything.**
- **Your data stays on your computer.** Only what a connected service needs is sent to it.

## How it is built

Salience is made of a few parts. Each has one job, so a part can be changed without breaking the others.

```mermaid
flowchart TB
    you(["You or your AI agent"])
    ways["<b>Ways in</b><br/>web page, terminal, agent tools"]
    base["<b>Base</b><br/>plans the work and asks for your yes"]
    research["<b>Research</b><br/>finds and checks facts"]
    studio["<b>Studio</b><br/>makes videos and texts"]
    posting["<b>Posting</b><br/>publishes and learns"]
    minds["<b>Minds</b><br/>the AI that reads, writes and looks"]

    you --> ways --> base
    base --> research
    base --> studio
    base --> posting
    research --> minds
    studio --> minds

    classDef person fill:#fff4d6,stroke:#d9a300,color:#222
    classDef core fill:#dbeafe,stroke:#2563eb,color:#111
    classDef part fill:#e7f7ec,stroke:#2f9e55,color:#111
    classDef ai fill:#f1e8fd,stroke:#8b5cf6,color:#111
    class you person
    class ways,base core
    class research,studio,posting part
    class minds ai
```

| Part | Its job | Code |
| --- | --- | --- |
| **Ways in** | Let you, or an AI agent, give orders and see what happens | `api/`, `mcp/`, `sdk/`, `base_cli.py` |
| **Base** | Plans each step, keeps the rules, asks for your yes | `base/`, `workflows/` |
| **Research** | Reads news and articles, picks facts, compares sources | `research/`, `intelligence/` |
| **Studio** | Writes, speaks, finds pictures, cuts and checks the video | `studio/` |
| **Posting** | Sends posts, reads comments and numbers, learns | `posting/` |
| **Minds** | Connects any AI model, or lets an agent answer | `minds/` |

All code is in [`src/salience/`](src/salience).

<details>
<summary><b>Show the detailed architecture</b></summary>

<br/>

Solid arrows show who gives work to whom. Dotted arrows lead to services outside your computer, shown in red.

```mermaid
flowchart TB
    people(["You, or your AI agent"])

    subgraph waysin["Ways in"]
        direction LR
        cli["Terminal"]
        page["Web page"]
        mcp["Agent tools (MCP)"]
        api["HTTP API"]
        cli --> api
        page --> api
        mcp --> api
    end

    subgraph basebox["Base: the manager"]
        direction LR
        goals["Goals, channels<br/>and timetable"]
        steps["Runs each step<br/>in order"]
        yes["Your yes<br/>and its limits"]
        reports["Reports<br/>and messages"]
        goals --> steps --> yes --> reports
    end

    subgraph researchbox["Research"]
        direction TB
        feeds["Finds articles"]
        topic["Keeps those<br/>about the topic"]
        facts["Picks and<br/>compares facts"]
        feeds --> topic --> facts
    end

    subgraph studiobox["Studio"]
        direction TB
        script["Writes the script<br/>or the post"]
        shots["Adds voice, music<br/>and pictures"]
        edit["Cuts and checks<br/>the video"]
        script --> shots --> edit
    end

    subgraph postingbox["Posting"]
        direction TB
        sender["Sends each post<br/>only once"]
        talk["Reads comments<br/>and numbers"]
        learn["Learns what<br/>works"]
        sender --> talk --> learn
    end

    subgraph mindsbox["Minds"]
        direction TB
        choose["Chosen model<br/>and daily limit"]
        answers["A model or<br/>an agent answers"]
        choose --> answers
    end

    news["News and articles"]
    media["Free pictures<br/>and footage"]
    networks["Social networks"]
    providers["AI providers"]

    subgraph storage["Kept on your computer, for every part"]
        direction LR
        db[("PostgreSQL<br/>goals, facts, posts")]
        temporal[("Temporal<br/>work in progress")]
        files[("Files<br/>videos, pictures")]
        db ~~~ temporal ~~~ files
    end

    people --> waysin --> basebox
    basebox --> researchbox & studiobox & postingbox
    researchbox -.-> news
    researchbox --> mindsbox
    studiobox --> mindsbox
    studiobox -.-> media
    postingbox -.-> networks
    mindsbox -.-> providers
    providers ~~~ storage

    classDef person fill:#fff4d6,stroke:#d9a300,color:#222
    classDef core fill:#dbeafe,stroke:#2563eb,color:#111
    classDef part fill:#e7f7ec,stroke:#2f9e55,color:#111
    classDef ai fill:#f1e8fd,stroke:#8b5cf6,color:#111
    classDef store fill:#e8edf3,stroke:#64748b,color:#111
    classDef out fill:#fdeaea,stroke:#dc5b5b,color:#111
    classDef box fill:transparent,stroke:#94a3b8
    class people person
    class cli,page,mcp,api,goals,steps,yes,reports core
    class feeds,topic,facts,script,shots,edit,sender,talk,learn part
    class choose,answers ai
    class db,temporal,files store
    class news,media,networks,providers out
    class waysin,basebox,researchbox,studiobox,postingbox,storage,mindsbox box
```

**Who may use whom.** A part may only use the parts before it in this line. A test checks it, with a few written exceptions:

`shared` → `research` → `minds` → `intelligence` → `studio` → `posting` → `base` → ways in

**What can be swapped:**

- **The brain:** any provider's model, an agent, or the tools built into a Mac.
- **The artist:** a video AI such as Runway, Kling, Google or Seedance, for people who look real, and a voice from ElevenLabs, Google or Sarvam that sounds like a person. Free tools work without one.
- **The editor's tools:** each voice, writer, picture source and way to move letters is one small tool.
- **Places to post:** each network is one file.

**Older code.** `acceptance/`, `creative/`, `cycles/`, `publication/` and some smaller folders come from an earlier design. They still work, but are not developed further.

More in the [architecture guide](docs/dev/architecture.md).

</details>

## Get started

You need a Mac with [Homebrew](https://brew.sh), [uv](https://docs.astral.sh/uv/) and Xcode. The Mac's own free tools for videos need macOS 27 with Apple Intelligence turned on. For Linux, see [what is different there](docs/dev/base-contract.md#on-linux).

**1. Install**

```bash
brew install postgresql@17 temporal ffmpeg
```

```bash
uv venv --python 3.13 .venv
```

```bash
uv pip install --python .venv/bin/python -e '.[dev]' greenlet
```

**2. Start it.** This lets it read news and fetch free pictures from the internet:

```bash
SALIENCE_DEV_LIVE_RESEARCH=1 SALIENCE_DEV_LIVE_STUDIO=1 \
RESEARCH_RSS_SEARCH_URLS='https://www.bing.com/news/search?q={topic}&format=rss&setlang={language}' \
RESEARCH_ALLOWED_DOMAINS=www.bing.com \
scripts/dev-local-stack.sh up
```

**3. Sign in and open the page**

```bash
export CONTROL_PLANE_TOKEN=$(cat ~/.local/share/salience/dev/token)
```

```bash
.venv/bin/content base open
```

**4. Make something**

```bash
.venv/bin/content base make "How bees find their way home"
```

This makes a video on your computer and posts it nowhere. It costs nothing, and takes some minutes.

### Useful commands

Each begins with `.venv/bin/content`.

| I want to | Command |
| --- | --- |
| See what needs me | `base status` |
| Write a post from checked facts | `base write "Why bees dance" --to own-page` |
| Make picture slides from checked facts | `base slides "Why bees dance" --to own-page` |
| Run a channel by itself | `base channel start "Beekeeping" --to own-page` |
| See how the week went | `base report` |
| Connect an AI model | `model connect anthropic` |
| Connect a video AI | `artist connect runway` |
| Use a voice that sounds human | `artist use elevenlabs/voice` |
| Check Hindi speech | `artist use sarvam/hearing` |
| Film your own story | `base story gossip.txt --spend 9` |
| Stop everything | `base stop-all` |

To stop the program itself, run `scripts/dev-local-stack.sh down`. To keep it running after a restart, see [always on](docs/dev/always-on.md).

## What works today

| | |
| --- | --- |
| ✅ **Works on a real Mac** | Research with real news, videos, posts and threads, your own page, moving titles and charts, short captions and a full sound, channels, reports, the always-on service |
| 🧪 **Built, not proven yet** | Posting to 13 networks, video AIs, voices and ears by key, stories with people who speak, videos on Linux, AI models with a real key, running on Linux. These were tried with stand-ins only |
| 🚧 **Not there yet** | Replies that Salience writes itself, several users |

The 13 networks are Bluesky, Discord, Facebook, Instagram, LinkedIn, Mastodon, PeerTube, Pinterest, Pixelfed, Telegram, Threads (words only), TikTok and YouTube.

## Roadmap

| When | What |
| --- | --- |
| **Now** | First post to a real network · first story with a real video AI · full run on a real Linux computer |
| **Next** | Hear the voices and pick one · better footage · a public address for files, for Instagram pictures · learning from real viewers |
| **Later** | Reply suggestions · more parts on the web page · several users |

The whole plan is in [ROADMAP.md](ROADMAP.md).

## Guides

| For everyone | For developers |
| --- | --- |
| [Everything you can do](docs/dev/full-loop.md) | [Developer guide](docs/dev/README.md) |
| [The page and AI agents](docs/dev/page-and-agents.md) | [Architecture](docs/dev/architecture.md) |
| [Connect a model](docs/dev/models.md) | [Base rules and API](docs/dev/base-contract.md) |
| [Connect a video AI, and film a story](docs/dev/artists.md) | [Plug-and-play design](docs/superpowers/specs/2026-12-26-plug-and-play-design.md) |
| [Always on](docs/dev/always-on.md) | [Write a studio tool](docs/dev/studio-tools.md) |
| [Run it with Docker](docs/dev/self-hosting.md) (demo data only) | [Add a place to post](docs/dev/posting-places.md) |

## Help and contributing

- **Want to help?** Read [CONTRIBUTING.md](CONTRIBUTING.md), then pick something from the [roadmap](ROADMAP.md).
- **Found a security problem?** Follow [SECURITY.md](SECURITY.md). Please do not open a public issue.
- **What changed?** See [CHANGELOG.md](CHANGELOG.md).

## License

No license has been chosen yet. Until there is one, please ask before you use or share this code.
