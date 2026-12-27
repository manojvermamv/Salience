# Developer guide

This guide takes you from a fresh copy of the code to your first tested change.

## Set up

You need Git, [uv](https://docs.astral.sh/uv/), PostgreSQL, Temporal and FFmpeg. On a Mac, [Homebrew](https://brew.sh) has the last three. For Linux, see [install and start](../guide/install.md).

1. Install the programs:

   ```bash
   brew install postgresql@17 temporal ffmpeg
   ```

2. Go to the folder of the code and make a Python environment. The version it needs stands in [pyproject.toml](../../pyproject.toml) under `requires-python`:

   ```bash
   uv venv --python 3.13 .venv
   ```

3. Install Salience with its test tools:

   ```bash
   uv pip install --python .venv/bin/python -e '.[dev]'
   ```

4. See that it works:

   ```bash
   .venv/bin/content --help
   ```

## Start the stack

The stack is the API, the worker, PostgreSQL and Temporal, all on your computer. Follow [install and start](../guide/install.md).

Code changes count only after a restart. Stop the stack:

```bash
scripts/dev-local-stack.sh down
```

Then start it with the same settings as before. If you run Salience as a service, see [always on](../guide/always-on.md) first.

## Where things live

All code is in [src/salience/](../../src/salience/).

| Folder or file | Its job |
| --- | --- |
| `shared/`, with `told.py`, `programs.py` and `config.py` beside it | What every part uses: the clock, wording, the record, trace ids, errors for people, settings |
| `governance/` | Budgets and what was spent |
| `research/` | Finds articles, reads them and compares what they say |
| `minds/` | Connects AI models, or lets an agent answer in their place |
| `intelligence/` | Keeps claims and writes the brief |
| `agents/` | Runs the steps of research as small agents |
| `studio/` | Makes videos, texts and slides, with tools that can be swapped |
| `posting/` | Posts, reads comments and numbers, and learns |
| `base/` | Goals, cycles, approvals, spending and timetables |
| `workflows/` | The work that runs in the worker, on Temporal |
| `api/` | The HTTP API and the web page |
| `sdk/` | The Python client |
| `mcp/` | The tools for an AI agent |
| `cli.py`, `base_cli.py`, `base_cli_commands.py` | The `content` command |

The parts stand in one line, and each may use only the parts before it. [test_import_directions.py](../../tests/unit/test_import_directions.py) keeps that rule and names the line.

Outside `src/`: database changes are in [migrations/](../../migrations/), tests in [tests/](../../tests/), and the Mac's own extra tools in [tools/](../../tools/). Everything else runs the same on a Mac and on Linux, so write new tools in Python.

## Make a change

1. Make a topic branch:

   ```bash
   git switch -c my-change
   ```

2. Write a test that fails, then the code that makes it pass. [Testing](testing.md) shows how to run it.

3. Keep the order of the packages. This test tells you when an import goes the wrong way:

   ```bash
   TEST_DATABASE_URL=none TEST_TEMPORAL_TARGET=none .venv/bin/python -m pytest -q tests/unit/test_import_directions.py
   ```

4. Run the tests of every part that you touched.

5. Check the types of the packages that you touched, for example:

   ```bash
   .venv/bin/python -m mypy src/salience/posting
   ```

   Steps 3 to 5 in one command, with the test files of your change:

   ```bash
   scripts/check.sh tests/unit/test_posting_rules.py
   ```

6. Update the guide that describes what you changed, then follow [CONTRIBUTING.md](../../CONTRIBUTING.md).

## Read next

- [Architecture](architecture.md): the parts, and how work travels
- [The base](base.md): its rules and its API
- [Write a studio tool](studio-tools.md)
- [Add a place to post](posting-places.md)
- [Add a research tool](research-tools.md)
- [Testing](testing.md)
- [Coding habits](habits.md): how every change is kept small and clean
- [Words](words.md): what each word means in the guides and in the code
- [Decisions](decisions.md): choices that look odd and are meant
- [After an upgrade](upgrading.md)
