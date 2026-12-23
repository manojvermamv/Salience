# Steady Goals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An unattended goal gets over passing trouble by itself, runs on a timetable, says yes only on checks that ran, and leaves a record that shows if it was changed.

**Architecture:** Four small parts without any step logic (`holds`, `timetable`, `permissions`, `record`) are built first, each pure or with an in-memory and a PostgreSQL form. Then the base's step machine uses them, together with `checks`, the reviewer that rests on results.

**Tech Stack:** Python 3.13, pydantic, FastAPI, PostgreSQL, zoneinfo.

**Spec:** `docs/superpowers/specs/2026-12-23-steady-goals-design.md`

## Global Constraints

- No new dependency. No code copied from another project.
- New modules pass `mypy --strict` and join both strict lists (`pyproject.toml`, `tests/unit/test_base_typing.py`).
- Database changes touch only `base_*` tables; new columns have defaults, so rows written by older code still read.
- A goal that uses none of this behaves as before. Its tests pass unchanged, except where a hold now has a cause.
- An automatic try never repeats finished or paid work, and never counts as one of the owner's resumes.
- Text shown to a person is a full, plain sentence with no ids, codes or secrets.
- Never read any `.env*` file, `secrets/` or `credentials/`. Nothing is sent, spent or downloaded.
- Commit messages say what changed for the user, and end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.

## Review Focus

- The clock jumps: a sleeping Mac, a restart in the middle of a wait, the night the clocks change.
- Two API processes that see the same due time or the same permission at the same moment.
- A stop between "due" and "started".
- A permission used up by a request whose save was lost.
- A record entry written while another is being written.

---

### Task 1: Causes, timetable, permissions and record

Touches no file that another task changes, so it can be built at any time.

**Files:** Create `src/salience/base/holds.py`, `timetable.py`, `permissions.py`, `record.py`, `postgres_record.py`. Test `tests/unit/test_base_holds.py`, `test_base_timetable.py`, `test_base_permissions.py`, `test_base_record.py`, `tests/integration/test_base_record.py`.

**Interfaces:**
- `holds.Cause = Literal["passing", "needs_setup", "needs_owner", "nothing_to_do"]`; `holds.Hold(cause, sentence, answers: tuple[str, ...] = (), part: str | None = None, wait_seconds: float | None = None)`, where `part` names what has to be set up, such as `claim_judge` or `place:youtube`.
- `holds.WAITS = (60, 600, 3600)`; `holds.next_try(hold, tries: int, now) -> datetime | None`: only for `passing`, `wait_seconds` when it is longer than the wait of that try and at most 6 hours, None after three tries. `holds.gave_up(hold) -> Hold`: `needs_owner`, with what was tried: "The feeds could not be reached. Tried 3 times in 71 minutes." `holds.trying_again(at, tries, time_zone) -> str`: "Trying again at 14:20 (2 of 3)."
- `holds.cause_of(stage, code: str | None) -> Cause`: one table from the codes that runs give to a cause. An unknown code is `needs_owner`.
- `timetable.Timetable(every: str, at: str | None, time_zone: str)`: `every` is `1h` to `720h` or `1d` to `31d`; `at` only with days; a real IANA zone. `timetable.next_start(timetable, after: datetime, last: datetime | None) -> datetime`: always later than `after`, one step however long the system was off. A time that does not exist on the night the clocks change is the first moment after the gap; one that exists twice is the first.
- `timetable.may_start(*, stopped, paused, unfinished: int, month_committed_micros, month_limit_micros: int | None, cycle_limit_micros) -> Skipped | None` with a sentence; `timetable.month_start(now, time_zone)`; `timetable.should_pause(results: Sequence[StartResult]) -> bool`: the last three were each skipped or without a result.
- `permissions.Permission(permission_id, goal_id, gate: Literal["create", "publish"], most_micros, uses, used, until, places: tuple[str, ...], goal_sha256, given_by, given_at, taken_back_at)`; `permissions.refusal(permission, *, gate, price_micros, places, goal_sha256, now) -> str | None`; at most 90 days; `goal_sha256` covers the whole goal but its timetable. `PermissionStore` with an in-memory form: `give`, `use(permission_id, request_id) -> bool` (atomic; the same request counts once), `take_back`, `of_goal`.
- `record.Entry(seq, workspace_id, at, kind, who, says, detail, before_sha256, sha256)`; `record.digest(entry)` over sorted JSON of everything but `sha256`; the first entry follows 64 zeros. `record.check(entries) -> Broken | None` names the first that does not fit: changed, missing, or out of place. `Record` protocol: `append(workspace_id, kind, who, says, detail)`, `entries(workspace_id, after=0, limit=500)`, `latest(workspace_id)`. `postgres_record.append(connection, ...)` works inside the caller's transaction and lets one writer at a time extend a workspace's chain. `postgres_record.TABLES` and `permissions` tables are text for the migration in Task 2. No secret can enter: `detail` with a key that looks like one (`token`, `secret`, `password`, `key`) is refused.
- [ ] For each part: failing tests, code, commit. `next_start` is tried on every hour of a year in `Europe/Berlin`, `America/New_York`, `Asia/Kolkata` and `Australia/Lord_Howe`. 20 writers at once give one unbroken chain on PostgreSQL. Changing, removing, adding or swapping any one entry is found.

### Task 2: The base goes on by itself

After posting Task 4.

**Files:** Create `src/salience/base/checks.py`, `src/salience/base/starts.py`, `migrations/versions/0071_base_steady.py`. Modify `src/salience/base/contracts.py`, `payloads.py`, `store.py`, `postgres.py`, `orchestrator.py`, `approvals.py`, `panic.py`, `runtime.py`, `notifications.py`; `src/salience/studio/postgres.py` and `src/salience/posting/postgres.py` (record entries only); routes, client, commands, docs. Test `tests/unit/test_base_checks.py`, `test_base_steady.py`, `tests/integration/test_base_steady_cycle.py`, `tests/e2e/test_base_steady_api.py`.

**Interfaces:**
- Every `_held` takes a `Hold`. `cycles.hold_cause`, `cycles.retry_at`; cycle data `auto_tries: dict[str, int]`, cleared when the stage is left. The run's key counts `attempts` and `auto_tries` together, so a new try is a new run. A run asked to stop must have ended before a new try.
- `tick` picks up held cycles whose `retry_at` has come, saved with the revision check so that one process wins. `needs_setup` is looked at again every 5 minutes by asking that part's own free check. The older creative step without a video never tries again by itself.
- `ended_empty` joins `CycleState` and `TERMINAL_STATES`, with every place in `reports/base-map.md` part D.
- `checks.look(gate, goal, subject, results) -> Passed(says, basis: tuple[str, ...]) | Failed(hold) | AskPerson(says)`, called before a request is opened. `Passed` opens the request and answers it as `checks`; `Failed` holds the cycle, so nothing finished is lost; `AskPerson` makes it a person's request. Disputed claims are taken out before the request is made; claims that may blame someone are taken out as the claims design says. The stand-in that always says yes becomes `NoChecksReviewer`, used only when no judge is set and the goal is a fixture's.
- `GoalFields.every`, `at`, `time_zone`, `month_limit_micros`; columns `next_start_at`, `timetable_paused_reason`, `last_starts` on goals. `starts.start_due(now)` runs in the base's loop: it moves `next_start_at` and makes the cycle in one transaction that also reads `stopped`.
- `base_permissions`, `base_record` tables. A decision, the start of a paid take, a send, each outcome and each stop append to the record in the transaction that saves them. The latest hash goes to the log and into each notification.
- `StopAllResult.work: list[Work]` with `Work(what, state: Literal["stopped", "cannot_stop", "already_out"], may_cost_micros, address, says)`; `all_quiet` only when every worker has confirmed.
- Notifications: one when asked, one at half its time, one when it ran out.
- Commands: `content base goal every|pause|unpause`, `allow|allowed|take-back`, `record check`, with routes and client methods.
- From Task 1's report (`reports/steady-1.md`, with the table of all holds): `src/salience/workflows/intelligence.py` gives a failed feed a code, and `posting.checks.Problem` says whether a place is not connected or the post does not fit; both files belong to this task. `record check` uses `check_all` with `base_record_heads`. The PostgreSQL form of `PermissionStore` is built here.
- An outage of the database or Temporal does not park a cycle by itself: a tick that failed for that reason is `passing` and follows the same waits.
- An automatic try is not a resume. It keeps the open request and its answer, so an outage while waiting never asks a question again, and a "no" given meanwhile stays a no. After an outage it keeps the stored job id and key, so a brief, creative or publication step is looked at again and never started a second time because of an outage. Tests: an outage at each gate followed by a yes, a no and an expiry; an outage in each running step.
- An outage builds its `passing` hold directly, not through `cause_of`. `next_start` gets the stored time in every round, not only when a start is due. The log names the newest entry's number as well as its hash, and only after the commit. A post is recorded by its id, since addresses lose their query.
- [ ] Steps, each with failing tests first: causes for every existing hold; automatic tries; setup checks; `ended_empty`; the reviewer `checks`; timetable; permissions; record; stop proof; reminders; routes and commands; docs.

### Task 3: Prove it

- [ ] The seven points under "Done when" in the spec, from a fresh state through the command line.
