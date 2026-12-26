# Salience developer guide

Use Python 3.13 and Git. Docker is needed for the single-host stack and for test-managed PostgreSQL and Temporal, unless you use the [local stack](base-contract.md#run-it-without-docker).

## Install

```bash
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
```

```bash
content --help
```

## Where things live

Code is in `src/salience/`:

- `api/`: FastAPI app (`app.py`), the fixture routes' scope check (`dependencies.py`), routers (`routes/`).
- `workflows/`: Temporal workflows, activities and the worker (`worker.py`).
- `base/`: the base contract: orchestrator, approval policy, store, notifications, runtime.
- `shared/`: what every part uses: the clock, common wording, the record, how a store reaches PostgreSQL. `tests/unit/test_import_directions.py` says which package may use which.
- `intelligence/`, `research/`: briefs, claims, scoring; research sources (RSS, fixtures).
- `minds/`: the connected model that checks, writes and looks ([connect a model](models.md)).
- `studio/`: making videos with tools that can be swapped ([how to write a tool](studio-tools.md), [connect an artist](artists.md)).
- `posting/`: putting a finished video in the places a goal names, and learning from its results.
- `creative/`: creative runs, projects, providers, local rendering and review.
- `publication/`: governed publication, providers and repository.
- `cycles/`, `governance/`: cycle records, scopes, audit and cost policy.
- `agents/`, `models/`: agent runs and the model gateway.
- `mcp/`: the tools an agent program gets ([page and agents](page-and-agents.md)).
- `db/`, `storage/`: SQLAlchemy models; object storage.
- `sdk/`, `cli.py`: Python client and the `content` command.
- `fixtures/`: mock effect provider used by the fixture stack.

Migrations are in `migrations/`; tests are in `tests/`.

## Run tests

See [testing](testing.md).

## Run a stack

- Docker: [self-hosting](self-hosting.md) and the [example deployment](example-deployment.md).
- No Docker: [base contract](base-contract.md).
- Always on, on a Mac: [starts with the computer, restarts what died, backs up each day](always-on.md).
- Use it: [the whole round](full-loop.md), with channels that run themselves, and [the page, and agents](page-and-agents.md). Call it: [API and CLI](api.md). Design: [architecture](architecture.md).
