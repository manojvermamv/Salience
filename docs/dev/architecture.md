# Architecture

Salience is a FastAPI control plane, a Temporal server and worker, and PostgreSQL. As it is set up here, everything is a fixture: nothing is paid and nothing is posted. A stack that is given a paid tool (`STUDIO_TOOLS`) or an outside place (`POSTING_PLACES`) with its keys pays and posts for real, each time with a person's yes, given then or [ahead of time](base-contract.md#allowing-ahead-of-time). `SALIENCE_EFFECTS_ENABLED=false` holds neither back: it is about the older publication lane.

## Services

```mermaid
flowchart TB
    Client["API client"] --> API["FastAPI control API"]
    API -->|"start workflows"| Temporal["Temporal"]
    API <-->|"jobs, base state"| DB[("PostgreSQL")]
    Temporal <-->|"workflow and activity tasks"| Worker["Salience worker"]
    Worker -->|"job state, outputs"| DB
    Temporal -->|"workflow history"| DB
    Worker -.->|"configured effects"| Mock["Mock effect provider"]
    Worker -.->|"optional HTTPS RSS fetches"| Sources["RSS sources"]
```

The Docker stack ([compose.yaml](../../compose.yaml) plus [the single-host overlay](../../deployment/v4/compose.single-host.yaml)) publishes only the API, on loopback. The [local stack](base-contract.md#run-it-on-a-mac-without-docker) runs the same services as host processes.

## A request

`create_configured_app` ([app.py](../../src/salience/api/app.py)) builds the app with a `TemporalControlPlane` ([control_plane.py](../../src/salience/workflows/control_plane.py)). A route checks the bearer token and scope, then the control plane writes a job record in PostgreSQL (keyed by idempotency key) and starts a Temporal workflow. The route returns 202 with a job ID. The worker ([worker.py](../../src/salience/workflows/worker.py)) runs the workflow and saves state to PostgreSQL. Clients read the job back through the API.

## The four stages

Research, creative and publication are runs: Temporal workflows started through the control plane. The brief stage is one only for a video: then it starts a run that plans it.

1. Research (intelligence): `IntelligenceLoopWorkflow` ([intelligence.py](../../src/salience/workflows/intelligence.py)) collects signals, scores opportunities, proposes claims and writes a first content brief. Sources are offline fixtures unless RSS feeds are configured. What feeds return is used only when a relevance judge ([relevance.py](../../src/salience/research/relevance.py)) says it is about the goal's topic. The judge is a program named by `RELEVANCE_JUDGE_COMMAND`, so any model can do it; with none set, no feed source is used ([the topic check](self-hosting.md#the-topic-check)).
2. Brief: the base re-issues the research run's brief with its claims as checked, in place and with no workflow ([the brief step](base-contract.md#the-brief-step)). On a stack with tools that make videos, a goal with a video intent then starts `VideoWorkflow` ([video.py](../../src/salience/workflows/video.py)), which writes and prices the video ([videos](base-contract.md#videos)).
3. Creative: `CreativeProductionWorkflow` ([creative.py](../../src/salience/workflows/creative.py)) records a script and direction. The fixture API refuses non-dry-run creative runs, so a default run ends at a dry-run step. A video that was planned is made by a second `VideoWorkflow` instead.
4. Publication: `GovernedPublicationWorkflow` ([publication.py](../../src/salience/workflows/publication.py)) takes an existing ready package, account, approval and budget. The fixture worker supplies an in-process fixture publisher.

## The base orchestrator

The base ([base/](../../src/salience/base/)) sits above the stages. A goal has an operating mode and an owner. The `Orchestrator` starts the research, creative and publication runs, and the two runs of a video, through the control plane and polls their state, has the control plane write the brief in place, opens approval gates between stages, and writes a timeline line for each step. A background runner (`run_forever`, started in the app lifespan unless `BASE_RUNNER_ENABLED=false`) moves cycles forward. Rules and routes are in the [base contract](base-contract.md).

```mermaid
flowchart LR
    Goal["Goal and mode"] --> R["Research"]
    R --> G1{"evidence gate"}
    G1 --> B["Brief"]
    B --> G2{"create gate"}
    G2 --> C["Creative"]
    C --> G3{"publish gate"}
    G3 --> P["Publication"]
```

The mode sets how far a cycle goes and who answers each gate (a person or the automated policy).

## Where state lives

- PostgreSQL: jobs, intelligence, creative and publication records, audit and cost records, and base goals, cycles, approvals and notifications. Schema changes are Alembic migrations in `migrations/`. Temporal also keeps its workflow history here in the Docker stack.
- Temporal: workflow execution state. The worker polls the task queue named by `WORKER_TASK_QUEUE`.
- Object storage (optional S3-compatible, Garage in the `storage` compose profile) and private project directories hold media for [creative projects](creative-projects.md).
