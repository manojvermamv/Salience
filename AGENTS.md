# Salience: instructions for coding agents

Read this first. The guides in docs/dev hold the details.

## Commands

Use `uv` and the project's `.venv`. Python is 3.13.

- Install: `uv venv --python 3.13 .venv` then `uv pip install --python .venv/bin/python -e '.[dev]'`
- Unit tests, always by file name:
  `TEST_DATABASE_URL=none TEST_TEMPORAL_TARGET=none .venv/bin/python -m pytest -q tests/unit/<file>`
- Import rule: run `tests/unit/test_import_directions.py` the same way after you add or move an import.
- Types: `.venv/bin/python -m mypy` with the source files you changed. Some older packages are not clean as a whole.
- All three in one: `scripts/check.sh tests/unit/<file>`. One line when all is well.
- Run it: `scripts/dev-local-stack.sh up`, then `.venv/bin/content base status`. Stop it with `scripts/dev-local-stack.sh down`.

## Traps

- Run unit tests with the two `TEST_` variables set to `none`, or with `scripts/check.sh`. Never set `TEST_WITH_DOCKER`.
- Never run the whole test tree. Name the files. Tests for a module are `tests/unit/test_<package>_<topic>.py`.
- Integration tests need the steps in docs/dev/testing.md. Run them one after the other, never two at once.
- Do not run files in `tests/live` unless the owner asks. They use real services.
- A code change counts only after the stack restarts. The always-on service runs its own copy of the code.
- Do not read `.env` files, `secrets/` or `credentials/`.

## Rules

- Work on a topic branch or an isolated worktree. Keep local changes that are not yours.
- Commit locally only. Push or merge into `main` only when the owner says so.
- Commit as the git author that this repository is set up with. Never change the author.
- Do not add an entry to `EXCEPTIONS` in the import test. Move the code.
- Do not skip, delete or loosen a test to make it pass. If a test looks wrong, stop and say why.
- Do not run a formatter over files. Match the style of the file you edit.
- Do not build on `start_creative` and `start_publication` in `src/salience/base/control.py`. They are left over
  from the first design. Ask before you change them.
- No local AI models. Connect a provider.
- Use a maintained library for a standard job. It must work on macOS and Linux. No GPL or AGPL code.
- Ask before you add a dependency. Pin it in pyproject.toml, or write beside it why it is a range.
- Guides are short steps in docs/guide and docs/dev. No ids, dates or counts. Remove a guide that is no longer true.
- The owner decides what is posted and what is paid. Never weaken an approval or a cost limit.

## Words

- docs/dev/words.md says what each word means in the guides and in the code. Read it before you name anything.
- `Place` and "program" each mean more than one thing. Check the import, and say which.
- Use the words the package already uses. Do not add a new word for an old thing.

## Read before you change

- Any change: docs/dev/habits.md
- Any package boundary: docs/dev/architecture.md
- A studio tool: docs/dev/studio-tools.md
- A posting place: docs/dev/posting-places.md
- A check (judge): docs/dev/checks.md
- A research tool: docs/dev/research-tools.md
- The base: docs/dev/base.md
- A migration or a workflow change: docs/dev/upgrading.md
- Tests, and a second worktree: docs/dev/testing.md
- A choice that looks odd: docs/dev/decisions.md

## How to work: the superpowers plugin

The `superpowers` plugin is active. Invoke the skill for the work before any response or action:

| Work | Skills, in this order |
| --- | --- |
| Build or implement | `superpowers:brainstorming`, then `superpowers:writing-plans`, then `superpowers:subagent-driven-development` |
| Debug | `superpowers:systematic-debugging` |
| Review | `superpowers:requesting-code-review` |
| Parallel tasks | `superpowers:dispatching-parallel-agents` |
| Branch wrap-up | `superpowers:finishing-a-development-branch` |
| Testing | `superpowers:test-driven-development` |

- Say "Using [skill] to [purpose]" before you apply a skill.
- Keep tasks small, with one commit for each task.
- For a bug, write a test that fails for the bug, then fix it.

## Done means

- You ran the named tests, the import test and mypy for the touched packages in this session.
- You show the commands and their results.
- The guide changed if the behaviour changed.
- The old code path is removed, or you say what is left.
