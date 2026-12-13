<a id="salience"></a>

# Salience V4

Salience researches content ideas, records source lineage, and prepares briefs and production plans for review. The self-hosted fixture lets you try the workflow with synthetic data and publication effects disabled.

<a id="run-a-safe-demo"></a>
<a id="prerequisites"></a>

## Run Salience on your own host

From a clean checkout with Bash, Git, Python 3.13, OpenSSL, and Docker Compose, start the stack on loopback.

```bash
salience_state_dir="$HOME/.local/share/salience/fixture"
mkdir -p "$(dirname "$salience_state_dir")"
./scripts/self-host.sh up "$salience_state_dir"
```

Open `http://127.0.0.1:18081/docs` on the host. Use the generated bearer token from the private state directory for protected routes. Follow the [self-hosting guide](docs/dev/self-hosting.md), [fixture examples](examples/README.md), and [example deployment](docs/dev/example-deployment.md).

<a id="architecture-at-a-glance"></a>

<a id="a-canonical-operational-core"></a>
<a id="governance-before-effects"></a>
<a id="provider-neutral-extensions"></a>
<a id="design-principle"></a>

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

The solid path runs in the default self-host fixture. Only the API container receives the preview bearer. Dashed lines show separately configured project execution in the same application. Operators edit projects locally, approve individual jobs and review the resulting files. [Architecture and configuration](docs/dev/architecture.md)

<a id="what-you-can-rely-on-today"></a>

<a id="an-evidence-linked-intelligence-loop"></a>
<a id="governed-creative-production-and-distribution"></a>
<a id="what-is-deliberately-not-here"></a>

## Current status and evidence

The default preview supports dry-run jobs, research and source lineage. For structured video, `/v1/creative/runs` returns a shot plan and stops before rendering. The separate [editable project workflow](docs/dev/creative-projects.md) has exercised signed owners, provider routing, synthetic audio and video, FFmpeg assembly, Chromium playback and three local export profiles.

Source migrations reach `0066`. The last inspected installed bundle remains at `0065`. Live generation, personal-media isolation, human review of the original Edge AI video, external devices and platform acceptance remain open. [Verification and limitations](docs/v4/validation.md) · [Structured video workflow](docs/superpowers/plans/2026-12-12-video-intent.md)

All 22 formal acceptance rows are `NOT RUN`. RG0 and full RG1 are held, P2 is blocked, and production publication effects are disabled. [Current release state](docs/v4/progress.md#current-state) · [Project plan](docs/planning/project/README.md)

**Initial audit/design checkpoint (frozen scope).** The initial record is COMPLETE_REVIEWED, with five designs COMPLETE_REVIEWED and implementation and target qualification NOT RUN. At that scope, 22 final-entry rows remain non-PASS, RG0/RG1 HELD, Slice 7/P2 BLOCKED, production disabled, main unmerged. Documentation whole-change review is PASS_AFTER_FIX_ROUND_1 for manifest `cafa0bd46ede2cc8aef51058f46541068a07cd031774c8b5501270bc2385ee9a`. Formal PR approval, external target qualification, and the final P1/RG0/RG1 audit remain NOT RUN. [Scoped review record](docs/v4/p1-rg0-rg1-audit-and-spec-review.md)

<a id="repository-guide"></a>

<a id="public-control-surface"></a>
<a id="verify-the-intelligence-loop"></a>
<a id="verify-browser-evidence"></a>

## Historical and separate qualification records

The [Phase 1–9 map](docs/salience-phase-1-9.architecture.html) preserves the earlier release workflow. A changed approval decision creates a new distribution and ready-package version. Its historical checks are `bash scripts/verify-phases-7-8.sh` and `bash scripts/verify-phase-9.sh`. The separate browser evidence check, `bash scripts/verify-browser-evidence.sh`, requires a provisioned Playwright environment. See [verification scope](docs/verification.md) before running these checks.

Use the [developer guide](docs/dev/README.md) to build, test, and troubleshoot. See the [manager overview](docs/planning/overview/README.md) and [qualification program](docs/planning/project/README.md) for the release sequence. The [documentation index](docs/README.md) links to the V4 blueprint and preserved evidence.

[Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Security](SECURITY.md)
