# Salience

**Salience runs your social media from start to finish, and asks you before anything goes public.**

Give it a topic, such as "beekeeping". It reads the news, checks the facts, makes videos and posts, publishes them after your yes, and learns what works.

![Status: early development](https://img.shields.io/badge/status-early_development-orange)

[What it does](#what-it-does) · [Get started](#get-started) · [How it is built](#how-it-is-built) · [What works today](#what-works-today) · [Guides](#guides)

> [!NOTE]
> Salience is young. It works on your own computer today. Read [what works today](#what-works-today) before you rely on it.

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
- **No surprise bills.** Nothing paid is used until you connect it and say what it may cost.
- **One command stops everything.**
- **Your data stays on your computer.** Only what a connected service needs is sent to it.

More in [your yes, your limits, and the stop button](docs/guide/approvals.md).

## Get started

**1. Install and start it.** Follow [install and start](docs/guide/install.md). It works on macOS and Linux and takes a few minutes.

**2. Make something.** This makes a video on your computer and posts it nowhere. It costs nothing.

```bash
.venv/bin/content base make "How bees find their way home"
```

**3. See what needs you.**

```bash
.venv/bin/content base status
```

**4. Go on from there.**

| I want to | Read |
| --- | --- |
| Make videos, posts, threads and slides | [Make things](docs/guide/make.md) |
| Let a channel run by itself | [Channels](docs/guide/channels.md) |
| Get a voice that sounds human, or people who look real | [Connect an AI](docs/guide/connect-ai.md) |
| Post to social networks | [Connect the places you post to](docs/guide/connect-networks.md) |
| Keep it running after a restart | [Keep it running](docs/guide/always-on.md) |
| Stop everything | `content base stop-all`, see [the stop button](docs/guide/approvals.md) |

Every command explains itself: add `--help` to any of them.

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

All code is in [`src/salience/`](src/salience). A part may only use the parts that come before it, and a test keeps that rule. Each of these can be swapped without touching the rest:

- **The brain:** any provider's AI model, an AI agent, or the tools built into the computer.
- **The artist:** a voice service or a video AI, connected with a key.
- **The editor's tools:** each voice, writer, picture source and way to move letters is one small tool.
- **Places to post:** each network is one file.

More in the [architecture guide](docs/dev/architecture.md).

## What works today

This is the one place that says how far each part is proven. The guides do not repeat it.

| | |
| --- | --- |
| ✅ **Works on a real Mac** | Research with real news, videos with captions and sound, posts, threads and slides, your own page, channels, reports, the always-on service |
| 🧪 **Built, tried with stand-ins only** | Posting to social networks, voices and video AIs by key, AI models with a real key, stories with people who speak, everything on Linux |
| 🚧 **Not there yet** | Replies that Salience writes itself, several users |

What comes next is in the [roadmap](ROADMAP.md).

## Guides

All guides are listed in the [docs map](docs/README.md).

| For everyone | For developers |
| --- | --- |
| [Install and start](docs/guide/install.md) | [Developer guide](docs/dev/README.md) |
| [Make videos, posts and slides](docs/guide/make.md) | [Architecture](docs/dev/architecture.md) |
| [A channel that runs itself](docs/guide/channels.md) | [The base: rules and API](docs/dev/base.md) |
| [Your yes, your limits, and the stop button](docs/guide/approvals.md) | [Write a studio tool](docs/dev/studio-tools.md) |
| [Connect an AI](docs/guide/connect-ai.md) | [Add a place to post](docs/dev/posting-places.md) |
| [Connect the places you post to](docs/guide/connect-networks.md) | [Run the tests](docs/dev/testing.md) |
| [The web page, and AI agents](docs/guide/agents.md) | [Your own topic check and claim check](docs/dev/checks.md) |
| [Keep it running](docs/guide/always-on.md) | [After an upgrade](docs/dev/upgrading.md) |
| [Settings](docs/guide/settings.md) · [When something waits or fails](docs/guide/troubleshooting.md) | [The demo stack in Docker](docs/dev/docker.md) |

## Help and contributing

- **Want to help?** Read [CONTRIBUTING.md](CONTRIBUTING.md), then pick something from the [roadmap](ROADMAP.md).
- **Found a security problem?** Follow [SECURITY.md](SECURITY.md). Please do not open a public issue.
- **What changed?** See [CHANGELOG.md](CHANGELOG.md).

## License

No license has been chosen yet. Until there is one, please ask before you use or share this code.
