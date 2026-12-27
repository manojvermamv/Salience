# Testing

This guide shows how to run the tests that belong to your change.

Run everything from the root of the repository, after the [setup](README.md#set-up). **Always name the test files.** The whole tree takes long.

## Unit tests

They need no PostgreSQL and no Temporal. The two settings say so:

```bash
TEST_DATABASE_URL=none TEST_TEMPORAL_TARGET=none .venv/bin/python -m pytest -q tests/unit/test_posting_rules.py
```

- Tests that make or measure media need `ffmpeg` and `ffprobe`. Tests of drawn scenes and lettering need Google Chrome or Chromium.
- A few unit tests also try PostgreSQL, and skip themselves when there is none.

To check a change in one go, name its test files. This also runs the import rule and checks the types of every source file that you changed. It prints one line when all is well:

```bash
scripts/check.sh tests/unit/test_posting_rules.py
```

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

## Two copies of the code at once

A second worktree, or a second agent, needs its own of everything that the first one holds:

- **Its own environment:** make a `.venv` in the worktree, as the [setup](README.md#set-up) shows.
- **Its own stack:** give `up` another folder and other ports, for example `API_PORT=8010 PG_PORT=55442 TEMPORAL_PORT=7243 scripts/dev-local-stack.sh up ~/salience-second`. Use the same folder for `down`.
- **Its own test database and test Temporal**, if it runs integration tests.

Unit tests need none of this and can run in both. Anything that needs the stack runs in one copy at a time unless each has its own.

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
| pytest runs `docker compose up` | `TEST_WITH_DOCKER=1` is set. Without it pytest starts nothing |
| The connection to PostgreSQL is refused, or its address is not valid | It is an integration test, and `TEST_DATABASE_URL` is `none` or wrong |
| A table or column does not exist | The test database lacks a migration. See above |

## Everything, as the build server does it

[verify-non-live.sh](../../scripts/verify-non-live.sh) runs all tests that are not live. Without test services of your own it sets `TEST_WITH_DOCKER=1`, so PostgreSQL and Temporal start in Docker, and removes them at the end. It reaches the containers by their own network addresses, so that part needs Linux. The files in [.github/workflows/](../../.github/workflows/) say what the build server runs.
