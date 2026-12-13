<a id="salience"></a>

# Salience V4

Research ideas, edit a shot plan and review media in an effects-disabled fixture. Start with [setup and operations](docs/dev/self-hosting.md) or [remaining work](docs/remaining-work.md).

<a id="run-a-safe-demo"></a><a id="prerequisites"></a>

## Run Salience on your own host

From a clean checkout with [prerequisites](docs/dev/self-hosting.md#before-you-start), choose an unused state directory.

```bash
mkdir -p "$HOME/.local/share/salience"
./scripts/self-host.sh up "$HOME/.local/share/salience/fixture"
```

Open `/docs` at the [address printed by the launcher](docs/dev/self-hosting.md#verify-the-running-stack) and try the [examples](examples/README.md). Keep the generated bearer private.

<a id="architecture-at-a-glance"></a><a id="a-canonical-operational-core"></a><a id="governance-before-effects"></a><a id="provider-neutral-extensions"></a>

## How it works

```mermaid
flowchart LR
    Client["Preview client"] --> API["Fixture API"]
    API --> Temporal["Temporal"]
    Temporal --> Worker["Salience worker"]
    API <--> DB[("PostgreSQL")]
    Worker --> DB
    Owner["Program owner"] -.-> Projects["Optional project routes"]
    Projects -.-> Temporal
    Worker -.-> Media["Pinned media tools and FFmpeg"]
    Media -.-> Review["Private artifacts and review"]
```

Dashed paths require separate [project configuration](docs/dev/creative-projects.md). [Architecture](docs/dev/architecture.md) · [Development](docs/dev/README.md) · [Documentation](docs/README.md)

<a id="design-principle"></a><a id="what-you-can-rely-on-today"></a><a id="an-evidence-linked-intelligence-loop"></a><a id="governed-creative-production-and-distribution"></a><a id="what-is-deliberately-not-here"></a>

## Current status and evidence

The default preview stops at a shot plan. Synthetic media passed [fixture checks](docs/v4/validation.md#self-host-reconciliation). Real publication is disabled. See the [formal gates](docs/remaining-work.md#approvals-and-evidence) and [frozen review](docs/v4/p1-rg0-rg1-audit-and-spec-review.md).

<a id="repository-guide"></a><a id="public-control-surface"></a><a id="verify-the-intelligence-loop"></a><a id="verify-browser-evidence"></a>

## Historical and separate qualification records

[Release sequence](docs/planning/README.md) · [Testing](docs/dev/testing.md) · [Release evidence](docs/v4/progress.md#current-state) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changes](CHANGELOG.md)
