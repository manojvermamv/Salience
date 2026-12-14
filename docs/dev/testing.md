# Testing Salience

Run the commands from the repository root in the [developer Python environment](README.md#install-the-project). The normal regression lane uses fixtures and excludes live tests. [CI workflow](../../.github/workflows/v4-documentation.yml)

Media tests require both `ffmpeg` and `ffprobe` on PATH. Check `ffmpeg -version` and `ffprobe -version` before running the full suite. Missing binaries can cause tests to stop before checking provider limits or cancellation.

## Test services

The pytest session starts PostgreSQL and Temporal through the base Compose file and migrates the test database before running tests. This setup runs for individual pytest files as well as the full suite. It connects to the containers' network addresses directly. Use Linux Docker networking, or provide both `TEST_DATABASE_URL` and `TEST_TEMPORAL_TARGET` for reachable disposable test services. The test hook skips service startup and migrations when both variables are set, so provision the schema beforehand. Some migration tests create and drop additional databases. [Pytest provisioning](../../tests/conftest.py)

## Run a focused test or regression suite

For the full suite, run `bash scripts/verify-non-live.sh`. It creates and cleans up a unique Compose project unless both disposable endpoints are supplied. A single endpoint is rejected.

For focused tests, define this Bash function from the repository root to manage services created by the pytest hook. It gives each invocation a unique Compose project and removes that disposable project's containers and volumes when the command exits. If both test endpoints are set, the function leaves those externally provisioned services alone.

```bash
salience_test_run() (
  salience_test_project="salience-tests-$(python -c 'from uuid import uuid4; print(uuid4().hex)')" || exit
  export COMPOSE_PROJECT_NAME="$salience_test_project"
  export SALIENCE_DEPLOYMENT_MODE=fixture
  if [[ -z ${TEST_DATABASE_URL:-} || -z ${TEST_TEMPORAL_TARGET:-} ]]; then
    trap 'docker compose --project-name "$salience_test_project" down --volumes || exit 1' EXIT
  fi
  "$@"
)

salience_test_run python -m pytest -q tests/unit/test_single_host_compose.py
```

The focused Compose tests inspect rendered configuration. The pytest provisioner still starts its test services unless both test endpoints were provided. For a clean build, API check, and persistence check in its own disposable deployment, run `./scripts/smoke-single-host.sh` from a clean checkout. It removes the deployment and volume it creates when it exits. [Compose tests](../../tests/unit/test_single_host_compose.py) · [Single-host smoke script](../../scripts/smoke-single-host.sh)

## Optional browser tests

Install the browser extra and headless Chromium to run browser-marked fixture tests. CI uses `--with-deps` during Chromium installation to install Linux system dependencies.

```bash
python -m pip install -e '.[dev,browser]'
python -m playwright install chromium --only-shell
salience_test_run python -m pytest tests/integration/test_browser_evidence.py -m browser -v
```

Run `salience_test_run bash scripts/verify-browser-evidence.sh` to capture evidence from the provisioned browser environment. It writes evidence under `artifacts/browser-evidence/` by default. [CI workflow](../../.github/workflows/v4-documentation.yml)

## Current references

Use `git rev-parse --verify HEAD^{commit}` to freeze a checkout and `python -m alembic heads` for the source migration head. Compare against the running image and database separately. Read package metadata from [pyproject.toml](../../pyproject.toml). The API schema version has its own lifecycle.

For authorized GitHub readback run `python3 docs/v4/verify_repository.py --output <private-report-path>`. The checker resolves the origin, default branch and HEAD. For a different reviewed target supply `--repository OWNER/REPO --target-branch BRANCH --commit REVISION`. The report records the selected identities. Each observed GitHub suite containing required jobs must have both results. A retry replaces only its own job in that suite. Incomplete check inventories hold the decision. Separate approval is still required.

Stage reviewed paths first. Run `python3 docs/v4/refresh_references.py` to detect drift, then use `--write` to refresh the working tree and inspect the diff before staging it. The tool reads working bytes for tracked paths. It derives the source lock, migration head, current handoff table and inventory in dependency order. Required root build files come from the checker’s input list. The local refresh compares protected rows against HEAD, including their classifications and checksums. Stop on protected evidence changes and request independent review. A refresh provides no qualification or gate approval.

## Documentation checks

```bash
python3 docs/v4/test_agenttube_reference.py
python3 docs/v4/verify_agenttube_reference.py
python3 docs/v4/test_repository_refs.py
python3 docs/v4/test_reference_contracts.py
python3 docs/v4/test_refresh_references.py
python3 docs/v4/refresh_references.py
python3 docs/v4/test_checks.py
python3 docs/v4/check.py --self-test
```

The checker compares the implementation evidence against the recorded candidate, checks documentation links and archives, and runs negative controls in self-test mode. A change in hashed application inputs can require updating current evidence through the [qualification process](../v4/IMPLEMENTATION-BLUEPRINT.md#current-execution). [Documentation checker](../v4/check.py)

## Historical checks

Use isolated fixture services for `bash scripts/verify-phases-7-8.sh` and `bash scripts/verify-phase-9.sh`. The fixtures exercise explicit budget reservations and actual-cost settlement. Check the stored records for durable reservation/actual settlement and verified webhook deduplication. The [Phase 1–9 map](../salience-phase-1-9.architecture.html) records that scope. Browser input remains `untrusted_external`. External acceptance remains NOT RUN. See [current evidence](../v4/validation.md#self-host-reconciliation).
