# Testing

This guide shows how to run the tests that belong to your change.

Run everything from the root of the repository, after the [setup](README.md#set-up). **Always name the test files.** The whole tree takes long, and parts of it need Docker.

## Unit tests

They need no PostgreSQL and no Temporal. The two settings stop pytest from starting Docker:

```bash
TEST_DATABASE_URL=none TEST_TEMPORAL_TARGET=none .venv/bin/python -m pytest -q tests/unit/test_posting_rules.py
```

- Tests that make or measure media need `ffmpeg` and `ffprobe`. Tests of drawn scenes and lettering need Google Chrome or Chromium.
- A few unit tests also try PostgreSQL, and skip themselves when there is none.

## Integration tests

They use a real PostgreSQL, and some use Temporal. Never point them at the Temporal server of a running stack: its worker and the tests would get in each other's way.

1. Get a test database. The local stack keeps one, `salience_test`, beside its own, and brings its tables up to date at each start. So start the stack once, as [install and start](../guide/install.md) shows.

2. In a second terminal, start a Temporal server only for the tests, on a free port. It forgets everything when you stop it with Ctrl+C:

   ```bash
   temporal server start-dev --headless --ip 127.0.0.1 --port 7399
   ```

3. In the first terminal, say where both are. Change the PostgreSQL port if you started the stack with another `PG_PORT`:

   ```bash
   export TEST_DATABASE_URL=postgresql://salience:salience@127.0.0.1:55432/salience_test
   ```

   ```bash
   export TEST_TEMPORAL_TARGET=127.0.0.1:7399
   ```

   ```bash
   export SALIENCE_DEPLOYMENT_MODE=fixture
   ```

4. Run the files that you need:

   ```bash
   .venv/bin/python -m pytest -q tests/integration/test_studio_store.py
   ```

**Run them one after the other.** Many tests make schemas, tables or whole databases in the same PostgreSQL. Two runs at once can block or break each other.

When you wrote a new migration, bring the test database up to date:

```bash
DATABASE_URL="$TEST_DATABASE_URL" .venv/bin/python -m alembic upgrade head
```

Tests in `tests/e2e` follow a longer path through several parts. Some need no services and others need both, so run them like integration tests.

## Stand-ins

No normal test talks to a real service. [tests/support/](../../tests/support/) has what stands in for them:

- **Services:** small web servers on your computer, written from each network's or provider's own description, such as [place_services.py](../../tests/support/place_services.py) and [studio_services.py](../../tests/support/studio_services.py). They keep what they were given, so that a test can count what was really sent.
- **Contracts:** checks that every tool or place has to pass: [tool_contract.py](../../tests/support/tool_contract.py), [place_contract.py](../../tests/support/place_contract.py) and [talk_contract.py](../../tests/support/talk_contract.py).
- **Worlds in memory:** the base, its stores and the clock without a database, such as [base_fakes.py](../../tests/support/base_fakes.py).

A stand-in shows that the code follows the description. It does not show that the real service behaves that way. See [what works today](../../README.md#what-works-today).

Tests in `tests/live` do use real services or this Mac's own models. Read a file before you run it.

## If a test fails before it begins

| What you see | What it means |
| --- | --- |
| pytest runs `docker compose up` | One of the two `TEST_` settings is missing. Set both |
| `No such file or directory: 'docker'`, or Docker cannot be reached | An older test that needs Docker. Search the file for `docker` to be sure |
| `No module named pip` | An older test that installs a package. An environment made by `uv` has no pip |
| The connection to PostgreSQL is refused, or its address is not valid | It is an integration test, and `TEST_DATABASE_URL` is `none` or wrong |
| A table or column does not exist | The test database lacks a migration. See above |

If your change is not near the older code, a failure of the second or third kind is not yours.

## Everything, as the build server does it

[verify-non-live.sh](../../scripts/verify-non-live.sh) runs all tests that are not live. Without test services of your own it starts PostgreSQL and Temporal in Docker, and removes them at the end. It reaches the containers by their own network addresses, so that part needs Linux. The files in [.github/workflows/](../../.github/workflows/) say what the build server runs.
