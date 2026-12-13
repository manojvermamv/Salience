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

Compose publishes only the API on the host, on [the configured loopback port](self-hosting.md#configure-a-new-state-directory). The API starts after migrations finish, Temporal is ready, and the current worker is polling for both workflow and activity tasks. PostgreSQL stores application records and Temporal history on the named volume. The worker's launch bundle is mounted read-only from the launcher state directory. [Base Compose configuration](../../compose.yaml) · [Single-host overlay](../../deployment/v4/compose.single-host.yaml) · [Self-host launcher](../../scripts/self-host.sh)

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

## Optional hosted project jobs

The same application can serve pre-enqueued project jobs. The operator chooses a dedicated owner bearer for one program or signed identities for multiple programs. The diagram shows the [signed configuration](creative-projects.md#signed-access-for-multiple-fixture-programs). The default wrapper mounts neither the registry nor the project directories.

```mermaid
flowchart TB
    CLI["Local CLI · draft and edit"] --> Queue["Private project revisions and ProjectQueue"]
    Owner["Signed owner"] --> API["hosted_router · inspect and approve"]
    API <-->|"Ownership and grants"| DB[("PostgreSQL")]
    API -->|"Check revision and attempt"| Queue
    API -->|"Approved dry run"| WF["Temporal · ProjectJobWorkflow"]
    WF --> Activity["ProjectActivities.execute"]
    Activity --> Host["ProgramHosts · recheck owner"]
    Host --> DB
    Host --> Dispatch["ProjectHost.execute · dispatch_project_job"]
    Dispatch -->|"Generation"| Tools["Pinned speech or video worker"]
    Tools --> Assets["Private clips and tracks"]
    Assets -->|"Operator imports rights-cleared inputs"| Assembly["FFmpeg assembly"]
    Dispatch -->|"Assembly job"| Assembly
    Assembly --> Files["Master, captions and receipt"]
    Files -->|"Verify hashes and access"| API
    Files --> Review["Local playback and revision review"]
    Review -->|"Separate export jobs"| Profiles["Local destination checks"]
```

The [HTTP handler](../../src/salience/api/routes/hosted_project.py) binds approval to a specific command. Temporal carries the command and result metadata. Media stays in private storage. [ProjectJobWorkflow](../../src/salience/workflows/project.py) calls an activity that checks [current program access](../../src/salience/creative/project_host.py) and dispatches through the [project queue](../../src/salience/creative/project_queue.py). The registry separates project and exchange paths. Each worker needs the same registration and trusted tools.

After a lost submit response, retry the identical request and inspect the job. Reconcile interrupted work before resuming. A missing generation pin requires a new job after provider configuration. No automatic switch occurs. The [review tool](../../src/salience/creative/project_review.py) binds the revision and exported bytes to the review. Local profile checks do not send files to platforms.

## Workflow and adapter boundaries

- **Intelligence.** The worker uses offline fixture sources by default. Configured RSS feeds or RSS search endpoints supply optional source material over HTTPS. The connector checks the allowed hostnames and applies the configured timeout and response size limits. Intelligence and selected-opportunity brief runs have their own API entry points. [Worker setup](../../src/salience/workflows/worker.py) · [RSS connector](../../src/salience/research/rss.py) · [Intelligence routes](../../src/salience/api/routes/intelligence.py)
- **Creative and publication.** Niche-only dry-run creative work records the script and direction and skips provider submission. A brief with valid structured video intent yields a production plan with shots, then ends with `video_intent_production_unavailable` before rendering. Governed publication uses a separate request that refers to an existing ready package, account, approval and budget. The single-host worker supplies an in-process fixture publisher. [Creative workflow](../../src/salience/workflows/creative.py) · [Publication workflow](../../src/salience/workflows/publication.py) · [Control-plane adapter](../../src/salience/api/dependencies.py)
- **Other configurations.** The base Compose file places Garage in the optional `storage` profile. Isolated P0, the opt-in signed V4 fixture routes, and routed publication qualification have separate configuration and entry points. [Base Compose configuration](../../compose.yaml) · [App factory](../../src/salience/api/app.py) · [P0 configuration](../../compose.p0.yaml) · [Routed publication configuration](../../deployment/v4/compose.routed-publication.yaml)

The earlier diagrams remain available in the [architecture design archive](../design/README.md), the [V4 implementation blueprint](../v4/IMPLEMENTATION-BLUEPRINT.md#v4-overview), and the [historical Phase 1–9 interactive map](../salience-phase-1-9.architecture.html).

## Governance and recovery

The [legacy publication contract](../v4/legacy-dispatch-contract.md#governed-publication-stage) separates `CreativeService` from `YouTubePublisherAdapter`. The fixture has no live social publishing. The official YouTube Data API private-session design does not publish a video. Live providers are disabled by default.

The earlier handoff made `ReadyToPublishPackage@v1` the only valid Phase-9 publishing input. A changed approval creates a new distribution and ready-package version. A package alone grants no authority. Check current rights, profile, disclosure, policy, approval, zero budget, account and G3 permit. Require `legacy:publication` and `legacy:publication:account:<UUID>`. Only `legacy:publication:reconcile:account:<UUID>` grants separate receipt readback. An expired permit cannot be renewed. A missing receipt does not authorize resubmission. Preserve conflicting close and publication evidence for typed recovery.

Migration `0009_governed_publication` and later hardening introduced triggers that reject direct mutation of approved decisions. [Item 7](../v4/item7-evidence.json) covers identity and hold protections. Migrations 0040 and 0041 preserve account, receipt and paired schedule identities. Never downgrade populated data to weaker protections. Keep compatible workers for patched histories, retain sidecars and disable opt-in drivers during rollback. Continue-As-New preserves queued messages, original deadlines and message limits. [Runtime and wait contract](../v4/IMPLEMENTATION-BLUEPRINT.md#p1-item-6-local-runtime-and-wait-contract)
