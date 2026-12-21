# Salience developer guide

Use Python 3.13 and Git to work on the source. Install Docker and Compose if you will run the test-managed PostgreSQL and Temporal services or build the [single-host fixture stack](self-hosting.md). The Python environment and the Docker deployment are separate. [Package metadata](../../pyproject.toml) · [Test setup](../../tests/conftest.py)

## Install the project

From the repository root, create a virtual environment and install Salience with the developer dependencies.

```bash
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
python -m pip check
content --help
```

The editable install exposes changes in `src/salience/` to the local Python environment. The single-host wrapper builds an image from a clean, committed checkout. For changes you want to exercise in an image, use a separate clean checkout of the commit and an unused state directory. [Self-host wrapper](../../scripts/self-host.sh)

## Work on a change

- Use the [architecture guide](architecture.md) to find the API, workflow, worker, and persistence code.
- Run the [focused tests and non-live regression suite](testing.md) as appropriate for the change.
- Use the [fixture API and CLI](api.md) to exercise a running stack.
- Read the [base contract](base-contract.md) for operating modes, approval gates and a Docker-free local stack.

The `browser` extra and Chromium are needed for the browser-marked tests. Follow the [browser test setup](testing.md#optional-browser-tests) when your change affects the browser adapter.

## Optional fixture waits

Use `V4_FIXTURE_AUTOWAITS=1` only with `SALIENCE_DEPLOYMENT_MODE=fixture`, disabled effects, a private queue and an explicit `V4_FIXTURE_WAIT_OPERATOR` holding current `cycles:case_operator` in that workspace. Enroll retained cases explicitly. Notifications use the PostgreSQL fixture sink. [Wait contract](../v4/IMPLEMENTATION-BLUEPRINT.md#p1-item-6-local-runtime-and-wait-contract)

## Run a fixture or edit media

Follow [setup and operations](self-hosting.md) or the [example deployment](example-deployment.md), then try the [dry-run examples](../../examples/README.md). For editable shot plans, provider selection and private playback, see [creative projects](creative-projects.md). Check [remaining work](../remaining-work.md) before treating a rehearsal as qualification.
