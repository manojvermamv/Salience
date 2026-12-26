# Salience

Salience researches content ideas, writes a brief and a creative plan, and prepares a publication package, one stage at a time through Temporal workflows. As it is set up here, everything is a fixture: nothing is paid and nothing is posted. A stack that is given a paid tool (`STUDIO_TOOLS`) or an outside place (`POSTING_PLACES`) with its keys pays and posts for real, each time with a person's yes, given then or [ahead of time](docs/dev/base-contract.md#allowing-ahead-of-time). `SALIENCE_EFFECTS_ENABLED=false` holds neither back: it is about the older publication lane.

## Run it

With Docker, build and start the stack from a clean checkout (see [self-hosting](docs/dev/self-hosting.md)):

```bash
./scripts/self-host.sh up "$HOME/.local/share/salience/fixture"
```

Without Docker, on a Mac with Homebrew `postgresql@17` and `temporal` (see the [base contract](docs/dev/base-contract.md)):

```bash
scripts/dev-local-stack.sh up
```

Open the page with `content base open`, or start work through the base: one-off runs, goals, cycles and approvals, from the `content base` command line or `/v1/base` (see the [base contract](docs/dev/base-contract.md#driving-the-base-from-the-command-line)). Then try the [examples](examples/README.md) or read the routes in `/openapi.json` on the API.

## How it fits together

```mermaid
flowchart LR
    Client --> API["FastAPI control API"]
    API --> Temporal
    Temporal <--> Worker
    API <--> DB[("PostgreSQL")]
    Worker --> DB
```

## Current limits

- One local [page](docs/dev/page-and-agents.md) (`content base open`) for a person, the `content` CLI, and an MCP server for AI agents, all on the HTTP API. Research, briefs, creative runs and publications start only through the base, with one exception: hosted creative project jobs.
- The automated reviewer rests on checks of claims, plans and finished videos. Older goals without a video have no such checks, so with real sources a person is asked.
- A default run ends at a dry-run creative step; real creative runs and publication are disabled.
- Formal qualification on a target environment has not been run.

## Docs

- [Documentation index](docs/README.md)
- [Developer guide](docs/dev/README.md) and [architecture](docs/dev/architecture.md)
- [Base contract](docs/dev/base-contract.md)
- [Connect a model](docs/dev/models.md) of any provider
- [Remaining work](docs/remaining-work.md)
