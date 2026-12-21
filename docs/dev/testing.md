# Testing Salience

Run commands from the repository root in the [developer environment](README.md#install). Tests use fixtures; live tests are excluded from the normal run.

Some tests assume Linux or Docker networking and fail on macOS. Media tests need `ffmpeg` and `ffprobe` on PATH.

## Test services

The pytest session needs PostgreSQL and Temporal. Either:

- Let pytest start them with Docker Compose (`compose.yaml`) and migrate the test database. This reaches the containers by their network addresses, so it needs Linux Docker networking.
- Or set both variables to services you provisioned, with the schema already migrated. When both are set, pytest starts nothing.

```bash
export TEST_DATABASE_URL=postgresql://salience:salience@127.0.0.1:55432/salience_test TEST_TEMPORAL_TARGET=127.0.0.1:7233 SALIENCE_DEPLOYMENT_MODE=fixture
```

Those values match the [local stack](base-contract.md#run-it-on-a-mac-without-docker) (`scripts/dev-local-stack.sh up`). Setting only one is rejected by `verify-non-live.sh`, and pytest ignores it and starts Docker. Some migration tests create and drop extra databases.

## Focused tests

```bash
SALIENCE_DEPLOYMENT_MODE=fixture python -m pytest -q tests/unit/test_single_host_compose.py
```

With Docker provisioning, pytest leaves its Compose containers running. Remove them with `docker compose down --volumes`, or use the full-suite script, which cleans up.

## Full suite

```bash
bash scripts/verify-non-live.sh
```

It runs everything not marked `live`. Unless both test variables are set, it creates a unique Compose project and removes it on exit.

## Smoke test

```bash
./scripts/smoke-single-host.sh
```

Builds a disposable single-host deployment from a clean checkout, checks the API and persistence, and removes it. See `.github/workflows/single-host-smoke.yml`.

## Browser tests

```bash
python -m pip install -e '.[dev,browser]'
```

```bash
python -m playwright install chromium --only-shell
```

```bash
python -m pytest tests/integration/test_browser_evidence.py -m browser -v
```

`bash scripts/verify-browser-evidence.sh` captures browser evidence under a timestamped directory in `artifacts/browser-evidence/`.
