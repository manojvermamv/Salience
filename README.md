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

Open [local API docs](http://127.0.0.1:18081/docs) and try the [examples](examples/README.md). Keep the generated bearer private.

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

The default preview stops at a shot plan. Synthetic media passed [fixture checks](docs/v4/validation.md#self-host-reconciliation). All 22 formal rows remain NOT RUN. RG0 and full RG1 are held, P2 is blocked and publication is disabled.

<details><summary>Frozen audit scope</summary>

**Initial audit/design checkpoint (frozen scope).** The initial record is COMPLETE_REVIEWED, with five designs COMPLETE_REVIEWED and implementation and target qualification NOT RUN. At that scope, 22 final-entry rows remain non-PASS, RG0/RG1 HELD, Slice 7/P2 BLOCKED, production disabled, main unmerged. Documentation whole-change review is PASS_AFTER_FIX_ROUND_1 for manifest `cafa0bd46ede2cc8aef51058f46541068a07cd031774c8b5501270bc2385ee9a`. Formal PR approval, external target qualification, and the final P1/RG0/RG1 audit remain NOT RUN. [Scoped review record](docs/v4/p1-rg0-rg1-audit-and-spec-review.md)

</details>

<a id="repository-guide"></a><a id="public-control-surface"></a><a id="verify-the-intelligence-loop"></a><a id="verify-browser-evidence"></a>

## Historical and separate qualification records

[Release sequence](docs/planning/README.md) · [Testing](docs/dev/testing.md) · [Release evidence](docs/v4/progress.md#current-state) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changes](CHANGELOG.md)
