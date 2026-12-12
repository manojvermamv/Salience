# Development architecture

Salience runs a private FastAPI control plane, a Temporal server and worker, and PostgreSQL on one Docker host. The single-host launcher selects fixture mode with external effects disabled. [Self-hosting guide](self-hosting.md) · [Example Linux deployment](example-deployment.md)

## Single-host services

The shaded area shows the services and storage in the Salience Compose project.

```mermaid
flowchart TB
    Client["Operator or API client"]
    Sources["Operator-configured HTTPS RSS sources"]

    subgraph Stack["Compose"]
        API["FastAPI control plane"]
        Temporal["Temporal server"]
        Worker["Salience worker"]
        Migrate["Alembic migration job"]
        Mock["HTTP mock effect provider"]
        Database[("PostgreSQL")]
        Volume[("Named PostgreSQL volume")]
    end

    Client -->|"HTTP on host loopback"| API
    API -->|"Start workflows and manage schedules"| Temporal
    API -->|"Create jobs and read results"| Database
    Temporal <-->|"Workflow and activity tasks"| Worker
    Worker -->|"Persist job state and outputs"| Database
    Temporal -->|"Persist workflow history"| Database
    Migrate -->|"Upgrade application schema"| Database
    Database -->|"Store database files"| Volume
    Worker -.->|"Configured mock adapter"| Mock
    Worker -.->|"Optional research fetches"| Sources
```

Compose publishes only the API on the host, at `127.0.0.1:18081` by default. The API starts after migrations finish, Temporal is ready, and the current worker is polling for both workflow and activity tasks. PostgreSQL stores application records and Temporal history on the named volume. The worker's launch bundle is mounted read-only from the launcher state directory. [Base Compose configuration](../../compose.yaml) · [Single-host overlay](../../deployment/v4/compose.single-host.yaml) · [Self-host launcher](../../scripts/self-host.sh)

## Dry-run job lifecycle

The plain fixture app checks the bearer token and required scope on protected routes. Submit a dummy job with `dry_run: true`, an idempotency key, and the `control:write` scope. The control plane uses PostgreSQL for the canonical job record and submits work directly to Temporal. The worker processes the workflow and activities on the configured task queue. Read the saved job state with the `control:read` scope. [App factory](../../src/salience/api/app.py) · [Control-plane adapter](../../src/salience/api/dependencies.py) · [Worker registration](../../src/salience/workflows/worker.py)

```mermaid
%%{init: {"sequence": {"actorMargin": 28, "width": 108, "wrap": true, "mirrorActors": false}}}%%
sequenceDiagram
    participant Client as API client
    participant API as Control API
    participant DB as PostgreSQL
    participant Temporal
    participant Worker as Salience worker

    Client->>API: POST /v1/jobs/dummy
    API->>DB: Look up idempotency key
    alt New job
        API->>DB: Create job record
        API->>Temporal: Start dummy workflow
        API-->>Client: 202 with job ID
        Worker->>Temporal: Poll for tasks
        Temporal-->>Worker: Deliver tasks
        Note over Worker: Generate local receipt
        Worker->>DB: Save checkpoints and result
        Worker-->>Temporal: Return results
    else Existing job
        API-->>Client: 202 with job ID
    end
    Client->>API: GET /v1/jobs/{job_id}
    API->>DB: Read job state
    API-->>Client: Return job state
```

The smoke script exercises this path and reads the same completed job after recreating the Compose services. The dry-run effect receipt comes from the worker's local effect service. [Dummy job route](../../src/salience/api/routes/control.py) · [Dummy workflow](../../src/salience/workflows/jobs.py) · [Effect service](../../src/salience/workflows/effects.py) · [Single-host smoke script](../../scripts/smoke-single-host.sh)

## Workflow and adapter boundaries

- **Intelligence.** The worker uses offline fixture sources by default. Configured RSS feeds or RSS search endpoints supply optional source material over HTTPS. The connector checks the allowed hostnames and applies the configured timeout and response size limits. Intelligence and selected-opportunity brief runs have their own API entry points. [Worker setup](../../src/salience/workflows/worker.py) · [RSS connector](../../src/salience/research/rss.py) · [Intelligence routes](../../src/salience/api/routes/intelligence.py)
- **Creative and publication.** Niche-only dry-run creative work records the script and direction and skips provider submission. A brief with valid structured video intent yields a production plan with shots, then ends with `video_intent_production_unavailable` before rendering. Governed publication uses a separate request that refers to an existing ready package, account, approval and budget. The single-host worker supplies an in-process fixture publisher. [Creative workflow](../../src/salience/workflows/creative.py) · [Publication workflow](../../src/salience/workflows/publication.py) · [Control-plane adapter](../../src/salience/api/dependencies.py)
- **Other configurations.** The base Compose file places Garage in the optional `storage` profile. Isolated P0, the opt-in signed V4 fixture routes, and routed publication qualification have separate configuration and entry points. [Base Compose configuration](../../compose.yaml) · [App factory](../../src/salience/api/app.py) · [P0 configuration](../../compose.p0.yaml) · [Routed publication configuration](../../deployment/v4/compose.routed-publication.yaml)

The earlier diagrams remain available in the [architecture design archive](../../docs-new-arch/README.md), the [V4 implementation blueprint](../v4/IMPLEMENTATION-BLUEPRINT.md#v4-overview), and the [historical Phase 1–9 interactive map](../salience-phase-1-9.architecture.html).
